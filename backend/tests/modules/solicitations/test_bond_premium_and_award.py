# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The quoted bond premium as an estimate line, and the change-over from bid bond to contract bonds."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.boq.models import BOQMarkup
from app.modules.guarantees.schemas import FacilityCreate, GuaranteeCreate, GuaranteeUpdate, TransitionRequest
from app.modules.guarantees.service import GuaranteesService
from app.modules.projects.models import Project
from app.modules.solicitations.schemas import (
    BondCreate,
    BondUpdate,
    EstimateCreate,
    ProgramCreate,
    SolicitationCreate,
)
from app.modules.solicitations.service import SolicitationsService
from app.modules.users.models import User
from tests._pg import isolated_engine

D = Decimal
TODAY = date(2026, 12, 28)


@pytest_asyncio.fixture
async def ctx():
    from app.modules.solicitations.validators import register_solicitations_rules

    register_solicitations_rules()
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            owner = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin")
            session.add(owner)
            await session.flush()
            project = Project(name="Job", owner_id=owner.id, currency="USD")
            session.add(project)
            await session.flush()
            svc = SolicitationsService(session)
            sol = await svc.create_solicitation(SolicitationCreate(title="School", currency="USD"), str(owner.id))
            await svc.approve_estimating(sol.id, str(owner.id))
            yield session, project, svc, sol


async def _bond(svc, sol, **kw):
    data = {"solicitation_id": sol.id, "reference": "BB-1", "currency": "USD", "premium": D("13500"), **kw}
    return await svc.create_bond(BondCreate(**data), "tester")


async def _reason(call) -> str:
    with pytest.raises(HTTPException) as exc:
        await call
    return exc.value.detail["reason"]


@pytest.mark.asyncio
async def test_the_premium_is_priced_when_asked_and_only_once(ctx) -> None:
    _session, _project, svc, sol = ctx
    bond = await _bond(svc, sol, issuer="Surety A")
    first = await svc.create_estimate(sol.id, EstimateCreate(), "tester")
    assert await svc.list_estimate_lines(first.id) == []  # never by itself

    line = await svc.add_bond_premium(first.id, bond.id)
    assert (line.kind, line.amount, line.description) == ("bond_premium", D("13500"), "BB-1 - Surety A")
    assert (await svc.estimate_view(first))["totals"]["total"] == D("13500")
    assert await _reason(svc.add_bond_premium(first.id, bond.id)) == "premium_already_in_estimate"

    # The next revision brings the line along and still knows where it came from.
    second = await svc.create_estimate(sol.id, EstimateCreate(copy_previous=True), "tester")
    assert await _reason(svc.add_bond_premium(second.id, bond.id)) == "premium_already_in_estimate"
    assert await _reason(svc.add_bond_premium(first.id, bond.id)) == "revision_closed"

    rule = "solicitations.bond_premium_line_current"
    assert rule not in [f["rule_id"] for f in await svc.findings(sol.id)]
    await svc.update_bond(bond.id, BondUpdate(premium=D("14000")))
    assert rule in [f["rule_id"] for f in await svc.findings(sol.id)]

    [copied] = await svc.list_estimate_lines(second.id)
    await svc.delete_estimate_line(copied.id)
    assert (await svc.add_bond_premium(second.id, bond.id)).amount == D("14000")


@pytest.mark.asyncio
async def test_no_line_without_a_premium_in_the_currency_of_the_estimate(ctx) -> None:
    _session, _project, svc, sol = ctx
    estimate = await svc.create_estimate(sol.id, EstimateCreate(), "tester")
    unknown = await _bond(svc, sol, premium=None)
    foreign = await _bond(svc, sol, reference="BB-2", currency="KWD")
    assert await _reason(svc.add_bond_premium(estimate.id, unknown.id)) == "premium_unknown"
    assert await _reason(svc.add_bond_premium(estimate.id, foreign.id)) == "premium_currency_mismatch"
    other = await svc.create_solicitation(SolicitationCreate(title="Other", currency="USD"), "tester")
    stray = await _bond(svc, other, reference="BB-3")
    assert await _reason(svc.add_bond_premium(estimate.id, stray.id)) == "not_found"
    free = await _bond(svc, sol, reference="BB-4", premium=D("0"))
    assert (await svc.add_bond_premium(estimate.id, free.id)).amount == 0


