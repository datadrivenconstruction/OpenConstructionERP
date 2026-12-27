# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Revision v213_952 builds the payment breakdown table the model describes."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from tests._pg import isolated_engine

pytestmark = pytest.mark.asyncio

_NAME = "v213_952_allocation"
_PATH = Path(__file__).resolve().parents[2] / "alembic" / "versions" / f"{_NAME}.py"
_spec = importlib.util.spec_from_file_location(_NAME, _PATH)
assert _spec and _spec.loader
_rev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_rev)


def _run(sync_conn, direction) -> None:
    with Operations.context(MigrationContext.configure(sync_conn)):
        direction()


def _shape(sync_conn) -> object:
    inspector = sa.inspect(sync_conn)
    if _rev._TABLE not in inspector.get_table_names():
        return None
    return (
        {c["name"]: (repr(c["type"]), c["nullable"]) for c in inspector.get_columns(_rev._TABLE)},
        sorted(i["name"] for i in inspector.get_indexes(_rev._TABLE)),
        sorted(f["name"] for f in inspector.get_foreign_keys(_rev._TABLE)),
        [u["name"] for u in inspector.get_unique_constraints(_rev._TABLE)],
    )


async def test_the_revision_builds_what_the_model_describes() -> None:
    assert len(_rev.revision) <= 32
    async with isolated_engine() as engine, engine.begin() as conn:
        from_model = await conn.run_sync(_shape)
        assert from_model is not None
        for direction, expected in ((_rev.downgrade, None), (_rev.upgrade, from_model)):
            await conn.run_sync(_run, direction)
            await conn.run_sync(_run, direction)
            assert await conn.run_sync(_shape) == expected
