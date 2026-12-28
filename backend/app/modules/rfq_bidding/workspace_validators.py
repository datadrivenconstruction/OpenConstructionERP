# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Validation rules of the request workspace, over the figures its page shows."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)
from app.core.validation.messages import DEFAULT_LOCALE, translate

#: Run by ``RequestWorkspaceService.read`` over ``{"coverage": ..., "excesses": [...]}``.
RFQ_WORKSPACE_RULE_SET = "rfq_workspace"
#: Run by ``RequestWorkspaceService.budget`` over the split it returns.
RFQ_BUDGET_RULE_SET = "rfq_budget_split"


def _locale(context: ValidationContext) -> str:
    return str((context.metadata or {}).get("locale") or DEFAULT_LOCALE)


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
        locale = _locale(context)
        if not over:
            return [self._outcome(True, translate("rfq.quantity_requested_once.pass", locale=locale))]
        return [
            self._outcome(
                False,
                translate(
                    "rfq.quantity_requested_once.fail",
                    locale=locale,
                    line=f"{item['ordinal']} {item['name']}".strip(),
                    requested=item["requested_quantity"],
                    quantity=item["bill_quantity"],
                    unit=item["unit"],
                ),
                element_ref=item["position_id"],
                suggestion=translate("rfq.quantity_requested_once.suggestion", locale=locale),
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
                    translate("rfq.bill_fully_requested.pass", locale=_locale(context))
                    if open_lines == 0
                    else translate(
                        "rfq.bill_fully_requested.fail", locale=_locale(context), open=open_lines, total=total
                    )
                ),
                details=dict(figures),
            )
        ]


class RFQBudgetSplitReconciles(ValidationRule):
    """The contracts, the open rest and the overlap must add up to the direct cost of the bill."""

    rule_id = "rfq.budget_split_reconciles"
    name = "Budget Split Reconciles"
    standard = "rfq"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "Compares the budget split over requests with the direct cost the bill itself reports."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = _data(context)
        if not data:
            return []
        parts = Decimal(data["assigned"]) - Decimal(data["overlap"])
        parts += Decimal(data["unassigned"]) + Decimal(data["not_requestable"])
        direct = Decimal(data["direct_cost"])
        passed = parts == direct
        key = "pass" if passed else "fail"
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=passed,
                message=translate(
                    f"{self.rule_id}.{key}",
                    locale=_locale(context),
                    parts=format(parts, "f"),
                    direct=format(direct, "f"),
                    currency=data["currency"],
                ),
            )
        ]


class RFQBudgetInOneCurrency(ValidationRule):
    """Money without an exchange rate is outside the split and has to be named."""

    rule_id = "rfq.budget_in_one_currency"
    name = "Budget In One Currency"
    standard = "rfq"
    severity = Severity.WARNING
    category = RuleCategory.COMPLETENESS
    description = "Names bill amounts in a currency the project has no exchange rate for."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=False,
                message=translate(
                    f"{self.rule_id}.fail",
                    locale=_locale(context),
                    amount=item["amount"],
                    currency=item["currency"],
                    lines=item["lines"],
                ),
                element_ref=item["currency"],
                suggestion=translate(f"{self.rule_id}.suggestion", locale=_locale(context)),
            )
            for item in _data(context).get("unconverted") or []
        ]


def register_workspace_validation_rules() -> None:
    """Register the workspace rules; idempotent, the registry keys rules by id."""
    for rule in (RFQQuantityRequestedOnce(), RFQBillFullyRequested()):
        rule_registry.register(rule, [RFQ_WORKSPACE_RULE_SET])
    for budget_rule in (RFQBudgetSplitReconciles(), RFQBudgetInOneCurrency()):
        rule_registry.register(budget_rule, [RFQ_BUDGET_RULE_SET])
