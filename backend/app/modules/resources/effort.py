# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Effort forecast of an assignment: actual plus remaining hours, against the plan.

A blank "remaining" means nobody estimated it, so there is no forecast. It is
never read as zero, which would present the hours booked so far as the final
figure. The one exception is a completed assignment: finished work has nothing
left, so its forecast is the actual.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

ZERO = Decimal("0")

REMAINING_MISSING = "effort_remaining_missing"
OVER_PLAN = "effort_over_plan"
LEFT_ON_COMPLETED = "effort_left_on_completed"


def estimate_at_completion(actual: Decimal | None, etc: Decimal | None) -> Decimal | None:
    """EAC = actual + estimate to complete; None while the remaining part is not estimated."""
    if etc is None:
        return None
    return (actual or ZERO) + etc


def remaining_for_forecast(status: str, remaining_h: Decimal | None) -> Decimal | None:
    """Hours left as the forecast counts them; None when nobody estimated them."""
    if remaining_h is None and status == "completed":
        return ZERO
    return remaining_h


def sum_or_none(values: Sequence[Decimal | None]) -> Decimal | None:
    """The sum, or None when any part is unknown."""
    known = [v for v in values if v is not None]
    return sum(known, ZERO) if len(known) == len(values) else None


def effort_summary(
    *,
    status: str,
    planned_h: Decimal | None,
    actual_h: Decimal,
    remaining_h: Decimal | None,
) -> dict[str, Any]:
    """Actual, remaining, forecast and the difference to the plan, with the findings that apply.

    Example: planned 100, actual 80, remaining 40 gives a forecast of 120, 20 hours
    and 20 percent over the plan.
    """
    remaining = remaining_for_forecast(status, remaining_h)
    forecast = estimate_at_completion(actual_h, remaining)
    difference = None if forecast is None or planned_h is None else forecast - planned_h
    percent = None
    if difference is not None and planned_h:
        percent = (difference / planned_h * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)

    warnings: list[str] = []
    if status == "in_progress" and planned_h is not None and remaining_h is None:
        warnings.append(REMAINING_MISSING)
    # Hours already booked beyond the plan are over it whatever is still left.
    at_least = forecast if forecast is not None else actual_h
    if status != "cancelled" and planned_h is not None and at_least > planned_h:
        warnings.append(OVER_PLAN)
    if status == "completed" and remaining_h is not None and remaining_h > 0:
        warnings.append(LEFT_ON_COMPLETED)
    return {
        "actual_h": actual_h,
        "remaining_h": remaining,
        "forecast_h": forecast,
        "difference_h": difference,
        "difference_pct": percent,
        "warnings": warnings,
    }
