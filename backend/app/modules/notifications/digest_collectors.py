# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Live sources of digest items: what is on a person's plate right now.

Events say what just happened; these say what is still open. Each collector
reads one module, returns at most :data:`LIMIT` items for one person and never
raises: a module that is missing or broken costs the digest its own lines and
nothing else. A module outside this list (opening requests, site instructions)
adds its own with :func:`register_collector`.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.digest_content import DigestItem, parse_due

logger = logging.getLogger(__name__)

LIMIT = 50
#: A record due within this many days is listed before it is late.
DUE_SOON_DAYS = 7

Collector = Callable[[AsyncSession, uuid.UUID, date, datetime | None], Awaitable[list[DigestItem]]]
_COLLECTORS: dict[str, Collector] = {}


def register_collector(name: str, fn: Collector) -> None:
    """Add (or replace) a collector. Idempotent per ``name``."""
    _COLLECTORS[name] = fn


def collector_names() -> list[str]:
    return sorted(_COLLECTORS)


def _assigned_category(due: date | None, created: datetime | None, since: datetime | None, today: date) -> str | None:
    """``issue_overdue`` when late, ``issue_new`` when created since the last digest, else ``None``."""
    if due is not None and due < today:
        return "issue_overdue"
    if created is not None and (since is None or created > since):
        return "issue_new"
    return None


async def _tasks(session: AsyncSession, user_id: uuid.UUID, today: date, since: datetime | None) -> list[DigestItem]:
    from app.modules.tasks.models import Task

    rows = (
        (
            await session.execute(
                select(Task)
                .where(Task.responsible_id == user_id, Task.status.in_(("draft", "open", "in_progress")))
                .limit(500)
            )
        )
        .scalars()
        .all()
    )
    out = []
    for r in rows:
        due = parse_due(r.due_date)
        cat = _assigned_category(due, r.created_at, since, today)
        if cat:
            out.append(
                DigestItem(
                    category=cat,
                    title=r.title,
                    project_id=str(r.project_id),
                    url=f"/tasks?id={r.id}",
                    entity_type="task",
                    entity_id=str(r.id),
                    due=due,
                )
            )
    return out[:LIMIT]


async def _rfis(session: AsyncSession, user_id: uuid.UUID, today: date, since: datetime | None) -> list[DigestItem]:
    from app.modules.rfi.models import RFI

    rows = (
        (await session.execute(select(RFI).where(RFI.assigned_to == user_id, RFI.status == "open").limit(500)))
        .scalars()
        .all()
    )
    out = []
    for r in rows:
        due = parse_due(r.response_due_date)
        cat = _assigned_category(due, r.created_at, since, today)
        if cat:
            out.append(
                DigestItem(
                    category=cat,
                    title=r.subject,
                    ref=r.rfi_number,
                    project_id=str(r.project_id),
                    url=f"/rfi?id={r.id}",
                    entity_type="rfi",
                    entity_id=str(r.id),
                    due=due,
                )
            )
    return out[:LIMIT]


async def _punch(session: AsyncSession, user_id: uuid.UUID, today: date, since: datetime | None) -> list[DigestItem]:
    from app.modules.punchlist.models import PunchItem

    rows = (
        (
            await session.execute(
                select(PunchItem)
                .where(PunchItem.assigned_to == str(user_id), PunchItem.status.notin_(("closed", "verified")))
                .limit(500)
            )
        )
        .scalars()
        .all()
    )
    out = []
    for r in rows:
        due = parse_due(r.due_date)
        cat = _assigned_category(due, r.created_at, since, today)
        if cat:
            out.append(
                DigestItem(
                    category=cat,
                    title=r.title,
                    project_id=str(r.project_id),
                    url=f"/punchlist?id={r.id}",
                    entity_type="punch",
                    entity_id=str(r.id),
                    due=due,
                )
            )
    return out[:LIMIT]


