# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Validation rules of the request workspace, over the figures its page shows."""

from __future__ import annotations

from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)

#: Run by ``RequestWorkspaceService.read`` over ``{"coverage": ..., "excesses": [...]}``.
RFQ_WORKSPACE_RULE_SET = "rfq_workspace"


def _data(context: ValidationContext) -> dict[str, Any]:
    return context.data if isinstance(context.data, dict) else {}


class RFQQuantityRequestedOnce(ValidationRule):
    """No quantity of the bill may be out for prices more than once unnoticed."""

    rule_id = "rfq.quantity_requested_once"
    name = "Quantity Requested Once"
    standard = "rfq"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "Flags a quantity that RFQs and tender packages together request beyond what the bill holds."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        over = _data(context).get("excesses") or []
        if not over:
            return [self._outcome(True, "No quantity of the bill is requested twice.")]
        return [
            self._outcome(
                False,
                (
                    f"{item['ordinal']} {item['name']}: {item['requested_quantity']} {item['unit']} requested, "
                    f"the bill holds {item['bill_quantity']}."
                ),
                element_ref=item["position_id"],
                suggestion="Take the quantity out of one of the requests, or cancel the request that is obsolete.",
                details=dict(item),
            )
            for item in over
        ]

    def _outcome(self, passed: bool, message: str, **extra: Any) -> RuleResult:
        return RuleResult(
            rule_id=self.rule_id,
            rule_name=self.name,
            severity=self.severity,
            category=self.category,
            passed=passed,
            message=message,
            **extra,
        )


class RFQBillFullyRequested(ValidationRule):
    """Name the part of the bill nobody has been asked to price."""

    rule_id = "rfq.bill_fully_requested"
    name = "Bill Fully Requested"
    standard = "rfq"
    severity = Severity.INFO
    category = RuleCategory.COMPLETENESS
    description = "Reports how many lines of the bill are not, or only partly, out for prices."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        figures = _data(context).get("coverage") or {}
        total = int(figures.get("lines_total") or 0)
        open_lines = int(figures.get("lines_open") or 0) + int(figures.get("lines_partial") or 0)
        if total == 0:
            return []
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=open_lines == 0,
                message=(
                    "Every line of the bill is out for prices."
                    if open_lines == 0
                    else f"{open_lines} of {total} lines of the bill are not fully out for prices."
                ),
                details=dict(figures),
            )
        ]


def register_workspace_validation_rules() -> None:
    """Register the workspace rules; idempotent, the registry keys rules by id."""
    for rule in (RFQQuantityRequestedOnce(), RFQBillFullyRequested()):
        rule_registry.register(rule, [RFQ_WORKSPACE_RULE_SET])
