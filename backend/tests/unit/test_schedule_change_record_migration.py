# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The planner's change record and the completion date columns: added twice, undone twice, no value invented."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests._pg import transactional_session

_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/v214_954_programme.py"
_ADDED = {"completion_date", "completion_source", "completion_day_basis", "completion_calendar_id"}


def _walk(connection, monkeypatch) -> None:
    spec = importlib.util.spec_from_file_location("schedule_change_record_migration", _PATH)
    migration = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(migration)
    monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))

    def added() -> dict:
        columns = sa.inspect(connection).get_columns("oe_contracts_contract")
        return {c["name"]: c for c in columns if c["name"] in _ADDED}

    migration.downgrade()
    migration.downgrade()
    assert not added()
    assert not sa.inspect(connection).has_table("oe_schedule_change_record")
    migration.upgrade()
    migration.upgrade()
    assert set(added()) == _ADDED
    assert all(c["nullable"] and c["default"] is None for c in added().values())
    unique = sa.inspect(connection).get_unique_constraints("oe_schedule_change_record")
    assert [sorted(u["column_names"]) for u in unique] == [["source_id", "source_kind"]]


@pytest.mark.asyncio
async def test_the_revision_runs_on_postgres(monkeypatch) -> None:
    async with transactional_session() as session:
        connection = await session.connection()
        await connection.run_sync(lambda sync: _walk(sync, monkeypatch))
