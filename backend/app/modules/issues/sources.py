# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue sources: one collector per issue-owning module, normalised to :class:`IssueRow`.

The bucket and priority maps mirror ``frontend/src/features/issues/issueSources.ts``
so the hub shows the same counts whether it reads this endpoint or a module
directly. Each collector imports its model inside the function: a module that
is not installed simply contributes nothing (the aggregator wraps every call
and rolls back on failure, like the deadlines collectors).

Adding a source: write a collector, append an :class:`IssueSource` to
:data:`ISSUE_SOURCES`, and add the matching key to ``IssueSource`` in
``issueSources.ts`` so the hub can label it.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

#: Rows read per source and request. Ordered newest first, so a very large
#: register degrades by dropping its oldest rows, and the response says so.
PER_SOURCE_CAP = 2000

BUCKETS: tuple[str, ...] = ("open", "in_progress", "resolved", "closed")
PRIORITIES: tuple[str, ...] = ("critical", "high", "medium", "low", "none")
PRIORITY_RANK: dict[str, int] = {"critical": 4, "high": 3, "medium": 2, "low": 1, "none": 0}


@dataclass
class IssueRow:
    """One issue of any source, in the register's shape."""

    source: str
    raw_id: str
    project_id: str
    title: str
    status: str
    raw_status: str
    priority: str = "none"
    reference: str | None = None
    assignee: str | None = None
    raised_by: str | None = None
    due_date: date | None = None
    created_at: datetime | None = None
    closed_at: datetime | None = None
    document_id: str | None = None
    file_version_id: str | None = None
    location: str | None = None
    deep_link: str = "/issues"
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return f"{self.source}:{self.raw_id}"


@dataclass(frozen=True)
class SourceContext:
    """Filters every collector pushes into its SQL."""

    project_id: uuid.UUID
    include_closed: bool = False
    document_id: str | None = None
    user_id: str | None = None
    cap: int = PER_SOURCE_CAP


Collector = Callable[[AsyncSession, SourceContext], Awaitable[list[IssueRow]]]


@dataclass(frozen=True)
class IssueSource:
    key: str
    module: str
    permission: str
    collect: Collector


# ── value helpers ────────────────────────────────────────────────────────────


