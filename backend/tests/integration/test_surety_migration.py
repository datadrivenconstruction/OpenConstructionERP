# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The surety revision adds nullable columns only, runs twice, and can be undone."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect

from tests._pg import transactional_session

_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/v214_955_surety.py"
_ADDED = {
    "oe_guarantees_guarantee": {
        "performance_cover",
        "payment_cover",
        "premium_estimated",
        "premium_source",
        "premium_actual",
    },
    "oe_contracts_security": {"performance_cover", "payment_cover"},
    "oe_changeorders_order": {"bond_premium_estimate", "bond_premium_actual"},
    "oe_solicitation_estimate_line": {"source_bond_id"},
}
_INDEX = "ux_solicitation_estimate_line_bond"


@pytest.mark.asyncio
async def test_upgrade_runs_twice_and_downgrade_removes_it(monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("surety_revision", _PATH)
    migration = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(migration)
    async with transactional_session(disable_fks=True) as session:

        def run(sync_session) -> None:
            connection = sync_session.connection()
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))

            def columns(table: str) -> dict[str, dict]:
                return {c["name"]: c for c in inspect(connection).get_columns(table)}

            def index() -> dict | None:
                found = inspect(connection).get_indexes("oe_solicitation_estimate_line")
                return next((i for i in found if i["name"] == _INDEX), None)

            migration.downgrade()
            migration.downgrade()
            assert index() is None
            for table, added in _ADDED.items():
                assert not added & columns(table).keys(), table
            migration.upgrade()
            migration.upgrade()
            assert index() is not None and index()["unique"]
            for table, added in _ADDED.items():
                present = columns(table)
                assert added <= present.keys(), table
                assert all(present[name]["nullable"] for name in added), table

        await session.run_sync(run)
