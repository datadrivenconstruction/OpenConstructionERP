# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bid bonds on a solicitation with no project, and company-wide surety capacity.

Two currencies with different decimals (USD 2, KWD 3, JPY 0) run through the same rules.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.guarantees.schemas import FacilityCreate, GuaranteeCreate
from app.modules.guarantees.service import GuaranteesService
from app.modules.projects.models import Project
from app.modules.solicitations import logic
from app.modules.solicitations.schemas import (
    BidDecisionSet,
    BondCreate,
    BondUpdate,
    ExtendBond,
    OurResultSet,
    ProgramCreate,
    ProgramUpdate,
    SolicitationCreate,
    SolicitationUpdate,
)
from app.modules.solicitations.service import SolicitationsService
from app.modules.users.models import User
from tests._pg import isolated_engine

D = Decimal
TODAY = date(2026, 12, 21)


@pytest.mark.parametrize(
    ("currency", "bid", "pct", "expected"),
    [
        ("USD", D("1234567.89"), D("10"), D("123456.79")),
        ("KWD", D("1234567.891"), D("10"), D("123456.789")),
        ("JPY", D("123456789"), D("2.5"), D("3086420")),
        ("USD", D("1000000"), None, None),
        ("KWD", None, D("5"), None),
    ],
)
def test_face_is_derived_only_from_a_stated_percentage(currency, bid, pct, expected) -> None:
    assert logic.required_face(bid, pct, currency) == expected


def _bond(**kw) -> logic.BondFacts:
    base = dict(
        id="b1",
        program_id="p",
        currency="USD",
        face_amount=D("1000000"),
        reserved_amount=None,
        outcome="pending",
        release_status="held",
    )
    return logic.BondFacts(**{**base, **kw})


def test_lost_bid_prompts_review_but_keeps_the_reservation() -> None:
    lost = _bond(outcome="lost")
    assert "release_review" in logic.review_flags(lost, TODAY)
    assert logic.counts_against_capacity(lost)
    assert not logic.counts_against_capacity(_bond(outcome="lost", release_status="released_confirmed"))


def test_overdue_decision_and_followup_are_flags_not_releases() -> None:
    late = _bond(bid_validity_until=TODAY - timedelta(days=1), next_followup_date=TODAY - timedelta(days=2))
    assert {"decision_overdue", "followup_overdue"} <= set(logic.review_flags(late, TODAY))
    assert logic.counts_against_capacity(late)


def test_combined_premium_is_not_priced_twice() -> None:
    combined = logic.estimating_cost(D("5000"), "USD", True)
    assert combined["covers"] == ["bid", "payment", "performance"]
    assert combined["separate_payment_performance_premium_expected"] is False
    assert logic.estimating_cost(D("5000"), "USD", False)["separate_payment_performance_premium_expected"] is True
    assert logic.estimating_cost(None, "USD", False)["amount"] is None


@pytest_asyncio.fixture
async def ctx():
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            owner = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin")
            session.add(owner)
            await session.flush()
            project = Project(name=f"P-{uuid.uuid4().hex[:6]}", owner_id=owner.id)
            session.add(project)
            await session.flush()
            yield session, project


async def _solicitation(svc, **kw):
    data = {"title": "Bridge", "currency": "USD", "country": "US", **kw}
    return await svc.create_solicitation(SolicitationCreate(**data), "tester")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("currency", "country", "bid", "limit"),
    [
        ("USD", "US", D("2500000.00"), D("10000000")),
        ("KWD", "KW", D("750000.125"), D("4000000.500")),
    ],
)
async def test_pursuit_bond_without_a_project_counts_against_capacity(ctx, currency, country, bid, limit) -> None:
    session, _project = ctx
    svc = SolicitationsService(session)
    sol = await _solicitation(svc, currency=currency, country=country, bond_required_pct=D("5"))
    program = await svc.create_program(
        ProgramCreate(
            surety_name="Surety A",
            currency=currency,
            aggregate_limit=limit,
            single_job_limit=limit / 2,
            capacity_confirmed_on=TODAY - timedelta(days=10),
        )
    )
    bond = await svc.create_bond(
        BondCreate(solicitation_id=sol.id, program_id=program.id, reference="BB-1", currency=currency, bid_amount=bid),
        "tester",
    )
    assert bond.face_amount == logic.quantize(bid * D("0.05"), currency)
    assert bond.premium is None  # the percentage is never a premium
    cap = (await svc.capacity(TODAY))["programs"][0]
    assert cap["reserved_by_pursuits"] == bond.face_amount and cap["unconfirmed_reservations"] == 1
    assert cap["available"] == limit - bond.face_amount and cap["confirmation_stale"] is False
    # A surety-confirmed reservation replaces the face estimate.
    await svc.update_bond(bond.id, BondUpdate(reserved_amount=bid / 5))
    cap = (await svc.capacity(TODAY))["programs"][0]
    assert cap["reserved_by_pursuits"] == bid / 5 and cap["unconfirmed_reservations"] == 0


