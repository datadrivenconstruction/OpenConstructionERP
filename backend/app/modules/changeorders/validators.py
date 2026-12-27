# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Change order validation rules (rule set ``changeorders``).

Rules run over a plain dict context built by the caller::

    {
        "change_order": {"id", "project_id", "code", "status", "previous_status",
                        "cost_impact", "currency", "schedule_impact_days",
                        "external_approval" (only when one is being recorded)},
        "items": [{"id", "original_quantity", "new_quantity", "original_rate",
                   "new_rate", "cost_delta", "currency"}],
    }
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.currency_registry import money_quantum, sentence_amount
from app.core.validation.engine import RuleResult, Severity, ValidationContext, rule_registry
from app.core.validation.messages import translate
from app.core.validation.money_rules import (
    MAX_SANE_AMOUNT,
    MONEY_TOLERANCE,
    MoneyRule,
    blank,
    currency_of,
    locale_of,
    rows,
    section,
    to_dec,
)
from app.modules.changeorders.allocations import allocations_of, commitments_touched
from app.modules.changeorders.external_approval import EXTERNAL_APPROVAL_KEY
from app.modules.changeorders.service import VALID_TRANSITIONS

CHANGEORDERS_RULE_SET = "changeorders"

#: A scope change can run for years, not for a century.
MAX_SCHEDULE_DAYS = Decimal("3650")


def external_of(co: dict[str, Any]) -> dict[str, Any] | None:
    """The outside approval being recorded by this write, if it is one."""
    found = co.get(EXTERNAL_APPROVAL_KEY)
    return found if isinstance(found, dict) else None


class ChangeOrderTotalMatchesItemsRule(MoneyRule):
    """The cost impact equals the sum of the item deltas, and each delta follows its numbers."""

    rule_id = "changeorders.total_matches_items"
    name = "Change order total equals the sum of its items"
    standard = CHANGEORDERS_RULE_SET
    description = "cost_impact must equal the item deltas, and each delta new qty x rate minus original"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        co = section(context, "change_order")
        items = rows(context, "items")
        ref = str(co.get("id", ""))
        currency = currency_of(co)
        out: list[RuleResult] = []
        # One minor unit of the order's currency: lines are rounded to it, so
        # a won order may differ from qty x rate by up to half a won per line.
        slack = max(MONEY_TOLERANCE, money_quantum(currency))
        total = Decimal("0")
        for item in items:
            delta = to_dec(item.get("cost_delta"))
            if delta is None:
                continue
            total += delta
            parts = [to_dec(item.get(k)) for k in ("original_quantity", "new_quantity", "original_rate", "new_rate")]
            if any(p is None for p in parts):
                continue
            oq, nq, orate, nrate = parts
            bad = self.total_mismatch(
                context, str(item.get("id", ref)), "item", delta, nq * nrate - oq * orate, currency, slack
            )
            if bad:
                out.append(bad)
        stated = to_dec(co.get("cost_impact"))
        if stated is not None and items:
            bad = self.total_mismatch(context, ref, "change order", stated, total, currency, slack)
            if bad:
                out.append(bad)
        return out or [self.ok(ref)]


class ChangeOrderRangesRule(MoneyRule):
    """Quantities and rates are non-negative and below the unit-slip ceiling."""

    rule_id = "changeorders.values_in_range"
    name = "Change order quantities and rates are sane"
    standard = CHANGEORDERS_RULE_SET
    description = "Item quantities and rates must be between 0 and 1e12; schedule impact within +-3650 days"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        co = section(context, "change_order")
        out: list[RuleResult] = []
        for item in rows(context, "items"):
            for field in ("original_quantity", "new_quantity", "original_rate", "new_rate"):
                bad = self.out_of_range(
                    context, str(item.get("id", "")), field, to_dec(item.get(field)), Decimal("0"), MAX_SANE_AMOUNT
                )
                if bad:
                    out.append(bad)
        bad = self.out_of_range(
            context,
            str(co.get("id", "")),
            "schedule_impact_days",
            to_dec(co.get("schedule_impact_days")),
            -MAX_SCHEDULE_DAYS,
            MAX_SCHEDULE_DAYS,
        )
        if bad:
            out.append(bad)
        return out or [self.ok(str(co.get("id", "")))]


