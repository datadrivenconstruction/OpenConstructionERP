# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Validation rules for a project's rules (project skills).

Rule set ``project_skills``, run over ``{"skills": [skill dicts]}``:

* ``project_skills.examples_agree`` - ERROR. A naming, sheet set or status
  rule whose own worked example contradicts it teaches people and agents the
  wrong thing; every check made with it is suspect.
* ``project_skills.template_unverified`` - WARNING. A rule seeded from a
  template marked ``to_verify`` and never edited since: it was written from
  general practice and nobody has confirmed it against the source standard.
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
from app.core.validation.messages import translate
from app.modules.project_skills.logic import try_skill

PROJECT_SKILLS_RULE_SET = "project_skills"
_CHECKABLE = {"naming", "sheet_set", "status_codes"}


def _locale(context: ValidationContext) -> str:
    locale = (context.metadata or {}).get("locale")
    return locale.strip() if isinstance(locale, str) and locale.strip() else "en"


def _skills(context: ValidationContext) -> list[dict[str, Any]]:
    data = context.data if isinstance(context.data, dict) else {}
    return [s for s in data.get("skills") or [] if isinstance(s, dict)]


def _example_agrees(skill: dict[str, Any], example: dict[str, Any]) -> bool:
    result = try_skill(skill, str(example.get("value") or ""))
    if not result.get("configured", True):
        return True
    ok = bool(result.get("ok", result.get("complete", True)))
    return ok == bool(example.get("valid", True))


class ExamplesAgreeWithRule(ValidationRule):
    """Every worked example behaves as it is marked under its own rule."""

    rule_id = "project_skills.examples_agree"
    name = "Rule examples agree with the rule"
    standard = PROJECT_SKILLS_RULE_SET
    severity = Severity.ERROR
    category = RuleCategory.CONSISTENCY
    description = "A worked example marked valid must pass its rule and one marked invalid must fail it."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        locale = _locale(context)
        out: list[RuleResult] = []
        for skill in _skills(context):
            if skill.get("kind") not in _CHECKABLE:
                continue
            for example in skill.get("examples") or []:
                if not isinstance(example, dict) or not example.get("value"):
                    continue
                passed = _example_agrees(skill, example)
                params = {"skill": skill.get("key"), "value": example.get("value")}
                out.append(
                    RuleResult(
                        rule_id=self.rule_id,
                        rule_name=self.name,
                        severity=self.severity,
                        category=self.category,
                        passed=passed,
                        message="OK" if passed else translate("project_skills.examples_agree.fail", locale, **params),
                        element_ref=str(skill.get("id") or skill.get("key")),
                        suggestion=None
                        if passed
                        else translate("project_skills.examples_agree.suggestion", locale, **params),
                        details=params,
                    )
                )
        return out


class TemplateRuleVerified(ValidationRule):
    """A template rule marked ``to_verify`` has been reviewed (edited at least once)."""

    rule_id = "project_skills.template_unverified"
    name = "Template rules are confirmed"
    standard = PROJECT_SKILLS_RULE_SET
    severity = Severity.WARNING
    category = RuleCategory.COMPLIANCE
    description = "A rule seeded from a template marked to verify must be confirmed against its source."

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        locale = _locale(context)
        out: list[RuleResult] = []
        for skill in _skills(context):
            if skill.get("source") in (None, "", "custom"):
                continue
            rule = skill.get("rule") or {}
            passed = not (rule.get("_status") == "to_verify" and int(skill.get("version") or 1) <= 1)
            params = {"skill": skill.get("key")}
            out.append(
                RuleResult(
                    rule_id=self.rule_id,
                    rule_name=self.name,
                    severity=self.severity,
                    category=self.category,
                    passed=passed,
                    message="OK" if passed else translate("project_skills.template_unverified.fail", locale, **params),
                    element_ref=str(skill.get("id") or skill.get("key")),
                    suggestion=None
                    if passed
                    else translate("project_skills.template_unverified.suggestion", locale, **params),
                    details={**params, "reference": rule.get("_reference")},
                )
            )
        return out


_RULES: list[ValidationRule] = [ExamplesAgreeWithRule(), TemplateRuleVerified()]


def register_project_skills_rules() -> None:
    """Register the rule set; idempotent (the registry overwrites by id)."""
    for rule in _RULES:
        rule_registry.register(rule, [PROJECT_SKILLS_RULE_SET])
