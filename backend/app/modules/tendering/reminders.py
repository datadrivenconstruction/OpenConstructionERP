# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Deadline reminders to the firms that have not yet answered a tender package.

A firm is a candidate when it was invited (its recipient entry is ``sent``) and
its link shows neither a submitted bid nor a decline. A reminder goes out at
most once per stage (``REMINDER_DAYS`` before the deadline) and never after the
deadline. The mail is the invitation again with a fresh personal link and one
added sentence; a link the firm already used for a draft carries the draft over.

``due_stage`` and ``pending_recipients`` are pure; ``ReminderService`` reads the
package and sends. Stages already sent are kept in ``metadata.reminders_sent``.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.tendering.intl import _parse_deadline
from app.modules.tendering.models import TenderBidInvitation, TenderPackage
from app.modules.tendering.schemas import DistributeRequest

logger = logging.getLogger(__name__)

#: Days before the deadline at which a reminder is due, nearest last.
REMINDER_DAYS: tuple[int, ...] = (7, 3, 1)
META_KEY = "reminders_sent"

#: Package states in which a reminder still makes sense.
REMINDABLE_STATES = frozenset({"issued", "collecting"})

RULE_REMINDER_HAS_DEADLINE = "tendering.reminder.package_has_deadline"
RULE_REMINDER_HAS_RECIPIENTS = "tendering.reminder.recipients_have_email"


def deadline_of(package: Any) -> datetime | None:
    """The package's submission deadline as an aware instant, ``None`` when it has none."""
    raw = getattr(package, "deadline", None)
    if raw:
        try:
            value = _parse_deadline(raw)
        except ValueError:
            value = None
        if value is not None:
            return value if value.tzinfo else value.replace(tzinfo=UTC)
    due: date | None = getattr(package, "bids_due", None)
    if due is not None:
        return datetime(due.year, due.month, due.day, 23, 59, 59, tzinfo=UTC)
    return None


def due_stage(deadline: datetime | None, now: datetime, sent: Iterable[int | str]) -> int | None:
    """The reminder stage (days before the deadline) that is due now and not yet sent.

    The nearest stage whose moment has passed wins, so a package issued two days
    before its deadline gets the 3-day stage once, not 7 and 3 together.
    """
    if deadline is None or now >= deadline:
        return None
    already = {int(s) for s in sent}
    passed = [d for d in REMINDER_DAYS if now >= deadline - timedelta(days=d)]
    if not passed:
        return None
    stage = min(passed)
    return None if stage in already else stage


def pending_recipients(recipients: Iterable[Mapping[str, Any]], invitations: Iterable[Any]) -> list[dict[str, Any]]:
    """Invited recipients with an email whose firm has neither submitted nor declined."""
    answered: set[str] = set()
    for inv in invitations:
        if getattr(inv, "submitted_at", None) is not None or getattr(inv, "declined_at", None) is not None:
            answered.add(str(getattr(inv, "recipient_id", "")))
    return [
        dict(r)
        for r in recipients
        if r.get("status") == "sent" and str(r.get("email") or "").strip() and str(r.get("id")) not in answered
    ]


def findings(package: Any, recipients: list[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Why a package cannot be reminded: no deadline, or nobody with an email to remind."""
    out: list[dict[str, str]] = []
    if deadline_of(package) is None:
        out.append({"rule_id": RULE_REMINDER_HAS_DEADLINE})
    if not any(str(r.get("email") or "").strip() for r in recipients):
        out.append({"rule_id": RULE_REMINDER_HAS_RECIPIENTS})
    return out


class ReminderService:
    """Plans and sends the reminders of one package, or of every open package."""

    def __init__(self, session: AsyncSession) -> None:
        from app.modules.tendering.service import TenderingService

        self.session = session
        self.tendering = TenderingService(session)

    async def plan(self, package_id: uuid.UUID, *, now: datetime | None = None) -> dict[str, Any]:
        """What a reminder run would do now; nothing is sent."""
        package = await self.tendering.get_package(package_id)
        return await self._plan(package, now or datetime.now(UTC))

    async def _plan(self, package: TenderPackage, now: datetime) -> dict[str, Any]:
        meta = package.metadata_ or {}
        recipients = self.tendering._read_recipients(package)  # noqa: SLF001
        invitations = (
            (
                await self.session.execute(
                    select(TenderBidInvitation).where(TenderBidInvitation.package_id == package.id)
                )
            )
            .scalars()
            .all()
        )
        deadline = deadline_of(package)
        sent = list((meta.get(META_KEY) or {}).keys()) if isinstance(meta.get(META_KEY), dict) else []
        stage = due_stage(deadline, now, sent) if package.status in REMINDABLE_STATES else None
        pending = pending_recipients(recipients, invitations)
        return {
            "package_id": str(package.id),
            "deadline": deadline.isoformat() if deadline else None,
            "stage_days": stage,
            "stages_sent": sorted(int(s) for s in sent),
            "recipients": [
                {"id": str(r.get("id")), "company_name": str(r.get("company_name", "")), "email": str(r.get("email"))}
                for r in pending
            ],
            "findings": findings(package, recipients),
        }

    async def send(
        self, package_id: uuid.UUID, *, actor_id: str | None = None, now: datetime | None = None, force: bool = False
    ) -> dict[str, Any]:
        """Send the due reminder to the firms that have not answered; records the stage.

        ``force`` sends even when no stage is due (the buyer's own nudge) and does not
        record a stage.
        """
        moment = now or datetime.now(UTC)
        package = await self.tendering.get_package(package_id)
        plan = await self._plan(package, moment)
        if plan["findings"] and not force:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"findings": plan["findings"]})
        stage = plan["stage_days"]
        if stage is None and not force:
            return {**plan, "sent": 0, "failed": 0, "results": []}
        ids = [r["id"] for r in plan["recipients"]]
        if not ids:
            return {**plan, "sent": 0, "failed": 0, "results": []}

        from app.modules.projects.repository import ProjectRepository
        from app.modules.tendering.invitation_email import email_locale, reminder_text

        project = await ProjectRepository(self.session).get_by_id(package.project_id)
        locale = email_locale(getattr(project, "locale", None) if project is not None else None)
        response = await self.tendering.distribute_package(
            package_id,
            DistributeRequest(recipient_ids=ids, resend=True, message=reminder_text(locale)),
            actor_id=actor_id,
        )
        if stage is not None:
            fresh = await self.tendering.get_package(package_id)
            meta = dict(fresh.metadata_ or {})
            log = dict(meta.get(META_KEY) or {}) if isinstance(meta.get(META_KEY), dict) else {}
            log[str(stage)] = moment.isoformat()
            meta[META_KEY] = log
            await self.tendering.repo.update_package_fields(package_id, metadata_=meta)
        return {
            **plan,
            "sent": response.sent_count,
            "failed": response.failed_count,
            "results": [r.model_dump(mode="json") for r in response.results],
        }

    async def run_due(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """Remind every open package that has a stage due; the entry point of a scheduled run."""
        moment = now or datetime.now(UTC)
        packages = (
            (
                await self.session.execute(
                    select(TenderPackage).where(TenderPackage.status.in_(sorted(REMINDABLE_STATES)))
                )
            )
            .scalars()
            .all()
        )
        out: list[dict[str, Any]] = []
        for package in packages:
            plan = await self._plan(package, moment)
            if plan["stage_days"] is None or plan["findings"] or not plan["recipients"]:
                continue
            try:
                out.append(await self.send(package.id, now=moment))
            except HTTPException:
                logger.warning("Tender reminder skipped for package %s", package.id, exc_info=True)
        return out
