# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""v213_863_charges: upgrades, is idempotent, downgrades and matches the ORM."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.modules.local_charges.models import LocalChargeCalculation, LocalChargeRule
from tests._pg import transactional_session

_PATH = Path(__file__).resolve().parents[3] / "alembic/versions/v213_863_charges.py"
_TABLES = (LocalChargeCalculation.__table__, LocalChargeRule.__table__)


@pytest.mark.asyncio
async def test_upgrade_idempotent_downgrade_and_match_with_the_models(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = importlib.util.spec_from_file_location("local_charges_migration", _PATH)
    assert spec is not None
    assert spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    async with transactional_session(disable_fks=True) as session:

        def run(sync_session) -> None:
            connection = sync_session.connection()
            for table in _TABLES:
                connection.execute(sa.text(f"DROP TABLE IF EXISTS {table.name} CASCADE"))
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
            migration.upgrade()
            migration.upgrade()
            inspector = sa.inspect(connection)
            for table in _TABLES:
                columns = {c["name"]: c for c in inspector.get_columns(table.name)}
                assert set(columns) == {c.name for c in table.columns}, table.name
                for column in table.columns:
                    found = columns[column.name]
                    assert found["nullable"] == column.nullable, column
                    if isinstance(column.type, sa.Numeric):
                        assert (found["type"].precision, found["type"].scale) == (
                            column.type.precision,
                            column.type.scale,
                        ), column
                    elif isinstance(column.type, sa.String) and column.type.length:
                        assert found["type"].length == column.type.length, column
                assert {i.name for i in table.indexes} <= {i["name"] for i in inspector.get_indexes(table.name)}
            uniques = {u["name"] for u in inspector.get_unique_constraints(LocalChargeRule.__tablename__)}
            assert "uq_oe_local_charges_rule_chain_version" in uniques
            migration.downgrade()
            migration.downgrade()
            assert not {t.name for t in _TABLES} & set(sa.inspect(connection).get_table_names())

        await session.run_sync(run)
