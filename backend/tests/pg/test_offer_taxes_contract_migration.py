# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Revision v213_offer_taxes_contract adds the agreed sales taxes to a contract."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests._pg import isolated_engine

pytestmark = pytest.mark.asyncio

_NAME = "v213_offer_taxes_contract"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{_NAME}.py"
_spec = importlib.util.spec_from_file_location(_NAME, _PATH)
assert _spec and _spec.loader
_rev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_rev)


def _run(sync_conn, direction) -> None:
    with Operations.context(MigrationContext.configure(sync_conn)):
        direction()


def _shape(sync_conn) -> dict[str, tuple[str, bool]]:
    columns = sa.inspect(sync_conn).get_columns(_rev._TABLE)
    return {c["name"]: (repr(c["type"]), c["nullable"]) for c in columns if c["name"] == _rev._COLUMN}


async def test_down_and_up_restore_exactly_the_model_column() -> None:
    assert len(_rev.revision) <= 32
    async with isolated_engine() as engine, engine.begin() as conn:
        from_models = await conn.run_sync(_shape)
        assert [nullable for _type, nullable in from_models.values()] == [True]
        await conn.run_sync(_run, _rev.downgrade)
        await conn.run_sync(_run, _rev.downgrade)
        assert await conn.run_sync(_shape) == {}
        await conn.run_sync(_run, _rev.upgrade)
        await conn.run_sync(_run, _rev.upgrade)
        assert await conn.run_sync(_shape) == from_models
