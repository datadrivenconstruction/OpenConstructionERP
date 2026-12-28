# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Validation rule set ``requirement_spec``.

The rules read one payload, built by ``RequirementSpecService.validation_payload``::

    {"article_code", "lines": [...], "targets": [...], "requirements": {id: {...}},
     "linked": [requirement ids with a BOQ item], "current_hash", "released_hash", "sources": [...]}

Every rule calls the same pure functions the service uses (``rules.py``) and keeps the findings of its
own codes, so a check has one implementation.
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
)
from app.modules.requirement_spec import rules
from app.modules.requirement_spec.messages import translate

RULE_SET = "requirement_spec"


def _data(context: ValidationContext) -> dict[str, Any]:
    return context.data if isinstance(context.data, dict) else {}


def _locale(context: ValidationContext) -> str:
    return str((getattr(context, "metadata", None) or {}).get("locale") or "en")


def _all_findings(context: ValidationContext) -> list[rules.Finding]:
    data = _data(context)
    if "article_code" not in data:
        return []
    found = rules.article_findings(
        article_code=data["article_code"],
        lines=data.get("lines") or [],
        targets=data.get("targets") or [],
        requirements=data.get("requirements") or {},
    )
    found += rules.position_findings(
        article_code=data["article_code"], lines=data.get("lines") or [], linked=data.get("linked") or []
    )
    found += rules.release_findings(
        article_code=data["article_code"],
        current_hash=data.get("current_hash") or "",
        released_hash=data.get("released_hash"),
    )
    return found + rules.source_findings(data.get("sources") or [])


class _SpecRule(ValidationRule):
    standard = "requirement_spec"
    category = RuleCategory.CONSISTENCY
    severity = Severity.ERROR
    key = ""
    codes: tuple[str, ...] = ()

    @property
    def _base(self) -> str:
        return f"requirement_spec.rules.{self.key}"

    def _result(self, locale: str, passed: bool, ref: str, severity: Severity | None = None) -> RuleResult:
        return RuleResult(
            rule_id=self.rule_id,
            rule_name=self.name,
            severity=severity or self.severity,
            category=self.category,
            passed=passed,
            message=translate("requirement_spec.rules.ok", locale=locale)
            if passed
            else translate(f"{self._base}.fail", locale=locale, ref=ref),
            element_ref=ref,
            suggestion=None if passed else translate(f"{self._base}.suggestion", locale=locale),
        )

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        loc = _locale(context)
        found = [f for f in _all_findings(context) if f.code in self.codes]
        if not found:
            return [self._result(loc, True, "article")]
        return [
            self._result(loc, False, f.ref, Severity.WARNING if f.severity == rules.WARNING else Severity.ERROR)
            for f in found
        ]


class ArticleHasRequirements(_SpecRule):
    key = "article_has_requirements"
    rule_id = "requirement_spec.article_has_requirements"
    name = "Article Has Requirements"
    description = "An article has at least one confirmed requirement before its specification is released."
    codes = ("article_without_requirements",)


class TargetsResolve(_SpecRule):
    key = "targets_resolve"
    rule_id = "requirement_spec.targets_resolve"
    name = "Targets Resolve"
    description = "Every target names a known selector kind and a requirement of this project."
    codes = ("target_selector_invalid", "target_requirement_missing")


class TargetsConfirmed(_SpecRule):
    key = "targets_confirmed"
    rule_id = "requirement_spec.targets_confirmed"
    name = "Targets Confirmed"
    severity = Severity.WARNING
    description = "A target suggested by extraction or AI is confirmed by a person before it counts."
    codes = ("target_unconfirmed",)


class ConstraintsConsistent(_SpecRule):
    key = "constraints_consistent"
    rule_id = "requirement_spec.constraints_consistent"
    name = "Constraints Consistent"
    description = "No two requirements on the same attribute of an article exclude each other."
    codes = ("constraint_conflict",)


class RequirementsVerifiable(_SpecRule):
    key = "requirements_verifiable"
    rule_id = "requirement_spec.requirements_verifiable"
    name = "Requirements Verifiable"
    severity = Severity.WARNING
    description = "A must requirement names how it is verified, and every requirement says where it comes from."
    codes = ("requirement_unverifiable", "requirement_without_origin")


class RequirementWithoutPosition(_SpecRule):
    key = "requirement_without_position"
    rule_id = "requirement_spec.requirement_without_position"
    name = "Requirement Has a BOQ Item"
    category = RuleCategory.COMPLETENESS
    severity = Severity.WARNING
    description = "Once an article is linked to the BOQ, every requirement of it names the item that covers it."
    codes = ("requirement_without_position",)


class ReleaseCurrent(_SpecRule):
    key = "release_current"
    rule_id = "requirement_spec.release_current"
    name = "Release Current"
    severity = Severity.WARNING
    description = "The specification has not changed since the current release was issued."
    codes = ("release_stale",)


class SourcesReliable(_SpecRule):
    key = "sources_reliable"
    rule_id = "requirement_spec.sources_reliable"
    name = "Sources Reliable"
    description = "The sources the requirements were read from are unchanged, readable and reviewed."
    codes = ("source_stale", "source_failed", "source_unreviewed")


SPEC_RULES: tuple[type[ValidationRule], ...] = (
    ArticleHasRequirements,
    TargetsResolve,
    TargetsConfirmed,
    ConstraintsConsistent,
    RequirementsVerifiable,
    RequirementWithoutPosition,
    ReleaseCurrent,
    SourcesReliable,
)


def register_requirement_spec_rules() -> None:
    """Idempotently register the requirement specification rules."""
    for rule in SPEC_RULES:
        rule_registry.register(rule(), rule_sets=[RULE_SET])


register_requirement_spec_rules()
