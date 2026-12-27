# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Local-charge validation rules (rule set ``local_charges``).

* ``local_charges.source_required`` - ERROR. Nobody can check a rate without the title of its source.
* ``local_charges.method_required`` - ERROR. The method, or the rate or amount it needs, is missing.
  Whole base and marginal give different amounts from the same brackets, so neither is assumed.
* ``local_charges.brackets_gap``    - ERROR. The brackets do not cover every base exactly once.
* ``local_charges.overlap``         - ERROR. Two rules for one charge apply to one site on one day.
* ``local_charges.not_reviewed``    - WARNING. The amount stays provisional, outside every total.
* ``local_charges.expired``         - WARNING. The charge has run out and nothing follows it.
* ``local_charges.self_reviewed``   - WARNING. The reviewer also entered the rule.

Errors block the review, not the saving: half-read ordinances are worth keeping, not worth using.
Payload: ``{"rules": [ChargeRule, ...], "today": date}`` with every version of the rules in question.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)
from app.modules.local_charges.charge_math import ChargeRule, bracket_problems, group_chains, open_versions, overlaps

logger = logging.getLogger(__name__)

LOCAL_CHARGES_RULE_SET = "local_charges"


def _rules(context: ValidationContext) -> list[ChargeRule]:
    data = context.data if isinstance(context.data, dict) else {}
    return [r for r in data.get("rules") or [] if isinstance(r, ChargeRule)]


def _open(context: ValidationContext) -> list[ChargeRule]:
    return [r for chain in group_chains(_rules(context)).values() for r in open_versions(chain)]


def _label(rule: ChargeRule) -> str:
    return f"{rule.charge_name} ({rule.place.label}, version {rule.version})"


class _LocalChargeRule(ValidationRule):
    standard = "custom"
    ok_message = "No findings."

    def _out(self, passed: bool, message: str, **extra: Any) -> RuleResult:
        return RuleResult(
            rule_id=self.rule_id,
            rule_name=self.name,
            severity=self.severity,
            category=self.category,
            passed=passed,
            message=message,
            **extra,
        )

    def _found(self, rule: ChargeRule, message: str, suggestion: str, **details: Any) -> RuleResult:
        return self._out(False, message, element_ref=rule.id, suggestion=suggestion, details=details)

    def check(self, context: ValidationContext) -> list[RuleResult]:
        raise NotImplementedError

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        return self.check(context) or [self._out(True, self.ok_message)]


class SourceRequiredRule(_LocalChargeRule):
    """A charge without the law or ordinance that sets it."""

    rule_id = "local_charges.source_required"
    name = "Local charge without a source"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "Every local charge names the law, ordinance or fee schedule that sets it."
    ok_message = "Every local charge names its source."

    def check(self, context: ValidationContext) -> list[RuleResult]:
        return [
            self._found(r, f"{_label(r)} names no source.", "Enter the title of the ordinance or fee schedule.")
            for r in _open(context)
            if not r.source_title.strip()
        ]


class MethodRequiredRule(_LocalChargeRule):
    """A charge that does not say how it is calculated."""

    rule_id = "local_charges.method_required"
    name = "Local charge without a calculation method"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "Every local charge states its method and the rate or amount that method needs."
    ok_message = "Every local charge states how it is calculated."

    def check(self, context: ValidationContext) -> list[RuleResult]:
        return [
            self._found(
                r,
                f"{_label(r)} does not say how it is calculated.",
                "Choose the method written in the source and enter its rate or amount.",
                method=r.method,
            )
            for r in _open(context)
            if r.method is None
            or (r.method == "flat" and r.rate_pct is None)
            or (r.method == "fixed" and r.fixed_amount is None)
        ]