async def _ncrs(session: AsyncSession, user_id: uuid.UUID, today: date, since: datetime | None) -> list[DigestItem]:
    """NCRs the person raised that are open and due within the week or late.

    The NCR record carries no assignee, so the reporter is the one asked to
    follow it up.
    """
    from app.modules.ncr.models import NCR

    horizon = today + timedelta(days=DUE_SOON_DAYS)
    rows = (
        (
            await session.execute(
                select(NCR)
                .where(
                    NCR.created_by == str(user_id),
                    NCR.status.notin_(("closed", "void")),
                    NCR.due_date.is_not(None),
                    NCR.due_date <= horizon,
                )
                .limit(LIMIT)
            )
        )
        .scalars()
        .all()
    )
    return [
        DigestItem(
            category="ncr_due",
            title=r.title,
            ref=r.ncr_number,
            project_id=str(r.project_id),
            url=f"/ncr?id={r.id}",
            entity_type="ncr",
            entity_id=str(r.id),
            due=r.due_date,
        )
        for r in rows
    ]


async def _meeting_actions(
    session: AsyncSession, user_id: uuid.UUID, today: date, since: datetime | None
) -> list[DigestItem]:
    from app.modules.meetings.models import MeetingActionItem

    horizon = today + timedelta(days=DUE_SOON_DAYS)
    rows = (
        (
            await session.execute(
                select(MeetingActionItem)
                .where(MeetingActionItem.owner_id == str(user_id), MeetingActionItem.status == "open")
                .limit(500)
            )
        )
        .scalars()
        .all()
    )
    out = []
    for r in rows:
        due = parse_due(r.due_date)
        if due is None or due > horizon:
            continue
        out.append(
            DigestItem(
                category="meeting_action_due",
                title=(r.description or "")[:200],
                project_id=str(r.project_id),
                url=f"/meetings?id={r.origin_meeting_id}",
                entity_type="meeting_action",
                entity_id=str(r.id),
                due=due,
            )
        )
    return out[:LIMIT]


async def _approvals(
    session: AsyncSession, user_id: uuid.UUID, today: date, since: datetime | None
) -> list[DigestItem]:
    """Pending approvals whose current step is the person's, with how long they wait."""
    from app.modules.approval_routes.models import Instance, Route, Step, StepState

    rows = (
        await session.execute(
            select(Instance, Route, Step)
            .join(Route, Route.id == Instance.route_id)
            .join(Step, (Step.route_id == Instance.route_id) & (Step.ordinal == Instance.current_step_ordinal))
            .where(
                Instance.status == "pending",
                (Instance.current_assignee_user_id == user_id)
                | ((Instance.current_assignee_user_id.is_(None)) & (Step.approver_user_id == user_id)),
            )
            .limit(LIMIT)
        )
    ).all()
    out = []
    for inst, route, step in rows:
        waiting_since = inst.started_at
        last = (
            await session.execute(
                select(StepState.decided_at)
                .where(StepState.instance_id == inst.id, StepState.decided_at.is_not(None))
                .order_by(StepState.decided_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if last is not None and (waiting_since is None or last > waiting_since):
            waiting_since = last
        due = None
        if step.sla_hours and waiting_since is not None:
            due = (waiting_since + timedelta(hours=step.sla_hours)).date()
        out.append(
            DigestItem(
                category="approval_waiting",
                title=f"{route.name} ({inst.target_kind})",
                project_id=str(route.project_id) if route.project_id else None,
                url="/governance?tab=approvals",
                entity_type="approval",
                entity_id=str(inst.id),
                due=due,
                since=waiting_since,
            )
        )
    return out


for _name, _fn in (
    ("tasks", _tasks),
    ("rfi", _rfis),
    ("punchlist", _punch),
    ("ncr", _ncrs),
    ("meeting_actions", _meeting_actions),
    ("approvals", _approvals),
):
    register_collector(_name, _fn)


async def collect_for_user(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    today: date | None = None,
    since: datetime | None = None,
) -> list[DigestItem]:
    """Every collector's items for one person; a failing collector is skipped."""
    today = today or datetime.now(UTC).date()
    out: list[DigestItem] = []
    for name, fn in list(_COLLECTORS.items()):
        try:
            async with session.begin_nested():
                out.extend(await fn(session, user_id, today, since))
        except Exception:
            logger.warning("digest collector %s failed", name, exc_info=True)
    return out