@pytest.mark.asyncio
async def test_no_percentage_means_no_derived_face_and_other_currency_is_rejected(ctx) -> None:
    session, _ = ctx
    svc = SolicitationsService(session)
    sol = await _solicitation(svc)
    bond = await svc.create_bond(
        BondCreate(solicitation_id=sol.id, reference="BB-2", currency="USD", bid_amount=D("900000")), "tester"
    )
    assert bond.face_amount is None
    program = await svc.create_program(ProgramCreate(surety_name="Eur Surety", currency="EUR"))
    with pytest.raises(HTTPException) as err:
        await svc.update_bond(bond.id, BondUpdate(program_id=program.id))
    assert err.value.status_code == 422


@pytest.mark.asyncio
async def test_lost_bid_keeps_capacity_until_the_surety_confirms_release(ctx) -> None:
    session, _ = ctx
    svc = SolicitationsService(session)
    sol = await _solicitation(svc)
    program = await svc.create_program(ProgramCreate(surety_name="S", currency="USD", aggregate_limit=D("5000000")))
    bond = await svc.create_bond(
        BondCreate(
            solicitation_id=sol.id, program_id=program.id, reference="BB-3", currency="USD", face_amount=D("1000000")
        ),
        "tester",
    )
    await svc.update_bond(bond.id, BondUpdate(outcome="lost"))
    out = await svc.bond_out(await svc.get_bond(bond.id), TODAY)
    assert "release_review" in out.review_flags
    assert (await svc.capacity(TODAY))["programs"][0]["reserved_by_pursuits"] == D("1000000")
    await svc.request_release(bond.id)
    assert (await svc.capacity(TODAY))["programs"][0]["reserved_by_pursuits"] == D("1000000")
    await svc.confirm_release(bond.id, TODAY)
    cap = (await svc.capacity(TODAY))["programs"][0]
    assert cap["reserved_by_pursuits"] == 0 and cap["available"] == D("5000000")


@pytest.mark.asyncio
async def test_stale_confirmation_and_single_job_limit_are_flagged(ctx) -> None:
    session, _ = ctx
    svc = SolicitationsService(session)
    sol = await _solicitation(svc)
    program = await svc.create_program(
        ProgramCreate(
            surety_name="S",
            currency="USD",
            aggregate_limit=D("5000000"),
            single_job_limit=D("500000"),
            capacity_confirmed_on=TODAY - timedelta(days=200),
        )
    )
    bond = await svc.create_bond(
        BondCreate(
            solicitation_id=sol.id,
            program_id=program.id,
            reference="BB-4",
            currency="USD",
            bid_amount=D("800000"),
            face_amount=D("800000"),
            confirm_over_limit=True,
        ),
        "tester",
    )
    cap = (await svc.capacity(TODAY))["programs"][0]
    assert cap["confirmation_stale"] is True and cap["bonds_over_single_job_limit"] == [str(bond.id)]
    assert (await svc.capacity(TODAY, stale_after_days=365))["programs"][0]["confirmation_stale"] is False


def test_limit_warnings_carry_the_numbers_and_spare_a_reducing_edit() -> None:
    bond = _bond(bid_amount=D("800000"), face_amount=D("800000"))
    over = logic.limit_warnings(bond, None, D("4500000"), D("5000000"), D("500000"))
    assert [(w["code"], w["limit"], w["amount"], w["over_by"]) for w in over] == [
        ("over_single_job_limit", D("500000"), D("800000"), D("300000")),
        ("over_aggregate_limit", D("5000000"), D("5300000"), D("300000")),
    ]
    lowered = _bond(bid_amount=D("800000"), face_amount=D("800000"), reserved_amount=D("600000"))
    assert logic.limit_warnings(lowered, bond, D("4500000"), D("5000000"), D("500000")) == []
    assert logic.limit_warnings(bond, None, D("4500000"), None, None) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("currency", "limit"), [("USD", D("1000000.00")), ("KWD", D("1000000.000"))])
