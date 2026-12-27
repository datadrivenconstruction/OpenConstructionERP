# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""E-mail one offer, with its PDF attached, to one mailbox.

The person sees the letter in the document language, may change it, and sends it with a click of their own.
The order of the steps is what makes a send traceable:

1. the offer row is locked, so two clicks, or a click and a new revision, cannot run side by side;
2. everything that can be refused is refused before anything changes;
3. a draft is issued, the PDF is drawn and the attempt is recorded as ``sending``, all in one commit;
4. only then does the mail leave, and its result is written to the same record.

A process that dies between 3 and 4 leaves an unconfirmed attempt on record, never a mail nobody knows of.
"""

from __future__ import annotations

import base64
import hashlib
import html
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.document_catalogue import english_section, is_rtl, merge_missing, section
from app.core.document_locale import normalize_document_locale, translate
from app.core.i18n import get_locale
from app.core.rate_limiter import RateLimiter
from app.core.validation.messages import translate as message
from app.modules.offers import pricing
from app.modules.offers.models import Offer, OfferDelivery
from app.modules.offers.schemas import DeliveryOut, EmailPreviewOut, EmailWording, OfferEmailDraft, OfferEmailIn
from app.modules.offers.service import OfferService, _conflict

logger = logging.getLogger(__name__)

DEFAULT_LOCALE = "en"
CATALOGUE = "offer_email"

#: One person's sends per hour and one offer's sends per day. A real offer goes to a few people.
MAX_PER_USER_HOUR = 30
MAX_PER_OFFER_DAY = 10
#: The same offer to the same mailbox within this time is a second click, not a second letter.
REPEAT_GUARD = timedelta(minutes=1)
#: The transport gives up long before this, so an attempt still open afterwards never reported back.
UNCONFIRMED_AFTER = timedelta(minutes=5)

#: Holds the hourly cap when requests arrive at once; the count in the database holds it across processes.
_sender_limiter = RateLimiter(max_requests=MAX_PER_USER_HOUR, window_seconds=3600)

_TABLES: dict[str, dict[str, str]] = {
    "en": {
        "intro": "Please find attached our offer {number} for the project {project}.",
        "validity": "The offer is valid until {date}.",
        "questions": "If you have any questions, simply reply to this e-mail.",
        "closing": "Kind regards",
    },
}
merge_missing(_TABLES, CATALOGUE)

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def _one_line(text: Any) -> str:
    """Text that ends up in a mail header: control characters, line breaks above all, become a space."""
    return " ".join(_CONTROL.sub(" ", str(text or "")).split())


def attachment_name(offer: Offer) -> str:
    """The PDF's file name in characters every mail client accepts; numbers may hold slashes or quotes."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{offer.number}-{offer.revision}").strip("-.")
    return f"{stem or 'offer'}.pdf"


def _greeting(language: str, customer: dict[str, Any]) -> str:
    """The salutation the platform's other letters use. A person's own name is left to the sender to add."""
    letters = {**section("tender_addendum"), DEFAULT_LOCALE: english_section("tender_addendum") or {}}
    company = "" if customer.get("party_kind") == "person" else _one_line(customer.get("name"))
    key = "greeting" if company else "greeting_generic"
    return translate(letters, language, key, DEFAULT_LOCALE, company=company)


def compose_letter(offer: Offer, project_name: str, company_name: str) -> tuple[str, str]:
    """``(subject, message)`` in the document language, both plain text for the sender to change."""
    language = normalize_document_locale(offer.locale, _TABLES, DEFAULT_LOCALE)

    def say(key: str, **params: str) -> str:
        return translate(_TABLES, language, key, DEFAULT_LOCALE, **params)

    number, project = _one_line(f"{offer.number} {offer.revision}"), _one_line(project_name)
    lines = [_greeting(language, offer.customer or {}), say("intro", number=number, project=project)]
    if offer.valid_until:
        lines.append(say("validity", date=pricing.format_date(offer.valid_until, offer.locale)))
    lines.append(say("questions"))
    signature = [say("closing"), _one_line((offer.contact_person or {}).get("name")), _one_line(company_name)]
    lines.append("\n".join(part for part in signature if part))
    subject = f"{_one_line(offer.title)} {number}: {project}"
    return subject[:200].strip(), "\n\n".join(lines)


def letter_html(offer: Offer, wording: EmailWording) -> str:
    """The mail body. Everything somebody typed is escaped."""
    from app.core.email import wrap

    language = normalize_document_locale(offer.locale, _TABLES, DEFAULT_LOCALE)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", wording.message.replace("\r\n", "\n")) if p.strip()]
    body = "".join(f"<p>{html.escape(p).replace(chr(10), '<br/>')}</p>" for p in paragraphs)
    heading = html.escape(_one_line(f"{offer.title} {offer.number} {offer.revision}"))
    return wrap(heading, body, lang=language, rtl=is_rtl(language))


def delivery_out(row: OfferDelivery) -> DeliveryOut:
    out = DeliveryOut.model_validate(row)
    if out.status == "sending" and datetime.now(UTC) - out.requested_at > UNCONFIRMED_AFTER:
        out.status = "unconfirmed"
    return out


