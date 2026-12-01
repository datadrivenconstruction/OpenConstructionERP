# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Deadline collectors for the issue sources the deadlines sweeper did not read yet.

Registered in ``deadlines.service._COLLECTORS`` so due and overdue issues reach
their owners through the one sweeper (and its nudge limits) instead of a
second loop. Punch items, RFIs, inspections and DLP defects were collected
already; these add NCRs, clash issues, BCF topics and issue-type tasks.
"""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.deadlines.logic import ON_TIME, classify, parse_due
from app.modules.deadlines.schemas import DeadlineItem

_CAP = 500

NCR_TERMINAL = {"closed", "void"}
CLASH_TERMINAL = {"resolved", "ignored", "archived"}
BCF_TERMINAL = {"closed", "done", "completed", "resolved", "fixed"}
TASK_TERMINAL = {"completed", "cancelled"}


def _item(
    *,
    module: str,
    entity_type: str,
    row_id: object,
    project_id: object,
    title: str,
    raw_due: object,
    status: str,
    terminal: set[str],
    owner: object,
    url: str,
    now_date: date,
    approaching_days: int,
    reference: str | None = None,
) -> DeadlineItem | None:
    due = parse_due(raw_due)
    cls, days, sev = classify(due, status.lower(), now_date, terminal, approaching_days)
    if cls == ON_TIME:
        return None
    return DeadlineItem(
        id=f"{module}:{row_id}",
        module=module,
        entity_type=entity_type,
        entity_id=str(row_id),
        project_id=str(project_id),
        title=title,
        reference=reference,
        due_date=due.isoformat() if due else None,
        owner_user_id=str(owner) if owner else None,
        status=status,
        classification=cls,
        days_overdue=days,
        severity=sev,
        action_url=url,
    )


async def collect_ncrs(
    session: AsyncSession, project_ids: list[uuid.UUID] | None, now_date: date, approaching_days: int
) -> list[DeadlineItem]:
    """NCRs past or near their close-out date; the raiser owns the reminder (an NCR has no assignee)."""
    from app.modules.ncr.models import NCR

    stmt = select(NCR).where(NCR.status.not_in(NCR_TERMINAL), NCR.due_date.is_not(None))
    if project_ids is not None:
        stmt = stmt.where(NCR.project_id.in_(project_ids))
    out = []
    for r in (await session.execute(stmt.order_by(NCR.due_date.asc()).limit(_CAP))).scalars():
        item = _item(
            module="ncr",
            entity_type="ncr",
            row_id=r.id,
            project_id=r.project_id,
            title=r.title,
            reference=r.ncr_number,
            raw_due=r.due_date,
            status=r.status,
            terminal=NCR_TERMINAL,
            owner=r.created_by,
            url=f"/ncr?highlight={r.id}",
            now_date=now_date,
            approaching_days=approaching_days,
        )
        if item:
            out.append(item)
    return out


async def collect_clash_issues(
    session: AsyncSession, project_ids: list[uuid.UUID] | None, now_date: date, approaching_days: int
) -> list[DeadlineItem]:
    from app.modules.clash.models import ClashIssue

    stmt = select(ClashIssue).where(ClashIssue.status.not_in(CLASH_TERMINAL), ClashIssue.due_date.is_not(None))
    if project_ids is not None:
        stmt = stmt.where(ClashIssue.project_id.in_(project_ids))
    out = []
    for r in (await session.execute(stmt.order_by(ClashIssue.due_date.asc()).limit(_CAP))).scalars():
        item = _item(
            module="clash",
            entity_type="clash_issue",
            row_id=r.id,
            project_id=r.project_id,
            title=r.server_assigned_id or f"Clash {r.signature_hash[:8]}",
            raw_due=r.due_date,
            status=r.status,
            terminal=CLASH_TERMINAL,
            owner=r.assignee_id,
            url=f"/clash?run={r.last_seen_run_id}",
            now_date=now_date,
            approaching_days=approaching_days,
        )
        if item:
            out.append(item)
    return out


async def collect_bcf_topics(
    session: AsyncSession, project_ids: list[uuid.UUID] | None, now_date: date, approaching_days: int
) -> list[DeadlineItem]:
    from app.modules.bcf.models import BCFTopic

    stmt = select(BCFTopic).where(
        func.lower(BCFTopic.topic_status).not_in(BCF_TERMINAL), BCFTopic.due_date.is_not(None)
    )
    if project_ids is not None:
        stmt = stmt.where(BCFTopic.project_id.in_(project_ids))
    out = []
    for r in (await session.execute(stmt.order_by(BCFTopic.due_date.asc()).limit(_CAP))).scalars():
        owner = r.assigned_to if _is_uuid(r.assigned_to) else None
        item = _item(
            module="bcf",
            entity_type="bcf_topic",
            row_id=r.id,
            project_id=r.project_id,
            title=r.title or f"Topic {str(r.guid)[:8]}",
            raw_due=r.due_date,
            status=r.topic_status or "Open",
            terminal=BCF_TERMINAL,
            owner=owner,
            url=f"/bcf?topic={r.id}",
            now_date=now_date,
            approaching_days=approaching_days,
        )
        if item:
            out.append(item)
    return out


async def collect_issue_tasks(
    session: AsyncSession, project_ids: list[uuid.UUID] | None, now_date: date, approaching_days: int
) -> list[DeadlineItem]:
    """Tasks of an issue type; plain to-dos stay with the tasks module."""
    from app.modules.issues.sources import ISSUE_TASK_TYPES
    from app.modules.tasks.models import Task

    stmt = select(Task).where(
        Task.task_type.in_(ISSUE_TASK_TYPES),
        Task.status.not_in(TASK_TERMINAL),
        Task.due_date.is_not(None),
    )
    if project_ids is not None:
        stmt = stmt.where(Task.project_id.in_(project_ids))
    out = []
    for r in (await session.execute(stmt.order_by(Task.due_date.asc()).limit(_CAP))).scalars():
        item = _item(
            module="issue_tasks",
            entity_type="task",
            row_id=r.id,
            project_id=r.project_id,
            # A private task's title is not shown to anyone but its owner.
            title="" if r.is_private else r.title,
            raw_due=r.due_date,
            status=r.status,
            terminal=TASK_TERMINAL,
            owner=r.responsible_id or r.created_by,
            url=f"/tasks?id={r.id}",
            now_date=now_date,
            approaching_days=approaching_days,
        )
        if item:
            out.append(item)
    return out


def _is_uuid(value: object) -> bool:
    try:
        uuid.UUID(str(value))
    except (TypeError, ValueError):
        return False
    return True
