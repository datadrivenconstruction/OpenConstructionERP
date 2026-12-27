"""Client proposal (T13), contract value over the baseline (T14) and the one-click hand-over."""

from __future__ import annotations

import io
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal

import pypdf
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

import app.core.audit_log  # noqa: F401 - registers ActivityLog with Base
from app.modules.bcf.models import BCFTopic
from app.modules.boq.models import BOQ, Position
from app.modules.changeorders.models import ChangeOrder
from app.modules.contacts.models import Contact
from app.modules.offers.lifecycle import LifecycleService, offer_content_hash
from app.modules.offers.schemas import OfferCreate
from app.modules.offers.service import OfferService
from app.modules.progress.models import ProgressEntry
from app.modules.projects.models import Project
from app.modules.schedule.models import Activity
from app.modules.signing.schemas import NativeSignRequest
from app.modules.signing.service import SigningService
from app.modules.tasks.models import Task
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio

HOURS_MARK = "7777.25"
ROWS = [
    ("1.1", "Excavation", "m3", "100", "12.50"),
    ("1.2", "Concrete", "m3", "40", "180.00"),
    ("1.3", "Terrace", "m2", "10", "300.00"),
]


@pytest_asyncio.fixture
async def session() -> AsyncIterator:
    async with transactional_session() as s:
        yield s


async def _sent(session):
    tag = uuid.uuid4().hex[:8]
    owner = User(email=f"own-{tag}@example.test", hashed_password="x", full_name="Owner")
    client = User(email=f"cli-{tag}@example.test", hashed_password="x", full_name="Client Person")
    session.add_all([owner, client])
    await session.flush()
    project = Project(name=f"P {tag}", owner_id=owner.id, currency="EUR", country_code="DE", locale="en")
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name=f"Bill {tag}")
    session.add(boq)
    await session.flush()
    for i, (ordinal, desc, unit, qty, rate) in enumerate(ROWS, start=1):
        session.add(
            Position(
                boq_id=boq.id, ordinal=ordinal, description=desc, unit=unit, quantity=qty, unit_rate=rate,
                total=str(Decimal(qty) * Decimal(rate)), sort_order=i,
                metadata_={"labor_hours": HOURS_MARK, "resources": [{"type": "labor", "hours": HOURS_MARK}]},
            )
        )  # fmt: skip
    contact = Contact(contact_type="client", company_name="Muster GmbH", primary_email="k@example.test", country_code="DE",
                      address={"street": "Hauptstr. 1", "postal_code": "10115", "city": "Berlin", "country": "DE"})  # fmt: skip
    session.add(contact)
    await session.flush()
    offers = OfferService(session)
    offer = await offers.create(OfferCreate(project_id=project.id, boq_id=boq.id, contact_id=contact.id), str(owner.id))
    await offers.send(offer.id)
    return LifecycleService(session), str(owner.id), str(client.id), project.id, offer.id


def _pdf_text(blob: bytes) -> str:
    return "\n".join(p.extract_text() or "" for p in pypdf.PdfReader(io.BytesIO(blob)).pages)


async def _accepted(session):
    svc, owner, client, project_id, offer_id = await _sent(session)
    link = await svc.request_offer_signature(offer_id, owner, client)
    await SigningService(session).sign_native(
        link["session_id"], NativeSignRequest(typed_name="Client Person", consent=True), user_id=client
    )
    await svc.accept_signed(offer_id, owner, create_contract=False)
    return svc, owner, client, project_id, offer_id


async def test_t13_proposal_hides_hours_and_totals_equal_the_bill(session) -> None:
    svc, owner, client, _project_id, offer_id = await _sent(session)
    offer = await OfferService(session).get(offer_id)

    pdf_bytes, _ = await OfferService(session).render(offer, user_id=owner)
    text = _pdf_text(pdf_bytes)

    expected = sum(Decimal(q) * Decimal(r) for _o, _d, _u, q, r in ROWS)
    assert Decimal(offer.totals["net"]) == expected
    assert HOURS_MARK not in text
    assert "hours" not in text.lower()
    assert all("hours" not in str(ln) and "labor" not in str(ln) for ln in offer.lines)
    assert "Excavation" in text

    link = await svc.request_offer_signature(offer_id, owner, client)
    assert link["link"].endswith(f"signing?session={link['session_id']}")
    again = await svc.request_offer_signature(offer_id, owner, client)
    assert again["session_id"] == link["session_id"]


