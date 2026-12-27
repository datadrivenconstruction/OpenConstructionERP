# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Revision v212d adds when claim quantities were recorded and what a reduced claim applied for."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests._pg import isolated_engine

pytestmark = pytest.mark.asyncio

_NAME = "v212d_claim_quantity_recorded"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{_NAME}.py"
_spec = importlib.util.spec_from_file_location(_NAME, _PATH)
assert _spec and _spec.loader
_rev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_rev)


def _run(sync_conn, direction) -> None:
    with Operations.context(MigrationContext.configure(sync_conn)):
        direction()


def _shape(sync_conn) -> dict[tuple[str, str], tuple[str, bool]]:
    wanted = {(table, column.name) for table, column in _rev._columns()}
    inspector = sa.inspect(sync_conn)
    return {
        (table, c["name"]): (repr(c["type"]), c["nullable"])
        for table in (_rev._LINE, _rev._CLAIM)
        for c in inspector.get_columns(table)
        if (table, c["name"]) in wanted
    }


async def test_down_and_up_restore_exactly_the_model_columns() -> None:
    assert len(_rev.revision) <= 32
    async with isolated_engine() as engine, engine.begin() as conn:
        from_models = await conn.run_sync(_shape)
        assert len(from_models) == len(_rev._columns())
        assert all(nullable for _type, nullable in from_models.values())
        await conn.run_sync(_run, _rev.downgrade)
        await conn.run_sync(_run, _rev.downgrade)
        assert await conn.run_sync(_shape) == {}
        await conn.run_sync(_run, _rev.upgrade)
        await conn.run_sync(_run, _rev.upgrade)
        assert await conn.run_sync(_shape) == from_models
