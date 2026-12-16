# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The project data a rule can watch, flattened to plain records with typed fields.

Each source names the permission needed to read it; the engine checks that permission for the
rule's owner on every run, so a rule never sees a row its owner could not open in the app. Derived
fields (days overdue, overrun %) are computed here from the stored values and ``today`` so the
conditions stay simple comparisons.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

FIELD_TYPES = ("text", "number", "date", "bool")
MAX_RECORDS = 5000


@dataclass(frozen=True, slots=True)
class FieldDef:
    key: str
    label: str
    type: str  # text | number | date | bool
    options: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"key": self.key, "label": self.label, "type": self.type}
        if self.options:
            out["options"] = list(self.options)
        return out


Fetch = Callable[[AsyncSession, uuid.UUID, date], Awaitable[list[dict[str, Any]]]]


@dataclass(frozen=True, slots=True)
class Source:
    key: str
    label: str
    entity_type: str
    read_permission: str
    module: str
    fields: tuple[FieldDef, ...]
    fetch: Fetch
    events: tuple[str, ...] = field(default_factory=tuple)

    def field(self, key: str) -> FieldDef | None:
        return next((f for f in self.fields if f.key == key), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "entity_type": self.entity_type,
            "read_permission": self.read_permission,
            "fields": [f.to_dict() for f in self.fields],
            "events": list(self.events),
        }


# ── value helpers ───────────────────────────────────────────────────────────


def to_number(value: Any) -> float | None:
    """Stored numbers arrive as Decimal, str or None; anything unparsable is None, not 0."""
    if value is None or value == "":
        return None
    try:
        return float(Decimal(str(value).replace(",", "").strip()))
    except (InvalidOperation, ValueError):
        return None


