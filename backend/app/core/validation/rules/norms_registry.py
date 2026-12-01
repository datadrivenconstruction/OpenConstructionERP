# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The ``norms_registry`` rule set: superseded norms on active projects, unverified citations, date order.

Each rule runs one pure check from :mod:`app.modules.norms_registry.validators`
over the payload the norms registry builds for a project.
"""

from __future__ import annotations

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
)
from app.core.validation.messages import translate
from app.core.validation.rules import _get_locale, _ok

NORMS_REGISTRY_RULE_SET = "norms_registry"


class _NormsRegistryRule(ValidationRule):
    standard = NORMS_REGISTRY_RULE_SET
    check_name: str = ""

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        locale = _get_locale(context)
        payload = context.data if isinstance(context.data, dict) else {}
        if not payload:
            return []
        from app.modules.norms_registry import validators as checks

        findings = getattr(checks, self.check_name)(payload)
        base = {
            "rule_id": self.rule_id,
            "rule_name": self.name,
            "severity": self.severity,
            "category": self.category,
        }
        if not findings:
            return [RuleResult(**base, passed=True, message=_ok(locale))]
        return [
            RuleResult(
                **base,
                passed=False,
                message=translate(f"{self.rule_id}.fail", locale=locale, **finding.params),
                element_ref=finding.element_ref,
                details=dict(finding.details),
                suggestion=translate(f"{self.rule_id}.suggestion", locale=locale),
            )
            for finding in findings
        ]


class NormSupersededSelected(_NormsRegistryRule):
    """Flags a superseded or withdrawn norm declared applicable to an active project."""

    rule_id = "norms_registry.superseded_selected"
    name = "Applicable Norm Is Current"
    severity = Severity.WARNING
    category = RuleCategory.COMPLIANCE
    description = "Flags a superseded or withdrawn norm declared applicable to an active project."
    check_name = "check_superseded_selected"


class NormSupersededReference(_NormsRegistryRule):
    """Flags a record of an active project citing a clause of a superseded or withdrawn norm."""

    rule_id = "norms_registry.superseded_reference"
    name = "Cited Clause Is From A Current Norm"
    severity = Severity.WARNING
    category = RuleCategory.COMPLIANCE
    description = "Flags a record of an active project citing a clause of a superseded or withdrawn norm."
    check_name = "check_superseded_reference"


class NormUnverifiedReference(_NormsRegistryRule):
    """Notes a citation taken from seed data not yet checked against the published text."""

    rule_id = "norms_registry.unverified_reference"
    name = "Cited Norm Entry Is Verified"
    severity = Severity.INFO
    category = RuleCategory.COMPLETENESS
    description = "Notes a citation taken from seed data not yet checked against the published text."
    check_name = "check_unverified_reference"


class NormEffectiveDates(_NormsRegistryRule):
    """Flags a norm whose effective end date is before its start date."""

    rule_id = "norms_registry.effective_dates"
    name = "Norm Effective Dates In Order"
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "Flags a norm whose effective end date is before its start date."
    check_name = "check_effective_dates"


NORMS_REGISTRY_RULES: tuple[type[ValidationRule], ...] = (
    NormSupersededSelected,
    NormSupersededReference,
    NormUnverifiedReference,
    NormEffectiveDates,
)

__all__ = ["NORMS_REGISTRY_RULES", "NORMS_REGISTRY_RULE_SET"]
