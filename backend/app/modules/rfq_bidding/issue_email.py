# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""E-mail an RFQ to the contacts it is issued to.

The letter is the tender invitation in the project's language with the scope
lines as a table, so a vendor can price it from the mail alone and answer to
the person who issued it. When no mail server is configured nothing is sent,
and the result says so.

What happened per contact is kept on the RFQ (``metadata.email_delivery``). Each
contact is claimed under a lock on the RFQ row and committed as ``sending``
before the mail goes out, and the outcome is committed before the next one. A
restart or a second call therefore carries on where the first stopped. A claim
whose process died is taken over after ``CLAIM_TIMEOUT``: whether that one mail
left is unknown, and a second invitation does less harm than a missing one.

Returning an RFQ to draft closes the round: the log moves to the history and the
next version goes to everybody again.
"""

from __future__ import annotations

import html
import logging
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.orm_write import apply_update
from app.modules.rfq_bidding.models import RFQ
from app.modules.rfq_bidding.schemas import RFQEmailResult

logger = logging.getLogger(__name__)

DELIVERY_KEY = "email_delivery"
HISTORY_KEY = "email_delivery_history"
ROUND_KEY = "email_delivery_round"
#: Metadata only the server writes; a client that sends them is not listened to.
SERVER_KEYS = frozenset({DELIVERY_KEY, HISTORY_KEY, ROUND_KEY})

#: RFQ statuses in which vendors may be mailed.
OUT_STATUSES = frozenset({"published", "issued", "bids_received"})

#: Far above the transport's own timeouts, so a slow mail server is not taken for a dead process.
CLAIM_TIMEOUT = timedelta(minutes=10)


def without_server_keys(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Client metadata without the keys that belong to the delivery log."""
    return {key: value for key, value in (metadata or {}).items() if key not in SERVER_KEYS}


def _delivery_log(metadata: dict[str, Any] | None) -> dict[str, Any]:
    stored = (metadata or {}).get(DELIVERY_KEY)
    return dict(stored) if isinstance(stored, dict) else {}


def _entry_status(entry: Any) -> str | None:
    return entry.get("status") if isinstance(entry, dict) else None


def _contact_key(contact_id: Any) -> str:
    """One spelling per contact, so writing an id in capitals does not earn a second mail."""
    try:
        return str(uuid.UUID(str(contact_id)))
    except ValueError:
        return str(contact_id)


def start_new_round(metadata: dict[str, Any] | None) -> dict[str, Any]:
    """Metadata with an empty delivery log; the previous one is kept in the history."""
    fresh = dict(metadata or {})
    number = int(fresh.get(ROUND_KEY) or 0)
    log = _delivery_log(fresh)
    fresh.pop(DELIVERY_KEY, None)
    if log:
        closed = {"round": number, "closed_at": datetime.now(UTC).isoformat(), "contacts": log}
        fresh[HISTORY_KEY] = [*(fresh.get(HISTORY_KEY) or []), closed]
    fresh[ROUND_KEY] = number + 1
    return fresh


async def allowed_contacts(
    session: AsyncSession, contact_ids: Iterable[Any], *, actor_id: str | None, project_id: Any
) -> set[str]:
    """Those of ``contact_ids`` the actor may pick, by the rule of ``GET /contacts/pickable/``.

    ``project_id`` is a project the caller was already cleared for; its roster
    counts even when the project is archived, as in the picker.
    """
    from app.dependencies import accessible_project_ids
    from app.modules.contacts.repository import ContactRepository
    from app.modules.users.models import User

    ids: dict[str, uuid.UUID] = {}
    for cid in contact_ids:
        try:
            ids[str(cid)] = uuid.UUID(str(cid))
        except ValueError:
            continue
    try:
        actor = await session.get(User, uuid.UUID(str(actor_id)))
    except ValueError:
        actor = None
    if actor is None or not ids:
        return set()
    owner_id: str | None = None
    projects: set[uuid.UUID] | None = None
    if actor.role != "admin":
        owner_id = str(actor.id)
        projects = {*(await accessible_project_ids(session, owner_id, live_only=True) or ()), project_id}
    found = await ContactRepository(session).pickable_ids(
        set(ids.values()), owner_id=owner_id, roster_project_ids=projects
    )
    return {cid for cid, parsed in ids.items() if parsed in found}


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


async def _locked_state(session: AsyncSession, rfq_id: uuid.UUID) -> tuple[str, dict[str, Any], list[str]] | None:
    """Status, metadata and chosen contacts as committed now, with the row locked."""
    row = (
        await session.execute(
            select(RFQ.status, RFQ.metadata_, RFQ.issued_to_contacts).where(RFQ.id == rfq_id).with_for_update()
        )
    ).one_or_none()
    return None if row is None else (row[0], dict(row[1] or {}), [_contact_key(cid) for cid in row[2] or []])


def _claim_is_live(entry: Any) -> bool:
    if _entry_status(entry) != "sending":
        return False
    try:
        return datetime.now(UTC) - datetime.fromisoformat(entry["at"]) < CLAIM_TIMEOUT
    except (KeyError, TypeError, ValueError):
        return False


