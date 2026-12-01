# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Restoring a BOQ snapshot brings back the rates, the WBS and the budget links.

A line is priced on three tiers (cost, target, sale), sits in a WBS node under a
cost code, rolls up into a cost line, and a budget line points at it. After a
snapshot is taken and the bill is changed, restoring the snapshot must give back
the same line: the same rates, the same WBS and cost code, and a budget line
that still finds its position.
"""

from __future__ import annotations

import uuid

import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, Position
from app.modules.boq.schemas import PositionCreate
from app.modules.boq.service import BOQService
from app.modules.costmodel.models import BudgetLine
from app.modules.projects.models import Project
from tests._pg import transactional_session

WBS_ID = str(uuid.uuid4())
COST_CODE_ID = str(uuid.uuid4())
COST_LINE_ID = uuid.uuid4()


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session(disable_fks=True) as s:
        yield s


async def _priced_bill(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    project = Project(name=f"Restore {uuid.uuid4().hex[:6]}", currency="EUR", region="DACH", owner_id=uuid.uuid4())
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Tender bill", status="draft", metadata_={})
    session.add(boq)
    await session.flush()
    service = BOQService(session)
    pos = await service.add_position(
        PositionCreate(
            boq_id=boq.id, ordinal="1.1", description="Concrete C30/37", unit="m3", quantity=10, unit_rate=120
        )
    )
    pos.net_cost_rate = "95"
    pos.target_rate = "110"
    pos.sale_rate = "120"
    pos.wbs_id = WBS_ID
    pos.cost_code_id = COST_CODE_ID
    pos.cost_line_id = COST_LINE_ID
    budget = BudgetLine(
        project_id=project.id, boq_position_id=pos.id, cost_line_id=COST_LINE_ID, category="material", currency="EUR"
    )
    session.add(budget)
    await session.flush()
    return project.id, boq.id, pos.id, budget.id


async def _restored(session: AsyncSession, boq_id: uuid.UUID, *, times: int = 1) -> Position:
    service = BOQService(session)
    snapshot = await service.create_snapshot(boq_id, name="Tender")
    await session.flush()
    for _ in range(times):
        await service.restore_snapshot(boq_id, snapshot.id)
        await session.flush()
    session.expire_all()
    rows = (await session.execute(select(Position).where(Position.boq_id == boq_id))).scalars().all()
    assert len(rows) == 1
    return rows[0]


async def test_the_three_rate_tiers_come_back(session: AsyncSession) -> None:
    _project_id, boq_id, _pos_id, _budget_id = await _priced_bill(session)
    row = await _restored(session, boq_id)
    assert (row.net_cost_rate, row.target_rate, row.sale_rate) == ("95", "110", "120")


async def test_the_wbs_and_cost_code_come_back(session: AsyncSession) -> None:
    _project_id, boq_id, _pos_id, _budget_id = await _priced_bill(session)
    row = await _restored(session, boq_id)
    assert (row.wbs_id, row.cost_code_id) == (WBS_ID, COST_CODE_ID)


async def test_the_cost_line_link_comes_back(session: AsyncSession) -> None:
    _project_id, boq_id, _pos_id, _budget_id = await _priced_bill(session)
    row = await _restored(session, boq_id)
    assert row.cost_line_id == COST_LINE_ID


async def test_a_budget_line_still_finds_its_position(session: AsyncSession) -> None:
    _project_id, boq_id, _pos_id, budget_id = await _priced_bill(session)
    row = await _restored(session, boq_id)
    budget = await session.get(BudgetLine, budget_id)
    assert budget.boq_position_id == row.id


async def test_restoring_twice_keeps_the_budget_link(session: AsyncSession) -> None:
    _project_id, boq_id, _pos_id, budget_id = await _priced_bill(session)
    row = await _restored(session, boq_id, times=2)
    budget = await session.get(BudgetLine, budget_id)
    assert budget.boq_position_id == row.id