class ChangeOrderCurrencyRule(MoneyRule):
    """A change order that carries money states one currency, the same on every item."""

    rule_id = "changeorders.currency_consistent"
    name = "Change order currency stated and consistent"
    standard = CHANGEORDERS_RULE_SET
    description = "Currency must be present on a change order with a cost impact and match its items"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        co = section(context, "change_order")
        ref = str(co.get("id", ""))
        impact = to_dec(co.get("cost_impact"))
        items = rows(context, "items")
        carries_money = (impact is not None and impact != 0) or any(
            (to_dec(i.get("cost_delta")) or 0) != 0 for i in items
        )
        if not carries_money:
            return [self.ok(ref)]
        found = self.currency_findings(context, ref, currency_of(co), [currency_of(i) for i in items])
        return found or [self.ok(ref)]


class ChangeOrderReferencesRule(MoneyRule):
    """A change order names its project and carries a code."""

    rule_id = "changeorders.references_present"
    name = "Change order references present"
    standard = CHANGEORDERS_RULE_SET
    severity = Severity.ERROR
    description = "project_id and code are required"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        co = section(context, "change_order")
        ref = str(co.get("id", ""))
        out = [
            self.fail(context, "reference_present", ref=ref, field=field)
            for field in ("project_id", "code")
            if blank(co.get(field))
        ]
        return out or [self.ok(ref)]


class ChangeOrderStatusTransitionRule(MoneyRule):
    """The status moved along an edge of the change order workflow."""

    rule_id = "changeorders.status_transition"
    name = "Change order status transition allowed"
    standard = CHANGEORDERS_RULE_SET
    description = "draft -> submitted -> approved/rejected -> executed; no skipping, nothing after executed"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        co = section(context, "change_order")
        ref = str(co.get("id", ""))
        if external_of(co) is not None:
            # Recording an outside approval takes a draft straight to approved, and nothing else.
            previous, current = co.get("previous_status"), co.get("status")
            if previous == "draft" and current == "approved":
                return [self.ok(ref)]
            return [self.fail(context, "status_transition", ref=ref, from_status=previous, to_status=current)]
        found = self.status_findings(context, ref, co.get("previous_status"), co.get("status"), VALID_TRANSITIONS)
        return found or [self.ok(ref)]


class ChangeOrderAllocationSumRule(MoneyRule):
    """The allocations of a change order across commitments add up to its amount."""

    rule_id = "changeorders.allocation_matches_amount"
    name = "Change order allocations add up to its amount"
    standard = CHANGEORDERS_RULE_SET
    severity = Severity.ERROR
    message_section = "co_allocation"
    description = "commitment_allocations must sum to the change order amount"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        co = section(context, "change_order")
        ref = str(co.get("id", ""))
        allocations = allocations_of(co.get("commitment_allocations"))
        amount = to_dec(co.get("cost_impact"))
        if not allocations or amount is None:
            return [self.ok(ref)]
        allocated = sum((a["amount"] for a in allocations), Decimal("0"))
        if abs(allocated - amount) <= MONEY_TOLERANCE:
            return [self.ok(ref)]
        currency = currency_of(co)
        return [
            self.fail(
                context,
                "sum",
                ref=ref,
                code=str(co.get("code") or ref),
                allocated=sentence_amount(allocated, currency),
                amount=sentence_amount(amount, currency),
            )
        ]


class ChangeOrderAllocationNeededRule(MoneyRule):
    """A change order touching several commitments says how its amount splits."""

    rule_id = "changeorders.allocation_needed"
    name = "Allocate a change order that touches several commitments"
    standard = CHANGEORDERS_RULE_SET
    severity = Severity.WARNING
    message_section = "co_allocation"
    description = "A change order linked to more than one order raises none of them until allocated"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        co = section(context, "change_order")
        ref = str(co.get("id", ""))
        touched = commitments_touched(co.get("linked_po_ids"), None)
        if touched < 2 or allocations_of(co.get("commitment_allocations")):
            return [self.ok(ref)]
        return [self.fail(context, "missing", ref=ref, code=str(co.get("code") or ref), count=touched)]


class _ExternalApprovalRule(MoneyRule):
    """Base for the rules on an approval given outside; they pass on every other write."""

    standard = CHANGEORDERS_RULE_SET
    severity = Severity.ERROR
    message_section = "co_external"

    def findings(self, context: ValidationContext, external: dict[str, Any], ref: str) -> list[RuleResult]:
        raise NotImplementedError

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        co = section(context, "change_order")
        ref = str(co.get("id", ""))
        external = external_of(co)
        if external is None:
            return [self.ok(ref)]
        return self.findings(context, external, ref) or [self.ok(ref)]


