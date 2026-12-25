# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A restart restates final accounts that 21.0.0 stored net of retention.

Every case goes through ``run_data_repairs``, the call the boot path makes, and
compares whole rows, so a repair that also moved ``updated_at`` or a component
would fail here.
"""

from __future__ import annotations

import importlib.util
import logging
import uuid
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from app.core.data_repairs import run_data_repairs
from app.modules.projects.models import Project
from app.modules.users.models import User
from app.modules.variations.models import FinalAccount
from app.modules.variations.schemas import FinalAccountCreate
from app.modules.variations.service import VariationsService

pytestmark = pytest.mark.asyncio

_REPAIR_ID = "variations_final_value_gross"
_LOGGER = "app.modules.variations.final_value_repair"


@pytest_asyncio.fixture
async def factory(pg_engine):
    """A session factory over one rolled-back transaction, the shape the repair runner takes."""
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    conn = await pg_engine.connect()
    trans = await conn.begin()
    try:
        yield async_sessionmaker(
            bind=conn, class_=AsyncSession, join_transaction_mode="create_savepoint", expire_on_commit=False
        )
    finally:
        if trans.is_active:
            await trans.rollback()
        await conn.close()


async def _project(session, currency: str) -> uuid.UUID:
    owner = User(email=f"fa-{uuid.uuid4().hex[:10]}@test.io", hashed_password="x")
    session.add(owner)
    await session.flush()
    project = Project(name="Close-out", owner_id=owner.id, currency=currency)
    session.add(project)
    await session.flush()
    return project.id


async def _account(
    factory,
    *,
    final: str,
    held: str = "75000",
    released: str = "0",
    original: str = "1500000",
    status: str = "closed",
    currency: str = "EUR",
) -> uuid.UUID:
    """Store an account; the other components add 178,000 to ``original``."""
    async with factory() as session:
        account = FinalAccount(
            project_id=await _project(session, currency),
            original_contract_value=Decimal(original),
            variations_total=Decimal("125000"),
            daywork_total=Decimal("35000"),
            claims_total=Decimal("18000"),
            retention_held=Decimal(held),
            retention_released=Decimal(released),
            final_value=Decimal(final),
            currency=currency,
            status=status,
            closed_at="2026-11-02T09:00:00Z" if status == "closed" else None,
        )
        session.add(account)
        await session.commit()
        return account.id


async def _row(factory, account_id: uuid.UUID) -> dict:
    async with factory() as session:
        result = await session.execute(
            text("SELECT * FROM oe_variations_final_account WHERE id = :id"), {"id": str(account_id)}
        )
        return dict(result.mappings().one())


async def _due(factory, account_id: uuid.UUID) -> Decimal:
    async with factory() as session:
        return (
            (await session.execute(select(FinalAccount).where(FinalAccount.id == account_id))).scalar_one().amount_due
        )


async def _restart(factory) -> int:
    report = await run_data_repairs(factory)
    outcome = next((o for o in report.outcomes if o.repair_id == _REPAIR_ID), None)
    assert outcome is not None, f"no repair {_REPAIR_ID!r} runs at start"
    assert outcome.status != "failed", outcome.error
    return outcome.rows_changed


def _migration():
    path = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "vvar01_final_value_gross.py"
    spec = importlib.util.spec_from_file_location("vvar01_final_value_gross", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run_migration(factory) -> None:
    migration = _migration()

    def _upgrade(sync_session) -> None:
        with patch.object(migration.op, "get_bind", return_value=sync_session.connection(), create=True):
            migration.upgrade()

    async with factory() as session:
        await session.run_sync(_upgrade)
        await session.commit()


@pytest.mark.parametrize("status", ["closed", "agreed", "disputed", "draft"])
async def test_a_net_value_is_restated_and_nothing_else_moves(factory, caplog, status) -> None:
    account = await _account(factory, final="1603000", status=status)
    before = await _row(factory, account)
    assert await _due(factory, account) == Decimal("1528000")  # retention taken off twice

    with caplog.at_level(logging.INFO, logger=_LOGGER):
        assert await _restart(factory) == 1

    assert await _row(factory, account) == {**before, "final_value": Decimal("1678000.00")}
    assert await _due(factory, account) == Decimal("1603000")
    line = next(r.getMessage() for r in caplog.records if str(account) in r.getMessage())
    assert "1603000.00 -> 1678000.00" in line


async def test_a_second_start_changes_nothing(factory) -> None:
    account = await _account(factory, final="1603000")
    assert await _restart(factory) == 1
    repaired = await _row(factory, account)
    assert await _restart(factory) == 0
    assert await _row(factory, account) == repaired


async def test_a_row_migrated_by_alembic_is_untouched(factory) -> None:
    account = await _account(factory, final="1603000")
    await _run_migration(factory)
    migrated = await _row(factory, account)
    assert migrated["final_value"] == Decimal("1678000.00")
    assert await _restart(factory) == 0
    assert await _row(factory, account) == migrated


async def test_retention_partly_released(factory) -> None:
    account = await _account(factory, held="100000", released="40000", final="1618000")
    assert await _restart(factory) == 1
    assert (await _row(factory, account))["final_value"] == Decimal("1678000.00")
    assert await _due(factory, account) == Decimal("1618000")


@pytest.mark.parametrize(("held", "released"), [("0", "0"), ("75000", "75000")])
async def test_an_account_with_nothing_held_is_untouched(factory, held, released) -> None:
    account = await _account(factory, held=held, released=released, final="1678000")
    before = await _row(factory, account)
    assert await _restart(factory) == 0
    assert await _row(factory, account) == before


async def test_a_three_decimal_currency_is_repaired_despite_the_rounded_components(factory) -> None:
    """21.0.0 computed 1,102,999.791 from the typed amounts; the stored components give 1,102,999.80."""
    account = await _account(factory, currency="KWD", original="1000000.125", held="75000.334", final="1102999.791")
    before = await _row(factory, account)
    assert before["original_contract_value"] == Decimal("1000000.13")
    assert before["retention_held"] == Decimal("75000.33")
    assert before["final_value"] == Decimal("1102999.79")

    assert await _restart(factory) == 1
    assert await _row(factory, account) == {**before, "final_value": Decimal("1178000.13")}
    assert await _restart(factory) == 0


async def test_a_right_value_is_untouched_when_the_retention_is_a_cent(factory) -> None:
    """Both formulas are within rounding here, so the row counts as right."""
    account = await _account(factory, held="0.01", final="1678000")
    before = await _row(factory, account)
    assert await _restart(factory) == 0
    assert await _row(factory, account) == before


async def test_a_value_that_fits_neither_formula_is_left_alone_and_logged(factory, caplog) -> None:
    account = await _account(factory, final="1650000")
    before = await _row(factory, account)
    with caplog.at_level(logging.INFO, logger=_LOGGER):
        assert await _restart(factory) == 0
    assert await _row(factory, account) == before
    assert any(str(account) in r.getMessage() and "Left" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("final", ["1650000", "1678000"])
async def test_the_migration_leaves_an_agreed_or_right_value_alone(factory, final) -> None:
    account = await _account(factory, final=final)
    before = await _row(factory, account)
    await _run_migration(factory)
    assert await _row(factory, account) == before


@pytest.mark.parametrize("status", ["draft", "closed"])
async def test_a_row_this_release_writes_is_untouched(factory, status) -> None:
    async with factory() as session:
        created = await VariationsService(session).create_final_account(
            FinalAccountCreate(
                project_id=await _project(session, "KWD"),
                original_contract_value=Decimal("1000000.125"),
                currency="KWD",
                retention_held=Decimal("75000.334"),
                status=status,
            )
        )
        await session.commit()
    before = await _row(factory, created.id)
    assert await _restart(factory) == 0
    assert await _row(factory, created.id) == before