async def test_bond_over_the_aggregate_limit_needs_a_confirmation(ctx, currency, limit) -> None:
    session, _ = ctx
    svc = SolicitationsService(session)
    sol = await _solicitation(svc, currency=currency)
    program = await svc.create_program(ProgramCreate(surety_name="S", currency=currency, aggregate_limit=limit))
    data = {"solicitation_id": sol.id, "program_id": program.id, "currency": currency}
    await svc.create_bond(BondCreate(**data, reference="BB-10", face_amount=limit * D("0.75")), "tester")
    second = BondCreate(**data, reference="BB-11", face_amount=limit / 2)
    with pytest.raises(HTTPException) as err:
        await svc.create_bond(second, "tester")
    assert err.value.status_code == 409 and err.value.detail["reason"] == "bond_over_capacity"
    assert D(err.value.detail["warnings"][0]["over_by"]) == limit / 4
    assert len(await svc.list_bonds(sol.id)) == 1

    bond = await svc.create_bond(second.model_copy(update={"confirm_over_limit": True}), "tester")
    assert [w.code for w in (await svc.bond_out(bond, TODAY)).limit_warnings] == ["over_aggregate_limit"]
    cap = (await svc.capacity(TODAY))["programs"][0]
    assert cap["over_committed"] == limit / 4 and cap["available"] == -(limit / 4)
    # Editing an over-committed bond asks again only when the edit adds to the excess.
    await svc.update_bond(bond.id, BondUpdate(notes="n"))
    await svc.update_bond(bond.id, BondUpdate(reserved_amount=limit * D("0.4")))
    with pytest.raises(HTTPException):
        await svc.update_bond(bond.id, BondUpdate(reserved_amount=limit))


@pytest.mark.asyncio
async def test_a_closed_pursuit_asks_for_release_and_keeps_the_reservation(ctx) -> None:
    session, _ = ctx
    svc = SolicitationsService(session)
    program = await svc.create_program(ProgramCreate(surety_name="S", currency="USD", aggregate_limit=D("5000000")))
    bonds = []
    for ref in ("BB-20", "BB-21"):
        sol = await _solicitation(svc)
        data = BondCreate(
            solicitation_id=sol.id, program_id=program.id, reference=ref, currency="USD", face_amount=D("1000000")
        )
        bonds.append((sol, await svc.create_bond(data, "tester")))
    await svc.set_our_result(bonds[0][0].id, OurResultSet(our_result="lost"))
    await svc.set_bid_decision(bonds[1][0].id, BidDecisionSet(decision="no_bid", reason="margin"), "tester")
    for _, bond in bonds:
        assert "release_review" in (await svc.bond_out(bond, TODAY)).review_flags
    cap = (await svc.capacity(TODAY))["programs"][0]
    assert cap["reserved_by_pursuits"] == D("2000000")
    assert all("release_review" in r["flags"] for r in cap["reservations"])


@pytest.mark.asyncio
async def test_lowering_a_program_limit_below_what_is_used_needs_a_confirmation(ctx) -> None:
    session, _ = ctx
    svc = SolicitationsService(session)
    sol = await _solicitation(svc)
    program = await svc.create_program(
        ProgramCreate(surety_name="S", currency="USD", aggregate_limit=D("5000000"), single_job_limit=D("2000000"))
    )
    data = BondCreate(
        solicitation_id=sol.id,
        program_id=program.id,
        reference="BB-22",
        currency="USD",
        bid_amount=D("1500000"),
        face_amount=D("1500000"),
    )
    await svc.create_bond(data, "tester")
    lower = ProgramUpdate(aggregate_limit=D("1000000"), single_job_limit=D("1200000"))
    with pytest.raises(HTTPException) as err:
        await svc.update_program(program.id, lower)
    assert err.value.status_code == 409 and err.value.detail["reason"] == "program_over_capacity"
    assert [(w["code"], D(w["over_by"])) for w in err.value.detail["warnings"]] == [
        ("over_single_job_limit", D("300000")),
        ("over_aggregate_limit", D("500000")),
    ]
    assert program.aggregate_limit == D("5000000")
    saved = await svc.update_program(program.id, lower.model_copy(update={"confirm_over_limit": True}))
    assert saved.aggregate_limit == D("1000000")
    # Already over: an unrelated edit or a raise asks nothing.
    await svc.update_program(program.id, ProgramUpdate(notes="n"))
    await svc.update_program(program.id, ProgramUpdate(aggregate_limit=D("1200000")))


