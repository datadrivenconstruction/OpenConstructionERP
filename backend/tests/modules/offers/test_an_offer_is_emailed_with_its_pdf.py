# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue #957: an offer leaves the app as an e-mail with its PDF, once, on record, or it says why not.

No test here opens a connection: the transport is always the recorder below.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select, update

from app.core import email as email_package
from app.core.email import service as email_service
from app.core.email.base import DeliveryResult
from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.boq.models import Position
from app.modules.contacts.models import Contact
from app.modules.offers import offer_email
from app.modules.offers import router as offers_router
from app.modules.offers.models import Offer, OfferDelivery
from app.modules.offers.offer_email import OfferMailService, compose_letter, delivery_out, letter_html
from app.modules.offers.schemas import EmailWording, OfferCreate, OfferEmailIn, OfferUpdate
from tests.modules.offers.test_draft_follows_its_client_and_a_revision_supersedes import (
    ADDRESS,
    _draft,
    _setup,
    _user,
    db_session,  # noqa: F401
)

MAILBOX = "bau@muster.example.com"
REFUSED = DeliveryResult.failure("recorder", reason="cannot reach mail.internal:587", code="unreachable")
LOST = DeliveryResult.failure("recorder", reason="server disconnected", code="unreachable", uncertain=True)


class _Recorder:
    """Stands in for the mail transport and notes what the database said when it was called."""

    def __init__(self, session, *, result: DeliveryResult | None = None, crash: bool = False) -> None:
        self.session, self.crash = session, crash
        self.result = result or DeliveryResult.success("recorder")
        self.messages: list = []
        self.status_at_call: list[str] = []

    async def send(self, message) -> DeliveryResult:
        self.messages.append(message)
        self.status_at_call += list((await self.session.execute(select(OfferDelivery.status))).scalars())
        if self.crash:
            raise RuntimeError("socket closed")
        return self.result


def _mail(monkeypatch, session, *, configured: bool = True, **how) -> _Recorder:
    recorder = _Recorder(session, **how)
    monkeypatch.setattr(email_service, "email_delivery_enabled", lambda _settings: configured)
    monkeypatch.setattr(email_package, "get_email_service", lambda: recorder)
    return recorder


def _letter(**kw) -> OfferEmailIn:
    return OfferEmailIn(**{"to": MAILBOX, "subject": "Angebot", "message": "Guten Tag", "issue": True, **kw})


async def _ready(session):
    service, user, project, boq, contact = await _setup(
        session, "contact", billing_address=ADDRESS, primary_email=MAILBOX
    )
    return service, user, project, boq, contact, await _draft(service, project, boq)


async def _rows(session, offer) -> list[OfferDelivery]:
    return list((await session.execute(select(OfferDelivery).where(OfferDelivery.offer_id == offer.id))).scalars())


async def test_sending_a_draft_issues_it_attaches_the_pdf_and_is_recorded(db_session, monkeypatch) -> None:  # noqa: F811
    _service, user, _project, _boq, _contact, offer = await _ready(db_session)
    recorder = _mail(monkeypatch, db_session)

    sent, delivery = await OfferMailService(db_session).send(offer.id, _letter(), str(user.id))

    assert sent.status == "sent"
    assert recorder.status_at_call == ["sending"]
    (mail,) = recorder.messages
    assert (mail.to, mail.subject) == (MAILBOX, "Angebot")
    (pdf,) = mail.attachments
    assert pdf.content.startswith(b"%PDF")
    assert pdf.filename.endswith(".pdf")
    assert (delivery.status, delivery.recipient, delivery.sent_by) == ("sent", MAILBOX, str(user.id))
    assert delivery.requested_at <= delivery.finished_at
    assert len(delivery.pdf_sha256) == 64


@pytest.mark.parametrize("how", [{"result": LOST}, {"crash": True}])
async def test_a_mail_that_may_have_arrived_is_not_called_undelivered(db_session, monkeypatch, how) -> None:  # noqa: F811
    _service, user, _project, _boq, _contact, offer = await _ready(db_session)
    _mail(monkeypatch, db_session, **how)
    _sent, delivery = await OfferMailService(db_session).send(offer.id, _letter(), str(user.id))
    assert (delivery.status, delivery_out(delivery).status) == ("unconfirmed", "unconfirmed")

    recorder = _mail(monkeypatch, db_session)
    assert await _refused(db_session, offer, user, _letter(issue=False)) == (409, "offer_mail_just_sent")
    assert recorder.messages == []


