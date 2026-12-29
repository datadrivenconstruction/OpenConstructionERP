# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The totals of many revisions need the memory of one bill and one query more per bill."""

from __future__ import annotations

import gc
import uuid
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.branch_service import BranchService
from app.modules.boq.models import Position
from app.modules.boq.repository import MoneyRow, PositionRepository
from app.modules.boq.revisions import RevisionService
from app.modules.boq.service import BOQService
from app.modules.schedule.baseline_boq_link import boq_revisions_of
from tests._pg import transactional_session
from tests.modules.boq._bills import add_line, add_markup, make_boq, make_project, mixed_bill

LINES = 5


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


def _live_lines() -> int:
    return sum(1 for o in gc.get_objects() if type(o) in (MoneyRow, Position))


async def _bills(session: AsyncSession, count: int) -> list[uuid.UUID]:
    project_id = await make_project(session)
    ids = []
    for n in range(count):
        boq_id = await make_boq(session, project_id, f"R{n}")
        for line in range(1, LINES + 1):
            await add_line(session, boq_id, str(line), "1", "100")
        await add_markup(session, boq_id, "Overhead", "10")
        ids.append(boq_id)
    session.expunge_all()
    return ids


@pytest.mark.asyncio
@pytest.mark.parametrize("bills", [2, 6])
async def test_one_bill_is_held_and_one_query_is_sent_per_bill(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch, bills: int
) -> None:
    ids = await _bills(session, bills)
    gc.collect()
    before = _live_lines()
    held: list[int] = []
    read = PositionRepository.money_rows_for_boq

    async def _spy(self: PositionRepository, boq_id: uuid.UUID) -> list[MoneyRow]:
        held.append(_live_lines() - before)
        rows = await read(self, boq_id)
        assert len(rows) == LINES
        return rows

    monkeypatch.setattr(PositionRepository, "money_rows_for_boq", _spy)
    sent: list[str] = []

    def _record(_conn: Any, _cursor: Any, statement: str, *_rest: Any) -> None:
        sent.append(statement)

    engine = session.bind.engine.sync_engine
    event.listen(engine, "before_cursor_execute", _record)
    try:
        totals = await BOQService(session).total_of_each_boq(ids)
    finally:
        event.remove(engine, "before_cursor_execute", _record)

    assert {str(t["grand_total"]) for t in totals.values()} == {"550.00"}
    assert held == [0] * bills, "the lines of one bill are gone before the next is read"
    # Markups, projects and rates once for all bills, then the lines of each.
    assert len(sent) == bills + 3


@pytest.mark.asyncio
async def test_the_short_rows_give_the_total_of_the_full_ones(session: AsyncSession) -> None:
    """Every metadata key a total reads is among the ones the short read asks for."""
    _, boq_id = await mixed_bill(session)
    await add_line(session, boq_id, "5", "1", "100", sort_order=50, metadata={"position_currency": "USD"})
    await add_line(session, boq_id, "6", "1", "100", sort_order=60, metadata={"project_currency": "USD"})
    await add_line(session, boq_id, "7", "1", "119", sort_order=70, metadata={"tax_inclusive": True})
    await add_line(session, boq_id, "8", "1", "10", sort_order=80, currency="GBP")
    await add_markup(session, boq_id, "VAT", "19", category="tax", apply_to="cumulative", sort_order=9)
    service = BOQService(session)

    full = (await service.compute_boq_totals([boq_id]))[boq_id]
    short = (await service.total_of_each_boq([boq_id]))[boq_id]

    assert short == full
    assert all(isinstance(full[k], Decimal) for k in ("direct_cost", "markups_total", "grand_total"))
    assert full["fx_missing"][0]["currency"] == "GBP"


@pytest.mark.asyncio
async def test_a_caller_that_shows_no_total_reads_no_line(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id, boq_id = await mixed_bill(session)
    branch = await BranchService(session).create_branch(boq_id, name="Option B")
    line_id = (
        await session.execute(select(Position.id).where(Position.boq_id == boq_id, Position.ordinal == "2"))
    ).scalar_one()
    revision = await RevisionService(session).create_revision(boq_id, user_id=None)
    assert revision.id != boq_id

    async def _refuse(*_args: Any) -> list[MoneyRow]:
        raise AssertionError("no total is shown here")

    monkeypatch.setattr(PositionRepository, "money_rows_for_boq", _refuse)

    assert [e["revision"] for e in await boq_revisions_of(session, project_id, [line_id])] == ["R0"]
    nodes = {n["boq_id"]: n for n in (await BranchService(session).tree(boq_id, with_totals=False))["nodes"]}
    assert nodes[branch.id]["position_count"] == nodes[boq_id]["position_count"] == 4
    assert {(n["direct_cost"], n["grand_total"], n.get("delta_vs_parent")) for n in nodes.values()} == {
        (None, None, None)
    }