async def test_the_signature_follows_the_content_and_acceptance_needs_it(session) -> None:
    svc, owner, client, _project_id, offer_id = await _sent(session)
    with pytest.raises(HTTPException) as err:
        await svc.accept_signed(offer_id, owner, create_contract=False)
    assert err.value.status_code == 409

    link = await svc.request_offer_signature(offer_id, owner, client)
    row = await SigningService(session).get_session(link["session_id"])
    assert row.document_content_hash == offer_content_hash(await OfferService(session).get(offer_id))
    await SigningService(session).sign_native(
        link["session_id"], NativeSignRequest(typed_name="Client Person", consent=True), user_id=client
    )
    offer, _, _ = await svc.accept_signed(offer_id, owner, create_contract=False)
    assert offer.status == "accepted"
    assert offer.metadata_["baseline"]["net"] == "11450.00"
    assert offer.metadata_["baseline"]["snapshot_id"]


async def test_t14_contract_value_is_baseline_plus_approved_change_orders(session) -> None:
    svc, owner, client, project_id, _offer_id = await _accepted(session)
    for code, status, amount in (
        ("CO-1", "approved", "1500.00"),
        ("CO-2", "approved", "-400.00"),
        ("CO-3", "submitted", "999.00"),
        ("CO-4", "rejected", "5000.00"),
    ):
        session.add(
            ChangeOrder(
                project_id=project_id, code=code, title=code, status=status, cost_impact=Decimal(amount), currency="EUR"
            )
        )
    await session.flush()

    value = await svc.contract_value(project_id)

    assert Decimal(value["baseline"]) == Decimal("11450.00")
    assert Decimal(value["approved_changes"]) == Decimal("1100.00")
    assert Decimal(value["contract_value"]) == Decimal("12550.00")
    assert Decimal(value["pending_changes"]) == Decimal("999.00")
    assert [r["code"] for r in value["change_orders"]] == ["CO-1", "CO-2", "CO-3"]

    approved = (await session.execute(select(ChangeOrder).where(ChangeOrder.code == "CO-1"))).scalar_one()
    link = await svc.request_change_order_signature(approved.id, owner, client)
    await SigningService(session).sign_native(
        link["session_id"], NativeSignRequest(typed_name="Client Person", consent=True), user_id=client
    )
    signed = {r["code"]: r["client_signed"] for r in (await svc.contract_value(project_id))["change_orders"]}
    assert signed == {"CO-1": True, "CO-2": False, "CO-3": False}


async def test_handover_creates_schedule_progress_tasks_and_a_drawing_topic_once(session) -> None:
    svc, owner, _client, project_id, offer_id = await _accepted(session)

    first = await svc.handover(offer_id, owner)

    assert first["already"] is False and first["skipped"] == []
    assert first["activities"] >= len(ROWS)
    assert first["progress_entries"] == len(ROWS)
    assert first["tasks"] >= 1 and first["bcf_topic_id"]
    for model, n in ((ProgressEntry, len(ROWS)), (BCFTopic, 1)):
        rows = (await session.execute(select(model).where(model.project_id == project_id))).scalars().all()
        assert len(rows) == n
    assert (await session.execute(select(Task).where(Task.project_id == project_id))).scalars().all()
    assert (await session.execute(select(Activity))).scalars().all()

    second = await svc.handover(offer_id, owner)
    assert second["already"] is True and second["schedule_id"] == first["schedule_id"]


async def test_handover_needs_an_accepted_offer(session) -> None:
    svc, owner, _client, _project_id, offer_id = await _sent(session)
    with pytest.raises(HTTPException) as err:
        await svc.handover(offer_id, owner)
    assert err.value.status_code == 409
