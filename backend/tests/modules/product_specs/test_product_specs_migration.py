# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""v3330_product_specs: chains after the last head, upgrades, is idempotent, downgrades, matches the ORM."""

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

_VERSIONS = Path(__file__).resolve().parents[3] / "alembic/versions"
_PATH = _VERSIONS / "v3330_product_specs.py"
_TABLES = (
    "oe_product_specs_evidence",
    "oe_product_specs_event",
    "oe_product_specs_position_link",
    "oe_product_specs_candidate",
    "oe_product_specs_spec",
)


def _load():
    spec = importlib.util.spec_from_file_location("product_specs_migration", _PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _graph() -> tuple[set[str], set[str]]:
    revisions: set[str] = set()
    parents: set[str] = set()
    for path in _VERSIONS.glob("*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            target = getattr(node, "target", None) or (node.targets[0] if isinstance(node, ast.Assign) else None)
            name = getattr(target, "id", None)
            if name not in ("revision", "down_revision") or getattr(node, "value", None) is None:
                continue
            value = ast.literal_eval(node.value)
            if name == "revision":
                revisions.add(value)
            else:
                parents.update([value] if isinstance(value, str) else value or [])
    return revisions, parents


def test_chains_after_the_previous_head_and_is_a_head_candidate() -> None:
    migration = _load()
    revisions, parents = _graph()
    assert migration.revision == "v3330_product_specs"
    assert migration.down_revision in revisions
    assert migration.revision not in parents or len(revisions - parents) == 1


def test_there_is_a_single_head() -> None:
    revisions, parents = _graph()
    assert len(revisions - parents) == 1


@pytest.mark.asyncio
async def test_upgrade_idempotent_downgrade_and_columns_match_the_models(monkeypatch) -> None:
    from app.modules.product_specs import models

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
            for table in (
                models.ProductSpec.__table__,
                models.ProductSpecCandidate.__table__,
                models.ProductSpecPositionLink.__table__,
                models.ProductSpecEvent.__table__,
            ):
                cols = {c["name"] for c in inspect(connection).get_columns(table.name)}
                assert {c.name for c in table.columns} == cols, table.name
            uniques = {u["name"] for u in inspect(connection).get_unique_constraints("oe_product_specs_spec")}
            assert "uq_oe_product_specs_spec_project_code" in uniques
            money = {c["name"]: c["type"] for c in inspect(connection).get_columns("oe_product_specs_spec")}
            assert isinstance(money["benchmark_unit_rate"], sa.Numeric)
            assert money["benchmark_unit_rate"].scale == 4
            migration.downgrade()
            assert not set(_TABLES) & tables()
            migration.downgrade()
            migration.upgrade()
            assert set(_TABLES) <= tables()

        await session.run_sync(run)
