# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Records that must not be overwritten, refused input and the ``solicitations`` rule set."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.validation.engine import rule_registry
from app.modules.guarantees.schemas import FacilityCreate, GuaranteeCreate
from app.modules.guarantees.service import GuaranteesService
from app.modules.projects.models import Project
from app.modules.solicitations import logic, models, schemas
from app.modules.solicitations.schemas import (
    AwardSet,
    BondCreate,
    ExtendBond,
    OfferCreate,
    OfferUpdate,
    ProgramCreate,
    ProgramUpdate,
    SolicitationCreate,
    SolicitationUpdate,
)
from app.modules.solicitations.service import SolicitationsService
from app.modules.users.models import User
from tests._pg import isolated_engine

D = Decimal


def _today() -> date:
    return datetime.now(UTC).date()


@pytest_asyncio.fixture
async def ctx():
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            owner = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin")
            session.add(owner)
            await session.flush()
            yield session, owner, SolicitationsService(session)


async def _sol(svc, **kw):
    return await svc.create_solicitation(SolicitationCreate(**{"title": "Bridge", "currency": "USD", **kw}), "u")


async def _bond(svc, sol, **kw):
    data = {"solicitation_id": sol.id, "reference": f"BB-{uuid.uuid4().hex[:4]}", "currency": "USD", **kw}
    return await svc.create_bond(BondCreate(**data), "u")


async def _project(session, owner) -> Project:
    project = Project(name=f"P-{uuid.uuid4().hex[:6]}", owner_id=owner.id, currency="USD")
    session.add(project)
    await session.flush()
    return project


def _refused(err, code: int, reason: str) -> None:
    assert (err.value.status_code, err.value.detail["reason"]) == (code, reason)


# -- bonds: release and project ------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_confirmed_release_keeps_its_date_and_is_never_in_the_future(ctx) -> None:
    _, _, svc = ctx
    bond = await _bond(svc, await _sol(svc))
    with pytest.raises(HTTPException) as err:
        await svc.confirm_release(bond.id, _today() + timedelta(days=3))
    _refused(err, 422, "date_in_future")
    assert bond.release_status == "held"
    first = _today() - timedelta(days=9)
    await svc.confirm_release(bond.id, first)
    await svc.confirm_release(bond.id, None)
    assert bond.release_confirmed_on == first


@pytest.mark.asyncio
async def test_linking_an_award_does_not_move_the_solicitation_to_another_project(ctx) -> None:
    session, owner, svc = ctx
    home, other = await _project(session, owner), await _project(session, owner)
    sol = await _sol(svc)
    bond = await _bond(svc, sol)

    async def guarantee(project):
        data = GuaranteeCreate(
            guarantee_type="performance_bond", amount=D("5"), currency="USD", reference=uuid.uuid4().hex[:8]
        )
        return await GuaranteesService(session).create(project.id, data, "u")

    await svc.link_award(bond.id, [(await guarantee(home)).id])
    linked = list(bond.awarded_guarantee_ids)
    with pytest.raises(HTTPException) as err:
        await svc.link_award(bond.id, [(await guarantee(other)).id])
    _refused(err, 409, "filed_under_other_project")
    assert sol.project_id == home.id and bond.awarded_guarantee_ids == linked


# -- refused input -------------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dates_that_cannot_be_true_are_refused(ctx) -> None:
    _, _, svc = ctx
    due = _today() + timedelta(days=30)
    with pytest.raises(HTTPException) as err:
        await _sol(svc, bid_due_date=due, bid_validity_until=due - timedelta(days=1))
    _refused(err, 422, "validity_before_due")
    sol = await _sol(svc, bid_due_date=due, bid_validity_until=due)
    with pytest.raises(HTTPException) as err:
        await svc.update_solicitation(sol.id, SolicitationUpdate(bid_due_date=due + timedelta(days=1)))
    _refused(err, 422, "validity_before_due")
    assert sol.bid_due_date == due

    bond = await _bond(svc, sol, expiry_date=due)
    with pytest.raises(HTTPException) as err:
        await svc.extend_bond(bond.id, ExtendBond(expiry_date=due - timedelta(days=1)))
    _refused(err, 422, "extension_not_later")
    await svc.confirm_release(bond.id, None)
    with pytest.raises(HTTPException) as err:
        await svc.extend_bond(bond.id, ExtendBond(expiry_date=due + timedelta(days=60)))
    _refused(err, 409, "bond_released")
    assert bond.extensions == []


@pytest.mark.asyncio
async def test_a_surety_program_needs_a_past_confirmation_and_a_matching_credit_line(ctx) -> None:
    session, _, svc = ctx
    with pytest.raises(HTTPException) as err:
        await svc.create_program(
            ProgramCreate(surety_name="A", currency="USD", capacity_confirmed_on=_today() + timedelta(days=3))
        )
    _refused(err, 422, "date_in_future")
    with pytest.raises(HTTPException) as err:
        await svc.create_program(ProgramCreate(surety_name="A", currency="USD", facility_id=uuid.uuid4()))
    _refused(err, 404, "not_found")
    line = await GuaranteesService(session).create_facility(
        FacilityCreate(name="Line", bank_name="B", currency="KWD", limit_amount=D("8"))
    )
    program = await svc.create_program(ProgramCreate(surety_name="A", currency="USD"))
    with pytest.raises(HTTPException) as err:
        await svc.update_program(program.id, ProgramUpdate(facility_id=line.id))
    _refused(err, 422, "facility_currency_mismatch")


