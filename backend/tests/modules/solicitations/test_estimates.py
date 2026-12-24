# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pre-bid estimating on a solicitation, with no project until award.

USD (2 decimals) and KWD (3 decimals) run through the same rules.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date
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
    OurResultSet,
    SolicitationCreate,
    SolicitationUpdate,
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
    assert err.value.status_code == 409 and err.value.detail["reason"] == "estimating_not_approved"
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


async def _project(session, owner, currency="USD") -> Project:
    project = Project(name=f"P-{uuid.uuid4().hex[:6]}", owner_id=owner.id, currency=currency)
    session.add(project)
    await session.flush()
    return project


async def _approved(svc, sol, *lines: EstimateLineCreate):
    await svc.approve_estimating(sol.id, "u")
    est = await svc.create_estimate(sol.id, EstimateCreate(copy_previous=False), "u")
    await svc.add_estimate_lines(est.id, list(lines) or [EstimateLineCreate(kind="labor", amount=D("100"))])
    return await svc.approve_estimate(est.id, "u")


async def _positions(session, boq_id) -> list[Position]:
    stmt = select(Position).where(Position.boq_id == boq_id).order_by(Position.sort_order)
    return list((await session.execute(stmt)).scalars())


def _refused(err, code: int, reason: str) -> None:
    assert (err.value.status_code, err.value.detail["reason"]) == (code, reason)


@pytest.mark.asyncio
async def test_an_estimate_is_not_carried_into_a_project_in_another_currency(ctx) -> None:
    session, owner, svc = ctx
    est = await _approved(svc, await _sol(svc, "KWD", "KW"))
    with pytest.raises(HTTPException) as err:
        await svc.promote_estimate(est.id, (await _project(session, owner, "USD")).id)
    _refused(err, 422, "estimate_currency_mismatch")
    assert err.value.detail["params"] == {"estimate": "KWD", "project": "USD"}
    assert err.value.detail["code"] == "solicitations.estimate_currency_mismatch" and err.value.detail["message"]
    assert est.promoted_boq_id is None
    await svc.promote_estimate(est.id, (await _project(session, owner, "KWD")).id)
    assert est.promoted_boq_id is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("quantity", "unit_cost", "amount", "carried"),
    [
        (D("100"), None, D("500"), (D("1"), "lsum", D("500"))),
        (D("3"), D("10"), D("99"), (D("1"), "lsum", D("99"))),
        (D("3"), D("33"), D("99"), (D("3"), "m", D("33"))),
        (D("3"), D("10.005"), None, (D("3"), "m", D("10.005"))),
        (None, D("10"), None, (D("1"), "m", D("0"))),
    ],
)
async def test_carried_quantity_times_rate_is_the_total(ctx, quantity, unit_cost, amount, carried) -> None:
    session, owner, svc = ctx
    line = EstimateLineCreate(kind="material", unit="m", quantity=quantity, unit_cost=unit_cost, amount=amount)
    est = await _approved(svc, await _sol(svc), line)
    await svc.promote_estimate(est.id, (await _project(session, owner)).id, confirm_unpriced=True)
    (pos,) = await _positions(session, est.promoted_boq_id)
    assert (D(pos.quantity), pos.unit, D(pos.unit_rate)) == carried
    assert D(pos.total) == D(pos.quantity) * D(pos.unit_rate)
    source = pos.metadata_["estimate_source"]
    assert source["unit"] == "m"
    for key, value in (("quantity", quantity), ("unit_cost", unit_cost), ("amount", amount)):
        assert (source[key] is None) if value is None else (D(source[key]) == value)


@pytest.mark.asyncio
async def test_only_one_revision_of_a_solicitation_is_carried(ctx) -> None:
    session, owner, svc = ctx
    sol, project = await _sol(svc), await _project(session, owner)
    first = await _approved(svc, sol)
    await svc.promote_estimate(first.id, project.id)
    second = await _approved(svc, sol)
    with pytest.raises(HTTPException) as err:
        await svc.promote_estimate(second.id, project.id)
    _refused(err, 409, "already_carried_to_project")
    # Once the carried bill is deleted, a new revision may take its place.
    await session.delete(await session.get(BOQ, first.promoted_boq_id))
    await session.flush()
    await svc.promote_estimate(second.id, project.id)
    assert second.promoted_boq_id is not None


@pytest.mark.asyncio
async def test_approving_a_newer_revision_supersedes_the_older_approved_one(ctx) -> None:
    _, _, svc = ctx
    sol = await _sol(svc)
    first = await _approved(svc, sol)
    second = await _approved(svc, sol)
    assert (first.status, second.status) == ("superseded", "approved")


