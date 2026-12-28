# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Takeoff validation rules: page scales (RFC 38 R4, R9) and the scope list.

Registered into the ``takeoff_scale`` rule set at import time (the module loader
imports ``validators`` for autodiscovery). The rules read
``context.data = {"page_scales": ..., "measurements": [...]}`` and apply the same
checks as ``GET /takeoff/documents/{id}/scale-validation/``.

The ``takeoff_scope`` set reads ``context.data = {"scope_items": [...]}`` with the items of
``GET /takeoff/scope/`` and reports the same findings as that endpoint.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)
from app.modules.takeoff import scale_math, scope_math

logger = logging.getLogger(__name__)

RULE_SET = "takeoff_scale"
SCOPE_RULE_SET = "takeoff_scope"


def _issues(data: Any, rule: str) -> list[dict[str, Any]]:
    if not isinstance(data, dict) or not isinstance(data.get("measurements"), list):
        return []
    rows = [SimpleNamespace(**m) if isinstance(m, dict) else m for m in data["measurements"]]
    return [i for i in scale_math.validate_document_scales(data.get("page_scales"), rows) if i["rule"] == rule]


class UncalibratedPageRule(ValidationRule):
    """A page carries scaled measurements but no calibrated scale."""

    rule_id = "takeoff.scale.uncalibrated_page"
    name = "Measured page has a calibrated scale"
    standard = "custom"
    severity = Severity.ERROR
    category = RuleCategory.COMPLETENESS
    description = "Every page with length, area or volume measurements needs its own calibrated scale."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=Severity.ERROR,
                category=self.category,
                passed=False,
                message=f"Page {i['page']} has measurements but no calibrated scale.",
                details=i["params"],
                suggestion="Pick a preset scale or calibrate the page with a known dimension.",
            )
            for i in _issues(context.data, self.rule_id)
        ]


class AnnotationMismatchRule(ValidationRule):
    """A measured quantity differs from the figure printed on the drawing by more than 2 %."""

    rule_id = "takeoff.scale.annotation_mismatch"
    name = "Measurement agrees with the drawing annotation"
    standard = "custom"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "Flags a measurement that differs from the quantity printed next to the shape by more than 2 %."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=Severity.WARNING,
                category=self.category,
                passed=False,
                message=(
                    f"Measurement differs by {i['params']['diff_pct']} % from the drawing note "
                    f'"{i["params"]["text"]}" on page {i["page"]}.'
                ),
                element_ref=i["measurement_id"],
                details=i["params"],
                suggestion="Check the page scale with a known dimension.",
            )
            for i in _issues(context.data, self.rule_id)
        ]


class _ScopeRule(ValidationRule):
    """Findings of one rule over the scope list."""

    standard = "custom"
    category = RuleCategory.COMPLETENESS
    messages: dict[str, tuple[str, str]] = {}

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        data = context.data
        items = data.get("scope_items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return []
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=False,
                message=self.messages[f["code"]][0].format(**f["params"]),
                element_ref=f["item_id"],
                details=f["params"],
                suggestion=self.messages[f["code"]][1],
            )
            for f in scope_math.findings(items)
            if f["rule"] == self.rule_id
        ]


class ScopePendingRule(_ScopeRule):
    """An item of the scope list has no measurement, or nobody decided who does it."""

    rule_id = "takeoff.scope.pending"
    name = "Every scope item is measured"
    severity = Severity.WARNING
    description = "Flags scope items without a measurement and items whose responsibility is open."
    messages = {
        "pending": ("{title} is not measured yet.", "Measure it, or exclude it with a reason."),
        "unresolved": ("Nobody decided who does {title}.", "Decide who does it, or exclude it with a reason."),
    }


class ScopeUnitMismatchRule(_ScopeRule):
    """The measurements of an item are in another unit than the item."""

    rule_id = "takeoff.scope.unit_mismatch"
    name = "Measurements are in the unit of the scope item"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "Flags a scope item whose measurement group is measured in another unit."
    messages = {
        "unit_mismatch": (
            "{title} is listed in {unit} but measured in {measured}.",
            "Correct the unit, or pick the right measurement group.",
        ),
    }


class ScopePricedByOthersRule(_ScopeRule):
    """Something others supply, or that is excluded, carries a price in the BOQ."""

    rule_id = "takeoff.scope.priced_but_by_others"
    name = "Nothing supplied by others is priced"
    severity = Severity.WARNING
    category = RuleCategory.CONSISTENCY
    description = "Flags a priced BOQ line for a scope item that others supply or that is excluded."
    messages = {
        "priced_but_by_others": (
            "{title} is supplied by others, but BOQ line {line} prices it.",
            "Take the price out of the line, or change who does it.",
        ),
        "priced_but_excluded": (
            "{title} is excluded, but BOQ line {line} prices it.",
            "Take the price out of the line, or change who does it.",
        ),
    }


def register_takeoff_validation_rules() -> None:
    """Register the scale and the scope rules, each into its own rule set."""
    rule_registry.register(UncalibratedPageRule(), [RULE_SET])
    rule_registry.register(AnnotationMismatchRule(), [RULE_SET])
    rule_registry.register(ScopePendingRule(), [SCOPE_RULE_SET])
    rule_registry.register(ScopeUnitMismatchRule(), [SCOPE_RULE_SET])
    rule_registry.register(ScopePricedByOthersRule(), [SCOPE_RULE_SET])
    logger.debug("Registered takeoff validation rules")


register_takeoff_validation_rules()
