"""Rule sets that were registered but never run through the engine now are.

Equipment rates and delay analysis called their rule classes directly, so a rule
a pack registered into the set never ran and the locale never reached them. The
baseline, DATEV / booking export and tender excerpt sets had no caller at all.
Each test reaches the set through the code path the module uses at its save or
export point.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi import HTTPException

from app.core.validation.engine import (
    RuleCategory,
    RuleResult,
    Severity,
    ValidationContext,
    ValidationRule,
    rule_registry,
)


class _Marker(ValidationRule):
    rule_id = "test.marker_in_set"
    name = "Marker"
    standard = "test"
    severity = Severity.WARNING
    category = RuleCategory.CUSTOM

    async def validate(self, context: ValidationContext) -> list[RuleResult]:
        return [
            RuleResult(
                rule_id=self.rule_id,
                rule_name=self.name,
                severity=self.severity,
                category=self.category,
                passed=False,
                message="marker",
            )
        ]


async def _with_marker(rule_set: str, run):
    rule_registry.register(_Marker(), [rule_set])
    try:
        return await run()
    finally:
        rule_registry._rule_sets[rule_set].remove(_Marker.rule_id)


@pytest.mark.asyncio
async def test_equipment_rates_run_every_rule_of_the_set() -> None:
    from app.modules.equipment.rate_validators import RATE_RULE_SET, run_rate_rules

    rows = await _with_marker(RATE_RULE_SET, lambda: run_rate_rules({"items": []}))
    assert "test.marker_in_set" in {r["rule_id"] for r in rows}


@pytest.mark.asyncio
async def test_delay_analysis_runs_every_rule_of_the_set() -> None:
    from app.modules.schedule_advanced.validators import DELAY_RULE_SET, run_delay_rules

    payload = {"analysis": {"id": "a", "name": "Window 1", "has_baseline": False}, "events": []}
    rows = await _with_marker(DELAY_RULE_SET, lambda: run_delay_rules(payload))
    ids = {r["rule_id"] for r in rows if not r["passed"]}
    assert ids == {"test.marker_in_set", "delay_analysis.no_baseline"}


@pytest.mark.asyncio
async def test_two_approved_baselines_of_one_schedule_are_refused() -> None:
    from app.modules.schedule.validators import enforce_single_approved_baseline

    one = [
        {"id": "b0", "name": "B0", "schedule_id": "s1", "is_active": False},
        {"id": "b1", "name": "B1", "schedule_id": "s1", "is_active": True},
    ]
    await enforce_single_approved_baseline(one)
    with pytest.raises(HTTPException) as caught:
        await enforce_single_approved_baseline([{**one[0], "is_active": True}, one[1]])
    assert caught.value.status_code == 422
    assert caught.value.detail["error"] == "baseline_not_single_approved"


@pytest.mark.asyncio
async def test_datev_export_rules_run_at_the_plan() -> None:
    import app.modules.dach_pack.hooks  # noqa: F401 - registers the DATEV writer
    import app.modules.dach_pack.validators  # noqa: F401 - registers the datev_export set
    from app.modules.finance.booking_export import Mapping
    from app.modules.finance.booking_rules import run_booking_rules

    payload = {
        "invoices": [],
        "mapping": Mapping.from_settings({}),
        "period_from": date(2026, 11, 1),
        "period_to": date(2026, 11, 30),
        "reexport": False,
        "connector_type": "datev_extf",
        "settings": {},
    }
    found = await run_booking_rules(payload, "datev")
    assert "datev.header_incomplete" in {f["rule_id"] for f in found}
    assert all(f["severity"] == "error" for f in found if f["rule_id"] == "datev.header_incomplete")


@pytest.mark.asyncio
async def test_tender_excerpts_outside_the_package_are_found_with_a_message() -> None:
    from app.modules.tendering.validators import excerpt_findings

    entries = [{"document_id": "d1", "page": 1, "label": "", "position_ids": ["p-in", "p-out"]}]
    found = await excerpt_findings(entries, {"p-in"})
    assert [(f["rule_id"], f["position_id"]) for f in found] == [("tendering.excerpt.lines_in_scope", "p-out")]
    assert found[0]["message"] and "tendering_excerpt" not in found[0]["message"]
    assert await excerpt_findings(entries, set()) == []
