# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Preliminaries validation rules (rule set ``preliminaries``).

Rules run over one line as a plain dict context::

    {"item": {"id", "project_id", "label", "item_type", "rate_per_period", "periods", "fixed_amount"}}

A line is priced either as ``rate_per_period * periods`` (time-related) or as its
``fixed_amount`` (fixed); the other figures are ignored by the roll-up. Errors
block the write (HTTP 422); the warnings name a line that silently adds nothing,
or a figure the total does not count.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.validation.engine import RuleResult, Severity, ValidationContext, rule_registry
from app.core.validation.money_rules import MAX_SANE_AMOUNT, MoneyRule, blank, section, to_dec
from app.modules.preliminaries import prelim_math

PRELIMINARIES_RULE_SET = "preliminaries"

_ZERO = Decimal("0")


def _label(item: dict[str, Any]) -> str:
    return str(item.get("label") or "").strip() or "-"


class _PrelimRule(MoneyRule):
    standard = PRELIMINARIES_RULE_SET
    message_section = "preliminaries"
    own_message_keys = frozenset({"priced_at_zero", "fixed_ignores_rate", "time_ignores_fixed"})


class PrelimReferencesRule(_PrelimRule):
    """A line belongs to a project."""

    rule_id = "preliminaries.references_present"
    name = "Preliminaries line has a project"
    description = "project_id is required"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        item = section(context, "item")
        ref = str(item.get("id", ""))
        if blank(item.get("project_id")):
            return [self.fail(context, "reference_present", ref=ref, field="project_id")]
        return [self.ok(ref)]


class PrelimValuesInRangeRule(_PrelimRule):
    """Rate, periods and fixed amount are not negative and not a unit slip."""

    rule_id = "preliminaries.values_in_range"
    name = "Preliminaries figures are sane"
    description = "rate_per_period, periods and fixed_amount in 0..1e12"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        item = section(context, "item")
        ref = str(item.get("id", ""))
        out = [
            r
            for r in (
                self.out_of_range(context, ref, field, to_dec(item.get(field)), _ZERO, MAX_SANE_AMOUNT)
                for field in ("rate_per_period", "periods", "fixed_amount")
            )
            if r
        ]
        return out or [self.ok(ref)]


class PrelimTimeRelatedPricedRule(_PrelimRule):
    """A time-related line with a rate but no periods (or the reverse) adds nothing to the total."""

    rule_id = "preliminaries.time_related_priced"
    name = "Time-related line has a rate and a duration"
    severity = Severity.WARNING
    description = "Time-related lines need rate_per_period > 0 and periods > 0 once either is entered"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        item = section(context, "item")
        ref = str(item.get("id", ""))
        if prelim_math.normalize_item_type(item.get("item_type")) != prelim_math.TIME_RELATED:
            return [self.ok(ref)]
        rate = to_dec(item.get("rate_per_period")) or _ZERO
        periods = to_dec(item.get("periods")) or _ZERO
        # A fresh blank line is not a finding; a half-priced one is.
        if (rate > _ZERO) != (periods > _ZERO):
            return [self.fail(context, "priced_at_zero", ref=ref, label=_label(item))]
        return [self.ok(ref)]


class PrelimIgnoredFiguresRule(_PrelimRule):
    """A figure the line's pricing basis does not use is not counted in the total."""

    rule_id = "preliminaries.no_ignored_figures"
    name = "Line carries only the figures its type counts"
    severity = Severity.WARNING
    description = "Fixed lines carry no rate or periods; time-related lines carry no fixed amount"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        item = section(context, "item")
        ref = str(item.get("id", ""))
        kind = prelim_math.normalize_item_type(item.get("item_type"))
        rate = to_dec(item.get("rate_per_period")) or _ZERO
        periods = to_dec(item.get("periods")) or _ZERO
        fixed = to_dec(item.get("fixed_amount")) or _ZERO
        if kind == prelim_math.FIXED and (rate > _ZERO or periods > _ZERO):
            return [self.fail(context, "fixed_ignores_rate", ref=ref, label=_label(item))]
        if kind == prelim_math.TIME_RELATED and fixed > _ZERO:
            return [
                self.fail(
                    context, "time_ignores_fixed", ref=ref, label=_label(item), amount=prelim_math.quantize_money(fixed)
                )
            ]
        return [self.ok(ref)]


PRELIMINARIES_RULES = (
    PrelimReferencesRule,
    PrelimValuesInRangeRule,
    PrelimTimeRelatedPricedRule,
    PrelimIgnoredFiguresRule,
)


def register_preliminaries_validation_rules() -> None:
    """Register the preliminaries rules with the platform rule registry (idempotent)."""
    for rule_class in PRELIMINARIES_RULES:
        rule_registry.register(rule_class(), [PRELIMINARIES_RULE_SET])


def prelim_payload(item: dict[str, Any], project_id: Any) -> dict[str, Any]:
    """The rule context for one line rendered by ``PrelimService.to_mapping`` (or a create body)."""
    return {"item": {**item, "project_id": str(project_id or "")}}


async def enforce_prelim_rules(
    data: dict[str, Any], *, target_id: str, project_id: str, operation: str, before: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Run the rule set at a write point: errors raise 422, warnings are returned."""
    from app.core.validation.money_rules import enforce_money_rules  # noqa: PLC0415

    register_preliminaries_validation_rules()
    return await enforce_money_rules(
        PRELIMINARIES_RULE_SET,
        data,
        target_type="preliminaries_item",
        target_id=target_id,
        project_id=project_id,
        operation=operation,
        before=before,
    )


register_preliminaries_validation_rules()

__all__ = [
    "PRELIMINARIES_RULES",
    "PRELIMINARIES_RULE_SET",
    "enforce_prelim_rules",
    "prelim_payload",
    "register_preliminaries_validation_rules",
]