async def _claim(session: AsyncSession, rfq_id: uuid.UUID, cid: str, *, delivery_round: int) -> tuple[str, str]:
    """Reserve one contact for this call, durably.

    Returns ``(outcome, token)``: ``claimed``, ``sent`` or ``sending`` when
    another call has it, ``closed`` when this version of the RFQ is no longer
    out, ``dropped`` when the contact was taken off the RFQ meanwhile.
    """
    state = await _locked_state(session, rfq_id)
    outcome, token = "claimed", uuid.uuid4().hex
    if state is None or state[0] not in OUT_STATUSES or int(state[1].get(ROUND_KEY) or 0) != delivery_round:
        outcome = "closed"
    elif cid not in state[2]:
        outcome = "dropped"
    else:
        metadata = state[1]
        log = _delivery_log(metadata)
        if _entry_status(log.get(cid)) == "sent":
            outcome = "sent"
        elif _claim_is_live(log.get(cid)):
            outcome = "sending"
        else:
            log[cid] = {"status": "sending", "at": datetime.now(UTC).isoformat(), "claim": token}
            await apply_update(session, RFQ, rfq_id, metadata_={**metadata, DELIVERY_KEY: log})
    await session.commit()
    return outcome, token


async def _record(session: AsyncSession, rfq_id: uuid.UUID, cid: str, token: str, *, ok: bool) -> None:
    """Commit the outcome of a claimed mail, in the round it was claimed in."""
    state = await _locked_state(session, rfq_id)
    if state is not None:
        metadata = state[1]
        outcome = {"status": "sent" if ok else "failed", "at": datetime.now(UTC).isoformat()}

        def settle(log: dict[str, Any]) -> dict[str, Any]:
            return {**log, cid: outcome} if (log.get(cid) or {}).get("claim") == token else log

        if DELIVERY_KEY in metadata:
            metadata[DELIVERY_KEY] = settle(_delivery_log(metadata))
        if HISTORY_KEY in metadata:
            metadata[HISTORY_KEY] = [{**past, "contacts": settle(past["contacts"])} for past in metadata[HISTORY_KEY]]
        await apply_update(session, RFQ, rfq_id, metadata_=metadata)
    await session.commit()


async def send_rfq_emails(session: AsyncSession, rfq: RFQ, *, actor_id: str | None) -> RFQEmailResult:
    """Mail the RFQ to every chosen contact that has not received it yet.

    Commits: first whatever the caller has pending, then every contact on its
    own. Never raises for a refused mail: the RFQ is out either way, and the
    result names the contacts who got nothing.
    """
    from app.config import get_settings
    from app.core.company_profile import read_company_profile
    from app.core.demo_mail import demo_mail_message, sender_is_demo
    from app.core.email import EmailMessage, get_email_service
    from app.core.email.service import email_delivery_enabled
    from app.modules.contacts.models import Contact
    from app.modules.projects.models import Project
    from app.modules.tendering.invitation_email import invitation_html, invitation_subject

    rfq_id = rfq.id
    delivery_round = int((rfq.metadata_ or {}).get(ROUND_KEY) or 0)
    log = _delivery_log(rfq.metadata_)
    chosen = list(dict.fromkeys(_contact_key(cid) for cid in rfq.issued_to_contacts or []))
    pending = [cid for cid in chosen if _entry_status(log.get(cid)) != "sent"]
    result = RFQEmailResult(
        configured=email_delivery_enabled(get_settings()), already_sent=[cid for cid in chosen if cid not in pending]
    )

    allowed = await allowed_contacts(session, pending, actor_id=actor_id, project_id=rfq.project_id)
    result.not_allowed = [cid for cid in pending if cid not in allowed]
    ids = {uuid.UUID(cid) for cid in allowed}
    rows = (await session.execute(select(Contact).where(Contact.id.in_(ids)))).scalars().all() if ids else []
    contacts = {row.id: row for row in rows}
    mailboxes = {cid: (contacts[uuid.UUID(cid)].primary_email or "").strip() for cid in pending if cid in allowed}
    result.without_email = [cid for cid, mailbox in mailboxes.items() if not mailbox]
    addressed = [cid for cid, mailbox in mailboxes.items() if mailbox]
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
    # One line: a line break in a title would end the header, and the transport refuses it.
    subject = " ".join(invitation_subject(locale, name).split())
    reply_to = await _reply_to(session, actor_id)

    # Read before the first commit, so every letter carries the version that was issued.
    content = {
        "locale": locale,
        "package_name": name,
        "project_name": getattr(project, "name", "") or "",
        "description": "\n\n".join(part for part in (rfq.description, rfq.scope_of_work) if part),
        "deadline": (rfq.submission_deadline or "")[:10],
        "custom_message": None,
        "action_url": "",
        "sender_company": sender,
        "extra_html": lines_table(list(rfq.lines)),
    }
    addressees = {}
    for cid in addressed:
        contact = contacts[uuid.UUID(cid)]
        person = " ".join(part for part in (contact.first_name, contact.last_name) if part)
        addressees[cid] = ", ".join(part for part in (person, contact.company_name or "") if part)
    service = get_email_service()
    for index, cid in enumerate(addressed):
        outcome, token = await _claim(session, rfq_id, cid, delivery_round=delivery_round)
        if outcome == "closed":
            result.failed.extend(addressed[index:])
            break
        if outcome == "sent":
            result.already_sent.append(cid)
        elif outcome == "sending":
            result.in_progress.append(cid)
        if outcome != "claimed":
            continue
        try:
            sent = await service.send(
                EmailMessage(
                    to=mailboxes[cid],
                    subject=subject,
                    html_body=invitation_html(company_name=addressees[cid], **content),
                    reply_to=reply_to,
                    tags=["rfq", str(rfq_id)],
                )
            )
            ok = bool(getattr(sent, "ok", False))
        except Exception:  # noqa: BLE001 - one unsendable mail must not stop the others
            logger.warning("RFQ mail raised: rfq=%s contact=%s", rfq_id, cid, exc_info=True)
            ok = False
        await _record(session, rfq_id, cid, token, ok=ok)
        (result.sent if ok else result.failed).append(cid)
    logger.info("RFQ mailed: %s sent=%d failed=%d", rfq_id, len(result.sent), len(result.failed))
    return result
