# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The one-design-session-per-project index: single head, dedupes, runs twice, can be undone.

Runs on PostgreSQL (the suite's database) and on a throwaway SQLite file.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect

from tests._pg import transactional_session

_BACKEND = Path(__file__).resolve().parents[2]
_PATH = _BACKEND / "alembic/versions/vdsn02_design_session_unique.py"
_TABLE = "oe_match_elements_session"
_INDEX = "uq_match_session_design_project"


def _load():
    spec = importlib.util.spec_from_file_location("design_session_unique_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _index(connection) -> dict | None:
    return next((i for i in inspect(connection).get_indexes(_TABLE) if i["name"] == _INDEX), None)


def _walk(migration, connection, monkeypatch) -> None:
    monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
    migration.downgrade()
    migration.downgrade()
    assert _index(connection) is None
    migration.upgrade()
    migration.upgrade()
    idx = _index(connection)
    assert idx is not None and idx["unique"]
    assert idx["column_names"] == ["project_id"]
    migration.downgrade()
    assert _index(connection) is None
    migration.upgrade()
    assert _index(connection) is not None


def test_the_revision_is_on_the_single_head_chain() -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(_BACKEND / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    (head,) = script.get_heads()
    assert "vdsn02_design_session_unique" in {rev.revision for rev in script.iterate_revisions(head, "base")}
    assert _load().down_revision == "vdsn02_design_revision_project_uid"


@pytest.mark.asyncio
async def test_upgrade_and_downgrade_on_postgresql(monkeypatch) -> None:
    migration = _load()
    async with transactional_session(disable_fks=True) as session:
        await session.run_sync(lambda s: _walk(migration, s.connection(), monkeypatch))


def test_upgrade_dedupes_and_enforces_on_sqlite(monkeypatch, tmp_path) -> None:
    migration = _load()
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'design.db'}")
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                f"CREATE TABLE {_TABLE} (id CHAR(32) PRIMARY KEY, project_id CHAR(32), source VARCHAR(20),"
                " is_archived BOOLEAN DEFAULT 0, created_at TIMESTAMP)"
            )
        )
        connection.execute(
            sa.text(
                f"INSERT INTO {_TABLE} VALUES ('old', 'p1', 'design', 0, '2026-01-01'),"
                " ('new', 'p1', 'design', 0, '2026-02-01'), ('bim', 'p1', 'bim', 0, '2026-03-01')"
            )
        )
        _walk(migration, connection, monkeypatch)
        rows = dict(connection.execute(sa.text(f"SELECT id, source FROM {_TABLE}")).fetchall())
        assert rows == {"old": "design_dup", "new": "design", "bim": "bim"}
        connection.execute(sa.text(f"INSERT INTO {_TABLE} VALUES ('b2', 'p1', 'bim', 0, '2026-04-01')"))
        with pytest.raises(sa.exc.IntegrityError):
            with connection.begin_nested():
                connection.execute(sa.text(f"INSERT INTO {_TABLE} VALUES ('d2', 'p1', 'design', 0, '2026-04-01')"))
    engine.dispose()


def test_the_session_that_owns_boq_positions_is_the_one_kept(monkeypatch, tmp_path) -> None:
    migration = _load()
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'design_used.db'}")
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                f"CREATE TABLE {_TABLE} (id CHAR(32) PRIMARY KEY, project_id CHAR(32), source VARCHAR(20),"
                " is_archived BOOLEAN DEFAULT 0, created_at TIMESTAMP)"
            )
        )
        connection.execute(
            sa.text(
                "CREATE TABLE oe_match_elements_group (id CHAR(32) PRIMARY KEY, session_id CHAR(32), boq_position_id CHAR(32))"
            )
        )
        connection.execute(
            sa.text(
                f"INSERT INTO {_TABLE} VALUES ('old', 'p1', 'design', 0, '2026-01-01'),"
                " ('new', 'p1', 'design', 0, '2026-02-01'), ('lone', 'p2', 'design', 0, '2026-01-01')"
            )
        )
        connection.execute(
            sa.text("INSERT INTO oe_match_elements_group VALUES ('g1', 'old', 'pos1'), ('g2', 'new', NULL)")
        )
        _walk(migration, connection, monkeypatch)
        rows = dict(connection.execute(sa.text(f"SELECT id, source FROM {_TABLE}")).fetchall())
        assert rows == {"old": "design", "new": "design_dup", "lone": "design"}
    engine.dispose()
