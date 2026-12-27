# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A 5D budget sync counts the work of a formal revision once.

Worked example: R0 holds a slab (1,000) and walls (500) under a section that
carries its subtotal. Its budget is 1,500. R1 is raised from it and an approved
change order adds a section with +300 and -120, whose header carries 180.
Syncing R1 may add exactly those two lines: the budget is then 1,680, the total
of the revised bill, and what was committed and spent on R0's lines stays.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.branch_diff import LINEAGE_KEY
from app.modules.boq.models import BOQ, Position
from app.modules.boq.revisions import REVISION_KEY, RevisionService
from app.modules.boq.service import BOQService
from app.modules.costmodel.models import BudgetLine
from app.modules.costmodel.service import CostModelService
from app.modules.finance.models import ProjectBudget
from app.modules.finance.service import FinanceService
from app.modules.projects.models import Project
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio

D = Decimal


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _add(session: AsyncSession, boq_id: uuid.UUID, ordinal: str, qty: str, rate: str, **extra) -> uuid.UUID:
    fields = {"description": f"Work {ordinal}", "unit": "m2", "total": str(D(qty) * D(rate)), "metadata_": {}}
    pos = Position(boq_id=boq_id, ordinal=ordinal, quantity=qty, unit_rate=rate, **{**fields, **extra})
    session.add(pos)
    await session.flush()
    return pos.id


async def _r0(session: AsyncSession, project_id: uuid.UUID | None = None) -> tuple[uuid.UUID, uuid.UUID]:
    if project_id is None:
        project = Project(name=f"Sync {uuid.uuid4().hex[:6]}", currency="EUR", owner_id=uuid.uuid4())
        session.add(project)
        await session.flush()
        project_id = project.id
    boq = BOQ(project_id=project_id, name="Main bill", status="final", is_locked=True, metadata_={})
    session.add(boq)
    await session.flush()
    boq_id = boq.id
    section = await _add(session, boq_id, "01", "0", "0", unit="section", total="1500", sort_order=0)
    await _add(session, boq_id, "01.1", "10", "100", parent_id=section, sort_order=1)
    await _add(session, boq_id, "01.2", "5", "100", parent_id=section, sort_order=2)
    session.expunge_all()
    return project_id, boq_id


async def _change_order(session: AsyncSession, boq_id: uuid.UUID) -> None:
    """The section an approved change order writes: +300, -120, header carrying 180."""
    meta = {"change_order_id": str(uuid.uuid4()), "origin": "change_order"}
    section = await _add(
        session, boq_id, "CO-1", "0", "0", unit="section", total="180", metadata_=dict(meta), sort_order=10
    )
    await _add(session, boq_id, "CO-1.001", "3", "100", parent_id=section, metadata_=dict(meta), sort_order=11)
    await _add(session, boq_id, "CO-1.002", "-1.2", "100", parent_id=section, metadata_=dict(meta), sort_order=12)
    session.expunge_all()


async def _revision(session: AsyncSession, source: uuid.UUID) -> uuid.UUID:
    new_id = (await RevisionService(session).create_revision(source, user_id=uuid.uuid4())).id
    session.expunge_all()
    return new_id


async def _forget_links(session: AsyncSession, boq_id: uuid.UUID) -> None:
    """Turn a revision into one raised before copied lines were linked."""
    for pos in (await session.execute(select(Position).where(Position.boq_id == boq_id))).scalars().all():
        pos.metadata_ = {k: v for k, v in (pos.metadata_ or {}).items() if k != LINEAGE_KEY}
    boq = (await session.execute(select(BOQ).where(BOQ.id == boq_id))).scalar_one()
    boq.metadata_ = {REVISION_KEY: {k: v for k, v in boq.metadata_[REVISION_KEY].items() if k != "lines_linked"}}
    await session.flush()
    session.expunge_all()


async def _planned(session: AsyncSession, project_id: uuid.UUID) -> Decimal:
    rows = await session.execute(select(BudgetLine.planned_amount).where(BudgetLine.project_id == project_id))
    return sum((D(str(v)) for v in rows.scalars()), D("0"))


async def _bill_total(session: AsyncSession, boq_id: uuid.UUID) -> Decimal:
    return (await BOQService(session).get_boq_with_positions(boq_id)).direct_cost_total


async def test_a_section_subtotal_never_becomes_a_budget_line(session: AsyncSession) -> None:
    project_id, r0 = await _r0(session)
    costs = CostModelService(session)
    before = await costs.budget_sync_status(project_id, r0)
    assert (before.positions, before.wired, before.unwired) == (2, 0, 2)
    assert len(await costs.generate_budget_from_boq(project_id, r0)) == 2
    assert await _planned(session, project_id) == D("1500")


async def test_a_revision_adds_only_its_change_order_lines(session: AsyncSession) -> None:
    project_id, r0 = await _r0(session)
    costs = CostModelService(session)
    base = await costs.generate_budget_from_boq(project_id, r0)
    base_ids = {line.id for line in base}
    await session.execute(
        update(BudgetLine).where(BudgetLine.id.in_(base_ids)).values(committed_amount="400", actual_amount="250")
    )
    r1 = await _revision(session, r0)
    await _change_order(session, r1)

    preview = await costs.budget_sync_status(project_id, r1)
    assert (preview.positions, preview.wired, preview.unwired, preview.carried) == (4, 0, 2, 2)
    assert (preview.carried_changed, preview.unmatched, preview.budgeted_revision) == (0, 0, "Main bill")

    added = await costs.generate_budget_from_boq(project_id, r1)
    assert sorted(D(str(line.planned_amount)) for line in added) == [D("-120"), D("300")]
    assert await _planned(session, project_id) == D("1680") == await _bill_total(session, r1)

    # Again, and from the original bill: nothing is left to add.
    assert await costs.generate_budget_from_boq(project_id, r1) == []
    assert await costs.generate_budget_from_boq(project_id, r0) == []

    session.expire_all()
    kept = (await session.execute(select(BudgetLine).where(BudgetLine.id.in_(base_ids)))).scalars().all()
    assert {(D(str(b.committed_amount)), D(str(b.actual_amount))) for b in kept} == {(D("400"), D("250"))}


