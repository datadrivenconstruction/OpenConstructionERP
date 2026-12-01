"""Accepting an offer awards one client contract with its lines and locks the bill the normal way.

A later revision of an already awarded offer cannot award a second contract, the contract carries
one line per priced line the customer took, and the bill is locked through the BOQ lock path, so
it gets the approver, the final status and the quantity baseline like a manual lock.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import func, select

import app.core.audit_log  # noqa: F401 - registers ActivityLog with Base
from app.modules.boq.models import BOQ, BOQSnapshot, Position
from app.modules.contacts.models import Contact
from app.modules.contracts.models import Contract, ContractLine
from app.modules.offers.schemas import AcceptRequest, OfferCreate
from app.modules.offers.service import OfferService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def session() -> AsyncIterator:
    async with transactional_session() as s:
        yield s


async def _sent_offer(session):
    tag = uuid.uuid4().hex[:8]
    owner = User(email=f"offer-{tag}@example.test", hashed_password="x", full_name="Offer Owner")
    session.add(owner)
    await session.flush()
    project = Project(name=f"Offer {tag}", owner_id=owner.id, currency="EUR", country_code="DE", locale="de")
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name=f"Bill {tag}")
    session.add(boq)
    await session.flush()
    rows = [
        ("1.1", "Excavation", "m3", "100", "12.50", None),
        ("1.2", "Concrete", "m3", "40", "180.00", None),
        ("1.3", "Terrace", "m2", "10", "300.00", "optional"),
        ("1.4", "Pergola", "pcs", "1", "900.00", "optional"),
    ]
    for i, (ordinal, description, unit, qty, rate, role) in enumerate(rows, start=1):
        session.add(
            Position(
                boq_id=boq.id, ordinal=ordinal, description=description, unit=unit, quantity=qty, unit_rate=rate,
                total=str(Decimal(qty) * Decimal(rate)), sort_order=i,
                metadata_={"offer_role": role} if role else {},
            )
        )  # fmt: skip
    customer = Contact(
        contact_type="client",
        company_name="Muster GmbH",
        primary_email="kunde@example.test",
        country_code="DE",
        address={"street": "Hauptstr. 1", "postal_code": "10115", "city": "Berlin", "country": "DE"},
    )
    session.add(customer)
    await session.flush()
    service = OfferService(session)
    offer = await service.create(
        OfferCreate(project_id=project.id, boq_id=boq.id, contact_id=customer.id), str(owner.id)
    )
    await service.send(offer.id)
    return service, str(owner.id), project.id, boq.id, offer.id


async def _contracts(session, project_id) -> int:
    return (
        await session.execute(select(func.count()).select_from(Contract).where(Contract.project_id == project_id))
    ).scalar_one()


async def test_a_revision_of_an_awarded_offer_cannot_award_a_second_contract(session) -> None:
    service, owner, project_id, _boq_id, first_id = await _sent_offer(session)
    _, first_contract, _ = await service.accept(first_id, AcceptRequest(create_contract=True), owner)
    assert first_contract is not None

    revision = await service.revise(first_id, owner)
    revision_id = revision.id
    await service.send(revision_id)

    with pytest.raises(HTTPException) as err:
        await service.accept(revision_id, AcceptRequest(create_contract=True), owner)

    assert err.value.status_code == 409
    assert await _contracts(session, project_id) == 1
    assert (await service.get(revision_id)).status == "sent"


async def test_a_revision_of_an_awarded_offer_can_still_be_accepted_without_a_contract(session) -> None:
    service, owner, project_id, _boq_id, first_id = await _sent_offer(session)
    await service.accept(first_id, AcceptRequest(create_contract=True), owner)
    revision = await service.revise(first_id, owner)
    revision_id = revision.id
    await service.send(revision_id)

    accepted, contract_id, _ = await service.accept(revision_id, AcceptRequest(create_contract=False), owner)

    assert accepted.status == "accepted"
    assert contract_id is None
    assert await _contracts(session, project_id) == 1


async def test_the_contract_carries_one_line_per_priced_line_taken(session) -> None:
    service, owner, _project_id, _boq_id, offer_id = await _sent_offer(session)

    _, contract_id, _ = await service.accept(
        offer_id, AcceptRequest(optional_ordinals=["1.3"], create_contract=True), owner
    )

    contract = await session.get(Contract, contract_id)
    lines = (await session.execute(select(ContractLine).where(ContractLine.contract_id == contract_id))).scalars().all()
    assert sorted(ln.code for ln in lines) == ["1.1", "1.2", "1.3"]
    assert sum(Decimal(str(ln.total_value)) for ln in lines) == Decimal(str(contract.total_value))
    assert all(ln.metadata_.get("boq_position_id") for ln in lines)


async def test_accepting_locks_the_bill_through_the_boq_lock(session) -> None:
    service, owner, _project_id, boq_id, offer_id = await _sent_offer(session)

    await service.accept(offer_id, AcceptRequest(create_contract=False), owner)

    boq = await session.get(BOQ, boq_id)
    await session.refresh(boq)
    assert boq.is_locked is True
    assert boq.status == "final"
    assert boq.approved_by == owner
    assert boq.approved_at
    snapshots = (
        await session.execute(select(func.count()).select_from(BOQSnapshot).where(BOQSnapshot.boq_id == boq_id))
    ).scalar_one()
    assert snapshots >= 1


async def test_an_already_locked_bill_does_not_block_acceptance(session) -> None:
    service, owner, _project_id, boq_id, offer_id = await _sent_offer(session)
    boq = await session.get(BOQ, boq_id)
    boq.is_locked = True
    await session.flush()

    accepted, _, _ = await service.accept(offer_id, AcceptRequest(create_contract=False), owner)

    assert accepted.status == "accepted"
