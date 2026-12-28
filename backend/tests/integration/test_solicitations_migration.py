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
_PATH2 = _PATH.with_name("vsol02_solicitation_offers.py")
_TABLES = ("oe_pursuit_bond", "oe_surety_program", "oe_solicitation")
_TABLES2 = (
    "oe_solicitation_award",
    "oe_solicitation_offer_line",
    "oe_solicitation_document",
    "oe_solicitation_offer",
)


def _load(path: Path = _PATH):
    spec = importlib.util.spec_from_file_location(f"solicitations_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_the_revision_is_chained_and_the_only_head() -> None:
    migration = _load()
    assert migration.revision == "vsol01_solicitations_bonds"
    assert _load(_PATH2).down_revision == migration.revision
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


@pytest.mark.asyncio
async def test_offers_revision_upgrades_twice_and_downgrades(monkeypatch) -> None:
    first, second = _load(), _load(_PATH2)
    async with transactional_session(disable_fks=True) as session:

        def run(sync_session) -> None:
            connection = sync_session.connection()
            for table in (*_TABLES2, *_TABLES):
                connection.execute(sa.text(f"DROP TABLE IF EXISTS {table} CASCADE"))
            ops = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(first, "op", ops)
            monkeypatch.setattr(second, "op", ops)
            first.upgrade()
            second.upgrade()
            second.upgrade()
            names = set(inspect(connection).get_table_names())
            assert set(_TABLES2) <= names
            assert "our_result" in {c["name"] for c in inspect(connection).get_columns("oe_solicitation")}
            amount = {c["name"]: c for c in inspect(connection).get_columns("oe_solicitation_offer")}["amount"]
            assert amount["nullable"]
            second.downgrade()
            assert not set(_TABLES2) & set(inspect(connection).get_table_names())
            assert "our_result" not in {c["name"] for c in inspect(connection).get_columns("oe_solicitation")}
            first.downgrade()

        await session.run_sync(run)


@pytest.mark.asyncio
async def test_estimates_revision_upgrades_twice_and_downgrades(monkeypatch) -> None:
    mods = [_load(_PATH), _load(_PATH2), _load(_PATH2.with_name("vsol03_solicitation_estimates.py"))]
    assert mods[2].down_revision == mods[1].revision
    tables = ("oe_solicitation_estimate_line", "oe_solicitation_estimate")
    async with transactional_session(disable_fks=True) as session:

        def run(sync_session) -> None:
            connection = sync_session.connection()
            for table in (*tables, *_TABLES2, *_TABLES):
                connection.execute(sa.text(f"DROP TABLE IF EXISTS {table} CASCADE"))
            ops = Operations(MigrationContext.configure(connection))
            for mod in mods:
                monkeypatch.setattr(mod, "op", ops)
                mod.upgrade()
            mods[2].upgrade()
            cols = {c["name"] for c in inspect(connection).get_columns("oe_solicitation")}
            assert {"bid_decision", "estimating_approved_at"} <= cols
            assert set(tables) <= set(inspect(connection).get_table_names())
            mods[2].downgrade()
            assert not set(tables) & set(inspect(connection).get_table_names())
            assert "bid_decision" not in {c["name"] for c in inspect(connection).get_columns("oe_solicitation")}
            mods[1].downgrade()
            mods[0].downgrade()

        await session.run_sync(run)


@pytest.mark.asyncio
async def test_checklist_revision_upgrades_twice_and_downgrades(monkeypatch) -> None:
    mods = [
        _load(_PATH.with_name(name))
        for name in (
            _PATH.name,
            "vwin12_win_loss_ledger.py",
            _PATH2.name,
            "vsol03_solicitation_estimates.py",
            "v213_860_bids.py",
        )
    ]
    tables = {"oe_solicitation_event", "oe_solicitation_requirement"}
    older = ("oe_solicitation_estimate_line", "oe_solicitation_estimate", *_TABLES2, *_TABLES)
    async with transactional_session(disable_fks=True) as session:

        def run(sync_session) -> None:
            connection = sync_session.connection()
            for table in (*sorted(tables), *older, "oe_win_loss_entry"):
                connection.execute(sa.text(f"DROP TABLE IF EXISTS {table} CASCADE"))
            ops = Operations(MigrationContext.configure(connection))
            for mod in mods:
                monkeypatch.setattr(mod, "op", ops)
                mod.upgrade()
            mods[-1].upgrade()
            assert tables <= set(inspect(connection).get_table_names())
            assert "bond_notice_days" in {c["name"] for c in inspect(connection).get_columns("oe_solicitation")}
            ledger = {c["name"]: c for c in inspect(connection).get_columns("oe_win_loss_entry")}
            assert ledger["solicitation_id"]["nullable"]
            assert {ledger[n]["type"].scale for n in ("our_price", "winning_price", "second_price")} == {4}
            assert not ledger["our_price"]["nullable"] and ledger["winning_price"]["nullable"]
            mods[-1].downgrade()
            ledger = {c["name"]: c for c in inspect(connection).get_columns("oe_win_loss_entry")}
            assert "solicitation_id" not in ledger and ledger["our_price"]["type"].scale == 2
            for mod in reversed(mods[:-1]):
                mod.downgrade()
            assert not tables & set(inspect(connection).get_table_names())

        await session.run_sync(run)


@pytest.mark.asyncio
async def test_the_file_columns_are_added_once_and_removed(monkeypatch) -> None:
    second, files = _load(_PATH2), _load(_PATH.with_name("v214_861_offer_files.py"))
    async with transactional_session(disable_fks=True) as session:

        def run(sync_session) -> None:
            connection = sync_session.connection()
            for table in _TABLES2:
                connection.execute(sa.text(f"DROP TABLE IF EXISTS {table} CASCADE"))
            ops = Operations(MigrationContext.configure(connection))
            monkeypatch.setattr(second, "op", ops)
            monkeypatch.setattr(files, "op", ops)

            def columns(table: str) -> set[str]:
                return {c["name"] for c in inspect(connection).get_columns(table)}

            files.upgrade()
            second.upgrade()
            before = columns("oe_solicitation_document"), columns("oe_solicitation_offer_line")
            files.upgrade()
            files.upgrade()
            assert columns("oe_solicitation_document") - before[0] == {
                "storage_key",
                "file_name",
                "mime_type",
                "file_size",
                "sha256",
                "uploaded_by",
            }
            assert columns("oe_solicitation_offer_line") - before[1] == {"line_no"}
            files.downgrade()
            files.downgrade()
            assert (columns("oe_solicitation_document"), columns("oe_solicitation_offer_line")) == before

        await session.run_sync(run)
