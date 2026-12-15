# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pay-application lines suggested from measured site progress.

A work package bills under a schedule-of-values line; that line may point at a
BOQ position, and the progress module records percent complete per position.
The position is the same whether the project was built from an IFC upload or
from our own design tools (their elements land on BOQ positions through
``element_key``), so this module never looks at the model itself.

Pure functions only: the service loads rows, this decides. The result is a
suggestion. A person reviews it and posts the pay application with the lines
they accept.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

#: Pay-application statuses that no longer count as billed.
UNBILLED_STATUSES: frozenset[str] = frozenset({"rejected"})

_CENT = Decimal("0.01")
_ZERO = Decimal("0")
_HUNDRED = Decimal("100")

#: Why a work package got no suggestion (a stable code the UI translates).
SKIP_NO_SOV_LINE = "no_sov_line"
SKIP_NO_POSITION = "no_position_link"
SKIP_NO_PROGRESS = "no_progress"
SKIP_NO_VALUE = "no_value"


def _d(raw: Any) -> Decimal:
    return _ZERO if raw in (None, "") else Decimal(str(raw))


def billed_by_package(
    applications: list[dict[str, Any]], *, exclude_application_id: str | None = None
) -> dict[str, Decimal]:
    """Amount already billed per work package across the agreement's pay applications.

    Approved amounts count once an application is approved or paid, the claim
    before that; rejected applications and the one being revised do not count.
    """
    from app.modules.subcontractors.progress_billing import _line_amount  # noqa: PLC0415

    billed: dict[str, Decimal] = {}
    for application in applications:
        if application.get("status") in UNBILLED_STATUSES:
            continue
        if exclude_application_id is not None and str(application.get("id")) == exclude_application_id:
            continue
        for line in application.get("lines", []):
            key = str(line["work_package_id"])
            billed[key] = billed.get(key, _ZERO) + _line_amount(application, line)
    return billed


def suggest_lines(packages: list[dict[str, Any]], billed: dict[str, Decimal]) -> dict[str, Any]:
    """One suggestion per work package.

    Each package dict carries ``id``, ``name``, ``planned_value``,
    ``contract_line_id`` and ``has_position`` (the SoV line names a BOQ
    position), plus ``percent`` and ``recorded_at`` / ``period_label`` when a
    reading exists. The suggested amount is the earned value to date less what
    was billed before, never below zero; ``over_billed`` marks a package
    already billed beyond what the site has earned.
    """
    items: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    total = _ZERO
    for pkg in packages:
        pid = str(pkg["id"])
        base = {"work_package_id": pid, "name": pkg.get("name", ""), "contract_line_id": pkg.get("contract_line_id")}
        value = _d(pkg.get("planned_value"))
        reason: str | None = None
        if pkg.get("contract_line_id") is None:
            reason = SKIP_NO_SOV_LINE
        elif not pkg.get("has_position"):
            reason = SKIP_NO_POSITION
        elif pkg.get("percent") is None:
            reason = SKIP_NO_PROGRESS
        elif value <= 0:
            reason = SKIP_NO_VALUE
        if reason is not None:
            skipped.append({**base, "reason": reason})
            continue
        percent = min(max(_d(pkg["percent"]), _ZERO), _HUNDRED)
        earned = (value * percent / _HUNDRED).quantize(_CENT, rounding=ROUND_HALF_UP)
        prior = billed.get(pid, _ZERO)
        amount = max(earned - prior, _ZERO)
        total += amount
        items.append(
            {
                **base,
                "percent": percent,
                "period_label": pkg.get("period_label"),
                "recorded_at": pkg.get("recorded_at"),
                "scheduled_value": value,
                "earned_to_date": earned,
                "billed_to_date": prior,
                "suggested_amount": amount,
                "over_billed": prior > earned,
            }
        )
    return {"items": items, "skipped": skipped, "total_suggested": total}
