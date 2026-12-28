# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Planned billing by month: the payment lines spread over the schedule dates of their BOQ positions.

The figures are contract value expected to be earned, never internal cost and
never cash: the cash flow forecast takes the months from here and moves them by
the payment terms and the retention.

Worked example. Line A is worth 500 and covers position 01 (weight 100) and
position 02 (weight 150). 01 is built 1 to 31 January; 02 from 22 January to
10 February, 10 days in each month. January earns (100 + 75) / 250 of the
line, 350.00, and February 75 / 250, 150.00. Every line is shared out to the
last cent, so the months and the undated part add up to the payment lines.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.currency_registry import money_quantum
from app.modules.contracts.sov_breakdown import HUNDRED, Q4, ZERO, allocate_exact

#: Schedules that are copies or studies of the one the work follows.
_NOT_THE_PLAN = frozenset({"baseline", "what_if"})
#: Rows that only roll other activities up; their span would count the work twice.
_ROLL_UPS = frozenset({"summary", "wbs", "hammock", "level_of_effort"})

Span = tuple[date, date]


@dataclass(frozen=True)
class PlanLine:
    """A payment line's value and the ``(position, weight)`` pairs it is measured from."""

    code: str
    value: Decimal
    sources: Sequence[tuple[uuid.UUID, Decimal]] = ()


@dataclass
class SpendPlan:
    months: dict[str, Decimal] = field(default_factory=dict)
    undated: Decimal = ZERO
    undated_lines: list[str] = field(default_factory=list)

    @property
    def total(self) -> Decimal:
        return sum(self.months.values(), self.undated)


def days_by_month(spans: Sequence[Span]) -> dict[str, int]:
    """Calendar days per month over all spans, both ends included."""
    days: dict[str, int] = {}
    for start, end in spans:
        at, last = start, max(start, end)
        while at <= last:
            following = date(at.year + (at.month == 12), at.month % 12 + 1, 1)
            stop = min(following - timedelta(days=1), last)
            key = f"{at.year:04d}-{at.month:02d}"
            days[key] = days.get(key, 0) + (stop - at).days + 1
            at = stop + timedelta(days=1)
    return days


def plan_months(lines: Sequence[PlanLine], spans: Mapping[uuid.UUID, Sequence[Span]], quantum: Decimal) -> SpendPlan:
    """Share every line's value out over the months its positions are built in. Pure.

    The weight of a position without dates stays undated, and so does a line
    without positions.
    """
    plan = SpendPlan()
    for line in lines:
        if not line.value:
            continue
        # Credits weigh by their size; a line whose only position has no price takes its dates.
        weighed = [(pid, abs(weight)) for pid, weight in line.sources]
        if len(weighed) == 1:
            weighed = [(weighed[0][0], HUNDRED)]
        cells: dict[str, Decimal] = {}
        open_weight = ZERO
        for pid, weight in weighed:
            days = days_by_month(spans.get(pid, ()))
            whole = sum(days.values())
            if not whole:
                open_weight += weight
                continue
            for key, count in days.items():
                cells[key] = cells.get(key, ZERO) + weight * count / whole
        keys = [key for key in sorted(cells) if cells[key]]
        if not keys:
            plan.undated += line.value
            plan.undated_lines.append(line.code)
            continue
        weights = [cells[key] for key in keys]
        if open_weight:
            weights.append(open_weight)
            plan.undated_lines.append(line.code)
        parts = allocate_exact(line.value, weights, quantum)
        for key, part in zip(keys, parts, strict=False):
            plan.months[key] = plan.months.get(key, ZERO) + part
        if open_weight:
            plan.undated += parts[-1]
    plan.months = dict(sorted(plan.months.items()))
    return plan


def _day(raw: Any) -> date | None:
    try:
        return date.fromisoformat(str(raw or "")[:10])
    except ValueError:
        return None


async def activity_spans(
    session: AsyncSession, project_id: uuid.UUID, positions: set[uuid.UUID]
) -> dict[uuid.UUID, list[Span]]:
    """The activity dates of each position, from the newest schedule that links it."""
    from app.modules.schedule.models import Activity, Schedule  # noqa: PLC0415

    if not positions:
        return {}
    rows = await session.execute(
        select(Schedule.id, Activity.start_date, Activity.end_date, Activity.boq_position_ids)
        .join(Schedule, Schedule.id == Activity.schedule_id)
        .where(
            Schedule.project_id == project_id,
            Schedule.schedule_type.not_in(_NOT_THE_PLAN),
            Activity.activity_type.not_in(_ROLL_UPS),
        )
        .order_by(Schedule.created_at.desc(), Schedule.id, Activity.sort_order, Activity.id)
    )
    wanted = {str(pid): pid for pid in positions}
    chosen: dict[uuid.UUID, uuid.UUID] = {}
    found: dict[uuid.UUID, list[Span]] = {}
    for schedule_id, start_raw, end_raw, linked in rows.all():
        start, end = _day(start_raw), _day(end_raw)
        if start is None or end is None:
            continue
        for raw in {str(item) for item in linked or []}:
            pid = wanted.get(raw)
            if pid is not None and chosen.setdefault(pid, schedule_id) == schedule_id:
                found.setdefault(pid, []).append((start, end))
    return found


async def contract_spend_plan(session: AsyncSession, contract: Any) -> SpendPlan:
    """The planned billing of one contract, from its stored breakdown and the live schedule."""
    from app.modules.contracts.service import adjusted_line_for  # noqa: PLC0415
    from app.modules.contracts.sov_breakdown_service import load_state  # noqa: PLC0415

    state = await load_state(session, contract)
    current = state.current()
    leaves = {ln.id: ln for ln in state.lines}
    lines = []
    for ln in state.lines:
        # A change order line is built with the line it adjusts.
        base = adjusted_line_for(ln, leaves) if ln.id in state.adjusts else None
        shares = current.get(str((base or ln).id), [])
        lines.append(
            PlanLine(ln.code or "-", Decimal(str(ln.total_value or 0)), [(s.position_id, s.amount) for s in shares])
        )
    spans = await activity_spans(session, contract.project_id, {pid for ln in lines for pid, _w in ln.sources})
    return plan_months(lines, spans, money_quantum(contract.currency or state.currency))


def as_payload(plan: SpendPlan, currency: str) -> dict[str, Any]:
    """The plan as the screen reads it, money as strings."""

    def text(value: Decimal) -> str:
        return str(value.quantize(Q4))

    running = ZERO
    months = []
    for key, value in plan.months.items():
        running += value
        months.append({"month": key, "planned": text(value), "cumulative": text(running)})
    return {
        "currency": currency,
        "months": months,
        "undated": text(plan.undated),
        "undated_lines": plan.undated_lines,
        "total": text(plan.total),
    }