class ExternalApprovalDatesRule(_ExternalApprovalRule):
    """The original approval date is stated and is not in the future."""

    rule_id = "changeorders.external_dates"
    name = "Outside approval dates"
    suggestion_key = "co_external.suggestion"
    description = "approved_on is required and not after today; an earlier effective date is a warning"

    def findings(self, context: ValidationContext, external: dict[str, Any], ref: str) -> list[RuleResult]:
        approved, effective, today = (external.get(k) for k in ("approved_on", "effective_on", "today"))
        if approved is None:
            return [self.fail(context, "date_missing", ref=ref)]
        if today is not None and approved > today:
            return [self.fail(context, "date_future", ref=ref, date=approved)]
        if effective is not None and effective < approved:
            return [
                self.fail(
                    context,
                    "effective_earlier",
                    ref=ref,
                    severity=Severity.WARNING,
                    effective=effective,
                    approved=approved,
                )
            ]
        return []


class ExternalApprovalPartyRule(_ExternalApprovalRule):
    """The person or authority that approved the change outside is named."""

    rule_id = "changeorders.external_party"
    name = "Outside approval names the approving party"
    suggestion_key = "co_external.suggestion"
    description = "party is required on an outside approval"

    def findings(self, context: ValidationContext, external: dict[str, Any], ref: str) -> list[RuleResult]:
        return [self.fail(context, "party_missing", ref=ref)] if blank(external.get("party")) else []


class ExternalApprovalEvidenceRule(_ExternalApprovalRule):
    """An outside approval has a document of this project, or a reason and a second person."""

    rule_id = "changeorders.external_evidence"
    name = "Outside approval is evidenced"
    suggestion_key = "co_external.suggestion"
    description = (
        "At least one project document is required; without one, a written reason recorded by "
        "someone who neither created nor submitted the order"
    )

    def findings(self, context: ValidationContext, external: dict[str, Any], ref: str) -> list[RuleResult]:
        if external.get("unknown_document_count"):
            return [self.fail(context, "document_unknown", ref=ref)]
        if not external.get("document_count") and blank(external.get("no_evidence_reason")):
            return [self.fail(context, "evidence_missing", ref=ref)]
        if not external.get("document_count") and external.get("own_order", True):
            found = self.fail(context, "own_order", ref=ref)
            found.suggestion = translate("co_external.own_order.suggestion", locale=locale_of(context))
            return [found]
        return []


class ExternalApprovalPeriodRule(_ExternalApprovalRule):
    """The original approval date is not in a period already certified or closed."""

    rule_id = "changeorders.external_period_open"
    name = "Outside approval falls in an open period"
    severity = Severity.WARNING
    description = "Warns when a certificate or a ledger already covers the original approval date"

    def findings(self, context: ValidationContext, external: dict[str, Any], ref: str) -> list[RuleResult]:
        periods = external.get("closed_periods") or []
        if not periods:
            return []
        named = ", ".join(f"{p.get('label')} ({p.get('period_to')})" for p in periods)
        return [self.fail(context, "period_closed", ref=ref, date=external.get("approved_on"), periods=named)]


CHANGEORDERS_RULES = (
    ChangeOrderTotalMatchesItemsRule,
    ChangeOrderRangesRule,
    ChangeOrderCurrencyRule,
    ChangeOrderReferencesRule,
    ChangeOrderStatusTransitionRule,
    ChangeOrderAllocationSumRule,
    ChangeOrderAllocationNeededRule,
    ExternalApprovalDatesRule,
    ExternalApprovalPartyRule,
    ExternalApprovalEvidenceRule,
    ExternalApprovalPeriodRule,
)


def register_changeorders_validation_rules() -> None:
    """Register the change order rules with the platform rule registry."""
    for rule_class in CHANGEORDERS_RULES:
        rule_registry.register(rule_class(), [CHANGEORDERS_RULE_SET])


__all__ = ["CHANGEORDERS_RULES", "CHANGEORDERS_RULE_SET", "MONEY_TOLERANCE", "register_changeorders_validation_rules"]