class OfferMailService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.offers = OfferService(session)
        self.repo = self.offers.repo

    @staticmethod
    def _configured() -> bool:
        from app.config import get_settings
        from app.core.email import service as email_service

        return email_service.email_delivery_enabled(get_settings())

    async def _reply_to(self, user_id: str) -> str | None:
        """The sender's own mailbox, so the customer's answer reaches a person."""
        from app.core.demo_accounts import is_non_mailbox_login
        from app.modules.users.models import User

        user = await self.session.get(User, uuid.UUID(str(user_id)))
        address = (user.email or "").strip() if user is not None else ""
        if not address or _CONTROL.search(address) or is_non_mailbox_login(address):
            return None
        return address

    async def draft(self, offer: Offer, user_id: str) -> OfferEmailDraft:
        """The letter as it would go out now, and every attempt so far."""
        from app.core.company_profile import read_company_profile

        project = await self.offers._project(offer.project_id)  # noqa: SLF001
        try:
            company = read_company_profile().get("legal_name", "") or ""
        except Exception:  # noqa: BLE001 - a missing letterhead only shortens the signature
            company = ""
        subject, text = compose_letter(offer, project.name, company)
        return OfferEmailDraft(
            configured=self._configured(),
            to=_one_line((offer.customer or {}).get("email")),
            subject=subject,
            message=text,
            reply_to=await self._reply_to(user_id),
            filename=attachment_name(offer),
            rtl=is_rtl(offer.locale),
            deliveries=[delivery_out(row) for row in await self.repo.deliveries(offer.id)],
        )

    def preview(self, offer: Offer, wording: EmailWording) -> EmailPreviewOut:
        """The mail as the recipient reads it. The logo travels as a part of the mail, so it is inlined here."""
        from app.core.email.templates import COMPANY_LOGO_CID, company_logo_png

        page = letter_html(offer, wording)
        logo = company_logo_png()
        if logo:
            kind = "jpeg" if logo[:2] == b"\xff\xd8" else "png"
            data = f"data:image/{kind};base64,{base64.b64encode(logo).decode('ascii')}"
            page = page.replace(f"cid:{COMPANY_LOGO_CID}", data)
        return EmailPreviewOut(html=page)

    async def send(self, offer_id: uuid.UUID, data: OfferEmailIn, user_id: str) -> tuple[Offer, OfferDelivery]:
        """Send the letter somebody confirmed. A mail the server refuses is a recorded result, not an error."""
        from app.core import email as email_package
        from app.core.email import EmailAttachment, EmailMessage

        offer = await self.offers.get(offer_id)
        await self.session.refresh(offer, with_for_update=True)
        await self._assert_sendable(offer, data, user_id)
        if offer.status == "draft":
            await self.offers.send(offer.id)
        pdf, _pages = await self.offers.render(offer, user_id=user_id, include_images=data.include_images)
        delivery = OfferDelivery(
            offer_id=offer.id,
            recipient=str(data.to),
            subject=data.subject,
            message=data.message,
            status="sending",
            pdf_sha256=hashlib.sha256(pdf).hexdigest(),
            sent_by=str(user_id),
            requested_at=datetime.now(UTC),
        )
        self.session.add(delivery)
        mail = EmailMessage(
            to=str(data.to),
            subject=data.subject,
            html_body=letter_html(offer, data),
            reply_to=await self._reply_to(user_id),
            tags=["offer", str(offer.id)],
            attachments=[EmailAttachment(filename=attachment_name(offer), content=pdf)],
        )
        await self.session.commit()

        try:
            result = await email_package.get_email_service().send(mail)
            ok, reason = bool(result.ok), str(getattr(result, "reason", "") or "")
        except Exception:  # noqa: BLE001 - the attempt is on record, so its failure has to be as well
            logger.exception("Offer %s: the mail transport failed", offer_id)
            ok, reason = False, "unexpected error"
        delivery.status = "sent" if ok else "failed"
        delivery.reason = "" if ok else _one_line(reason)[:300]
        delivery.finished_at = datetime.now(UTC)
        await self.session.commit()
        await self.session.refresh(offer)
        await self.session.refresh(delivery)
        logger.info("Offer %s e-mailed: status=%s", offer_id, delivery.status)
        return offer, delivery

    async def _assert_sendable(self, offer: Offer, data: OfferEmailIn, user_id: str) -> None:
        self.offers.refuse_superseded(offer)
        if offer.status not in ("draft", "sent", "accepted") or (offer.status == "draft" and not data.issue):
            raise _conflict("offer_not_issued", message("errors.offer_mail_needs_issued", locale=get_locale()))
        if not self._configured():
            raise _conflict("mail_not_configured", message("errors.offer_mail_off", locale=get_locale()))
        if offer.status == "draft" and (await self.offers._project_changes(offer)).get("boq_changed"):  # noqa: SLF001
            # Issuing takes the new prices over, and nobody has seen them on this offer yet.
            raise _conflict("offer_boq_changed", message("offer.boq_changed", locale=get_locale()))
        now = datetime.now(UTC)
        for earlier in await self.repo.deliveries(offer.id, limit=MAX_PER_OFFER_DAY):
            if (
                earlier.recipient.lower() == str(data.to).lower()
                and earlier.status != "failed"
                and now - earlier.requested_at < REPEAT_GUARD
            ):
                raise _conflict("offer_mail_just_sent", message("errors.offer_mail_just_sent", locale=get_locale()))
        per_offer = await self.repo.deliveries_since(now - timedelta(days=1), offer_id=offer.id)
        per_user = await self.repo.deliveries_since(now - timedelta(hours=1), sent_by=str(user_id))
        if (
            per_offer >= MAX_PER_OFFER_DAY
            or per_user >= MAX_PER_USER_HOUR
            or not _sender_limiter.is_allowed(str(user_id))[0]
        ):
            raise HTTPException(
                status_code=429,
                detail={
                    "error": "offer_mail_limit",
                    "message": message("errors.offer_mail_limit", locale=get_locale()),
                },
            )