async def test_failed_attempts_do_not_use_up_the_limits(db_session, monkeypatch) -> None:  # noqa: F811
    _service, user, _project, _boq, _contact, offer = await _ready(db_session)
    _mail(monkeypatch, db_session, result=REFUSED)
    monkeypatch.setattr(offer_email, "MAX_PER_OFFER_DAY", 2)
    monkeypatch.setattr(offer_email, "MAX_PER_USER_HOUR", 2)
    mails = OfferMailService(db_session)
    for _attempt in range(3):
        await mails.send(offer.id, _letter(), str(user.id))
    _mail(monkeypatch, db_session)
    assert (await mails.send(offer.id, _letter(), str(user.id)))[1].status == "sent"


async def test_a_demo_login_cannot_send_and_is_told_so(db_session, monkeypatch) -> None:  # noqa: F811
    _service, user, _project, _boq, _contact, offer = await _ready(db_session)
    recorder = _mail(monkeypatch, db_session)
    mails = OfferMailService(db_session)
    assert (await mails.draft(offer, str(user.id))).refusal == ""
    monkeypatch.setattr("app.core.demo_accounts.DEMO_ACCOUNT_EMAILS", frozenset({user.email}))
    assert (await mails.draft(offer, str(user.id))).refusal
    assert await _refused(db_session, offer, user, _letter()) == (403, "offer_mail_demo")
    assert recorder.messages == []
    assert offer.status == "draft"


async def _behind_the_back(session, offer, **values) -> None:
    """Change the row the way another request does: this session still holds what it read before."""
    await session.flush()
    await session.execute(
        update(Offer).where(Offer.id == offer.id).values(**values).execution_options(synchronize_session=False)
    )


async def test_an_autosave_cannot_change_an_offer_issued_meanwhile(db_session) -> None:  # noqa: F811
    service, _user_, _project, _boq, contact, offer = await _ready(db_session)
    before = offer.texts["intro"]["body"]
    await _behind_the_back(db_session, offer, status="sent")
    assert offer.status == "draft"
    # The client moved in the same moment; that must not reach the issued offer either.
    contact.company_name = "Renamed GmbH"
    with pytest.raises(HTTPException) as refused:
        await service.update(offer.id, OfferUpdate(texts={"intro": {"body": "late"}}))
    assert refused.value.detail["error"] == "offer_frozen"
    await db_session.refresh(offer)
    assert offer.texts["intro"]["body"] == before
    assert offer.customer["name"] == "Muster GmbH"


async def test_two_saves_at_once_keep_both_texts(db_session) -> None:  # noqa: F811
    service, _user_, _project, _boq, _contact, offer = await _ready(db_session)
    other = {**offer.texts, "closing": {"source": "offer", "body": "from the other tab", "block_id": None}}
    await _behind_the_back(db_session, offer, texts=other)
    saved = await service.update(offer.id, OfferUpdate(texts={"intro": {"body": "from this tab"}}))
    assert saved.texts["closing"]["body"] == "from the other tab"
    assert saved.texts["intro"]["body"] == "from this tab"


async def test_a_failure_is_on_record_and_can_be_tried_again(db_session, monkeypatch) -> None:  # noqa: F811
    _service, user, _project, _boq, _contact, offer = await _ready(db_session)
    _mail(monkeypatch, db_session, result=REFUSED)
    mails = OfferMailService(db_session)

    sent, delivery = await mails.send(offer.id, _letter(), str(user.id))
    assert (sent.status, delivery.status) == ("sent", "failed")
    shown = delivery_out(delivery).reason
    assert shown == translate("errors.offer_mail_reason_unreachable", locale=get_locale())
    assert "mail.internal" not in shown + delivery.reason

    _mail(monkeypatch, db_session)
    _offer, again = await mails.send(offer.id, _letter(issue=False), str(user.id))
    assert again.status == "sent"
    assert sorted(r.status for r in await _rows(db_session, offer)) == ["failed", "sent"]


