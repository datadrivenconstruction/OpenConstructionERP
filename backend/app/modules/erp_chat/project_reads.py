# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Which bills, schedule and projects a read tool answers from, for the chat and MCP alike.

A value nobody entered or calculated is returned as ``None``, never as 0 or
``False``: the assistant repeats what it reads as a fact.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


class NotInProjectError(Exception):
    """The bill or schedule named by id is not one of this project's."""


# ── Values ──────────────────────────────────────────────────────────────────


def decimal_text(value: Any) -> str | None:
    """A stored number as a plain decimal string, ``None`` when nothing readable is stored."""
    if value is None or value == "":
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return format(number, "f") if number.is_finite() else None


def number_or_none(value: Any) -> float | None:
    """A stored ratio or score as a number, ``None`` when it is empty or unreadable."""
    text = decimal_text(value)
    return None if text is None else float(text)


def text_or_none(value: Any) -> str | None:
    """A stored text, ``None`` when it is empty."""
    return str(value).strip() or None if value is not None else None


# ── Pages ───────────────────────────────────────────────────────────────────


def int_arg(raw: Any, default: int, lo: int, hi: int) -> int:
    """An integer argument inside its bounds; the default when the model sent something else."""
    try:
        value = int(raw)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(lo, min(value, hi))


def page_info(rows: str, *, offset: int, returned: int, total: int) -> dict[str, Any]:
    """Where a page stands in its list; ``rows`` names the list in ``data`` that the page describes."""
    end = offset + returned
    return {
        "rows": rows,
        "offset": offset,
        "returned": returned,
        "total": total,
        "next_offset": end if returned and end < total else None,
    }


def page_note(page: dict[str, Any]) -> str:
    """One sentence for a result that does not hold every row, empty when it does."""
    if page["returned"] >= page["total"]:
        return ""
    if page["next_offset"] is None:
        return f" This page starts at {page['offset']} and holds {page['returned']} of {page['total']} rows."
    return (
        f" Only part of the {page['total']} rows is shown: call again with offset set to page.next_offset "
        "for more, or narrow the filter."
    )


# ── Bills ───────────────────────────────────────────────────────────────────


@dataclass
class BillSelection:
    """The bills an answer covers and the project's other bills, which it has to name."""

    current: list[Any] = field(default_factory=list)
    others: list[Any] = field(default_factory=list)

    def named_others(self) -> list[dict[str, Any]]:
        return [{"id": str(b.id), "name": b.name, "status": b.status} for b in self.others]


async def select_bills(session: AsyncSession, project_id: uuid.UUID, boq_id: uuid.UUID | None = None) -> BillSelection:
    """The named bill, else the bills that make up the project's estimate; newest first."""
    from app.modules.boq.models import BOQ
    from app.modules.boq.project_bills import governing_boq_ids

    stmt = (
        select(BOQ.id, BOQ.name, BOQ.status)
        .where(BOQ.project_id == project_id)
        .order_by(BOQ.created_at.desc(), BOQ.id.desc())
    )
    bills = list((await session.execute(stmt)).all())
    wanted = {boq_id} if boq_id is not None else set(await governing_boq_ids(session, [project_id]))
    chosen = BillSelection([b for b in bills if b.id in wanted], [b for b in bills if b.id not in wanted])
    if boq_id is not None and not chosen.current:
        raise NotInProjectError("Bill of quantities not found in this project.")
    return chosen


def names(rows: Iterable[Any], limit: int = 10) -> str:
    """Quoted names for a summary line."""
    listed = list(rows)
    return ", ".join(f"'{r.name}'" for r in listed[:limit]) + (" and more" if len(listed) > limit else "")


def others_note(selection: BillSelection) -> str:
    """A sentence naming the bills the answer leaves out."""
    if not selection.others:
        return ""
    return f" Not included: {names(selection.others)}; pass boq_id to read one of them."


async def project_currency(session: AsyncSession, project_id: uuid.UUID) -> str | None:
    """The project's currency code, ``None`` when it has none."""
    from app.modules.projects.models import Project

    return text_or_none(
        (await session.execute(select(Project.currency).where(Project.id == project_id))).scalar_one_or_none()
    )


def currency_label(currency: str | None) -> str:
    """The currency for a summary line, saying so when the project has none."""
    return currency or "(the project has no currency set)"


# ── Schedules ───────────────────────────────────────────────────────────────


@dataclass
class ScheduleSelection:
    """The schedule an answer covers and the project's other schedules."""

    chosen: Any | None = None
    others: list[Any] = field(default_factory=list)

    def named_others(self) -> list[dict[str, Any]]:
        return [{"id": str(s.id), "name": s.name, "status": getattr(s, "status", None)} for s in self.others]


async def select_schedule(
    service: Any, project_id: uuid.UUID, schedule_id: uuid.UUID | None = None
) -> ScheduleSelection:
    """The named schedule, else the newest one that is not archived."""
    if schedule_id is None:
        current, _ = await service.list_schedules_for_project(project_id, limit=50)
        if current:
            return ScheduleSelection(current[0], list(current[1:]))
        archived, _ = await service.list_schedules_for_project(project_id, limit=50, archive_state="archived")
        return ScheduleSelection(None, list(archived))
    every, _ = await service.list_schedules_for_project(project_id, limit=500, archive_state="all")
    chosen = next((s for s in every if s.id == schedule_id), None)
    if chosen is None:
        raise NotInProjectError("Schedule not found in this project.")
    return ScheduleSelection(chosen, [s for s in every if s.id != schedule_id])