def _s(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _first_line(value: object, limit: int = 200) -> str | None:
    text = _s(value)
    if not text:
        return None
    return text.split("\n", 1)[0][:limit]


def to_date(value: object) -> date | None:
    """Any stored due value (date, datetime, ISO string) as a calendar date."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def to_datetime(value: object) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def normalize_priority(value: object) -> str:
    s = (_s(value) or "").lower()
    if s in ("critical", "blocker"):
        return "critical"
    if s in ("high", "major", "urgent"):
        return "high"
    if s in ("medium", "normal"):
        return "medium"
    if s in ("low", "minor"):
        return "low"
    return "none"


def _closed_at(bucket: str, *candidates: object) -> datetime | None:
    if bucket != "closed":
        return None
    for c in candidates:
        dt = to_datetime(c)
        if dt is not None:
            return dt
    return None


def _status_filter(column: Any, open_statuses: set[str], ctx: SourceContext) -> Any | None:
    return None if ctx.include_closed else column.in_(open_statuses)


async def _rows(session: AsyncSession, stmt: Any) -> list[Any]:
    return list((await session.execute(stmt)).scalars().all())


# ── collectors ───────────────────────────────────────────────────────────────

_PUNCH = {"open": "open", "in_progress": "in_progress", "resolved": "resolved"}


async def collect_punch(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    from app.modules.punchlist.models import PunchItem

    stmt = select(PunchItem).where(PunchItem.project_id == ctx.project_id)
    if (cond := _status_filter(PunchItem.status, set(_PUNCH), ctx)) is not None:
        stmt = stmt.where(cond)
    if ctx.document_id:
        stmt = stmt.where(PunchItem.document_id == ctx.document_id)
    out = []
    for p in await _rows(session, stmt.order_by(PunchItem.created_at.desc()).limit(ctx.cap)):
        bucket = _PUNCH.get(p.status, "closed")
        out.append(
            IssueRow(
                source="punch",
                raw_id=str(p.id),
                project_id=str(p.project_id),
                title=_s(p.title) or "Punch item",
                status=bucket,
                raw_status=p.status,
                priority=normalize_priority(p.priority),
                assignee=_s(p.assigned_to),
                raised_by=_s(p.created_by),
                due_date=to_date(p.due_date),
                created_at=to_datetime(p.created_at),
                closed_at=_closed_at(bucket, p.verified_at, p.resolved_at, p.updated_at),
                document_id=_s(p.document_id),
                file_version_id=_s(getattr(p, "file_version_id", None)),
                location=_s(p.area) or _s(p.asset_label),
                deep_link=f"/punchlist?highlight={p.id}",
            )
        )
    return out


_NCR = {
    "identified": "open",
    "under_review": "in_progress",
    "corrective_action": "in_progress",
    "verification": "resolved",
}
_NCR_PRIORITY = {"critical": "critical", "major": "high", "minor": "medium", "observation": "low"}


async def collect_ncr(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    from app.modules.ncr.models import NCR

    stmt = select(NCR).where(NCR.project_id == ctx.project_id)
    if (cond := _status_filter(NCR.status, set(_NCR), ctx)) is not None:
        stmt = stmt.where(cond)
    if ctx.document_id:
        stmt = stmt.where(NCR.document_id == ctx.document_id)
    out = []
    for n in await _rows(session, stmt.order_by(NCR.created_at.desc()).limit(ctx.cap)):
        bucket = _NCR.get(n.status, "closed")
        out.append(
            IssueRow(
                source="ncr",
                raw_id=str(n.id),
                project_id=str(n.project_id),
                title=_s(n.title) or f"NCR-{n.ncr_number}",
                reference=_s(n.ncr_number),
                status=bucket,
                raw_status=n.status,
                priority=_NCR_PRIORITY.get(n.severity, "medium"),
                raised_by=_s(n.created_by),
                due_date=to_date(n.due_date),
                created_at=to_datetime(n.created_at),
                closed_at=_closed_at(bucket, n.verified_at, n.updated_at),
                document_id=_s(getattr(n, "document_id", None)),
                file_version_id=_s(getattr(n, "file_version_id", None)),
                location=_s(n.location_description),
                deep_link=f"/ncr?highlight={n.id}",
            )
        )
    return out


_RFI = {"draft": "open", "open": "open", "answered": "resolved"}


async def collect_rfi(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    from app.modules.rfi.models import RFI

    stmt = select(RFI).where(RFI.project_id == ctx.project_id)
    if (cond := _status_filter(RFI.status, set(_RFI), ctx)) is not None:
        stmt = stmt.where(cond)
    if ctx.document_id:
        stmt = stmt.where(RFI.document_id == ctx.document_id)
    out = []
    for r in await _rows(session, stmt.order_by(RFI.created_at.desc()).limit(ctx.cap)):
        bucket = _RFI.get(r.status, "closed")
        out.append(
            IssueRow(
                source="rfi",
                raw_id=str(r.id),
                project_id=str(r.project_id),
                title=_s(r.subject) or _s(r.rfi_number) or "RFI",
                reference=_s(r.rfi_number),
                status=bucket,
                raw_status=r.status,
                priority=normalize_priority(r.priority),
                assignee=_s(r.ball_in_court) if _is_uuid(r.ball_in_court) else _s(r.assigned_to),
                raised_by=_s(r.raised_by),
                due_date=to_date(r.response_due_date) or to_date(r.date_required),
                created_at=to_datetime(r.created_at),
                closed_at=_closed_at(bucket, r.responded_at, r.updated_at),
                document_id=_s(getattr(r, "document_id", None)),
                file_version_id=_s(getattr(r, "file_version_id", None)),
                deep_link=f"/rfi/{r.id}",
            )
        )
    return out


def _is_uuid(value: object) -> bool:
    try:
        uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return False
    return True


def _is_markup_issue(m: Any) -> bool:
    return bool(m.assignee_id or m.type == "cloud" or _s(m.label) or _s(m.text))


async def collect_markup(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    from app.modules.markups.models import Markup

    stmt = select(Markup).where(Markup.project_id == ctx.project_id)
    if not ctx.include_closed:
        stmt = stmt.where(Markup.status == "active")
    if ctx.document_id:
        stmt = stmt.where(Markup.document_id == ctx.document_id)
    out = []
    for m in await _rows(session, stmt.order_by(Markup.created_at.desc()).limit(ctx.cap)):
        if not _is_markup_issue(m):
            continue
        bucket = "open" if m.status == "active" else "closed"
        link = f"/markups?openDoc={m.document_id}&page={m.page}" if m.document_id else "/markups"
        out.append(
            IssueRow(
                source="markup",
                raw_id=str(m.id),
                project_id=str(m.project_id),
                title=_s(m.label) or _first_line(m.text) or f"{(m.type or 'markup').capitalize()} call-out",
                status=bucket,
                raw_status=m.status,
                assignee=_s(m.assignee_id),
                raised_by=_s(m.author_id) or _s(m.created_by),
                created_at=to_datetime(m.created_at),
                closed_at=_closed_at(bucket, m.updated_at),
                document_id=_s(m.document_id),
                file_version_id=_s(m.file_version_id),
                location=f"p. {m.page}" if m.page else None,
                deep_link=link,
            )
        )
    return out


_CLASH = {"new": "open", "persisted": "open", "active": "open", "reviewed": "in_progress"}


async def collect_clash(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    from app.modules.clash.models import ClashIssue

    if ctx.document_id:
        return []
    stmt = select(ClashIssue).where(ClashIssue.project_id == ctx.project_id)
    if (cond := _status_filter(ClashIssue.status, set(_CLASH), ctx)) is not None:
        stmt = stmt.where(cond)
    out = []
    for c in await _rows(session, stmt.order_by(ClashIssue.created_at.desc()).limit(ctx.cap)):
        bucket = _CLASH.get(c.status, "closed")
        tags = c.tags if isinstance(c.tags, list) else []
        out.append(
            IssueRow(
                source="clash",
                raw_id=str(c.id),
                project_id=str(c.project_id),
                title=_s(c.server_assigned_id) or (_s(tags[0]) if tags else None) or f"Clash {c.signature_hash[:8]}",
                reference=_s(c.server_assigned_id),
                status=bucket,
                raw_status=c.status,
                priority=normalize_priority(c.priority),
                assignee=_s(c.assignee_id),
                due_date=to_date(c.due_date),
                created_at=to_datetime(c.created_at),
                closed_at=_closed_at(bucket, c.updated_at),
                deep_link=f"/clash?run={c.last_seen_run_id}",
            )
        )
    return out


_BCF_CLOSED = {"closed", "done", "completed"}


def _bcf_bucket(raw: str) -> str:
    s = raw.strip().lower()
    if s in _BCF_CLOSED:
        return "closed"
    if s in ("resolved", "fixed"):
        return "resolved"
    if s in ("assigned", "in progress", "in_progress", "inprogress"):
        return "in_progress"
    return "open"


async def collect_bcf(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    from sqlalchemy import func

    from app.modules.bcf.models import BCFTopic

    if ctx.document_id:
        return []
    stmt = select(BCFTopic).where(BCFTopic.project_id == ctx.project_id)
    if not ctx.include_closed:
        stmt = stmt.where(func.lower(BCFTopic.topic_status).not_in(_BCF_CLOSED))
    out = []
    for t in await _rows(session, stmt.order_by(BCFTopic.created_at.desc()).limit(ctx.cap)):
        bucket = _bcf_bucket(t.topic_status or "")
        out.append(
            IssueRow(
                source="bcf",
                raw_id=str(t.id),
                project_id=str(t.project_id),
                title=_s(t.title) or f"Topic {str(t.guid)[:8]}",
                reference=_s(t.topic_index),
                status=bucket,
                raw_status=t.topic_status or "open",
                priority=normalize_priority(t.priority),
                assignee=_s(t.assigned_to),
                raised_by=_s(t.created_by) or _s(t.creation_author),
                due_date=to_date(t.due_date),
                created_at=to_datetime(t.creation_date) or to_datetime(t.created_at),
                closed_at=_closed_at(bucket, t.modified_date, t.updated_at),
                deep_link=f"/bcf?topic={t.id}",
            )
        )
    return out


_NEIGHBOUR = {"received": "open", "acknowledged": "in_progress", "action_taken": "resolved"}


async def collect_neighbour(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    from app.modules.site_logistics.models import NeighbourIssue

    if ctx.document_id:
        return []
    stmt = select(NeighbourIssue).where(NeighbourIssue.project_id == ctx.project_id)
    if (cond := _status_filter(NeighbourIssue.state, set(_NEIGHBOUR), ctx)) is not None:
        stmt = stmt.where(cond)
    out = []
    for n in await _rows(session, stmt.order_by(NeighbourIssue.created_at.desc()).limit(ctx.cap)):
        bucket = _NEIGHBOUR.get(n.state, "closed")
        loc = n.location if isinstance(n.location, dict) else {}
        out.append(
            IssueRow(
                source="neighbour",
                raw_id=str(n.id),
                project_id=str(n.project_id),
                title=_first_line(n.description) or f"Neighbour complaint: {n.kind}",
                status=bucket,
                raw_status=n.state,
                priority="high" if n.overdue_notified_on else "medium",
                assignee=_s(n.owner_user_id),
                due_date=to_date(n.response_due) if n.state == "received" else None,
                created_at=to_datetime(n.created_at) or to_datetime(n.reported_on),
                closed_at=_closed_at(bucket, n.updated_at),
                location=_s(loc.get("label") or loc.get("address")),
                deep_link=f"/site-logistics?neighbourIssue={n.id}",
            )
        )
    return out


async def collect_inspection(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    """A failed or partly passed inspection is an issue until a follow-up NCR names it."""
    from sqlalchemy import or_

    from app.modules.inspections.models import QualityInspection

    if ctx.document_id:
        return []
    stmt = (
        select(QualityInspection)
        .where(
            QualityInspection.project_id == ctx.project_id,
            or_(QualityInspection.status == "failed", QualityInspection.result.in_(("fail", "partial"))),
        )
        .order_by(QualityInspection.created_at.desc())
        .limit(ctx.cap)
    )
    rows = await _rows(session, stmt)
    followed: set[str] = set()
    if rows:
        try:
            from app.modules.ncr.models import NCR

            ids = [str(r.id) for r in rows]
            res = await session.execute(
                select(NCR.linked_inspection_id).where(
                    NCR.project_id == ctx.project_id, NCR.linked_inspection_id.in_(ids)
                )
            )
            followed = {str(x) for x in res.scalars().all() if x}
        except Exception:  # noqa: BLE001 - NCR module optional
            followed = set()
    out = []
    for r in rows:
        bucket = "closed" if str(r.id) in followed or r.status == "cancelled" else "open"
        if bucket == "closed" and not ctx.include_closed:
            continue
        out.append(
            IssueRow(
                source="inspection",
                raw_id=str(r.id),
                project_id=str(r.project_id),
                title=_s(r.title) or _s(r.inspection_number) or "Inspection",
                reference=_s(r.inspection_number),
                status=bucket,
                raw_status=r.result or r.status,
                priority="high" if r.result == "fail" or r.status == "failed" else "medium",
                assignee=_s(r.inspector_id),
                raised_by=_s(r.created_by),
                created_at=to_datetime(r.created_at),
                closed_at=_closed_at(bucket, r.updated_at),
                location=_s(r.location),
                deep_link=f"/inspections?highlight={r.id}",
            )
        )
    return out


_SUPERVISION = {"open": "open", "refused_motivated": "in_progress", "addressed": "resolved"}


async def collect_supervision(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    """Supervision remarks other than plain conformance records."""
    from app.modules.site_supervision.models import SupervisionEntry

    if ctx.document_id:
        return []
    stmt = select(SupervisionEntry).where(
        SupervisionEntry.project_id == ctx.project_id, SupervisionEntry.category != "conformance"
    )
    if (cond := _status_filter(SupervisionEntry.status, set(_SUPERVISION), ctx)) is not None:
        stmt = stmt.where(cond)
    out = []
    for e in await _rows(session, stmt.order_by(SupervisionEntry.created_at.desc()).limit(ctx.cap)):
        bucket = _SUPERVISION.get(e.status, "closed")
        fields = e.structured_fields if isinstance(e.structured_fields, dict) else {}
        out.append(
            IssueRow(
                source="supervision",
                raw_id=str(e.id),
                project_id=str(e.project_id),
                title=_first_line(e.observation) or f"Remark {e.ordinal}",
                reference=_s(e.ordinal),
                status=bucket,
                raw_status=e.status,
                priority="high" if e.category in ("deviation", "motivated_refusal") else "medium",
                raised_by=_s(e.created_by),
                due_date=to_date(fields.get("due_date")),
                created_at=to_datetime(e.created_at),
                closed_at=_closed_at(bucket, e.resolved_at, e.updated_at),
                location=_s(fields.get("location")),
                deep_link=f"/site-supervision?visit={e.visit_id}",
            )
        )
    return out


#: Task types that are issues rather than plain to-dos.
ISSUE_TASK_TYPES: frozenset[str] = frozenset({"topic", "issue"})
_TASK = {"draft": "open", "open": "open", "in_progress": "in_progress"}
_TASK_PRIORITY = {"urgent": "critical", "high": "high", "normal": "medium", "low": "low"}


async def collect_task(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    from sqlalchemy import or_

    from app.modules.tasks.models import Task

    if ctx.document_id:
        return []
    stmt = select(Task).where(Task.project_id == ctx.project_id, Task.task_type.in_(ISSUE_TASK_TYPES))
    # A private task is visible to its creator and its responsible person only.
    if ctx.user_id:
        stmt = stmt.where(
            or_(Task.is_private.is_(False), Task.created_by == ctx.user_id, Task.responsible_id == ctx.user_id)
        )
    else:
        stmt = stmt.where(Task.is_private.is_(False))
    if (cond := _status_filter(Task.status, set(_TASK), ctx)) is not None:
        stmt = stmt.where(cond)
    out = []
    for t in await _rows(session, stmt.order_by(Task.created_at.desc()).limit(ctx.cap)):
        bucket = _TASK.get(t.status, "closed")
        out.append(
            IssueRow(
                source="task",
                raw_id=str(t.id),
                project_id=str(t.project_id),
                title=_s(t.title) or "Task",
                status=bucket,
                raw_status=t.status,
                priority=_TASK_PRIORITY.get(t.priority, "none"),
                assignee=_s(t.responsible_id),
                raised_by=_s(t.created_by),
                due_date=to_date(t.due_date),
                created_at=to_datetime(t.created_at),
                closed_at=_closed_at(bucket, t.updated_at),
                deep_link=f"/tasks?id={t.id}",
            )
        )
    return out


_DEFECT = {"open": "open", "rectifying": "in_progress", "rectified": "resolved"}
_DEFECT_PRIORITY = {"critical": "critical", "major": "high", "minor": "medium"}


async def collect_defect(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    """Defects-liability defects not already carried by a punch item or an NCR."""
    from app.modules.defects_liability.models import DlpDefect

    if ctx.document_id:
        return []
    stmt = select(DlpDefect).where(
        DlpDefect.project_id == ctx.project_id, DlpDefect.punchlist_id.is_(None), DlpDefect.ncr_id.is_(None)
    )
    if (cond := _status_filter(DlpDefect.status, set(_DEFECT), ctx)) is not None:
        stmt = stmt.where(cond)
    out = []
    for d in await _rows(session, stmt.order_by(DlpDefect.created_at.desc()).limit(ctx.cap)):
        bucket = _DEFECT.get(d.status, "closed")
        out.append(
            IssueRow(
                source="defect",
                raw_id=str(d.id),
                project_id=str(d.project_id),
                title=_first_line(d.description) or _s(d.reference) or "Defect",
                reference=_s(d.reference),
                status=bucket,
                raw_status=d.status,
                priority=_DEFECT_PRIORITY.get(d.severity or "", "medium"),
                assignee=_s(d.responsible_party),
                raised_by=_s(d.created_by),
                due_date=to_date(d.due_date),
                created_at=to_datetime(d.raised_date) or to_datetime(d.created_at),
                closed_at=_closed_at(bucket, d.rectified_date, d.updated_at),
                deep_link=f"/defects-liability?highlight={d.id}",
            )
        )
    return out


async def collect_commissioning(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    from app.modules.commissioning.models import CxIssue, CxSystem

    if ctx.document_id:
        return []
    stmt = (
        select(CxIssue, CxSystem.name)
        .join(CxSystem, CxSystem.id == CxIssue.system_id)
        .where(CxSystem.project_id == ctx.project_id)
    )
    if not ctx.include_closed:
        stmt = stmt.where(CxIssue.status == "open")
    out = []
    rows = (await session.execute(stmt.order_by(CxIssue.created_at.desc()).limit(ctx.cap))).all()
    for issue, system_name in rows:
        bucket = "open" if issue.status == "open" else "closed"
        out.append(
            IssueRow(
                source="commissioning",
                raw_id=str(issue.id),
                project_id=str(ctx.project_id),
                title=_first_line(issue.description) or "Commissioning issue",
                status=bucket,
                raw_status=issue.status,
                priority=normalize_priority(issue.severity),
                raised_by=_s(issue.raised_by),
                created_at=to_datetime(issue.created_at),
                closed_at=_closed_at(bucket, issue.closed_at, issue.updated_at),
                location=_s(system_name),
                deep_link=f"/commissioning?system={issue.system_id}",
            )
        )
    return out


_OPENING = {
    "draft": "open",
    "rejected": "open",
    "submitted": "in_progress",
    "under_review": "in_progress",
    # approved openings still have to be built and checked on site
    "approved": "resolved",
    "approved_with_changes": "resolved",
    "built": "resolved",
}


async def collect_opening(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    """Opening and penetration requests until verified on site or withdrawn."""
    from app.modules.openings.models import OpeningRequest

    stmt = select(OpeningRequest).where(OpeningRequest.project_id == ctx.project_id)
    if (cond := _status_filter(OpeningRequest.status, set(_OPENING), ctx)) is not None:
        stmt = stmt.where(cond)
    if ctx.document_id:
        stmt = stmt.where(OpeningRequest.document_id == ctx.document_id)
    out = []
    for o in await _rows(session, stmt.order_by(OpeningRequest.created_at.desc()).limit(ctx.cap)):
        bucket = _OPENING.get(o.status, "closed")
        place = [x for x in (_s(o.level), _s(o.host_element_name)) if x]
        out.append(
            IssueRow(
                source="opening",
                raw_id=str(o.id),
                project_id=str(o.project_id),
                title=_s(o.title) or _s(o.number) or "Opening request",
                reference=_s(o.number),
                status=bucket,
                raw_status=o.status,
                priority="high" if o.firestop_required or _s(o.fire_rating_required) else "medium",
                assignee=_s(o.reviewer_id),
                raised_by=_s(o.created_by),
                due_date=to_date(o.due_date),
                created_at=to_datetime(o.created_at),
                closed_at=_closed_at(bucket, o.verified_at, o.decided_at, o.updated_at),
                document_id=_s(o.document_id),
                location=" / ".join(place) or None,
                deep_link=f"/openings/{o.id}",
            )
        )
    return out


#: A draft notice has not been issued to anyone yet, so it is not an issue.
_NOTICE = {"issued": "open", "escalated": "in_progress", "responded": "in_progress"}
_NOTICE_CLOSED = ("closed", "withdrawn")


async def collect_site_notice(session: AsyncSession, ctx: SourceContext) -> list[IssueRow]:
    """Issued site instructions and notices until closed or withdrawn."""
    from app.modules.site_notices.models import SiteNotice, SiteNoticeRemark

    stmt = select(SiteNotice).where(SiteNotice.project_id == ctx.project_id)
    wanted = set(_NOTICE) | (set(_NOTICE_CLOSED) if ctx.include_closed else set())
    stmt = stmt.where(SiteNotice.status.in_(wanted))
    if ctx.document_id:
        if not _is_uuid(ctx.document_id):
            return []
        stmt = stmt.where(SiteNotice.document_id == uuid.UUID(ctx.document_id))
    notices = await _rows(session, stmt.order_by(SiteNotice.created_at.desc()).limit(ctx.cap))
    places: dict[uuid.UUID, str] = {}
    if notices:
        res = await session.execute(
            select(SiteNoticeRemark.notice_id, SiteNoticeRemark.location)
            .where(SiteNoticeRemark.notice_id.in_([n.id for n in notices]), SiteNoticeRemark.location != "")
            .order_by(SiteNoticeRemark.ordinal)
        )
        for notice_id, location in res.all():
            places.setdefault(notice_id, location)
    out = []
    for n in notices:
        bucket = _NOTICE.get(n.status, "closed")
        users = n.recipient_user_ids if isinstance(n.recipient_user_ids, list) else []
        out.append(
            IssueRow(
                source="site_notice",
                raw_id=str(n.id),
                project_id=str(n.project_id),
                title=_s(n.subject) or _s(n.notice_number) or "Site notice",
                reference=_s(n.notice_number),
                status=bucket,
                raw_status=n.status,
                priority="critical"
                if n.kind == "stop_work_order"
                else "high"
                if n.status == "escalated" or (n.response_due_date and n.response_due_date < date.today())
                else "medium",
                assignee=_s(users[0]) if users else None,
                raised_by=_s(n.issued_by) or _s(n.created_by),
                due_date=to_date(n.response_due_date),
                created_at=to_datetime(n.issued_at) or to_datetime(n.created_at),
                closed_at=_closed_at(bucket, n.closed_at, n.updated_at),
                document_id=_s(n.document_id),
                location=_s(places.get(n.id)),
                deep_link=f"/site-notices/{n.id}",
                extra={"kind": n.kind},
            )
        )
    return out


#: The closed list of sources the register unions, in display order.
ISSUE_SOURCES: tuple[IssueSource, ...] = (
    IssueSource("punch", "oe_punchlist", "punchlist.read", collect_punch),
    IssueSource("ncr", "oe_ncr", "ncr.read", collect_ncr),
    IssueSource("rfi", "oe_rfi", "rfi.read", collect_rfi),
    IssueSource("clash", "oe_clash", "clash.read", collect_clash),
    IssueSource("bcf", "oe_bcf", "bcf.read", collect_bcf),
    IssueSource("inspection", "oe_inspections", "inspections.read", collect_inspection),
    IssueSource("supervision", "oe_site_supervision", "site_supervision.read", collect_supervision),
    IssueSource("task", "oe_tasks", "tasks.read", collect_task),
    IssueSource("defect", "oe_defects_liability", "defects_liability.read", collect_defect),
    IssueSource("commissioning", "oe_commissioning", "commissioning.read", collect_commissioning),
    IssueSource("neighbour", "oe_site_logistics", "site_logistics.read", collect_neighbour),
    IssueSource("markup", "oe_markups", "markups.read", collect_markup),
    IssueSource("opening", "oe_openings", "openings.read", collect_opening),
    IssueSource("site_notice", "oe_site_notices", "site_notices.read", collect_site_notice),
)

SOURCE_KEYS: tuple[str, ...] = tuple(s.key for s in ISSUE_SOURCES)
