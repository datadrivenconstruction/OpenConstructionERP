# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""One bond for payment and performance, and the premium estimated for it next to the one charged."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.validation.engine import ValidationContext
from app.modules.boq.models import BOQ, BOQMarkup, Position
from app.modules.contracts.models import Contract, ContractSecurity, ProgressClaim
from app.modules.contracts.schemas import ContractSecurityCreate, ContractSecurityUpdate
from app.modules.contracts.service import ContractsService
from app.modules.contracts.validators import ContractPerformanceBondRule
from app.modules.guarantees import logic
from app.modules.guarantees.models import Guarantee
from app.modules.guarantees.schemas import FacilityCreate, GuaranteeCreate, GuaranteeUpdate, TransitionRequest
from app.modules.guarantees.service import GuaranteesService, first_payment_gate
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import isolated_engine

D = Decimal
COMBINED = "payment_performance_bond"


@pytest.fixture(autouse=True)
def _rules_registered():
    from app.modules.guarantees.validators import register_guarantees_rules

    register_guarantees_rules()


@pytest_asyncio.fixture
async def ctx():
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            owner = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin")
            session.add(owner)
            await session.flush()
            project = Project(name="Works", owner_id=owner.id, currency="USD")
            session.add(project)
            await session.flush()
            contract = Contract(
                code="MC-1",
                title="Main contract",
                project_id=project.id,
                total_value=D("1000000"),
                currency="USD",
                terms={"performance_security_required": True},
            )
            session.add(contract)
            await session.flush()
            yield session, project, contract


async def _bond(session, project, **kw) -> Guarantee:
    data = {"guarantee_type": COMBINED, "amount": D("1000000"), "currency": "USD", "status": "issued", **kw}
    return await GuaranteesService(session).create(project.id, GuaranteeCreate(**data), "tester")


async def _count(session, model) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["contract", "register"])
async def test_one_bond_answers_for_both_kinds_from_either_entry_point(ctx, entry) -> None:
    session, project, contract = ctx
    service = ContractsService(session)
    covers = {"performance_cover": D("1000000"), "payment_cover": D("600000")}
    if entry == "contract":
        sec = await service.create_security(
            ContractSecurityCreate(
                contract_id=contract.id, security_type=COMBINED, amount=D("1000000"), status="active", **covers
            )
        )
        reg = await session.get(Guarantee, sec.guarantee_id)
    else:
        reg = await _bond(session, project, contract_id=contract.id, **covers)
        sec = await session.get(ContractSecurity, reg.contract_security_id)

    assert (reg.guarantee_type, sec.security_type, sec.status) == (COMBINED, COMBINED, "active")
    assert (reg.performance_cover, reg.payment_cover) == (D("1000000"), D("600000"))
    assert (sec.performance_cover, sec.payment_cover) == (D("1000000"), D("600000"))
    assert reg.reference.startswith("PPB-")
    # One instrument is one row on either side.
    assert (await _count(session, Guarantee), await _count(session, ContractSecurity)) == (1, 1)

    gate = await first_payment_gate(session, contract.id)
    assert gate["allowed"] is True and gate["performance_bond_id"] == reg.id
    assert await service._contract_is_bonded(contract)  # noqa: SLF001

    # The register stays the only writer, the cover included.
    with pytest.raises(HTTPException) as exc:
        await service.update_security(sec.id, ContractSecurityUpdate(payment_cover=D("1")))
    assert exc.value.status_code == 409 and exc.value.detail["fields"] == ["payment_cover"]


@pytest.mark.asyncio
async def test_a_combined_bond_not_yet_issued_holds_the_first_payment(ctx) -> None:
    session, project, contract = ctx
    contract.terms = {}
    bond = await _bond(session, project, contract_id=contract.id, status="draft")
    with pytest.raises(HTTPException) as exc:
        await first_payment_gate(session, contract.id)
    assert exc.value.detail["error"] == "performance_bond_missing"

    session.add(ProgressClaim(contract_id=contract.id, claim_number="IPC-1", status="submitted"))
    await session.flush()
    service = GuaranteesService(session)
    rule = "guarantees.performance_bond_before_first_payment"
    assert rule in [f["rule_id"] for f in await service.findings(project.id)]
    await service.transition(project.id, bond.id, TransitionRequest(status="issued"))
    assert rule not in [f["rule_id"] for f in await service.findings(project.id)]


@pytest.mark.asyncio
async def test_capacity_and_exposure_count_the_face_amount_once(ctx) -> None:
    session, project, contract = ctx
    service = GuaranteesService(session)
    line = await service.create_facility(
        FacilityCreate(name="Line", bank_name="Surety A", currency="USD", limit_amount=D("5000000"))
    )
    await _bond(
        session,
        project,
        contract_id=contract.id,
        facility_id=line.id,
        performance_cover=D("1000000"),
        payment_cover=D("1000000"),
    )
    data = await service.exposure(project.id)
    assert data["live_count"] == 1
    assert data["totals"] == [{"currency": "USD", "amount": D("1000000")}]
    assert data["credit_lines"][0]["used_amount"] == D("1000000")
    coverage = await ContractsService(session).security_coverage(contract.id)
    assert (coverage["count"], D(coverage["total_active_amount"])) == (1, D("1000000"))


