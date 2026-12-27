# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue #957: a revision created by mistake can be taken back.

Creating a revision supersedes the offer the customer holds. Discarding the draft puts exactly that offer
back, read from the ids the draft recorded, and touches no other revision.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException

from app.core.i18n import get_locale, set_locale
from app.modules.offers import router as offers_router
from app.modules.offers.models import Offer
from app.modules.offers.schemas import AcceptRequest
from tests.modules.doc_templates.test_doc_templates_api import _user, db_session  # noqa: F401
from tests.modules.offers.test_draft_follows_its_client_and_a_revision_supersedes import ADDRESS, _draft, _setup

pytestmark = pytest.mark.asyncio


async def _sent(session):
    service, user, project, boq, _contact = await _setup(session, "contact", billing_address=ADDRESS)
    offer = await _draft(service, project, boq)
    await service.send(offer.id)
    return service, user, offer


async def test_discarding_puts_the_sent_offer_back_and_it_can_be_accepted(db_session) -> None:
    service, user, offer = await _sent(db_session)
    revision = await service.revise(offer.id, str(user.id))
    assert revision.metadata_["superseded_revisions"] == [str(offer.id)]
    assert (await service.response(revision)).discardable is True
    revision_id = revision.id

    current = await service.discard(revision_id)

    assert (current.id, current.status) == (offer.id, "sent")
    assert await db_session.get(Offer, revision_id) is None
    accepted, _contract, _n = await service.accept(offer.id, AcceptRequest(create_contract=False), str(user.id))
    assert accepted.status == "accepted"


async def test_an_offer_whose_validity_has_passed_comes_back_expired(db_session) -> None:
    service, user, offer = await _sent(db_session)
    revision = await service.revise(offer.id, str(user.id))
    offer.valid_until = revision.issue_date - timedelta(days=1)
    await db_session.flush()
    assert (await service.discard(revision.id)).status == "expired"


async def test_the_last_day_of_validity_still_counts(db_session) -> None:
    service, user, offer = await _sent(db_session)
    revision = await service.revise(offer.id, str(user.id))
    offer.valid_until = revision.issue_date
    await db_session.flush()
    assert (await service.discard(revision.id)).status == "sent"


@pytest.mark.parametrize("decision", ["accepted", "declined"])
async def test_a_decided_offer_keeps_its_decision(db_session, decision) -> None:
    service, user, offer = await _sent(db_session)
    # Accepting locks the bill, which expires the session's objects.
    user_id = str(user.id)
    if decision == "accepted":
        await service.accept(offer.id, AcceptRequest(create_contract=False), user_id)
    else:
        await service.decline(offer.id)
    revision = await service.revise(offer.id, user_id)
    assert revision.metadata_["superseded_revisions"] == []
    current = await service.discard(revision.id)
    assert (current.id, current.status) == (offer.id, decision)


async def test_a_revision_replaced_earlier_stays_replaced(db_session) -> None:
    service, user, first = await _sent(db_session)
    second = await service.revise(first.id, str(user.id))
    await service.send(second.id)
    third = await service.revise(second.id, str(user.id))

    current = await service.discard(third.id)

    assert (current.id, current.status) == (second.id, "sent")
    assert (await service.get(first.id)).status == "superseded"


async def test_without_a_record_nothing_is_guessed(db_session) -> None:
    service, user, offer = await _sent(db_session)
    revision = await service.revise(offer.id, str(user.id))
    revision.metadata_ = {k: v for k, v in revision.metadata_.items() if k != "superseded_revisions"}
    await db_session.flush()
    current = await service.discard(revision.id)
    assert (current.id, current.status) == (offer.id, "superseded")


async def test_only_a_draft_revision_can_be_discarded(db_session) -> None:
    service, user, project, boq, _contact = await _setup(db_session, "contact", billing_address=ADDRESS)
    first = await _draft(service, project, boq)
    assert (await service.response(first)).discardable is False
    before = get_locale()
    set_locale("de")
    try:
        for status in ("draft", "sent", "accepted"):
            if status == "sent":
                await service.send(first.id)
            elif status == "accepted":
                await service.accept(first.id, AcceptRequest(create_contract=False), str(user.id))
            assert first.status == status
            with pytest.raises(HTTPException) as refused:
                await service.discard(first.id)
            assert refused.value.status_code == 409
            assert refused.value.detail["error"] == "offer_not_a_draft_revision"
            assert "Entwurf einer Revision" in refused.value.detail["message"]
    finally:
        set_locale(before)
    assert await db_session.get(Offer, first.id) is not None


async def test_the_route_is_scoped_to_the_project_and_needs_the_write_permission(db_session) -> None:
    service, user, offer = await _sent(db_session)
    revision = await service.revise(offer.id, str(user.id))
    stranger = await _user(db_session, role="editor")
    with pytest.raises(HTTPException) as refused:
        await offers_router.discard_offer(revision.id, db_session, str(stranger.id))
    assert refused.value.status_code == 404
    assert (await service.get(revision.id)).status == "draft"
    with pytest.raises(HTTPException) as unknown:
        await offers_router.discard_offer(uuid.uuid4(), db_session, str(user.id))
    assert unknown.value.status_code == 404

    out = await offers_router.discard_offer(revision.id, db_session, str(user.id))
    assert (out.id, out.status) == (offer.id, "sent")

    routes = {(m, r.path): r for r in offers_router.router.routes for m in getattr(r, "methods", ())}
    assert offers_router._WRITE in routes[("DELETE", "/{offer_id}")].dependencies
