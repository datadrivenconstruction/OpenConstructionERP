# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Validation rules of the payment breakdown. Rule set ``contracts.sov_breakdown``.

* ``SB-001`` ERROR: a position's shares do not add up to the whole position.
* ``SB-002`` WARNING: two lines are linked to the same whole position.
* ``SB-003`` ERROR: a line covers several positions that carry no value to weigh them by.
* ``SB-004`` ERROR: a share names a position or line that cannot take it.
* ``SB-005`` ERROR: a new payment line has no value.
* ``SB-006`` WARNING: a position's value changed since its shares were confirmed.
* ``SB-007`` WARNING: the schedule of values does not add up to the contract sum.
* ``SB-008`` WARNING: a line that claims have billed gets a different mapping.
* ``SB-009`` INFO: payment lines or positions are not mapped yet.
* ``SB-010`` ERROR: a position is put in full on a second line.

A finding carries a key and parameters; the screen words it in the reader's language.
"""

from __future__ import annotations

from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
    validation_engine,
)

RULE_SET = "contracts.sov_breakdown"


class _BreakdownRule(ValidationRule):
    """Reports every entry the plan filed under ``fact``."""

    standard = "custom"
    category = RuleCategory.CONSISTENCY
    fact = ""
    message = ""

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = context.data if isinstance(context.data, dict) else {}
        facts = (data.get("breakdown") or {}).get(self.fact) or []
        if not facts:
            return [self._result(True, "OK", {})]
        return [self._result(False, self.message.format(**fact), dict(fact)) for fact in facts]

    def _result(self, passed: bool, message: str, details: dict[str, Any]) -> RuleResult:
        return RuleResult(
            rule_id=self.rule_id,
            rule_name=self.name,
            severity=self.severity,
            category=self.category,
            passed=passed,
            message=message,
            details={"key": self.fact, **details},
        )


class SharesTakeWholePosition(_BreakdownRule):
    rule_id = "SB-001"
    name = "Shares add up to the whole position"
    severity = Severity.ERROR
    description = "A position split over payment lines is billed in full and never twice."
    fact = "shares"
    message = "Position {ordinal}: its shares on {lines} do not make up the whole position."


class PositionLinkedTwice(_BreakdownRule):
    rule_id = "SB-002"
    name = "Position linked to one line"
    severity = Severity.WARNING
    description = "Two lines linked to the same whole position both bill its progress; split it instead."
    fact = "linked_twice"
    message = "Position {ordinal} is on more than one line in full ({lines}). State how it is split."


class PositionTakenTwice(_BreakdownRule):
    rule_id = "SB-010"
    name = "Position given in full to one line only"
    severity = Severity.ERROR
    description = "A position on two lines needs a stated split, or both lines bill all of it."
    fact = "two_wholes"
    message = "Position {ordinal} is on more than one line in full ({lines}). State how it is split."


class LineHasWeights(_BreakdownRule):
    rule_id = "SB-003"
    name = "Positions of a line carry a value"
    severity = Severity.ERROR
    description = "The percent of a line is weighted by the value of its positions."
    fact = "no_weight"
    message = "Line {line} covers several positions without a value, so its progress cannot be weighted."


class ShareTargetsExist(_BreakdownRule):
    rule_id = "SB-004"
    name = "Shares name a usable position and line"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "A share needs a priced position of this project and a line of this contract that is billed."
    fact = "bad_target"
    message = "A share on line {line} names a position or line that cannot be used: {ordinal}."


class NewLineHasValue(_BreakdownRule):
    rule_id = "SB-005"
    name = "New payment line has a value"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "A payment line is billed at a percent of its value."
    fact = "no_value"
    message = "New line {line} has no value. State one, or map priced positions to it."


class PositionUnchanged(_BreakdownRule):
    rule_id = "SB-006"
    name = "Position unchanged since it was mapped"
    severity = Severity.WARNING
    description = "The confirmed weights stay until a person confirms the mapping again."
    fact = "changed"
    message = "Position {ordinal} was {before} when it was mapped and is {after} now."


class ScheduleMeetsContractSum(_BreakdownRule):
    rule_id = "SB-007"
    name = "Schedule of values equals the contract sum"
    severity = Severity.WARNING
    description = "The payment lines together should bill exactly the contract sum."
    fact = "difference"
    message = "The schedule of values is {scheduled}, the contract sum {contract_sum}: difference {difference}."


class BilledLineKeepsMapping(_BreakdownRule):
    rule_id = "SB-008"
    name = "Billed line keeps its mapping"
    severity = Severity.WARNING
    description = "Issued claims keep their figures; the next one bills the difference at the new weights."
    fact = "billed"
    message = (
        "Line {line} is already billed on {claims}. Those claims stay as they are; the next one uses the new mapping."
    )


class EverythingMapped(_BreakdownRule):
    rule_id = "SB-009"
    name = "Lines and positions are mapped"
    severity = Severity.INFO
    category = RuleCategory.COMPLETENESS
    description = "Unmapped items stay listed until a person maps them or says they are not measured."
    fact = "pending"
    message = "Not mapped yet: {lines} payment lines, {positions} positions."


SOV_BREAKDOWN_RULES: tuple[type[_BreakdownRule], ...] = (
    SharesTakeWholePosition,
    PositionLinkedTwice,
    LineHasWeights,
    ShareTargetsExist,
    NewLineHasValue,
    PositionUnchanged,
    ScheduleMeetsContractSum,
    BilledLineKeepsMapping,
    EverythingMapped,
    PositionTakenTwice,
)


def register_sov_breakdown_rules() -> None:
    """Register the rules with the platform rule registry."""
    for rule_class in SOV_BREAKDOWN_RULES:
        rule_registry.register(rule_class(), [RULE_SET])


register_sov_breakdown_rules()


async def evaluate(facts: dict[str, list[dict[str, str]]]) -> list[dict[str, Any]]:
    """Failed findings: rule id, severity, English message, and the key and params to translate."""
    report = await validation_engine.validate(
        data={"breakdown": facts}, rule_sets=[RULE_SET], target_type=RULE_SET, target_id=""
    )
    out = []
    for r in report.results:
        if r.passed or r.is_engine_error:
            continue
        details = dict(r.details or {})
        out.append(
            {
                "rule_id": r.rule_id,
                "severity": str(getattr(r.severity, "value", r.severity)),
                "message": r.message,
                "key": details.pop("key", ""),
                "params": {k: str(v) for k, v in details.items()},
            }
        )
    rank = {"error": 0, "warning": 1}
    return sorted(out, key=lambda f: rank.get(f["severity"], 2))
