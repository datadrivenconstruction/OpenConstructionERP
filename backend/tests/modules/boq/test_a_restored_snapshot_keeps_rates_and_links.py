# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Restoring a BOQ snapshot brings back every line field and what hangs off a line.

A line is priced on three tiers (cost, target, sale), sits in a WBS node under a
cost code, rolls up into a cost line, and a budget line points at it. After a
snapshot is taken and the bill is changed, restoring the snapshot must give back
the same line: the same rates, the same WBS and cost code, and a budget line
that still finds its position. Every other field of the line comes back too, and
rows that cascade from a line (cost allocations) survive when the line does.
"""

from __future__ import annotations

import uuid

import pytest_asyncio
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, BOQMarkup, Position
from app.modules.boq.schemas import PositionCreate
from app.modules.boq.service import BOQService
from app.modules.costmodel.models import BudgetLine, PositionAllocation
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


# Columns restore owns or regenerates; everything else is user data.
_NOT_COMPARED = {"id", "boq_id", "created_at", "updated_at", "version", "link_group_id", "link_role"}
_FIELDS = {
    "confidence": "high",
    "risk_dispersion": "medium",
    "price_basis": "quote",
    "node_type": "assembly",
    "contractor_id": str(uuid.uuid4()),
    "contract_id": str(uuid.uuid4()),
    "funding_source_id": str(uuid.uuid4()),
    "stage_id": str(uuid.uuid4()),
}


def _values(row: Position) -> dict[str, object]:
    return {
        attr.key: getattr(row, attr.key)
        for attr in sa_inspect(Position).column_attrs
        if attr.columns[0].name not in _NOT_COMPARED
    }


async def _real_fks(session: AsyncSession) -> None:
    """From here on, deletes cascade as they do in production."""
    await (await session.connection()).exec_driver_sql("SET session_replication_role = origin")


async def test_every_field_of_a_line_comes_back(session: AsyncSession) -> None:
    _project_id, boq_id, pos_id, _budget_id = await _priced_bill(session)
    pos = await session.get(Position, pos_id)
    for key, value in _FIELDS.items():
        setattr(pos, key, value)
    await session.flush()
    before = _values(pos)
    service = BOQService(session)
    snapshot = await service.create_snapshot(boq_id, name="Tender")
    for key in _FIELDS:
        setattr(pos, key, None)
    pos.description = "Changed after the snapshot"
    await session.flush()

    await service.restore_snapshot(boq_id, snapshot.id)
    await session.flush()
    session.expire_all()
    row = await session.get(Position, pos_id)
    assert _values(row) == before


async def test_a_restored_line_keeps_its_cost_allocations(session: AsyncSession) -> None:
    project_id, boq_id, pos_id, _budget_id = await _priced_bill(session)
    allocation = PositionAllocation(
        project_id=project_id, boq_id=boq_id, position_id=pos_id, cost_line_id=COST_LINE_ID, share=1
    )
    session.add(allocation)
    await session.flush()
    allocation_id = allocation.id
    await _real_fks(session)
    await _restored(session, boq_id)
    assert await session.get(PositionAllocation, allocation_id) is not None


async def test_a_line_the_snapshot_does_not_have_takes_its_allocations_along(session: AsyncSession) -> None:
    project_id, boq_id, _pos_id, _budget_id = await _priced_bill(session)
    service = BOQService(session)
    snapshot = await service.create_snapshot(boq_id, name="Tender")
    extra = await service.add_position(
        PositionCreate(boq_id=boq_id, ordinal="1.2", description="Rebar", unit="t", quantity=1, unit_rate=900)
    )
    allocation = PositionAllocation(
        project_id=project_id, boq_id=boq_id, position_id=extra.id, cost_line_id=COST_LINE_ID, share=1
    )
    session.add(allocation)
    await session.flush()
    allocation_id = allocation.id
    await _real_fks(session)

    await service.restore_snapshot(boq_id, snapshot.id)
    await session.flush()
    session.expire_all()
    assert await session.get(Position, extra.id) is None
    assert await session.get(PositionAllocation, allocation_id) is None


async def test_a_scoped_markup_stays_on_its_line(session: AsyncSession) -> None:
    _project_id, boq_id, pos_id, _budget_id = await _priced_bill(session)
    standard = BOQMarkup(boq_id=boq_id, name="Overhead", percentage="10")
    session.add(standard)
    await session.flush()
    scoped = BOQMarkup(
        boq_id=boq_id, name="Overhead concrete", percentage="12", scope_position_id=pos_id, overrides_id=standard.id
    )
    session.add(scoped)
    await session.flush()
    await _restored(session, boq_id)
    markups = (await session.execute(select(BOQMarkup).where(BOQMarkup.boq_id == boq_id))).scalars().all()
    by_name = {m.name: m for m in markups}
    assert by_name["Overhead concrete"].scope_position_id == pos_id
    assert by_name["Overhead concrete"].overrides_id == by_name["Overhead"].id


async def test_a_snapshot_from_before_the_full_capture_still_restores(session: AsyncSession) -> None:
    _project_id, boq_id, pos_id, _budget_id = await _priced_bill(session)
    session.add(BOQMarkup(boq_id=boq_id, name="Overhead", percentage="10"))
    await session.flush()
    service = BOQService(session)
    snapshot = await service.create_snapshot(boq_id, name="Tender")
    old_keys = {"id", "ordinal", "description", "unit", "quantity", "unit_rate", "total", "parent_id"}
    old_keys |= {"classification", "source", "metadata", "sort_order", "reference_code", "net_cost_rate"}
    old_keys |= {"target_rate", "sale_rate", "wbs_id", "cost_code_id", "cost_line_id", "cad_element_ids"}
    old_keys |= {"cad_model_id", "peer_group"}
    data = dict(snapshot.snapshot_data)
    data["positions"] = [{k: v for k, v in p.items() if k in old_keys} for p in data["positions"]]
    data["markups"] = [
        {k: v for k, v in m.items() if k not in {"id", "scope_position_id", "overrides_id", "metadata"}}
        for m in data["markups"]
    ]
    snapshot.snapshot_data = data
    await session.flush()

    await service.restore_snapshot(boq_id, snapshot.id)
    await session.flush()
    session.expire_all()
    row = await session.get(Position, pos_id)
    assert (row.net_cost_rate, row.target_rate, row.sale_rate) == ("95", "110", "120")
    markups = (await session.execute(select(BOQMarkup).where(BOQMarkup.boq_id == boq_id))).scalars().all()
    assert [(m.name, m.scope_position_id) for m in markups] == [("Overhead", None)]