@pytest.mark.asyncio
async def test_a_currency_is_three_letters_and_an_offer_takes_it_from_the_solicitation(ctx) -> None:
    _, _, svc = ctx
    with pytest.raises(HTTPException) as err:
        await _sol(svc, currency="X")
    _refused(err, 422, "currency_invalid")
    sol = await _sol(svc, currency="kwd")
    with pytest.raises(HTTPException) as err:
        await svc.add_offer(sol.id, OfferCreate(proponent_name="A", currency="1"))
    _refused(err, 422, "currency_invalid")
    offer = await svc.add_offer(sol.id, OfferCreate(proponent_name="A", amount=D("5")))
    assert (sol.currency, offer.currency) == ("KWD", "KWD")
    with pytest.raises(HTTPException) as err:
        await svc.update_offer(offer.id, OfferUpdate(currency="E1"))
    _refused(err, 422, "currency_invalid")


@pytest.mark.parametrize(
    ("schema", "model"),
    [
        (schemas.SolicitationUpdate, models.Solicitation),
        (schemas.ProgramUpdate, models.SuretyProgram),
        (schemas.BondUpdate, models.PursuitBond),
        (schemas.OfferUpdate, models.SolicitationOffer),
        (schemas.EstimateUpdate, models.SolicitationEstimate),
        (schemas.EstimateLineUpdate, models.SolicitationEstimateLine),
    ],
)
def test_an_explicit_null_never_reaches_a_column_that_refuses_it(schema: type[BaseModel], model) -> None:
    columns = model.__table__.c
    sent = schema.model_validate({name: None for name in schema.model_fields if name in columns})
    kept = sent.model_dump(exclude_unset=True)
    assert set(kept) == {name for name in schema.model_fields if name in columns and columns[name].nullable}


# -- the rule set --------------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_rules_report_what_a_person_should_check(ctx) -> None:
    from app.modules.solicitations import on_startup

    await on_startup()
    _, _, svc = ctx
    sol = await _sol(svc)
    first = await svc.add_offer(sol.id, OfferCreate(proponent_name="Acme", amount=D("9"), published_rank=1))
    assert await svc.findings(sol.id) == []
    await svc.add_offer(sol.id, OfferCreate(proponent_name="Acme", parent_offer_id=first.id))
    assert await svc.findings(sol.id) == []  # a linked revision is the same bidder on purpose

    await svc.add_offer(sol.id, OfferCreate(proponent_name=" ACME ", published_rank=1))
    await svc.set_award(sol.id, AwardSet(offer_id=first.id))
    await svc.update_offer(first.id, OfferUpdate(status="withdrawn"))
    await _bond(svc, sol, expiry_date=_today(), bid_validity_until=_today() + timedelta(days=5))
    # Written before these dates and currencies were refused.
    sol.currency, sol.bid_due_date, sol.bid_validity_until = "", date(2026, 5, 2), date(2026, 5, 1)
    found = await svc.findings(sol.id)
    assert {f["rule_id"] for f in found} == {
        "solicitations.validity_after_due",
        "solicitations.currency_set",
        "solicitations.proponent_once",
        "solicitations.rank_once",
        "solicitations.award_offer_live",
        "solicitations.bond_expiry_covers_validity",
    }
    assert [f["element_ref"] for f in found if f["rule_id"] == "solicitations.proponent_once"] == ["Acme"]


@pytest.mark.asyncio
async def test_the_rule_set_is_registered_at_startup() -> None:
    from app.modules.solicitations import on_startup
    from app.modules.solicitations.validators import RULE_IDS

    await on_startup()
    assert {r.rule_id for r in rule_registry.get_rules_for_sets(["solicitations"])} == set(RULE_IDS)


# -- capacity ------------------------------------------------------------------------------------------------------


def test_only_a_live_guarantee_takes_over_the_reservation() -> None:
    linked = {"facility_id": "f", "currency": "USD"}
    assert logic.reconciles_with_program("f", [{**linked, "status": "issued"}], "USD")
    assert not logic.reconciles_with_program("f", [{**linked, "status": "draft"}], "USD")


@pytest.mark.asyncio
async def test_a_draft_guarantee_does_not_free_the_bid_bond(ctx) -> None:
    session, owner, svc = ctx
    gsvc = GuaranteesService(session)
    line = await gsvc.create_facility(
        FacilityCreate(name="Line", bank_name="B", currency="USD", limit_amount=D("8000000"))
    )
    program = await svc.create_program(
        ProgramCreate(surety_name="A", currency="USD", aggregate_limit=D("8000000"), facility_id=line.id)
    )
    bond = await _bond(svc, await _sol(svc), program_id=program.id, face_amount=D("1000000"))
    data = GuaranteeCreate(
        guarantee_type="performance_bond", amount=D("3000000"), currency="USD", facility_id=line.id, reference="PB-1"
    )
    perf = await gsvc.create((await _project(session, owner)).id, data, "u")
    assert perf.status == "draft"
    await svc.link_award(bond.id, [perf.id])
    cap = (await svc.capacity(_today()))["programs"][0]
    assert cap["reserved_by_pursuits"] == D("1000000") and cap["available"] == D("7000000")