@pytest.mark.asyncio
async def test_a_derived_face_follows_the_bid_amount_and_a_typed_one_stays(ctx) -> None:
    session, _ = ctx
    svc = SolicitationsService(session)
    program = await svc.create_program(ProgramCreate(surety_name="S", currency="USD", aggregate_limit=D("150000")))
    sol = await _solicitation(svc, bond_required_pct=D("10"))
    base = {"solicitation_id": sol.id, "currency": "USD", "bid_amount": D("1000000")}
    derived = await svc.create_bond(BondCreate(reference="BB-30", program_id=program.id, **base), "tester")
    typed = await svc.create_bond(BondCreate(reference="BB-31", face_amount=D("5000"), **base), "tester")
    with pytest.raises(HTTPException) as err:
        await svc.update_bond(derived.id, BondUpdate(bid_amount=D("2000000")))
    assert err.value.status_code == 409
    row = await svc.update_bond(derived.id, BondUpdate(bid_amount=D("2000000"), confirm_over_limit=True))
    assert row.face_amount == D("200000")
    assert (await svc.update_bond(typed.id, BondUpdate(bid_amount=D("2000000")))).face_amount == D("5000")


@pytest.mark.asyncio
async def test_single_job_limit_is_compared_with_the_bid_amount(ctx) -> None:
    session, _ = ctx
    svc = SolicitationsService(session)
    program = await svc.create_program(ProgramCreate(surety_name="S", currency="USD", single_job_limit=D("10000000")))
    sol = await _solicitation(svc, bond_required_pct=D("10"))
    data = {"solicitation_id": sol.id, "program_id": program.id, "currency": "USD"}
    big = BondCreate(**data, reference="BB-40", bid_amount=D("50000000"))
    with pytest.raises(HTTPException) as err:
        await svc.create_bond(big, "tester")
    assert [(w["code"], D(w["over_by"])) for w in err.value.detail["warnings"]] == [
        ("over_single_job_limit", D("40000000"))
    ]
    over = await svc.create_bond(big.model_copy(update={"confirm_over_limit": True}), "tester")
    unknown = await svc.create_bond(BondCreate(**data, reference="BB-41", face_amount=D("20000000")), "tester")
    cap = (await svc.capacity(TODAY))["programs"][0]
    assert cap["bonds_over_single_job_limit"] == [str(over.id)]
    assert cap["bonds_single_job_unchecked"] == [str(unknown.id)]


@pytest.mark.asyncio
async def test_award_link_does_not_double_count_capacity(ctx) -> None:
    session, project = ctx
    svc = SolicitationsService(session)
    gsvc = GuaranteesService(session)
    facility = await gsvc.create_facility(
        FacilityCreate(name="Surety line", bank_name="Surety A", currency="USD", limit_amount=D("8000000"))
    )
    other = await gsvc.create_facility(
        FacilityCreate(name="Other line", bank_name="Surety B", currency="USD", limit_amount=D("8000000"))
    )
    sol = await _solicitation(svc)
    program = await svc.create_program(
        ProgramCreate(surety_name="Surety A", currency="USD", aggregate_limit=D("8000000"), facility_id=facility.id)
    )
    bond = await svc.create_bond(
        BondCreate(
            solicitation_id=sol.id, program_id=program.id, reference="BB-5", currency="USD", face_amount=D("1000000")
        ),
        "tester",
    )
    perf = await gsvc.create(
        project.id,
        GuaranteeCreate(
            guarantee_type="performance_bond",
            amount=D("3000000"),
            currency="USD",
            status="issued",
            facility_id=facility.id,
            reference="PB-1",
        ),
        "tester",
    )
    cap = (await svc.capacity(TODAY))["programs"][0]
    assert cap["used_by_guarantees"] == D("3000000") and cap["reserved_by_pursuits"] == D("1000000")

    await svc.link_award(bond.id, [perf.id])
    cap = (await svc.capacity(TODAY))["programs"][0]
    assert cap["used_total"] == D("3000000") and cap["reserved_by_pursuits"] == 0  # counted once
    assert (await svc.get_solicitation(sol.id)).project_id == project.id

    # An awarded guarantee carried by a different credit line does not hide the reservation.
    bond2 = await svc.create_bond(
        BondCreate(
            solicitation_id=sol.id, program_id=program.id, reference="BB-6", currency="USD", face_amount=D("700000")
        ),
        "tester",
    )
    foreign = await gsvc.create(
        project.id,
        GuaranteeCreate(
            guarantee_type="performance_bond",
            amount=D("900000"),
            currency="USD",
            status="issued",
            facility_id=other.id,
            reference="PB-2",
        ),
        "tester",
    )
    await svc.link_award(bond2.id, [foreign.id])
    cap = (await svc.capacity(TODAY))["programs"][0]
    assert cap["reserved_by_pursuits"] == D("700000")


