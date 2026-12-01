"""Executes ``cde_n14_norms_registry`` against real PostgreSQL.

Down then up must recreate every table, the generated ``search_vector`` column
and its GIN index, survive a cluster without ``pg_trgm``, and be idempotent.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import Connection

from tests._pg import isolated_engine

MIGRATION_PATH = Path(__file__).resolve().parents[3] / "alembic" / "versions" / "cde_n14_norms_registry.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("cde_n14_norms_registry_migration", MIGRATION_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _apply(sync_conn: Connection, step: Callable[[], None]) -> None:
    with Operations.context(MigrationContext.configure(sync_conn)):
        step()


def _state(sync_conn: Connection, clause: str) -> tuple[set[str], set[str], set[str]]:
    insp = sa.inspect(sync_conn)
    tables = set(insp.get_table_names())
    columns = {c["name"] for c in insp.get_columns(clause)} if clause in tables else set()
    indexes = {i["name"] for i in insp.get_indexes(clause) if i["name"]} if clause in tables else set()
    return tables, columns, indexes


def test_migration_chains_off_an_existing_revision() -> None:
    module = _load()
    assert module.revision == "cde_n14_norms_registry"
    assert (MIGRATION_PATH.parent / f"{module.down_revision}.py").is_file()


@pytest.mark.asyncio
async def test_down_up_round_trip_rebuilds_tables_and_search_index() -> None:
    module = _load()
    names = {module._DOC, module._CLAUSE, module._SEL, module._LINK, module._DRAFT}
    async with isolated_engine() as engine, engine.begin() as conn:
        await conn.run_sync(_apply, module.upgrade)  # no-op on a create_all database
        await conn.run_sync(_apply, module.downgrade)
        tables, _, _ = await conn.run_sync(_state, module._CLAUSE)
        assert not names & tables

        await conn.run_sync(_apply, module.upgrade)
        await conn.run_sync(_apply, module.upgrade)
        tables, columns, indexes = await conn.run_sync(_state, module._CLAUSE)
        assert names <= tables
        assert "search_vector" in columns
        assert "ix_oe_norms_registry_clause_search" in indexes

        # The transaction is still usable whether or not pg_trgm was available.
        await conn.execute(
            sa.text(f"INSERT INTO {module._DOC} (id, country, code, title) VALUES ('d1', 'EU', 'EN 1990', 'Basis')")
        )
        await conn.execute(
            sa.text(
                f"INSERT INTO {module._CLAUSE} (id, document_id, number, title, body) "
                "VALUES ('c1', 'd1', '2.1', 'Basic requirements', 'A structure shall be designed')"
            )
        )
        hit = await conn.scalar(
            sa.text(
                f"SELECT count(*) FROM {module._CLAUSE} WHERE search_vector @@ plainto_tsquery('simple', 'structure')"
            )
        )
        assert hit == 1