async def _award(session, project, svc, sol, **kw):
    gsvc = GuaranteesService(session)
    line = await gsvc.create_facility(
        FacilityCreate(name="Line", bank_name="Surety A", currency="USD", limit_amount=D("8000000"))
    )
    program = await svc.create_program(
        ProgramCreate(surety_name="Surety A", currency="USD", aggregate_limit=D("8000000"), facility_id=line.id)
    )
    bond = await _bond(svc, sol, program_id=program.id, reserved_amount=D("1000000"), **kw)

    async def give(gtype: str, status: str = "issued"):
        return await gsvc.create(
            project.id,
            GuaranteeCreate(
                guarantee_type=gtype, amount=D("1000000"), currency="USD", status=status, facility_id=line.id
            ),
            "tester",
        )

    async def load() -> tuple[Decimal, Decimal]:
        cap = (await svc.capacity(TODAY))["programs"][0]
        return cap["used_by_guarantees"], cap["reserved_by_pursuits"]

    return gsvc, bond, give, load


@pytest.mark.asyncio
async def test_the_change_over_counts_capacity_once(ctx) -> None:
    session, project, svc, sol = ctx
    gsvc, bond, give, load = await _award(session, project, svc, sol)
    perf, pay = await give("performance_bond"), await give("payment_bond", "draft")
    await svc.link_award(bond.id, [perf.id, pay.id])
    # One bond is issued, the other is still being drawn up: its part is not reserved on top.
    assert await load() == (D("1000000"), D("0"))
    await gsvc.transition(project.id, pay.id, TransitionRequest(status="issued"))
    assert await load() == (D("2000000"), D("0"))
    # The job is finished: the bid bond does not come back to life.
    for row in (perf, pay):
        await gsvc.transition(project.id, row.id, TransitionRequest(status="released"))
    assert await load() == (D("0"), D("0"))


@pytest.mark.asyncio
async def test_a_partly_issued_award_keeps_the_rest_reserved(ctx) -> None:
    session, project, svc, sol = ctx
    gsvc, bond, give, load = await _award(session, project, svc, sol)
    combined = await give("payment_performance_bond", "draft")
    await svc.link_award(bond.id, [combined.id])
    assert await load() == (D("0"), D("1000000"))
    await gsvc.transition(project.id, combined.id, TransitionRequest(status="issued"))
    assert await load() == (D("1000000"), D("0"))


@pytest.mark.asyncio
async def test_an_award_carries_the_combined_quote_to_one_bond(ctx) -> None:
    session, project, svc, sol = ctx
    gsvc, bond, give, _load = await _award(session, project, svc, sol, premium_covers_payment_performance=True)
    pay, perf = await give("payment_bond"), await give("performance_bond")
    await svc.link_award(bond.id, [pay.id])
    await svc.link_award(bond.id, [perf.id])
    await svc.link_award(bond.id, [perf.id, pay.id])
    assert (pay.premium_estimated, perf.premium_estimated) == (D("13500"), None)
    assert pay.premium_source["id"] == str(bond.id)
    await gsvc.update(project.id, pay.id, GuaranteeUpdate(premium_estimated=D("12000"), premium_actual=D("12500")))
    await svc.link_award(bond.id, [pay.id])
    assert (pay.premium_estimated, pay.premium_actual) == (D("12000"), D("12500"))


@pytest.mark.asyncio
async def test_a_bid_only_premium_is_not_the_contract_premium(ctx) -> None:
    session, project, svc, sol = ctx
    estimate = await svc.create_estimate(sol.id, EstimateCreate(), "tester")
    _gsvc, bond, give, _load = await _award(session, project, svc, sol)
    await svc.add_bond_premium(estimate.id, bond.id)
    await svc.approve_estimate(estimate.id, "tester")
    await svc.promote_estimate(estimate.id, project.id)
    combined = await give("payment_performance_bond")
    await svc.link_award(bond.id, [combined.id])
    assert combined.premium_estimated is None

    # The bill the estimate went into prices the contract bond: that figure is the estimate.
    session.add(
        BOQMarkup(
            boq_id=estimate.promoted_boq_id,
            name="Contract bond",
            markup_type="fixed",
            category="bond",
            fixed_amount="9000",
            percentage="0",
        )
    )
    await session.flush()
    await svc.link_award(bond.id, [combined.id])
    assert combined.premium_estimated == D("9000") and combined.premium_source["kind"] == "boq_markup"
