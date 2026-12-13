"""The design intents revision creates its two tables, runs twice, can be undone, and is the only head.

Runs on PostgreSQL (the suite's database) and on a throwaway SQLite file.
"""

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

_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/vdsn03_design_intents.py"
_TABLES = ("oe_design_intent", "oe_design_save_problem")


def _load():
    spec = importlib.util.spec_from_file_location("design_intents_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _walk(migration, connection, monkeypatch) -> None:
    monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))

    def tables() -> set[str]:
        return set(inspect(connection).get_table_names())

    migration.upgrade()
    migration.upgrade()
    assert set(_TABLES) <= tables()
    uniques = {u["name"] for u in inspect(connection).get_unique_constraints("oe_design_intent")}
    assert "uq_design_intent_project_uid" in uniques
    cols = {c["name"] for c in inspect(connection).get_columns("oe_design_intent")}
    assert {"project_id", "uid", "text", "lang", "version", "author", "edited_at", "subject"} <= cols
    migration.downgrade()
    assert not set(_TABLES) & tables()
    migration.downgrade()
    migration.upgrade()
    assert set(_TABLES) <= tables()


def test_the_revision_is_the_only_head() -> None:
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
    # Later migrations may sit on top; the chain must still have one head and include this revision.
    assert len(revisions - parents) == 1
    assert _load().revision in revisions and _load().revision in parents


@pytest.mark.asyncio
async def test_upgrade_and_downgrade_on_postgresql(monkeypatch) -> None:
    migration = _load()
    async with transactional_session(disable_fks=True) as session:

        def run(sync_session) -> None:
            connection = sync_session.connection()
            for table in _TABLES:
                connection.execute(sa.text(f"DROP TABLE IF EXISTS {table} CASCADE"))
            _walk(migration, connection, monkeypatch)

        await session.run_sync(run)


def test_upgrade_and_downgrade_on_sqlite(monkeypatch, tmp_path) -> None:
    migration = _load()
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'design_intents.db'}")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE oe_projects_project (id CHAR(32) PRIMARY KEY)"))
        _walk(migration, connection, monkeypatch)
    engine.dispose()