def to_date(value: Any) -> date | None:
    """ISO date or datetime strings (the domain stores both) to a date."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _changed_at(row: Any) -> str | None:
    stamp = getattr(row, "updated_at", None) or getattr(row, "created_at", None)
    return stamp.isoformat() if isinstance(stamp, datetime) else None


def _days_between(later: date | None, earlier: date | None) -> int | None:
    if later is None or earlier is None:
        return None
    return (later - earlier).days


# ── sources ─────────────────────────────────────────────────────────────────


async def _boq_lines(session: AsyncSession, project_id: uuid.UUID, today: date) -> list[dict[str, Any]]:
    from app.modules.boq.models import BOQ, Position

    rows = (
        await session.execute(
            select(Position, BOQ.name)
            .join(BOQ, BOQ.id == Position.boq_id)
            .where(BOQ.project_id == project_id)
            .order_by(BOQ.name, Position.sort_order)
            .limit(MAX_RECORDS)
        )
    ).all()
    parents = {r[0].parent_id for r in rows if r[0].parent_id is not None}
    out = []
    for pos, boq_name in rows:
        quantity = to_number(pos.quantity)
        rate = to_number(pos.unit_rate)
        is_section = pos.id in parents or not (pos.unit or "").strip()
        out.append(
            {
                "id": str(pos.id),
                "label": f"{pos.ordinal} {(pos.description or '').strip()[:80]}".strip(),
                "link": f"/boq/{pos.boq_id}?position={pos.id}",
                "changed_at": _changed_at(pos),
                "boq_id": str(pos.boq_id),
                "boq_name": boq_name,
                "ordinal": pos.ordinal,
                "description": pos.description or "",
                "unit": pos.unit or "",
                "quantity": quantity,
                "unit_rate": rate,
                "total": to_number(pos.total),
                "is_section": is_section,
                "is_priced": bool(rate) and rate > 0,
            }
        )
    return out


async def _rfis(session: AsyncSession, project_id: uuid.UUID, today: date) -> list[dict[str, Any]]:
    from app.modules.rfi.models import RFI

    rows = (await session.execute(select(RFI).where(RFI.project_id == project_id).limit(MAX_RECORDS))).scalars().all()
    out = []
    for rfi in rows:
        due = to_date(rfi.response_due_date) or to_date(rfi.date_required)
        overdue = _days_between(today, due)
        out.append(
            {
                "id": str(rfi.id),
                "label": f"{rfi.rfi_number} {rfi.subject}"[:120],
                "link": f"/rfi?open={rfi.id}",
                "changed_at": _changed_at(rfi),
                "rfi_number": rfi.rfi_number,
                "subject": rfi.subject,
                "status": rfi.status,
                "response_due_date": due.isoformat() if due else None,
                "days_overdue": overdue if overdue is not None and overdue > 0 else 0,
                "cost_impact": bool(rfi.cost_impact),
                "schedule_impact": bool(rfi.schedule_impact),
                "is_open": rfi.status not in ("closed", "answered", "responded", "void", "cancelled"),
            }
        )
    return out


async def _budget_lines(session: AsyncSession, project_id: uuid.UUID, today: date) -> list[dict[str, Any]]:
    from app.modules.finance.models import ProjectBudget

    rows = (
        (await session.execute(select(ProjectBudget).where(ProjectBudget.project_id == project_id).limit(MAX_RECORDS)))
        .scalars()
        .all()
    )
    out = []
    for line in rows:
        budget = to_number(line.revised_budget) or to_number(line.original_budget) or 0.0
        forecast = to_number(line.forecast_final) or 0.0
        actual = to_number(line.actual) or 0.0
        committed = to_number(line.committed) or 0.0
        exposure = max(forecast, actual, committed)
        overrun = exposure - budget
        out.append(
            {
                "id": str(line.id),
                "label": (line.category or "Budget line")[:120],
                "link": f"/finance?project={project_id}&budget={line.id}",
                "changed_at": _changed_at(line),
                "category": line.category or "",
                "currency": line.currency_code or "",
                "budget": round(budget, 2),
                "committed": round(committed, 2),
                "actual": round(actual, 2),
                "forecast_final": round(forecast, 2),
                "overrun_amount": round(overrun, 2),
                "overrun_pct": round(overrun / budget * 100, 2) if budget > 0 else None,
            }
        )
    return out


async def _submittals(session: AsyncSession, project_id: uuid.UUID, today: date) -> list[dict[str, Any]]:
    from app.modules.submittals.models import Submittal

    rows = (
        (await session.execute(select(Submittal).where(Submittal.project_id == project_id).limit(MAX_RECORDS)))
        .scalars()
        .all()
    )
    out = []
    for sub in rows:
        required = to_date(sub.date_required)
        submitted = to_date(sub.date_submitted)
        until = _days_between(required, today)
        out.append(
            {
                "id": str(sub.id),
                "label": f"{sub.submittal_number} {sub.title}"[:120],
                "link": f"/submittals?open={sub.id}",
                "changed_at": _changed_at(sub),
                "submittal_number": sub.submittal_number,
                "title": sub.title,
                "spec_section": sub.spec_section or "",
                "status": sub.status,
                "date_required": required.isoformat() if required else None,
                "days_until_required": until,
                "is_submitted": submitted is not None
                or sub.status not in ("draft", "open", "pending", "not_submitted"),
            }
        )
    return out


async def _change_orders(session: AsyncSession, project_id: uuid.UUID, today: date) -> list[dict[str, Any]]:
    from app.modules.changeorders.models import ChangeOrder
    from app.modules.finance.models import ProjectBudget

    rows = (
        (await session.execute(select(ChangeOrder).where(ChangeOrder.project_id == project_id).limit(MAX_RECORDS)))
        .scalars()
        .all()
    )
    budgets = (
        (await session.execute(select(ProjectBudget).where(ProjectBudget.project_id == project_id))).scalars().all()
    )
    total_budget = sum((to_number(b.revised_budget) or to_number(b.original_budget) or 0.0) for b in budgets)
    out = []
    for co in rows:
        cost = to_number(co.approved_amount) if co.approved_amount is not None else to_number(co.cost_impact)
        cost = cost or 0.0
        out.append(
            {
                "id": str(co.id),
                "label": f"{co.code} {co.title}"[:120],
                "link": f"/changeorders?open={co.id}",
                "changed_at": _changed_at(co),
                "code": co.code,
                "title": co.title,
                "status": co.status,
                "currency": co.currency or "",
                "cost_impact": round(cost, 2),
                "cost_impact_abs": round(abs(cost), 2),
                "schedule_impact_days": int(
                    co.approved_time_days or co.time_impact_days or co.schedule_impact_days or 0
                ),
                "pct_of_budget": round(abs(cost) / total_budget * 100, 2) if total_budget > 0 else None,
            }
        )
    return out


SOURCES: dict[str, Source] = {
    s.key: s
    for s in (
        Source(
            key="boq_lines",
            label="BOQ lines",
            entity_type="boq_position",
            read_permission="boq.read",
            module="oe_boq",
            fetch=_boq_lines,
            events=("boq.position.created", "boq.position.updated", "boq.positions.bulk_created"),
            fields=(
                FieldDef("boq_name", "BOQ", "text"),
                FieldDef("ordinal", "Ordinal", "text"),
                FieldDef("description", "Description", "text"),
                FieldDef("unit", "Unit", "text"),
                FieldDef("quantity", "Quantity", "number"),
                FieldDef("unit_rate", "Unit rate", "number"),
                FieldDef("total", "Total", "number"),
                FieldDef("is_section", "Is a section heading", "bool"),
                FieldDef("is_priced", "Has a unit rate", "bool"),
            ),
        ),
        Source(
            key="rfis",
            label="RFIs",
            entity_type="rfi",
            read_permission="rfi.read",
            module="oe_rfi",
            fetch=_rfis,
            events=("rfi.created", "rfi.updated", "rfi.responded", "rfi.closed"),
            fields=(
                FieldDef("rfi_number", "Number", "text"),
                FieldDef("subject", "Subject", "text"),
                FieldDef("status", "Status", "text"),
                FieldDef("response_due_date", "Response due", "date"),
                FieldDef("days_overdue", "Days overdue", "number"),
                FieldDef("cost_impact", "Cost impact", "bool"),
                FieldDef("schedule_impact", "Schedule impact", "bool"),
                FieldDef("is_open", "Is open", "bool"),
            ),
        ),
        Source(
            key="budget_lines",
            label="Budget lines",
            entity_type="budget_line",
            read_permission="finance.read",
            module="oe_finance",
            fetch=_budget_lines,
            fields=(
                FieldDef("category", "Category", "text"),
                FieldDef("budget", "Budget", "number"),
                FieldDef("committed", "Committed", "number"),
                FieldDef("actual", "Actual", "number"),
                FieldDef("forecast_final", "Forecast at completion", "number"),
                FieldDef("overrun_amount", "Overrun amount", "number"),
                FieldDef("overrun_pct", "Overrun %", "number"),
            ),
        ),
        Source(
            key="submittals",
            label="Submittals",
            entity_type="submittal",
            read_permission="submittals.read",
            module="oe_submittals",
            fetch=_submittals,
            events=("submittal.created", "submittal.updated", "submittal.submitted"),
            fields=(
                FieldDef("submittal_number", "Number", "text"),
                FieldDef("title", "Title", "text"),
                FieldDef("spec_section", "Spec section", "text"),
                FieldDef("status", "Status", "text"),
                FieldDef("date_required", "Required by", "date"),
                FieldDef("days_until_required", "Days until required", "number"),
                FieldDef("is_submitted", "Is submitted", "bool"),
            ),
        ),
        Source(
            key="change_orders",
            label="Change orders",
            entity_type="change_order",
            read_permission="changeorders.read",
            module="oe_changeorders",
            fetch=_change_orders,
            events=("changeorder.approved", "changeorders.approval.started", "changeorders.approval.advanced"),
            fields=(
                FieldDef("code", "Code", "text"),
                FieldDef("title", "Title", "text"),
                FieldDef("status", "Status", "text"),
                FieldDef("cost_impact", "Cost impact", "number"),
                FieldDef("cost_impact_abs", "Cost impact (absolute)", "number"),
                FieldDef("schedule_impact_days", "Schedule impact (days)", "number"),
                FieldDef("pct_of_budget", "Share of budget %", "number"),
            ),
        ),
    )
}


def event_names() -> dict[str, str]:
    """Every subscribable bus event -> the source it refreshes."""
    return {event: s.key for s in SOURCES.values() for event in s.events}
