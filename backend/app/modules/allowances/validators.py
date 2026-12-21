# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Allowances register validation rules (rule set ``allowances``).

Rules run over a plain dict context::

    {
        "allowance": {"id", "project_id", "label", "allowance_type", "held_amount", "currency"},
        "drawdowns": [{"id", "amount", "kind"}],   # kind: "drawdown" | "release"
    }

Errors block the write (HTTP 422); warnings come back with the saved record.
Over-drawing stays a warning on purpose: a provisional sum that turned out too
small must still be trackable.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.core.validation.engine import RuleResult, Severity, ValidationContext, rule_registry
from app.core.validation.money_rules import (
    MAX_SANE_AMOUNT,
    MONEY_TOLERANCE,
    MoneyRule,
    blank,
    currency_of,
    rows,
    section,
    to_dec,
)

ALLOWANCES_RULE_SET = "allowances"

_ZERO = Decimal("0")
_OWN_KEYS = frozenset({"overdrawn", "release_exceeds_drawn"})


def _drawn(context: ValidationContext) -> Decimal:
    """Net drawn: drawdowns count positive, releases negative."""
    total = _ZERO
    for row in rows(context, "drawdowns"):
        amount = to_dec(row.get("amount")) or _ZERO
        total += -amount if row.get("kind") == "release" else amount
    return total


def _money(amount: Decimal, currency: str) -> str:
    from app.core.currency_registry import sentence_amount  # noqa: PLC0415

    return sentence_amount(amount, currency)


class _AllowanceRule(MoneyRule):
    standard = ALLOWANCES_RULE_SET
    message_section = "allowances"
    own_message_keys = _OWN_KEYS


class AllowanceReferencesRule(_AllowanceRule):
    """An allowance belongs to a project and has a label the register can show."""

    rule_id = "allowances.references_present"
    name = "Allowance has a project and a label"
    description = "project_id and label are required"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        a = section(context, "allowance")
        ref = str(a.get("id", ""))
        out = [
            self.fail(context, "reference_present", ref=ref, field=f)
            for f in ("project_id", "label")
            if blank(a.get(f))
        ]
        return out or [self.ok(ref)]


class AllowanceValuesInRangeRule(_AllowanceRule):
    """The held amount is not negative and every drawdown or release moves real money."""

    rule_id = "allowances.values_in_range"
    name = "Allowance amounts are sane"
    description = "held_amount in 0..1e12; each drawdown or release amount above zero"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        a = section(context, "allowance")
        ref = str(a.get("id", ""))
        checks = [(ref, "held_amount", to_dec(a.get("held_amount")), _ZERO, MAX_SANE_AMOUNT)]
        for row in rows(context, "drawdowns"):
            checks.append(
                (str(row.get("id") or ref), "amount", to_dec(row.get("amount")), MONEY_TOLERANCE, MAX_SANE_AMOUNT)
            )
        out = [r for r in (self.out_of_range(context, *c) for c in checks) if r]
        return out or [self.ok(ref)]


class AllowanceReleaseWithinDrawnRule(_AllowanceRule):
    """Releases hand back what was drawn; they cannot take the drawn total below zero."""

    rule_id = "allowances.release_within_drawn"
    name = "Releases do not exceed drawdowns"
    description = "Net drawn (drawdowns minus releases) is never negative"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        a = section(context, "allowance")
        ref = str(a.get("id", ""))
        drawn = _drawn(context)
        if drawn < _ZERO:
            return [self.fail(context, "release_exceeds_drawn", ref=ref, drawn=_money(drawn, currency_of(a)))]
        return [self.ok(ref)]


class AllowanceCurrencyRule(_AllowanceRule):
    """An allowance holding money states its currency, or the register files it as unspecified."""

    rule_id = "allowances.currency_present"
    name = "Allowance currency stated"
    severity = Severity.WARNING
    description = "A non-zero held amount needs a currency"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        a = section(context, "allowance")
        ref = str(a.get("id", ""))
        if to_dec(a.get("held_amount")) and not currency_of(a):
            return [self.fail(context, "currency_present", ref=ref)]
        return [self.ok(ref)]


class AllowanceOverdrawnRule(_AllowanceRule):
    """Drawn beyond the held amount: allowed, but the estimate is short by the excess."""

    rule_id = "allowances.not_overdrawn"
    name = "Allowance not overdrawn"
    severity = Severity.WARNING
    description = "Net drawn does not exceed the held amount"

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        a = section(context, "allowance")
        ref = str(a.get("id", ""))
        held = to_dec(a.get("held_amount")) or _ZERO
        drawn = _drawn(context)
        if drawn - held > MONEY_TOLERANCE:
            currency = currency_of(a)
            return [
                self.fail(context, "overdrawn", ref=ref, drawn=_money(drawn, currency), held=_money(held, currency))
            ]
        return [self.ok(ref)]


ALLOWANCES_RULES = (
    AllowanceReferencesRule,
    AllowanceValuesInRangeRule,
    AllowanceReleaseWithinDrawnRule,
    AllowanceCurrencyRule,
    AllowanceOverdrawnRule,
)


def register_allowances_validation_rules() -> None:
    """Register the allowances rules with the platform rule registry (idempotent)."""
    for rule_class in ALLOWANCES_RULES:
        rule_registry.register(rule_class(), [ALLOWANCES_RULE_SET])


def allowance_payload(allowance: Any, drawdowns: list[Any] | None = None) -> dict[str, Any]:
    """The rule context for an allowance (an ORM row or a namespace) and its drawdowns."""
    items = list(drawdowns if drawdowns is not None else (getattr(allowance, "drawdowns", None) or []))
    return {
        "allowance": {
            "id": str(getattr(allowance, "id", "") or ""),
            "project_id": str(getattr(allowance, "project_id", "") or ""),
            "label": getattr(allowance, "label", "") or "",
            "allowance_type": getattr(allowance, "allowance_type", "") or "",
            "held_amount": getattr(allowance, "held_amount", None),
            "currency": getattr(allowance, "currency", "") or "",
        },
        "drawdowns": [
            {
                "id": str(getattr(d, "id", "") or ""),
                "amount": getattr(d, "amount", None),
                "kind": getattr(d, "kind", None) or "drawdown",
            }
            for d in items
        ],
    }


async def enforce_allowance_rules(
    data: dict[str, Any],
    *,
    target_id: str,
    project_id: str | None,
    operation: str,
    before: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Run the rule set at a write point: errors raise 422, warnings are returned."""
    from app.core.validation.money_rules import enforce_money_rules  # noqa: PLC0415

    register_allowances_validation_rules()
    return await enforce_money_rules(
        ALLOWANCES_RULE_SET,
        data,
        target_type="allowance",
        target_id=target_id,
        project_id=project_id,
        operation=operation,
        before=before,
    )


register_allowances_validation_rules()

__all__ = [
    "ALLOWANCES_RULES",
    "ALLOWANCES_RULE_SET",
    "allowance_payload",
    "enforce_allowance_rules",
    "register_allowances_validation_rules",
]