def critical_flag(is_critical: Any, total_float: Any) -> bool | None:
    """Whether an activity is critical; ``None`` while no critical path run has covered it."""
    if is_critical:
        return True
    return None if total_float is None else False


def overall_progress(rows: Iterable[tuple[Any, Any]]) -> float | None:
    """Duration-weighted percent complete of (progress, duration) rows, ``None`` without any duration."""
    weight = done = Decimal(0)
    for progress, duration in rows:
        days = Decimal(str(duration or 0))
        if days > 0:
            weight += days
            done += days * Decimal(str(progress or 0))
    return float(round(done / weight, 1)) if weight else None


# ── Projects ────────────────────────────────────────────────────────────────


async def is_admin_user(session: AsyncSession, user_id: str) -> bool:
    """Whether the asking person holds the global admin role."""
    from app.modules.users.repository import UserRepository

    try:
        uid = uuid.UUID(str(user_id))
    except (TypeError, ValueError):
        return False
    user = await UserRepository(session).get_by_id(uid)
    return bool(user and getattr(user, "role", "") == "admin")


async def list_visible_projects(
    session: AsyncSession,
    user_id: str,
    args: dict[str, Any],
    project_ids: Sequence[uuid.UUID] | frozenset[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """The asking person's projects as a page; ``project_ids`` narrows it before the page is cut."""
    from app.config import get_settings
    from app.modules.projects.service import ProjectService

    offset = int_arg(args.get("offset"), 0, 0, 1_000_000)
    limit = int_arg(args.get("limit"), 50, 1, 200)
    query = str(args.get("query") or "").strip()[:200] or None
    projects, total = await ProjectService(session, get_settings()).list_projects(
        owner_id=uuid.UUID(str(user_id)),
        is_admin=await is_admin_user(session, user_id),
        offset=offset,
        limit=limit,
        project_ids=project_ids,
        search=query,
    )
    page = page_info("projects", offset=offset, returned=len(projects), total=total)
    return {
        "renderer": "projects_grid",
        "data": {
            "projects": [
                {
                    "id": str(p.id),
                    "name": p.name,
                    "code": text_or_none(p.project_code),
                    "status": p.status,
                    "region": text_or_none(p.region),
                    "currency": text_or_none(p.currency),
                    "contract_value": decimal_text(p.contract_value),
                }
                for p in projects
            ],
            "total": total,
            "query": query,
            "page": page,
        },
        "summary": f"{total} projects found" + (f" for '{query}'" if query else "") + "." + page_note(page),
    }


# ── Validation reports ──────────────────────────────────────────────────────


async def stored_validation_reports(session: AsyncSession, project_id: uuid.UUID, limit: int) -> dict[str, Any]:
    """The latest stored reports with their age; never starts a run, because a run stores a report."""
    from app.modules.validation.repository import ValidationReportRepository

    repo = ValidationReportRepository(session)
    reports = await repo.list_for_project(project_id, limit=limit)
    if not reports:
        return {
            "renderer": "validation_dashboard",
            "data": {"reports": [], "total": 0, "new_run_started": False},
            "summary": "No validation reports are stored for this project, so whether it passes is unknown. "
            "A person can start a run in the Validation module.",
        }
    now = datetime.now(UTC)

    def age(created: datetime) -> int:
        aware = created if created.tzinfo else created.replace(tzinfo=UTC)
        return max((now - aware).days, 0)

    rows = [
        {
            "id": str(r.id),
            "target_type": r.target_type,
            "target_id": r.target_id,
            "rule_set": r.rule_set,
            "status": r.status,
            "score": text_or_none(r.score),
            "total_rules": r.total_rules,
            "passed_count": r.passed_count,
            "warning_count": r.warning_count,
            "error_count": r.error_count,
            "created_at": r.created_at.isoformat(),
            "age_days": age(r.created_at),
        }
        for r in reports
    ]
    total = await repo.count_for_project(project_id)
    latest = rows[0]
    score = f"score {latest['score']}" if latest["score"] is not None else "no score"
    return {
        "renderer": "validation_dashboard",
        "data": {"reports": rows, "total": total, "new_run_started": False},
        "summary": f"{total} stored validation report(s)"
        + (f", the latest {len(rows)} listed" if total > len(rows) else "")
        + f". Latest: {latest['status']} ({score}), stored {latest['created_at'][:10]}, {latest['age_days']} day(s) "
        "ago. No new run was started; changes made since then are not checked.",
    }


# ── Risk exposure ───────────────────────────────────────────────────────────


async def risk_exposure(session: AsyncSession, project_id: uuid.UUID) -> dict[str, Any] | None:
    """Probability-weighted cost exposure of the register, ``None`` when the project has no risks."""
    from app.modules.risk.service import RiskService

    summary = await RiskService(session).get_summary(project_id)
    if not summary["total_risks"]:
        return None
    return {
        "risks": summary["total_risks"],
        "high_or_critical": summary["high_critical_count"],
        "by_currency": {c or "unknown": decimal_text(v) for c, v in summary["exposure_by_currency"].items() if v}
        or None,
    }
