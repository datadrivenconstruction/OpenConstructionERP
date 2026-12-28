# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Revision v213_957 adds the record of offers sent by e-mail and the place of a text block."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests._pg import isolated_engine

pytestmark = pytest.mark.asyncio

_NAME = "v213_957_delivery"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{_NAME}.py"
_spec = importlib.util.spec_from_file_location(_NAME, _PATH)
assert _spec and _spec.loader
_rev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_rev)


def _run(sync_conn, direction) -> None:
    with Operations.context(MigrationContext.configure(sync_conn)):
        direction()


def _shape(sync_conn) -> dict[str, object]:
    insp = sa.inspect(sync_conn)
    text = {c["name"]: (repr(c["type"]), c["nullable"]) for c in insp.get_columns(_rev._TEXT)}
    portal = {c["name"]: (repr(c["type"]), c["nullable"]) for c in insp.get_columns(_rev._PORTAL)}
    shape: dict[str, object] = {"position": text.get("position"), "invited_by": portal.get("invited_by")}
    if insp.has_table(_rev._DELIVERY):
        shape["columns"] = {c["name"]: (repr(c["type"]), c["nullable"]) for c in insp.get_columns(_rev._DELIVERY)}
        shape["indexes"] = {i["name"]: i["column_names"] for i in insp.get_indexes(_rev._DELIVERY)}
        shape["keys"] = [
            (k["constrained_columns"], k["referred_table"], k["options"]) for k in insp.get_foreign_keys(_rev._DELIVERY)
        ]
    return shape


async def test_down_and_up_restore_exactly_the_model_tables() -> None:
    assert len(_rev.revision) <= 32
    async with isolated_engine() as engine, engine.begin() as conn:
        from_models = await conn.run_sync(_shape)
        assert set(from_models) == {"position", "invited_by", "columns", "indexes", "keys"}
        assert from_models["invited_by"]
        await conn.run_sync(_run, _rev.downgrade)
        await conn.run_sync(_run, _rev.downgrade)
        assert await conn.run_sync(_shape) == {"position": None, "invited_by": None}
        await conn.run_sync(_run, _rev.upgrade)
        await conn.run_sync(_run, _rev.upgrade)
        assert await conn.run_sync(_shape) == from_models
