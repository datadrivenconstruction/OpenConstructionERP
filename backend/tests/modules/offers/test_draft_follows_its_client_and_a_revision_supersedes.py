# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue #957: a project without a linked client, a contact that changes, a revised offer.

* ``project.client_id`` may hold a typed name; the offer then starts without a customer.
* A draft's customer follows its contact; an issued offer keeps what it was sent with.
* Revising an offer supersedes the revision the customer holds, so nobody can accept or decline it.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.core.i18n import get_locale, set_locale
from app.modules.boq.models import BOQ, Position
from app.modules.contacts.models import Contact
from app.modules.offers.lifecycle import LifecycleService
from app.modules.offers.schemas import AcceptRequest, ContextResponse, OfferCreate, OfferUpdate
from app.modules.offers.service import OfferService
from app.modules.projects.models import Project
from tests.modules.doc_templates.test_doc_templates_api import _user, db_session  # noqa: F401

pytestmark = pytest.mark.asyncio

ADDRESS = {"street": "Hauptstr. 1", "postal_code": "10115", "city": "Berlin", "country": "DE"}


async def _setup(session, client_id: str | None = None, **contact_kw):
    user = await _user(session)
    contact = Contact(contact_type="client", company_name="Muster GmbH", country_code="DE", **contact_kw)
    session.add(contact)
    await session.flush()
    project = Project(
        name="Haus B",
        owner_id=user.id,
        currency="EUR",
        country_code="DE",
        locale="de",
        client_id=str(contact.id) if client_id == "contact" else client_id,
    )
    session.add(project)
    await session.flush()
    boq = BOQ(project_id=project.id, name="Bill")
    session.add(boq)
    await session.flush()
    session.add(
        Position(
            boq_id=boq.id,
            ordinal="1.1",
            description="Concrete",
            unit="m3",
            quantity="40",
            unit_rate="180.00",
            total=str(Decimal("7200.00")),
            sort_order=1,
        )
    )
    await session.flush()
    return OfferService(session), user, project, boq, contact


async def _draft(service, project, boq):
    return await service.create(OfferCreate(project_id=project.id, boq_id=boq.id), None)


@pytest.mark.parametrize("client_id", ["Familie Muster", "", None, str(uuid.uuid4())])
async def test_an_offer_without_a_linked_client_is_a_draft_without_a_customer(db_session, client_id) -> None:
    service, _user_, project, boq, _contact = await _setup(db_session, client_id)

    context = await service.context(project.id, boq.id)
    assert context["client_contact_id"] is None
    ContextResponse.model_validate({**context, "permissions": {"create_contract": True}})

    offer = await _draft(service, project, boq)
    assert (offer.status, offer.contact_id, offer.customer) == ("draft", None, {})
    assert "offer.customer_present" in {f.rule_id for f in (await service.validate(offer)).findings}


async def test_a_linked_client_is_still_taken_over(db_session) -> None:
    service, _user_, project, boq, contact = await _setup(db_session, "contact", payment_terms_days="45")
    assert (await service.context(project.id, boq.id))["client_contact_id"] == contact.id
    offer = await _draft(service, project, boq)
    assert offer.contact_id == contact.id
    assert offer.customer["name"] == "Muster GmbH"
    assert offer.payment_days == 45


async def test_a_draft_follows_its_contact_and_a_sent_offer_does_not(db_session) -> None:
    service, user, project, boq, contact = await _setup(db_session, "contact")
    offer = await _draft(service, project, boq)
    await service.update(offer.id, OfferUpdate(texts={"intro": {"source": "offer", "body": "Dear {customer_name}"}}))
    missing = {f.rule_id for f in (await service.validate(offer)).findings}
    assert "offer.billing_address_present" in missing

    contact.billing_address = ADDRESS
    contact.company_name = "Muster Bau GmbH"
    await db_session.flush()

    draft = await service.get(offer.id)
    assert draft.customer["billing_address"]["city"] == "Berlin"
    assert draft.texts["intro"]["resolved"] == "Dear Muster Bau GmbH"
    assert "offer.billing_address_present" not in {f.rule_id for f in (await service.validate(draft)).findings}

    await service.send(offer.id)
    contact.company_name = "Renamed later GmbH"
    await db_session.flush()
    assert (await service.get(offer.id)).customer["name"] == "Muster Bau GmbH"

    revision = await service.revise(offer.id, str(user.id))
    assert revision.customer["name"] == "Renamed later GmbH"
    assert (await service.get(offer.id)).customer["name"] == "Muster Bau GmbH"


async def test_a_customer_kind_set_by_hand_survives_a_contact_change(db_session) -> None:
    service, _user_, project, boq, contact = await _setup(db_session, "contact")
    offer = await _draft(service, project, boq)
    await service.update(offer.id, OfferUpdate(customer_kind="private"))
    contact.vat_number = "DE123456789"
    await db_session.flush()
    draft = await service.get(offer.id)
    assert draft.customer["vat_id"] == "DE123456789"
    assert draft.customer_kind == "private"


async def test_a_revised_offer_is_superseded_and_can_no_longer_be_decided(db_session) -> None:
    service, user, project, boq, _contact = await _setup(db_session, "contact", billing_address=ADDRESS)
    offer = await _draft(service, project, boq)
    await service.send(offer.id)

    revision = await service.revise(offer.id, str(user.id))

    old = await service.get(offer.id)
    assert (old.status, revision.status) == ("superseded", "draft")
    assert old.decided_at is None
    before = get_locale()
    set_locale("de")
    try:
        for decide in (
            service.accept(offer.id, AcceptRequest(create_contract=False), str(user.id)),
            service.decline(offer.id),
            LifecycleService(db_session).request_offer_signature(offer.id, str(user.id), None),
        ):
            with pytest.raises(HTTPException) as refused:
                await decide
            assert refused.value.status_code == 409
            assert refused.value.detail["error"] == "offer_superseded"
            assert "neuere Revision" in refused.value.detail["message"]
    finally:
        set_locale(before)

    assert (await service.send(revision.id)).status == "sent"
    assert (await service.decline(revision.id)).status == "declined"


async def test_a_declined_offer_keeps_its_decision_when_it_is_revised(db_session) -> None:
    service, user, project, boq, _contact = await _setup(db_session, "contact", billing_address=ADDRESS)
    offer = await _draft(service, project, boq)
    await service.send(offer.id)
    await service.decline(offer.id)
    await service.revise(offer.id, str(user.id))
    assert (await service.get(offer.id)).status == "declined"