class BracketsGapRule(_LocalChargeRule):
    """Brackets that leave some base without a rate, or give it two."""

    rule_id = "local_charges.brackets_gap"
    name = "Local charge brackets have a gap"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "Bracket limits rise, each has a rate and the last one is open."
    ok_message = "All brackets are complete."

    def check(self, context: ValidationContext) -> list[RuleResult]:
        return [
            self._found(
                r,
                f"The brackets of {_label(r)} do not cover every amount exactly once.",
                "Enter rising limits, a rate for each bracket and leave the last limit empty.",
                problems=problems,
            )
            for r in _open(context)
            if r.method in ("whole_base", "marginal") and (problems := bracket_problems(r.brackets))
        ]


class OverlapRule(_LocalChargeRule):
    """Two rules for one charge valid on the same day for the same site."""

    rule_id = "local_charges.overlap"
    name = "Two rules for one local charge on the same day"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "One charge has one rule on any day; with two the calculation stops."
    ok_message = "No charge has two rules on one day."

    def check(self, context: ValidationContext) -> list[RuleResult]:
        return [
            self._found(
                mine,
                f"{_label(mine)} and {_label(other)} apply on the same day.",
                "Close the period of one of them, withdraw it, or name the charges differently if both are due.",
                other=other.id,
            )
            for pair in overlaps(_rules(context))
            for mine, other in (pair, pair[::-1])
        ]


class NotReviewedRule(_LocalChargeRule):
    """A rule nobody has compared with its source yet."""

    rule_id = "local_charges.not_reviewed"
    name = "Local charge not reviewed"
    severity = Severity.WARNING
    category = RuleCategory.COMPLIANCE
    description = "An unreviewed rule gives a provisional amount that no total includes."
    ok_message = "Every local charge is reviewed."

    def check(self, context: ValidationContext) -> list[RuleResult]:
        return [
            self._found(r, f"{_label(r)} is not reviewed.", "Compare it with the source and mark it as reviewed.")
            for r in _open(context)
            if not r.reviewed
        ]


class ExpiredRule(_LocalChargeRule):
    """A charge whose last period has ended."""

    rule_id = "local_charges.expired"
    name = "Local charge has expired"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "The last period of a charge has ended and no newer version follows."
    ok_message = "No local charge has run out."

    def check(self, context: ValidationContext) -> list[RuleResult]:
        data = context.data if isinstance(context.data, dict) else {}
        today = data.get("today") or datetime.now(UTC).date()
        out: list[RuleResult] = []
        for chain in group_chains(_rules(context)).values():
            still = open_versions(chain)
            if still and all(r.valid_until is not None and r.valid_until < today for r in still):
                last = max(still, key=lambda r: r.version)
                out.append(
                    self._found(
                        last,
                        f"{_label(last)} ended on {last.valid_until}.",
                        "Check whether a new ordinance replaces it and enter a new version.",
                    )
                )
        return out


class SelfReviewedRule(_LocalChargeRule):
    """The same person entered and reviewed the rule."""

    rule_id = "local_charges.self_reviewed"
    name = "Local charge reviewed by the person who entered it"
    severity = Severity.WARNING
    category = RuleCategory.COMPLIANCE
    description = "A second person should compare the rule with its source."
    ok_message = "Every review was made by a second person."

    def check(self, context: ValidationContext) -> list[RuleResult]:
        return [
            self._found(
                r, f"{_label(r)} was reviewed by the person who entered it.", "Ask a second person to check it."
            )
            for r in _open(context)
            if r.reviewed and r.reviewed_by is not None and r.reviewed_by == r.entered_by
        ]


LOCAL_CHARGES_RULES: tuple[type[ValidationRule], ...] = (
    SourceRequiredRule,
    MethodRequiredRule,
    BracketsGapRule,
    OverlapRule,
    NotReviewedRule,
    ExpiredRule,
    SelfReviewedRule,
)


def register_local_charges_rules() -> None:
    """Register every rule under the ``local_charges`` set. Idempotent."""
    for rule_cls in LOCAL_CHARGES_RULES:
        rule_registry.register(rule_cls(), [LOCAL_CHARGES_RULE_SET])
    logger.debug("Registered %d local_charges validation rules", len(LOCAL_CHARGES_RULES))