@pytest.mark.asyncio
async def test_two_simultaneous_carry_overs_leave_one_bill() -> None:
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            owner = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin")
            session.add(owner)
            await session.flush()
            project = await _project(session, owner)
            svc = SolicitationsService(session)
            est = await _approved(svc, await _sol(svc))
            await session.commit()

        async def carry() -> str:
            async with factory() as session:
                try:
                    await SolicitationsService(session).promote_estimate(est.id, project.id)
                    await asyncio.sleep(0.3)
                    await session.commit()
                except HTTPException as exc:
                    return exc.detail["reason"]
                return "carried"

        assert sorted(await asyncio.gather(carry(), carry())) == ["already_carried_to_project", "carried"]
        async with factory() as session:
            assert (await session.execute(select(func.count()).select_from(BOQ))).scalar_one() == 1


@pytest.mark.asyncio
async def test_unpriced_lines_need_a_confirmation_and_stay_marked(ctx) -> None:
    session, owner, svc = ctx
    est = await _approved(
        svc,
        await _sol(svc),
        EstimateLineCreate(kind="labor", amount=D("100")),
        EstimateLineCreate(kind="subcontractor", description="Roofing - price pending"),
    )
    project = await _project(session, owner)
    with pytest.raises(HTTPException) as err:
        await svc.promote_estimate(est.id, project.id)
    _refused(err, 409, "unpriced_lines")
    assert err.value.detail["params"] == {"lines": "1"}
    await svc.promote_estimate(est.id, project.id, confirm_unpriced=True)
    priced, roofing = await _positions(session, est.promoted_boq_id)
    assert roofing.metadata_["unpriced"] is True and "unpriced" not in priced.metadata_


@pytest.mark.asyncio
async def test_a_long_wbs_code_does_not_break_the_carry_over(ctx) -> None:
    session, owner, svc = ctx
    code = "1." * 27 + "9"
    est = await _approved(svc, await _sol(svc), EstimateLineCreate(kind="labor", amount=D("1"), wbs_code=code))
    await svc.promote_estimate(est.id, (await _project(session, owner)).id)
    (pos,) = await _positions(session, est.promoted_boq_id)
    assert pos.ordinal == code[:50] and pos.metadata_["wbs_code"] == code


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["no_bid", "lost", "cancelled"])
async def test_a_pursuit_that_was_not_won_is_not_carried(ctx, status) -> None:
    session, owner, svc = ctx
    sol = await _sol(svc)
    est = await _approved(svc, sol)
    await svc.update_solicitation(sol.id, SolicitationUpdate(status=status))
    with pytest.raises(HTTPException) as err:
        await svc.promote_estimate(est.id, (await _project(session, owner)).id)
    _refused(err, 409, "solicitation_not_won")
    assert sol.status == status


@pytest.mark.asyncio
async def test_our_lost_result_also_stops_the_carry_over(ctx) -> None:
    session, owner, svc = ctx
    sol = await _sol(svc)
    est = await _approved(svc, sol)
    await svc.set_our_result(sol.id, OurResultSet(our_result="lost"))
    with pytest.raises(HTTPException) as err:
        await svc.promote_estimate(est.id, (await _project(session, owner)).id)
    _refused(err, 409, "solicitation_not_won")


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["awarded", "lost", "cancelled"])
async def test_a_recorded_result_closes_the_bid_decision(ctx, status) -> None:
    _, _, svc = ctx
    sol = await _sol(svc)
    await svc.update_solicitation(sol.id, SolicitationUpdate(status=status))
    for decision in (BidDecisionSet(decision="no_bid", reason="late"), BidDecisionSet(decision="bid")):
        with pytest.raises(HTTPException) as err:
            await svc.set_bid_decision(sol.id, decision, "u")
        _refused(err, 409, "result_recorded")
    assert sol.status == status and sol.bid_decision == "pending"


@pytest.mark.asyncio
async def test_a_second_approval_keeps_the_first_record(ctx) -> None:
    _, _, svc = ctx
    est = await _approved(svc, await _sol(svc))
    est.approved_at = date(2026, 1, 5)
    again = await svc.approve_estimate(est.id, "someone else")
    assert (again.approved_by, again.approved_at) == ("u", date(2026, 1, 5))


@pytest.mark.asyncio
async def test_a_solicitation_with_an_award_guarantee_stays_under_its_project(ctx) -> None:
    session, owner, svc = ctx
    sol = await _sol(svc)
    est = await _approved(svc, sol)
    home, other = await _project(session, owner), await _project(session, owner)
    sol.project_id = home.id
    with pytest.raises(HTTPException) as err:
        await svc.promote_estimate(est.id, other.id)
    _refused(err, 409, "filed_under_other_project")
    await svc.promote_estimate(est.id, home.id)
    assert sol.project_id == home.id


@pytest.mark.asyncio
async def test_a_carry_over_into_the_wrong_project_can_be_redone_after_deleting_the_bill(ctx) -> None:
    session, owner, svc = ctx
    sol = await _sol(svc)
    wrong, right = await _project(session, owner), await _project(session, owner)
    first = await _approved(svc, sol)
    await svc.promote_estimate(first.id, wrong.id)
    second = await _approved(svc, sol)
    assert await svc.current_project(second.id) == wrong.id
    await session.delete(await session.get(BOQ, first.promoted_boq_id))
    await session.flush()
    await svc.promote_estimate(second.id, right.id)
    assert sol.project_id == right.id
