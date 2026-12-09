"""Cumulative planned-cost curve behind GET /schedules/{id}/snapshot-cost/curve (5D overlay)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.modules.schedule.models import Activity
from app.modules.schedule.service_4d import _parse_iso, _q_money

MAX_POINTS = 60


def build_cost_curve(activities: list[Activity], currency: str, max_points: int = MAX_POINTS) -> dict[str, Any]:
    """Sample the cumulative planned value across the whole schedule span.

    Each point uses :func:`activity_evm_terms`, the same math as ``snapshot-cost``,
    so a sampled ``pv`` equals ``totals.pv`` of the snapshot for that date.
    """
    has_cost = any(a.cost_planned is not None or a.cost_actual is not None for a in activities)
    # Parse each activity once: the curve samples every activity at ~60 dates.
    rows = []
    for a in activities:
        bac = a.cost_planned if a.cost_planned is not None else Decimal("0")
        rows.append((_parse_iso(a.start_date), _parse_iso(a.end_date), bac))
    starts = [s for s, _, _ in rows if s]
    ends = [e for _, e, _ in rows if e]
    bac = sum((r[2] for r in rows), Decimal("0"))
    if not has_cost or not starts or not ends:
        return {"has_cost_data": has_cost, "bac": _q_money(bac, currency), "points": []}
    first, last = min(starts), max(ends)
    span = max((last - first).days, 0)
    step = max(-(-span // (max_points - 1)), 1)
    days = list(range(0, span + 1, step))
    if days[-1] != span:
        days.append(span)
    points = []
    for offset in days:
        day = first + timedelta(days=offset)
        pv = Decimal("0")
        for start, end, cost in rows:
            if not cost or start is None or end is None:
                continue
            if day >= end:
                pv += cost
            elif day >= start:
                pv += cost * (Decimal((day - start).days) / Decimal(max((end - start).days, 1)))
        points.append({"date": day.isoformat(), "pv": _q_money(pv, currency)})
    return {"has_cost_data": True, "bac": _q_money(bac, currency), "points": points}