async def _refused(session, offer, user, letter: OfferEmailIn) -> tuple[int, str]:
    with pytest.raises(HTTPException) as refused:
        await OfferMailService(session).send(offer.id, letter, str(user.id))
    return refused.value.status_code, refused.value.detail["error"]


async def test_without_a_mail_server_nothing_changes_and_it_says_so(db_session, monkeypatch) -> None:  # noqa: F811
    service, user, _project, _boq, _contact, offer = await _ready(db_session)
    recorder = _mail(monkeypatch, db_session, configured=False)

    assert await _refused(db_session, offer, user, _letter()) == (409, "mail_not_configured")
    assert (await OfferMailService(db_session).draft(offer, str(user.id))).configured is False
    assert (await service.get(offer.id)).status == "draft"
    assert recorder.messages == []
    assert await _rows(db_session, offer) == []
    # Issuing without e-mail keeps working.
    assert (await service.send(offer.id)).status == "sent"


async def test_a_draft_is_only_issued_when_the_sender_agreed(db_session, monkeypatch) -> None:  # noqa: F811
    service, user, _project, boq, _contact, offer = await _ready(db_session)
    recorder = _mail(monkeypatch, db_session)
    assert await _refused(db_session, offer, user, _letter(issue=False)) == (409, "offer_not_issued")

    position = (await db_session.execute(select(Position).where(Position.boq_id == boq.id))).scalars().one()
    position.unit_rate, position.total = "200.00", "8000.00"
    await db_session.flush()
    assert await _refused(db_session, offer, user, _letter()) == (409, "offer_boq_changed")
    assert (await service.get(offer.id)).status == "draft"
    assert recorder.messages == []


async def test_a_superseded_offer_is_not_mailed(db_session, monkeypatch) -> None:  # noqa: F811
    service, user, _project, _boq, _contact, offer = await _ready(db_session)
    recorder = _mail(monkeypatch, db_session)
    await service.send(offer.id)
    await service.revise(offer.id, str(user.id))
    assert await _refused(db_session, offer, user, _letter()) == (409, "offer_superseded")
    assert recorder.messages == []


async def test_a_second_click_and_a_flood_are_refused(db_session, monkeypatch) -> None:  # noqa: F811
    _service, user, _project, _boq, _contact, offer = await _ready(db_session)
    recorder = _mail(monkeypatch, db_session)
    mails = OfferMailService(db_session)
    await mails.send(offer.id, _letter(), str(user.id))
    assert await _refused(db_session, offer, user, _letter(to=MAILBOX.upper())) == (409, "offer_mail_just_sent")

    for n in range(offer_email.MAX_PER_OFFER_DAY - 1):
        await mails.send(offer.id, _letter(to=f"p{n}@muster.example.com"), str(user.id))
    assert await _refused(db_session, offer, user, _letter(to="last@muster.example.com")) == (429, "offer_mail_limit")
    assert len(recorder.messages) == offer_email.MAX_PER_OFFER_DAY


async def test_one_person_cannot_mail_without_limit_across_offers(db_session, monkeypatch) -> None:  # noqa: F811
    _service, user, _project, _boq, _contact, offer = await _ready(db_session)
    _mail(monkeypatch, db_session)
    monkeypatch.setattr(offer_email, "MAX_PER_USER_HOUR", 1)
    await OfferMailService(db_session).send(offer.id, _letter(), str(user.id))
    assert await _refused(db_session, offer, user, _letter(to="b@muster.example.com")) == (429, "offer_mail_limit")


@pytest.mark.parametrize(
    "bad",
    [
        {"to": ["a@muster.example.com", "b@muster.example.com"]},
        {"subject": "Angebot\r\nBcc: b@muster.example.com"},
        {"subject": "Angebot\u2028x"},
        {"subject": "  "},
        {"message": " \n "},
    ],
)
def test_a_letter_has_one_recipient_and_one_line_of_subject(bad) -> None:
    assert _letter().address() == MAILBOX
    with pytest.raises(ValidationError):
        _letter(**bad)


