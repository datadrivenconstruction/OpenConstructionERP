# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pre-bid estimating on a solicitation, with no project until award.

USD (2 decimals) and KWD (3 decimals) run through the same rules.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.boq.models import BOQ, Position
from app.modules.projects.models import Project
from app.modules.solicitations import logic
from app.modules.solicitations.schemas import (
    BidDecisionSet,
    EstimateCreate,
    EstimateLineCreate,
    EstimateLineUpdate,
    SolicitationCreate,
)
from app.modules.solicitations.service import SolicitationsService
from app.modules.users.models import User
from tests._pg import isolated_engine

D = Decimal


@pytest_asyncio.fixture
async def ctx():
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            owner = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin")
            session.add(owner)
            await session.flush()
            yield session, owner, SolicitationsService(session)


async def _sol(svc, currency="USD", country="US"):
    return await svc.create_solicitation(
        SolicitationCreate(title="Library", reference="RFP-7", currency=currency, country=country), "tester"
    )


async def _projects(session) -> int:
    return (await session.execute(select(func.count()).select_from(Project))).scalar_one()


def test_line_amount_prefers_a_stated_amount_and_never_invents_one() -> None:
    assert logic.line_amount(D("3"), D("10.005"), None, "USD") == D("30.02")
    assert logic.line_amount(D("3"), D("10.0005"), None, "KWD") == D("30.002")
    assert logic.line_amount(D("3"), D("10"), D("99"), "USD") == D("99")
    assert logic.line_amount(None, D("10"), None, "USD") is None
    totals = logic.estimate_totals(
        [{"kind": "labor", "quantity": D("2"), "unit_cost": D("5"), "amount": None}, {"kind": "other"}], "USD"
    )
    assert totals["total"] == D("10") and totals["unpriced_lines"] == 1


@pytest.mark.asyncio
async def test_estimating_needs_its_own_approval_and_creates_no_project(ctx) -> None:
    session, owner, svc = ctx
    before = await _projects(session)
    sol = await _sol(svc)
    with pytest.raises(HTTPException) as err:
        await svc.create_estimate(sol.id, EstimateCreate(), "u")
    assert err.value.status_code == 409 and err.value.detail == {"reason": "estimating_not_approved"}
    await svc.approve_estimating(sol.id, "u")
    got = await svc.get_solicitation(sol.id)
    assert got.estimating_approved_at is not None and got.bid_decision == "pending"
    await svc.create_estimate(sol.id, EstimateCreate(), "u")
    assert await _projects(session) == before and got.project_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("currency", "country", "unit_cost", "expected"),
    [
        ("USD", "US", D("12.50"), D("1250.00")),
        ("KWD", "KW", D("12.505"), D("1250.500")),
    ],
)
async def test_hybrid_estimate_keeps_lines_assumptions_and_totals(ctx, currency, country, unit_cost, expected) -> None:
    _, _, svc = ctx
    sol = await _sol(svc, currency, country)
    await svc.approve_estimating(sol.id, "u")
    est = await svc.create_estimate(sol.id, EstimateCreate(method="hybrid", assumptions="Site access by 1 March"), "u")
    await svc.add_estimate_lines(
        est.id,
        [
            EstimateLineCreate(
                kind="allowance",
                description="MEP allowance",
                amount=D("50000"),
                wbs_code="2.1",
                assumptions="per sqm benchmark",
            ),
            EstimateLineCreate(
                kind="labor",
                description="Concrete crew",
                unit="h",
                quantity=D("100"),
                unit_cost=unit_cost,
                wbs_code="1.1",
                schedule_ref="A1010",
                baseline_ref="BL0",
                attachments=[{"title": "quote.pdf"}],
            ),
            EstimateLineCreate(kind="subcontractor", description="Roofing - price pending"),
        ],
    )
    view = await svc.estimate_view(est)
    assert view["totals"]["by_kind"]["labor"] == expected
    assert view["totals"]["total"] == expected + D("50000") and view["totals"]["unpriced_lines"] == 1
    assert [line.wbs_code for line in view["lines"]] == ["2.1", "1.1", ""]


