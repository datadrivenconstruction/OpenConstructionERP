# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The solicitations revision creates its three tables, runs twice, and can be undone."""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect

from tests._pg import transactional_session

_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/vsol01_solicitations_bonds.py"
_TABLES = ("oe_pursuit_bond", "oe_surety_program", "oe_solicitation")


def _load():
    spec = importlib.util.spec_from_file_location("solicitations_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_the_revision_is_chained_and_the_only_head() -> None:
    migration = _load()
    assert migration.revision == "vsol01_solicitations_bonds"
    revisions: set[str] = set()
    parents: set[str] = set()
    for path in _PATH.parent.glob("*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            target = getattr(node, "target", None) or (node.targets[0] if isinstance(node, ast.Assign) else None)
            name = getattr(target, "id", None)
            if name not in ("revision", "down_revision") or node.value is None:
                continue
            value = ast.literal_eval(node.value)
            if name == "revision":
                revisions.add(value)
            else:
                parents.update([value] if isinstance(value, str) else value or [])
    assert migration.down_revision in revisions
    assert len(revisions - parents) == 1


@pytest.mark.asyncio
async def test_upgrade_and_downgrade_on_postgresql(monkeypatch) -> None:
    migration = _load()
    async with transactional_session(disable_fks=True) as session:

        def run(sync_session) -> None:
            connection = sync_session.connection()
            for table in _TABLES:
                connection.execute(sa.text(f"DROP TABLE IF EXISTS {table} CASCADE"))
            monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))

            def tables() -> set[str]:
                return set(inspect(connection).get_table_names())

            migration.upgrade()
            migration.upgrade()
            assert set(_TABLES) <= tables()
            cols = {c["name"]: c for c in inspect(connection).get_columns("oe_pursuit_bond")}
            assert cols["face_amount"]["nullable"] and cols["premium"]["nullable"]
            migration.downgrade()
            assert not set(_TABLES) & tables()

        await session.run_sync(run)