@pytest.mark.parametrize(
    "bad",
    [
        "a@muster.example.com\r\nBcc: b@muster.example.com",
        "a@muster.example.com, b@muster.example.com",
        "a@muster.example.com;b@muster.example.com",
        "Name <a@muster.example.com>",
        "not an address",
        "",
    ],
)
async def test_a_wrong_address_is_refused_in_the_senders_language(db_session, monkeypatch, bad) -> None:  # noqa: F811
    _service, user, _project, _boq, _contact, offer = await _ready(db_session)
    recorder = _mail(monkeypatch, db_session)
    assert await _refused(db_session, offer, user, _letter(to=bad)) == (422, "offer_mail_address")
    assert recorder.messages == []
    assert offer.status == "draft"


async def test_the_proposal_is_in_the_document_language_and_addressed(db_session, monkeypatch) -> None:  # noqa: F811
    service, user, project, _boq, _contact, offer = await _ready(db_session)
    _mail(monkeypatch, db_session)
    draft = await OfferMailService(db_session).draft(offer, str(user.id))
    assert (draft.to, draft.configured, draft.deliveries) == (MAILBOX, True, [])
    assert "Muster GmbH" in draft.message
    assert "anbei erhalten Sie unser Angebot" in draft.message
    assert project.name in draft.subject

    await service.update(offer.id, OfferUpdate(locale="fr"))
    assert "Veuillez trouver ci-joint" in compose_letter(offer, project.name, "")[1]


def test_everything_typed_is_escaped_in_the_mail() -> None:
    offer = Offer(title="<i>T</i>", number="1", revision="A", locale="en", customer={})
    page = letter_html(offer, EmailWording(subject="s", message="<script>x</script>\nline\n\nnext"))
    assert "<script>" not in page
    assert "<i>T</i>" not in page
    assert "&lt;script&gt;x&lt;/script&gt;<br/>line</p><p>next</p>" in page


def test_an_attempt_that_never_reported_back_reads_as_unconfirmed() -> None:
    row = OfferDelivery(
        id=uuid.uuid4(),
        recipient=MAILBOX,
        subject="s",
        status="sending",
        reason="",
        requested_at=datetime.now(UTC) - timedelta(minutes=6),
    )
    assert delivery_out(row).status == "unconfirmed"
    row.requested_at = datetime.now(UTC)
    assert delivery_out(row).status == "sending"


async def test_a_contact_of_somebody_else_cannot_be_put_on_an_offer(db_session) -> None:  # noqa: F811
    _service, user, project, boq, contact, offer = await _ready(db_session)
    stranger = await _user(db_session)
    # An administrator may open every contact; these two are not.
    user.role = stranger.role = "editor"
    foreign = Contact(
        contact_type="client", company_name="Other", primary_email="x@other.example.com", tenant_id=str(stranger.id)
    )
    db_session.add(foreign)
    await db_session.flush()

    for call in (
        offers_router.create_offer(
            OfferCreate(project_id=project.id, boq_id=boq.id, contact_id=foreign.id), db_session, str(user.id)
        ),
        offers_router.update_offer(offer.id, OfferUpdate(contact_id=foreign.id), db_session, str(user.id)),
    ):
        with pytest.raises(HTTPException) as refused:
            await call
        assert refused.value.status_code == 404
    # The project's own client is open to everybody who works on the project.
    await _service.check_contact(contact.id, project.id, str(user.id))


async def test_the_mail_routes_refuse_a_foreign_offer(db_session, monkeypatch) -> None:  # noqa: F811
    _service, _owner, _project, _boq, _contact, offer = await _ready(db_session)
    recorder = _mail(monkeypatch, db_session)
    outsider = await _user(db_session)
    outsider.role = "editor"
    await db_session.flush()
    stranger = str(outsider.id)
    for call in (
        offers_router.offer_email_draft(offer.id, db_session, stranger),
        offers_router.preview_offer_email(offer.id, _letter(), db_session, stranger),
        offers_router.send_offer_email(offer.id, _letter(), db_session, stranger),
        offers_router.offer_text_changes(offer.id, db_session, stranger),
    ):
        with pytest.raises(HTTPException) as refused:
            await call
        assert refused.value.status_code in (403, 404)
    assert recorder.messages == []
