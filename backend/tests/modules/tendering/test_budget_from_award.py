# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""An awarded package writes budget lines on the cost codes of its bill positions.

Worked example: the drywall package is awarded on two positions, 300.345 at
10 x 100.00 and 300.346 at 5 x 200.00. The budget gets 1,000.00 on cost code
300.345 and 1,000.00 on 300.346, as subcontract. Running it again changes
nothing but the amounts; a position the estimate already budgeted is left
alone, and an award that maps to no cost code is refused.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.boq.models import BOQ, Position
from app.modules.costmodel.models import BudgetLine, CostLine
from app.modules.projects.models import Project
from app.modules.tendering.award_budget import create_budget_from_award
from app.modules.tendering.models import TenderBid, TenderPackage
from app.modules.users.models import User
from tests._pg import isolated_engine

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture(scope="module")
async def engine():
    async with isolated_engine() as eng:
        yield eng


@pytest_asyncio.fixture
async def session(engine):
    async with engine.connect() as conn:
        outer = await conn.begin()
        factory = async_sessionmaker(
            bind=conn, class_=AsyncSession, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        async with factory() as s:
            yield s
        await outer.rollback()


async def _awarded(s: AsyncSession, *, with_cost_lines: bool = True) -> dict:
    owner = User(email=f"b-{uuid.uuid4().hex[:6]}@x.de", hashed_password="x", full_name="Buyer", role="admin")
    s.add(owner)
    await s.flush()
    project = Project(name="Hafen", owner_id=owner.id, currency="EUR")
    s.add(project)
    await s.flush()
    boq = BOQ(project_id=project.id, name="Bill")
    s.add(boq)
    await s.flush()
    positions = [
        Position(
            boq_id=boq.id,
            ordinal="300.345",
            description="Drywall",
            unit="m2",
            quantity="10",
            unit_rate="90",
            total="900",
        ),
        Position(
            boq_id=boq.id,
            ordinal="300.346",
            description="Ceiling",
            unit="m2",
            quantity="5",
            unit_rate="180",
            total="900",
        ),
    ]
    s.add_all(positions)
    await s.flush()
    if with_cost_lines:
        s.add_all(
            CostLine(
                project_id=project.id, code=p.ordinal, description=p.description, boq_position_id=p.id, boq_id=boq.id
            )
            for p in positions
        )
    package = TenderPackage(project_id=project.id, boq_id=boq.id, name="Drywall", status="evaluating", metadata_={})
    s.add(package)
    await s.flush()
    bid = TenderBid(
        package_id=package.id,
        company_name="Trockenbau West",
        total_amount="2000.00",
        currency="EUR",
        status="accepted",
        line_items=[
            {
                "position_id": str(positions[0].id),
                "description": "Drywall",
                "unit": "m2",
                "quantity": 10,
                "unit_rate": "100",
            },
            {
                "position_id": str(positions[1].id),
                "description": "Ceiling",
                "unit": "m2",
                "quantity": 5,
                "unit_rate": "200",
            },
        ],
    )
    s.add(bid)
    await s.flush()
    package.status = "awarded"
    package.metadata_ = {"awarded_bid_id": str(bid.id)}
    await s.flush()
    return {"project": project, "package": package, "positions": positions}


async def _budget(s: AsyncSession, project_id: uuid.UUID) -> list[BudgetLine]:
    return list((await s.execute(select(BudgetLine).where(BudgetLine.project_id == project_id))).scalars())


async def test_award_writes_budget_lines_on_cost_codes_as_subcontract(session: AsyncSession) -> None:
    g = await _awarded(session)
    out = await create_budget_from_award(session, g["package"].id)
    assert (out["created"], out["updated"], out["planned_total"]) == (2, 0, "2000.00")
    rows = {b.metadata_["cost_code"]: b for b in await _budget(session, g["project"].id)}
    assert set(rows) == {"300.345", "300.346"}
    assert rows["300.345"].planned_amount == "1000.00"
    assert rows["300.345"].category == "subcontractor"
    assert rows["300.345"].cost_line_id is not None


async def test_running_it_again_updates_and_never_duplicates(session: AsyncSession) -> None:
    g = await _awarded(session)
    await create_budget_from_award(session, g["package"].id)
    bid_id = g["package"].metadata_["awarded_bid_id"]
    bid = await session.get(TenderBid, uuid.UUID(bid_id))
    bid.line_items = [{**bid.line_items[0], "unit_rate": "110"}, bid.line_items[1]]
    await session.flush()
    out = await create_budget_from_award(session, g["package"].id)
    assert (out["created"], out["updated"]) == (0, 2)
    rows = {b.metadata_["cost_code"]: b for b in await _budget(session, g["project"].id)}
    assert len(rows) == 2 and rows["300.345"].planned_amount == "1100.00"


async def test_a_position_the_estimate_already_budgeted_is_left_alone(session: AsyncSession) -> None:
    g = await _awarded(session)
    session.add(
        BudgetLine(
            project_id=g["project"].id, boq_position_id=g["positions"][0].id, category="material", planned_amount="900"
        )
    )
    await session.flush()
    out = await create_budget_from_award(session, g["package"].id)
    assert (out["created"], out["skipped_existing_budget"]) == (1, ["300.345"])


async def test_no_cost_code_mapping_is_refused_with_a_clear_message(session: AsyncSession) -> None:
    g = await _awarded(session, with_cost_lines=False)
    with pytest.raises(HTTPException) as refused:
        await create_budget_from_award(session, g["package"].id)
    assert refused.value.status_code == 422
    assert "cost code" in refused.value.detail
    assert await _budget(session, g["project"].id) == []


async def test_an_open_package_is_refused(session: AsyncSession) -> None:
    g = await _awarded(session)
    g["package"].status = "evaluating"
    await session.flush()
    with pytest.raises(HTTPException) as refused:
        await create_budget_from_award(session, g["package"].id)
    assert refused.value.status_code == 409
