# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Cost-index series validation rules (rule set ``price_index``).

Rules run over a series with its points as a plain dict context::

    {"series": {"id", "name"}, "points": [{"id", "period", "factor"}]}   # period "YYYY-MM"

Escalation divides the index at one month by the index at another, so a series
must hold one value per month. A second value for a month refuses the write
(HTTP 422, where the database used to answer with a 500). A missing month and
a month-on-month move too large for a construction index (usually a slipped
decimal point) come back as warnings.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.validation.engine import RuleResult, Severity, ValidationContext, rule_registry
from app.core.validation.money_rules import MAX_SANE_AMOUNT, MoneyRule, rows, section, to_dec

PRICE_INDEX_RULE_SET = "price_index"

#: A construction cost index moving more than this in one month is almost always a typo.
MONTHLY_JUMP_LIMIT = Decimal("0.20")
#: Missing months listed in one message; the rest are counted, not printed.
_GAP_LIST_LIMIT = 6
_ZERO = Decimal("0")
_MIN_FACTOR = Decimal("0.000001")


def _month_index(period: Any) -> int | None:
    """``"YYYY-MM"`` as a running month number, ``None`` when it is not one."""
    text = str(period or "").strip()
    if len(text) != 7 or text[4] != "-" or not (text[:4].isdigit() and text[5:].isdigit()):
        return None
    month = int(text[5:])
    return int(text[:4]) * 12 + month - 1 if 1 <= month <= 12 else None


def _period(index: int) -> str:
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _series_ref(context: ValidationContext) -> str:
    return str(section(context, "series").get("id", ""))


class _IndexRule(MoneyRule):
    standard = PRICE_INDEX_RULE_SET
    message_section = "price_index"
    own_message_keys = frozenset({"duplicate_period", "period_gap", "factor_jump"})


class IndexPeriodUniqueRule(_IndexRule):
    """One index value per month."""

    rule_id = "price_index.period_unique"
    name = "One index value per month"
    description = "No two points of a series share a period"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        seen: set[str] = set()
        out: list[RuleResult] = []
        for point in rows(context, "points"):
            period = str(point.get("period") or "").strip()
            if period in seen:
                out.append(self.fail(context, "duplicate_period", ref=str(point.get("id") or ""), period=period))
            seen.add(period)
        return out or [self.ok(_series_ref(context))]


class IndexValuesInRangeRule(_IndexRule):
    """Every index value is positive (escalation divides by it) and not a unit slip."""

    rule_id = "price_index.values_in_range"
    name = "Index values are positive"
    description = "factor in 0.000001..1e12"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        out = [
            r
            for r in (
                self.out_of_range(
                    context, str(p.get("id") or ""), "factor", to_dec(p.get("factor")), _MIN_FACTOR, MAX_SANE_AMOUNT
                )
                for p in rows(context, "points")
            )
            if r
        ]
        return out or [self.ok(_series_ref(context))]


class IndexNoGapsRule(_IndexRule):
    """Every month between the first and the last point has a value."""

    rule_id = "price_index.no_gaps"
    name = "No missing months in the series"
    severity = Severity.WARNING
    description = "Escalation to or from a month the series does not hold cannot be calculated"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        months = {m for m in (_month_index(p.get("period")) for p in rows(context, "points")) if m is not None}
        if len(months) < 2:
            return [self.ok(_series_ref(context))]
        missing = [m for m in range(min(months), max(months) + 1) if m not in months]
        if not missing:
            return [self.ok(_series_ref(context))]
        shown = ", ".join(_period(m) for m in missing[:_GAP_LIST_LIMIT])
        if len(missing) > _GAP_LIST_LIMIT:
            shown += f" (+{len(missing) - _GAP_LIST_LIMIT})"
        return [self.fail(context, "period_gap", ref=_series_ref(context), periods=shown)]


class IndexMonthlyJumpRule(_IndexRule):
    """Two consecutive months do not differ by more than the plausible monthly move."""

    rule_id = "price_index.monthly_jump"
    name = "No implausible month-on-month jump"
    severity = Severity.WARNING
    description = "Consecutive months differ by at most 20 per cent"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        by_month: dict[int, tuple[str, Decimal]] = {}
        for p in rows(context, "points"):
            month = _month_index(p.get("period"))
            factor = to_dec(p.get("factor"))
            if month is not None and factor is not None and factor > _ZERO:
                by_month[month] = (str(p.get("id") or ""), factor)
        out: list[RuleResult] = []
        for month in sorted(by_month):
            if month - 1 not in by_month:
                continue
            _, previous = by_month[month - 1]
            ref, factor = by_month[month]
            change = factor / previous - 1
            if abs(change) > MONTHLY_JUMP_LIMIT:
                out.append(
                    self.fail(
                        context,
                        "factor_jump",
                        ref=ref,
                        previous=format(previous.normalize(), "f"),
                        previous_period=_period(month - 1),
                        factor=format(factor.normalize(), "f"),
                        period=_period(month),
                        change=(change * 100).quantize(Decimal("0.1")),
                    )
                )
        return out or [self.ok(_series_ref(context))]


PRICE_INDEX_RULES = (IndexPeriodUniqueRule, IndexValuesInRangeRule, IndexNoGapsRule, IndexMonthlyJumpRule)


def register_price_index_validation_rules() -> None:
    """Register the cost-index rules with the platform rule registry (idempotent)."""
    for rule_class in PRICE_INDEX_RULES:
        rule_registry.register(rule_class(), [PRICE_INDEX_RULE_SET])


def series_payload(series_id: Any, points: list[Any]) -> dict[str, Any]:
    """The rule context for a series and its points (ORM rows or namespaces)."""
    return {
        "series": {"id": str(series_id or "")},
        "points": [
            {
                "id": str(getattr(p, "id", "") or ""),
                "period": getattr(p, "period", ""),
                "factor": getattr(p, "factor", None),
            }
            for p in points
        ],
    }


async def enforce_price_index_rules(
    data: dict[str, Any], *, target_id: str, operation: str, before: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Run the rule set at a write point: errors raise 422, warnings are returned."""
    from app.core.validation.money_rules import enforce_money_rules  # noqa: PLC0415

    register_price_index_validation_rules()
    return await enforce_money_rules(
        PRICE_INDEX_RULE_SET,
        data,
        target_type="cost_index_series",
        target_id=target_id,
        operation=operation,
        before=before,
    )


register_price_index_validation_rules()

__all__ = [
    "PRICE_INDEX_RULES",
    "PRICE_INDEX_RULE_SET",
    "enforce_price_index_rules",
    "register_price_index_validation_rules",
    "series_payload",
]