@pytest.mark.asyncio
async def test_new_revision_keeps_the_old_one_and_closed_revisions_do_not_change(ctx) -> None:
    _, _, svc = ctx
    sol = await _sol(svc)
    await svc.approve_estimating(sol.id, "u")
    r1 = await svc.create_estimate(sol.id, EstimateCreate(), "u")
    (line,) = await svc.add_estimate_lines(r1.id, [EstimateLineCreate(kind="material", amount=D("100"))])
    r2 = await svc.create_estimate(sol.id, EstimateCreate(), "u")
    assert (r1.status, r2.revision_no) == ("superseded", 2)
    with pytest.raises(HTTPException) as err:
        await svc.update_estimate_line(line.id, EstimateLineUpdate(amount=D("1")))
    assert err.value.status_code == 409
    copied = await svc.list_estimate_lines(r2.id)
    assert [c.amount for c in copied] == [D("100")] and copied[0].id != line.id
    await svc.update_estimate_line(copied[0].id, EstimateLineUpdate(amount=D("120")))
    assert (await svc.list_estimate_lines(r1.id))[0].amount == D("100")


@pytest.mark.asyncio
async def test_no_bid_keeps_the_estimate_and_needs_a_reason(ctx) -> None:
    _, _, svc = ctx
    sol = await _sol(svc)
    await svc.approve_estimating(sol.id, "u")
    est = await svc.create_estimate(sol.id, EstimateCreate(), "u")
    await svc.add_estimate_lines(est.id, [EstimateLineCreate(kind="labor", amount=D("10"))])
    with pytest.raises(HTTPException):
        await svc.set_bid_decision(sol.id, BidDecisionSet(decision="no_bid"), "u")
    got = await svc.set_bid_decision(sol.id, BidDecisionSet(decision="no_bid", reason="margin too thin"), "u")
    assert got.status == "no_bid" and got.bid_decision_reason == "margin too thin"
    assert len(await svc.list_estimates(sol.id)) == 1 and len(await svc.list_estimate_lines(est.id)) == 1


@pytest.mark.asyncio
async def test_award_carries_the_approved_estimate_into_the_project_once(ctx) -> None:
    session, owner, svc = ctx
    sol = await _sol(svc)
    await svc.approve_estimating(sol.id, "u")
    est = await svc.create_estimate(sol.id, EstimateCreate(assumptions="basis A"), "u")
    lines = await svc.add_estimate_lines(
        est.id,
        [
            EstimateLineCreate(
                kind="labor",
                description="Crew",
                unit="h",
                quantity=D("10"),
                unit_cost=D("20"),
                wbs_code="1.1",
                schedule_ref="A10",
                baseline_ref="BL1",
            ),
            EstimateLineCreate(kind="allowance", description="Fit-out allowance", amount=D("500"), wbs_code="2"),
        ],
    )
    project = Project(name=f"P-{uuid.uuid4().hex[:6]}", owner_id=owner.id)
    session.add(project)
    await session.flush()
    with pytest.raises(HTTPException) as err:
        await svc.promote_estimate(est.id, project.id)  # not approved yet
    assert err.value.status_code == 409
    await svc.approve_estimate(est.id, "u")
    await svc.promote_estimate(est.id, project.id)

    boq = (await session.execute(select(BOQ).where(BOQ.project_id == project.id))).scalar_one()
    positions = (
        (await session.execute(select(Position).where(Position.boq_id == boq.id).order_by(Position.sort_order)))
        .scalars()
        .all()
    )
    assert [p.total for p in positions] == ["200.00", "500"] or [Decimal(p.total) for p in positions] == [
        D("200"),
        D("500"),
    ]
    assert [p.metadata_["estimate_line_id"] for p in positions] == [str(line.id) for line in lines]
    assert positions[0].metadata_["wbs_code"] == "1.1" and positions[0].metadata_["baseline_ref"] == "BL1"
    got = await svc.get_solicitation(sol.id)
    assert got.project_id == project.id and got.status == "awarded"
    with pytest.raises(HTTPException) as again:
        await svc.promote_estimate(est.id, project.id)
    assert again.value.status_code == 409
