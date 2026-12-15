# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Takeoff validation rules: page scales (RFC 38 R4, R9).

Registered into the ``takeoff_scale`` rule set at import time (the module loader
imports ``validators`` for autodiscovery). The rules read
``context.data = {"page_scales": ..., "measurements": [...]}`` and apply the same
checks as ``GET /takeoff/documents/{id}/scale-validation/``.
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
from app.modules.takeoff import scale_math

logger = logging.getLogger(__name__)

RULE_SET = "takeoff_scale"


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


def register_takeoff_validation_rules() -> None:
    """Register the takeoff scale rules into their own rule set."""
    rule_registry.register(UncalibratedPageRule(), [RULE_SET])
    rule_registry.register(AnnotationMismatchRule(), [RULE_SET])
    logger.debug("Registered takeoff scale validation rules")


register_takeoff_validation_rules()