@pytest.mark.asyncio
async def test_cover_stays_within_the_face_amount_and_on_a_combined_bond(ctx) -> None:
    session, project, contract = ctx
    service = GuaranteesService(session)
    with pytest.raises(HTTPException) as exc:
        await _bond(session, project, payment_cover=D("1000001"))
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        await _bond(session, project, guarantee_type="performance_bond", performance_cover=D("5"))
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        await ContractsService(session).create_security(
            ContractSecurityCreate(contract_id=contract.id, security_type="insurance_pl", payment_cover=D("5"))
        )
    assert exc.value.status_code == 422

    bond = await _bond(session, project, contract_id=contract.id, payment_cover=D("800000"))
    with pytest.raises(HTTPException):
        await service.update(project.id, bond.id, GuaranteeUpdate(amount=D("700000")))
    await session.refresh(bond)
    await service.transition(project.id, bond.id, TransitionRequest(status="reduced", new_amount=D("500000")))
    assert (bond.performance_cover, bond.payment_cover) == (None, D("500000"))
    sec = await session.get(ContractSecurity, bond.contract_security_id)
    assert (sec.amount, sec.payment_cover) == (D("500000"), D("500000"))


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "passed"), [("active", True), ("required", False)])
async def test_the_contract_rule_takes_a_combined_bond_as_the_performance_bond(status, passed) -> None:
    data = {"contract": {"id": "c", "terms": {}}, "securities": [{"security_type": COMBINED, "status": status}]}
    if passed:
        data["contract"]["terms"] = {"requires_performance_bond": True}
    results = await ContractPerformanceBondRule().validate(ValidationContext(data=data))
    assert [r.passed for r in results] == [passed]


# -- premium ----------------------------------------------------------------


async def _bill(session, project, *premiums: str) -> list[BOQMarkup]:
    boq = BOQ(project_id=project.id, name="Bid")
    session.add(boq)
    await session.flush()
    session.add(
        Position(
            boq_id=boq.id,
            ordinal="1",
            description="Works",
            unit="lsum",
            quantity="1",
            unit_rate="900000",
            total="900000",
        )
    )
    lines = [
        BOQMarkup(boq_id=boq.id, name=f"Bond {i}", markup_type="fixed", category="bond", fixed_amount=p, percentage="0")
        for i, p in enumerate(premiums)
    ]
    session.add_all(lines)
    await session.flush()
    return lines


@pytest.mark.asyncio
async def test_the_estimated_premium_is_taken_from_a_bill_once(ctx) -> None:
    session, project, _contract = ctx
    service = GuaranteesService(session)
    [line] = await _bill(session, project, "13500")
    bond = await _bond(session, project)
    [source] = await service.premium_sources(project.id)
    assert (source["amount"], source["currency"], source["used_by"]) == (D("13500"), "USD", None)

    await service.premium_from_estimate(project.id, bond.id, line.id)
    assert bond.premium_estimated == D("13500") and bond.premium_actual is None
    assert bond.premium_source["kind"] == "boq_markup"

    for target in (bond, await _bond(session, project, guarantee_type="payment_bond")):
        with pytest.raises(HTTPException) as exc:
            await service.premium_from_estimate(project.id, target.id, line.id)
        assert exc.value.status_code == 409

    # The charged premium is its own figure and is compared with the estimate.
    await service.update(project.id, bond.id, GuaranteeUpdate(premium_actual=D("14000")))
    assert (bond.premium_estimated, bond.premium_actual) == (D("13500"), D("14000"))
    rule = "guarantees.premium_within_estimate"
    assert [f["element_ref"] for f in await service.findings(project.id) if f["rule_id"] == rule] == [bond.reference]


@pytest.mark.asyncio
async def test_a_carried_premium_never_replaces_or_repeats(ctx) -> None:
    session, project, _contract = ctx
    service = GuaranteesService(session)
    source = {"kind": "pursuit_bond", "id": "b"}
    perf = await _bond(session, project, guarantee_type="performance_bond")
    pay = await _bond(session, project, guarantee_type="payment_bond")
    # A premium quoted for both is one cost: it sits on one of them, also when asked again.
    assert (await service.carry_premium([pay, perf], D("13500"), "USD", source)).id == perf.id
    assert await service.carry_premium([pay, perf], D("99"), "USD", source) is None
    assert (perf.premium_estimated, pay.premium_estimated) == (D("13500"), None)

    typed = await _bond(session, project, premium_estimated=D("0"))
    assert await service.carry_premium([typed], D("13500"), "USD", source) is None
    assert typed.premium_estimated == 0
    # A figure somebody cleared stays cleared.
    await service.update(project.id, typed.id, GuaranteeUpdate(premium_estimated=None))
    assert await service.carry_premium([typed], D("13500"), "USD", source) is None
    other = await _bond(session, project, currency="KWD")
    assert await service.carry_premium([other], D("13500"), "USD", source) is None


def test_type_sets() -> None:
    assert set(logic.PERFORMANCE_TYPES) & set(logic.PAYMENT_TYPES) == {COMBINED}
    assert set(logic.REGISTER_TO_SECURITY_TYPE) == set(logic.GUARANTEE_TYPES)