async def test_a_chain_of_revisions_is_budgeted_once(session: AsyncSession) -> None:
    project_id, r0 = await _r0(session)
    costs = CostModelService(session)
    await costs.generate_budget_from_boq(project_id, r0)
    r1 = await _revision(session, r0)
    await _change_order(session, r1)
    await costs.generate_budget_from_boq(project_id, r1)
    r2 = await _revision(session, r1)
    await _add(session, r2, "03", "2", "10")

    added = await costs.generate_budget_from_boq(project_id, r2)
    assert [D(str(line.planned_amount)) for line in added] == [D("20")]
    assert await _planned(session, project_id) == D("1700")


async def test_a_repriced_copy_is_reported_and_its_budget_line_stays(session: AsyncSession) -> None:
    project_id, r0 = await _r0(session)
    costs = CostModelService(session)
    await costs.generate_budget_from_boq(project_id, r0)
    r1 = await _revision(session, r0)
    await session.execute(
        update(Position).where(Position.boq_id == r1, Position.ordinal == "01.1").values(quantity="12", total="1200")
    )
    session.expunge_all()
    preview = await costs.budget_sync_status(project_id, r1)
    assert (preview.unwired, preview.carried, preview.carried_changed) == (0, 2, 1)
    assert await costs.generate_budget_from_boq(project_id, r1) == []
    assert await _planned(session, project_id) == D("1500")


async def test_a_revision_of_a_bill_without_a_budget_is_budgeted_whole(session: AsyncSession) -> None:
    project_id, r0 = await _r0(session)
    r1 = await _revision(session, r0)
    costs = CostModelService(session)
    assert len(await costs.generate_budget_from_boq(project_id, r1)) == 2
    # The original now describes work that is already budgeted.
    assert await costs.generate_budget_from_boq(project_id, r0) == []


async def test_a_separate_bill_and_a_plain_copy_still_add_their_own_lines(session: AsyncSession) -> None:
    project_id, r0 = await _r0(session)
    costs = CostModelService(session)
    await costs.generate_budget_from_boq(project_id, r0)
    _, other = await _r0(session, project_id)
    assert len(await costs.generate_budget_from_boq(project_id, other)) == 2
    copy_id = (await BOQService(session).duplicate_boq(r0)).id
    session.expunge_all()
    assert len(await costs.generate_budget_from_boq(project_id, copy_id)) == 2
    assert await _planned(session, project_id) == D("4500")


async def test_an_older_revision_is_matched_by_its_lines(session: AsyncSession) -> None:
    project_id, r0 = await _r0(session)
    costs = CostModelService(session)
    await costs.generate_budget_from_boq(project_id, r0)
    r1 = await _revision(session, r0)
    await _change_order(session, r1)
    await _forget_links(session, r1)
    assert len(await costs.generate_budget_from_boq(project_id, r1)) == 2
    assert await _planned(session, project_id) == D("1680")


async def test_an_older_revision_that_cannot_be_matched_is_refused_before_anything_is_written(
    session: AsyncSession,
) -> None:
    project_id, r0 = await _r0(session)
    costs = CostModelService(session)
    await costs.generate_budget_from_boq(project_id, r0)
    r1 = await _revision(session, r0)
    await _change_order(session, r1)
    await _forget_links(session, r1)
    await session.execute(
        update(Position)
        .where(Position.boq_id == r1, Position.ordinal == "01.2")
        .values(ordinal="09.9", description="Reworded", reference_code=None)
    )
    session.expunge_all()

    assert (await costs.budget_sync_status(project_id, r1)).unmatched == 1
    with pytest.raises(HTTPException) as refused:
        await costs.generate_budget_from_boq(project_id, r1)
    assert refused.value.status_code == 409
    assert "Main bill" in refused.value.detail
    assert await _planned(session, project_id) == D("1500")


async def test_a_revision_whose_source_bill_was_deleted_still_belongs_to_the_first_bill(session: AsyncSession) -> None:
    project_id, r0 = await _r0(session)
    costs = CostModelService(session)
    await costs.generate_budget_from_boq(project_id, r0)
    r2 = await _revision(session, await _revision(session, r0))
    await session.execute(update(BOQ).where(BOQ.id == r2).values(parent_estimate_id=None))
    session.expunge_all()
    assert await costs.generate_budget_from_boq(project_id, r2) == []
    assert (await costs.budget_sync_status(project_id, r2)).carried == 2


async def test_the_finance_budget_does_not_take_the_revision_a_second_time(session: AsyncSession) -> None:
    project_id, r0 = await _r0(session)
    finance = FinanceService(session)
    first = await finance.seed_budget_from_boq(project_id, r0)
    r1 = await _revision(session, r0)
    again = await finance.seed_budget_from_boq(project_id, r1)
    assert {row.id for row in again} == {row.id for row in first}
    rows = await session.execute(select(ProjectBudget.original_budget).where(ProjectBudget.project_id == project_id))
    assert sum((D(str(v)) for v in rows.scalars()), D("0")) == D("1500")