@pytest.mark.asyncio
async def test_extension_is_recorded_and_premium_flows_as_its_own_cost(ctx) -> None:
    session, _ = ctx
    svc = SolicitationsService(session)
    sol = await _solicitation(svc, currency="JPY", country="JP")
    bond = await svc.create_bond(
        BondCreate(
            solicitation_id=sol.id,
            reference="BB-7",
            currency="JPY",
            bid_amount=D("500000000"),
            face_amount=D("25000000"),
            premium=D("120000"),
            premium_covers_payment_performance=True,
            expiry_date=TODAY + timedelta(days=30),
        ),
        "tester",
    )
    await svc.extend_bond(bond.id, ExtendBond(expiry_date=TODAY + timedelta(days=120), note="owner asked"))
    got = await svc.get_bond(bond.id)
    assert got.expiry_date == TODAY + timedelta(days=120) and got.extensions[0]["note"] == "owner asked"
    cost = await svc.estimating_cost(bond.id)
    assert cost["amount"] == D("120000") and cost["covers"] == ["bid", "payment", "performance"]


@pytest.mark.asyncio
async def test_award_link_refuses_a_guarantee_on_a_project_the_caller_cannot_open(ctx) -> None:
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from app.dependencies import get_current_user_id, get_current_user_payload, get_session
    from app.modules.solicitations.permissions import register_solicitations_permissions
    from app.modules.solicitations.router import router

    session, project = ctx
    register_solicitations_permissions()
    svc = SolicitationsService(session)
    sol = await _solicitation(svc)
    bond = await svc.create_bond(
        BondCreate(solicitation_id=sol.id, reference="BB-9", currency="USD", face_amount=D("100000")), "tester"
    )
    guarantee = await GuaranteesService(session).create(
        project.id,
        GuaranteeCreate(guarantee_type="performance_bond", amount=D("500000"), currency="USD", reference="PB-9"),
        "tester",
    )
    outsider = User(email=f"x-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="editor")
    session.add(outsider)
    await session.flush()

    app = FastAPI()
    app.include_router(router, prefix="/s")

    async def _session():
        yield session

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = lambda: str(outsider.id)
    app.dependency_overrides[get_current_user_payload] = lambda: {
        "sub": str(outsider.id),
        "role": "editor",
        "permissions": [],
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        resp = await client.post(f"/s/bonds/{bond.id}/link-award/", json={"guarantee_ids": [str(guarantee.id)]})
    assert resp.status_code in (403, 404), resp.text
    assert (await svc.get_solicitation(sol.id)).project_id is None
    assert (await svc.get_bond(bond.id)).awarded_guarantee_ids == []


@pytest.mark.asyncio
async def test_editing_and_extending_a_bond_worked_example(ctx) -> None:
    session, project = ctx
    svc = SolicitationsService(session)
    guarantees = GuaranteesService(session)
    line = await guarantees.create_facility(
        FacilityCreate(name="Line", bank_name="B", currency="EUR", limit_amount=D("500000"))
    )
    await guarantees.create(
        project.id,
        GuaranteeCreate(
            guarantee_type="performance_bond",
            amount=D("180000"),
            currency="EUR",
            status="issued",
            facility_id=line.id,
            reference="PB-1",
        ),
        "tester",
    )
    program = await svc.create_program(
        ProgramCreate(surety_name="S", currency="EUR", aggregate_limit=D("500000"), facility_id=line.id)
    )
    other = await _solicitation(svc, title="Other", currency="EUR")
    sol = await _solicitation(svc, currency="EUR", bond_required_pct=D("5"), bid_validity_until=date(2027, 4, 30))
    common = {"program_id": program.id, "currency": "EUR"}
    await svc.create_bond(
        BondCreate(solicitation_id=other.id, reference="BB-0", face_amount=D("90000"), **common), "tester"
    )
    bond = await svc.create_bond(
        BondCreate(
            solicitation_id=sol.id,
            reference="BB-1",
            bid_amount=D("2400000"),
            expiry_date=date(2027, 3, 31),
            **common,
        ),
        "tester",
    )

    async def available() -> D:
        return (await svc.capacity(TODAY))["programs"][0]["available"]

    assert bond.face_amount == D("120000") and await available() == D("110000")
    await svc.update_bond(bond.id, BondUpdate(bid_amount=D("2650000")))
    assert bond.face_amount == D("132500") and await available() == D("97500")

    async def rules() -> set[str]:
        return {f["rule_id"] for f in await svc.findings(sol.id)}

    assert "solicitations.bond_expiry_covers_validity" in await rules()
    # The expiry moves only through the extension; repeating the recorded date is no change.
    with pytest.raises(HTTPException) as err:
        await svc.update_bond(bond.id, BondUpdate(expiry_date=date(2027, 6, 30)))
    assert err.value.status_code == 422 and err.value.detail["reason"] == "expiry_only_by_extend"
    version = bond.version
    await svc.update_bond(bond.id, BondUpdate(expiry_date=date(2027, 3, 31)))
    assert bond.version == version and bond.extensions == []
    with pytest.raises(HTTPException) as err:
        await svc.extend_bond(bond.id, ExtendBond(expiry_date=date(2027, 3, 31)))
    assert err.value.detail["reason"] == "extension_not_later"
    user = await session.get(User, project.owner_id)
    await svc.extend_bond(bond.id, ExtendBond(expiry_date=date(2027, 6, 30), note="owner asked"), str(user.id))
    entry = bond.extensions[0]
    assert (entry["from_expiry"], entry["to_expiry"]) == ("2027-03-31", "2027-06-30")
    assert entry["recorded_by"] == (user.full_name or user.email) and "to_validity" not in entry
    assert "solicitations.bond_expiry_covers_validity" not in await rules()


@pytest.mark.asyncio
async def test_a_released_bond_keeps_its_terms(ctx) -> None:
    session, _ = ctx
    svc = SolicitationsService(session)
    sol = await _solicitation(svc)
    bond = await svc.create_bond(
        BondCreate(solicitation_id=sol.id, reference="BB-1", currency="USD", face_amount=D("500"), expiry_date=TODAY),
        "tester",
    )
    await svc.confirm_release(bond.id, None)
    for change in (
        {"face_amount": D("600")},
        {"expiry_date": TODAY + timedelta(days=9)},
        {"bid_validity_until": TODAY},
    ):
        with pytest.raises(HTTPException) as err:
            await svc.update_bond(bond.id, BondUpdate(**change))
        assert err.value.status_code == 409 and err.value.detail["reason"] == "bond_released"
    with pytest.raises(HTTPException) as err:
        await svc.extend_bond(bond.id, ExtendBond(expiry_date=TODAY + timedelta(days=9)))
    assert err.value.status_code == 409
    # Notes stay open, also when the form sends the unchanged amount along.
    await svc.update_bond(bond.id, BondUpdate(face_amount=D("500.00"), notes="paper returned"))
    assert bond.notes == "paper returned" and bond.expiry_date == TODAY


def test_a_bond_expires_soon_only_within_the_notice_asked_for() -> None:
    assert logic.expires_soon(TODAY + timedelta(days=30), 30, TODAY)
    assert logic.expires_soon(TODAY, 30, TODAY)
    assert not logic.expires_soon(TODAY + timedelta(days=31), 30, TODAY)
    assert not logic.expires_soon(TODAY - timedelta(days=1), 30, TODAY)
    assert not logic.expires_soon(TODAY, None, TODAY)
    assert not logic.expires_soon(None, 30, TODAY)


@pytest.mark.asyncio
async def test_expiring_soon_is_reported_until_the_bond_is_released(ctx) -> None:
    session, _ = ctx
    svc = SolicitationsService(session)
    sol = await _solicitation(svc)
    soon = datetime.now(UTC).date() + timedelta(days=10)
    bond = await svc.create_bond(
        BondCreate(solicitation_id=sol.id, reference="BB-1", currency="USD", expiry_date=soon), "tester"
    )

    async def reported() -> bool:
        return "solicitations.bond_expiring_soon" in {f["rule_id"] for f in await svc.findings(sol.id)}

    assert not await reported()
    await svc.update_solicitation(sol.id, SolicitationUpdate(bond_notice_days=14))
    assert await reported()
    await svc.confirm_release(bond.id, None)
    assert not await reported()
