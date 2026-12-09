"""Cumulative planned-cost curve behind GET /schedules/{id}/snapshot-cost/curve (5D overlay)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from app.modules.schedule.models import Activity
from app.modules.schedule.service_4d import _parse_iso, _q_money, activity_evm_terms

MAX_POINTS = 60


def build_cost_curve(activities: list[Activity], currency: str, max_points: int = MAX_POINTS) -> dict[str, Any]:
    """Sample the cumulative planned value across the whole schedule span.

    Each point uses :func:`activity_evm_terms`, the same math as ``snapshot-cost``,
    so a sampled ``pv`` equals ``totals.pv`` of the snapshot for that date.
    """
    has_cost = any(a.cost_planned is not None or a.cost_actual is not None for a in activities)
    starts = [d for d in (_parse_iso(a.start_date) for a in activities) if d]
    ends = [d for d in (_parse_iso(a.end_date) for a in activities) if d]
    bac = sum((activity_evm_terms(a, date.min)[0] for a in activities), Decimal("0"))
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
        pv = sum((activity_evm_terms(a, day)[1] for a in activities), Decimal("0"))
        points.append({"date": day.isoformat(), "pv": _q_money(pv, currency)})
    return {"has_cost_data": True, "bac": _q_money(bac, currency), "points": points}
