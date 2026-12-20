"""A validation run executes and reports its rules in registration order.

The registry used to collect the rule ids of the requested sets into a Python
``set`` and iterate that, so the order of rules (and of the rows in every
report, export and the capped error digest the NCR bridge receives) followed
string hashing and changed from one process to the next.
"""

import pytest

from app.core.validation.engine import (
    RuleCategory,
    RuleRegistry,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationEngine,
    ValidationRule,
)


def _rule(rule_id: str, standard: str) -> ValidationRule:
    class _Rule(ValidationRule):
        severity = Severity.ERROR
        category = RuleCategory.QUALITY

        async def validate(self, context: ValidationContext) -> list[RuleResult]:
            return [
                RuleResult(
                    rule_id=self.rule_id,
                    rule_name=self.name,
                    severity=self.severity,
                    category=self.category,
                    passed=False,
                    message=self.rule_id,
                )
            ]

    rule = _Rule()
    rule.rule_id = rule_id
    rule.name = rule_id
    rule.standard = standard
    return rule


def _registry() -> RuleRegistry:
    registry = RuleRegistry()
    for i in range(40):
        registry.register(_rule(f"alpha.rule_{i:02d}", "alpha"))
    for i in range(10):
        registry.register(_rule(f"beta.rule_{i:02d}", "beta"))
    # A rule shared by both sets must run once, where it first appears.
    registry.register(_rule("alpha.rule_05", "alpha"), ["alpha", "beta"])
    return registry


def test_rules_for_sets_follow_registration_order_and_dedupe() -> None:
    ids = [r.rule_id for r in _registry().get_rules_for_sets(["alpha", "beta"])]
    expected = [f"alpha.rule_{i:02d}" for i in range(40)] + [f"beta.rule_{i:02d}" for i in range(10)]
    assert ids == expected


def test_requested_set_order_decides_which_set_runs_first() -> None:
    ids = [r.rule_id for r in _registry().get_rules_for_sets(["beta", "alpha"])]
    assert ids[:11] == [f"beta.rule_{i:02d}" for i in range(10)] + ["alpha.rule_05"]
    assert len(ids) == len(set(ids)) == 50


@pytest.mark.asyncio
async def test_report_rows_and_error_digest_keep_registration_order() -> None:
    report = await ValidationEngine(_registry()).validate(data={}, rule_sets=["alpha"])
    assert [r.rule_id for r in report.errors] == [f"alpha.rule_{i:02d}" for i in range(40)]
