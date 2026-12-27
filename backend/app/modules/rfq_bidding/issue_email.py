# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""E-mail an RFQ to the contacts it is issued to.

The letter is the tender invitation in the project's language with the scope
lines as a table, so a vendor can price it from the mail alone and answer to
the person who issued it. What happened per contact is kept on the RFQ
(``metadata.email_delivery``), so a contact is mailed once and a failed or
later added one can be sent again. When no mail server is configured nothing
is sent, and the result says so.
"""

from __future__ import annotations

import html
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.rfq_bidding.models import RFQ
from app.modules.rfq_bidding.schemas import RFQEmailResult

logger = logging.getLogger(__name__)

DELIVERY_KEY = "email_delivery"


def lines_table(lines: list[Any]) -> str:
    """The scope lines as an HTML table: number, code, description, quantity, unit."""
    if not lines:
        return ""
    cell = "padding:4px 8px; border-bottom:1px solid #e5e5ea; vertical-align:top;"
    rows = "".join(
        "<tr>"
        + "".join(
            f"<td style='{cell}{align}'>{html.escape(text)}</td>"
            for text, align in (
                (str(line.line_no), ""),
                (line.code or "", ""),
                (line.description or "", ""),
                (format(line.quantity.normalize(), "f") if line.quantity is not None else "", " text-align:right;"),
                (line.unit or "", ""),
            )
        )
        + "</tr>"
        for line in lines
    )
    return f"<table style='width:100%; border-collapse:collapse; font-size:13px;'>{rows}</table>"


async def _reply_to(session: AsyncSession, actor_id: str | None) -> str | None:
    """The issuing person's mailbox, so the vendor's answer reaches somebody."""
    from app.core.demo_accounts import is_non_mailbox_login
    from app.modules.users.models import User

    if not actor_id:
        return None
    email = (await session.execute(select(User.email).where(User.id == uuid.UUID(str(actor_id))))).scalar_one_or_none()
    return email if email and not is_non_mailbox_login(email) else None


async def send_rfq_emails(session: AsyncSession, rfq: RFQ, *, actor_id: str | None) -> RFQEmailResult:
    """Mail the RFQ to every chosen contact that has not received it yet.

    Never raises for a refused mail: the RFQ is out either way, and the result
    names the contacts who got nothing.
    """
    from app.config import get_settings
    from app.core.company_profile import read_company_profile
    from app.core.demo_mail import demo_mail_message, sender_is_demo
    from app.core.email import EmailMessage, get_email_service
    from app.core.email.service import email_delivery_enabled
    from app.modules.contacts.models import Contact
    from app.modules.projects.models import Project
    from app.modules.tendering.invitation_email import invitation_html, invitation_subject

    stored = (rfq.metadata_ or {}).get(DELIVERY_KEY)
    log: dict[str, Any] = dict(stored) if isinstance(stored, dict) else {}
    chosen = list(dict.fromkeys(str(cid) for cid in rfq.issued_to_contacts or []))
    pending = [cid for cid in chosen if (log.get(cid) or {}).get("status") != "sent"]
    result = RFQEmailResult(
        configured=email_delivery_enabled(get_settings()), already_sent=[cid for cid in chosen if cid not in pending]
    )

    ids = []
    for cid in pending:
        try:
            ids.append(uuid.UUID(cid))
        except ValueError:
            continue
    rows = (await session.execute(select(Contact).where(Contact.id.in_(ids)))).scalars().all() if ids else []
    contacts = {str(row.id): row for row in rows}
    addressed = [cid for cid in pending if cid in contacts and (contacts[cid].primary_email or "").strip()]
    result.without_email = [cid for cid in pending if cid not in addressed]
    if not result.configured or not addressed:
        return result
    if await sender_is_demo(session, actor_id):
        result.failed, result.refusal = addressed, demo_mail_message()
        return result

    project = await session.get(Project, rfq.project_id)
    locale = getattr(project, "locale", None) or "en"
    try:
        sender = read_company_profile().get("legal_name", "") or ""
    except Exception:  # noqa: BLE001 - a missing letterhead is no reason to send nothing
        sender = ""
    name = f"{rfq.rfq_number} {rfq.title}"
    reply_to = await _reply_to(session, actor_id)
    table = lines_table(list(rfq.lines))
    service = get_email_service()
    for cid in addressed:
        contact = contacts[cid]
        person = " ".join(part for part in (contact.first_name, contact.last_name) if part)
        company = contact.company_name or ""
        sent = await service.send(
            EmailMessage(
                to=contact.primary_email.strip(),
                subject=invitation_subject(locale, name),
                html_body=invitation_html(
                    locale=locale,
                    company_name=", ".join(part for part in (person, company) if part),
                    package_name=name,
                    project_name=getattr(project, "name", "") or "",
                    description="\n\n".join(part for part in (rfq.description, rfq.scope_of_work) if part),
                    deadline=(rfq.submission_deadline or "")[:10],
                    custom_message=None,
                    action_url="",
                    sender_company=sender,
                    extra_html=table,
                ),
                reply_to=reply_to,
                tags=["rfq", str(rfq.id)],
            )
        )
        ok = bool(getattr(sent, "ok", False))
        (result.sent if ok else result.failed).append(cid)
        log[cid] = {"status": "sent" if ok else "failed", "at": datetime.now(UTC).isoformat()}
    rfq.metadata_ = {**(rfq.metadata_ or {}), DELIVERY_KEY: log}
    await session.flush()
    logger.info("RFQ mailed: %s sent=%d failed=%d", rfq.id, len(result.sent), len(result.failed))
    return result
