"""Openings rule set: size, plausibility against the host, fire rating on rated hosts, decisions, overdue."""

from __future__ import annotations

import pytest

from app.core.validation.engine import Severity, ValidationContext, rule_registry
from app.modules.openings.validators import (
    OPENINGS_RULE_SET,
    OpeningDecisionDocumentedRule,
    OpeningFireRatingRule,
    OpeningNotOverdueRule,
    OpeningSizePlausibleRule,
    OpeningSizeRequiredRule,
    register_openings_validation_rules,
)

pytestmark = pytest.mark.asyncio


def _op(**kw: object) -> dict:
    base = {
        "id": "o1",
        "status": "submitted",
        "shape": "rect",
        "width_mm": "400",
        "height_mm": "300",
        "clearance_mm": "25",
        "host_thickness_mm": "200",
        "host_element_type": "IfcWall",
        "host_fire_rating": "EI 90",
        "fire_rating_required": "EI 90",
        "firestop_required": True,
        "decision_note": None,
        "due_date": "2026-12-10",
    }
    base.update(kw)
    return {"opening": base}


async def _run(rule: object, data: dict, locale: str = "en", today: str = "2026-12-01"):
    return await rule.validate(ValidationContext(data=data, metadata={"locale": locale, "today": today}))


def _failed(results):
    return [r for r in results if not r.passed]


CASES = [
    (OpeningSizeRequiredRule, _op(), _op(height_mm=None)),
    (OpeningSizePlausibleRule, _op(), _op(width_mm="9000")),
    (OpeningFireRatingRule, _op(), _op(fire_rating_required="")),
    (OpeningDecisionDocumentedRule, _op(status="rejected", decision_note="Beam zone"), _op(status="rejected")),
    (OpeningNotOverdueRule, _op(), _op(due_date="2026-11-01")),
]


@pytest.mark.parametrize(("rule_cls", "good", "bad"), CASES, ids=lambda v: getattr(v, "__name__", ""))
async def test_rule_passes_and_fails(rule_cls: type, good: dict, bad: dict) -> None:
    rule = rule_cls()
    assert not _failed(await _run(rule, good))
    failed = _failed(await _run(rule, bad))
    assert failed
    assert "openings." not in failed[0].message and "quality." not in failed[0].message


async def test_round_needs_only_diameter_and_draft_needs_nothing() -> None:
    rule = OpeningSizeRequiredRule()
    assert not _failed(await _run(rule, _op(shape="round", width_mm=None, height_mm=None, diameter_mm="110")))
    assert not _failed(await _run(rule, _op(status="draft", width_mm=None, height_mm=None)))


async def test_beam_hole_over_depth_ratio_warns() -> None:
    results = _failed(await _run(OpeningSizePlausibleRule(), _op(host_element_type="IfcBeam", host_thickness_mm="500")))
    assert results and results[0].severity == Severity.WARNING
    assert "40" in results[0].message
    small = _op(host_element_type="IfcBeam", host_thickness_mm="500", width_mm="100", height_mm="100", clearance_mm="0")
    assert not _failed(await _run(OpeningSizePlausibleRule(), small))


async def test_fire_rating_missing_is_error_only_once_submitted() -> None:
    rule = OpeningFireRatingRule()
    submitted = _failed(await _run(rule, _op(fire_rating_required=None)))
    draft = _failed(await _run(rule, _op(status="draft", fire_rating_required=None)))
    assert submitted[0].severity == Severity.ERROR
    assert draft[0].severity == Severity.WARNING
    no_stop = _failed(await _run(rule, _op(firestop_required=False)))
    assert no_stop[0].severity == Severity.WARNING
    assert not _failed(await _run(rule, _op(host_fire_rating=None, fire_rating_required=None)))


async def test_messages_follow_locale() -> None:
    en = _failed(await _run(OpeningFireRatingRule(), _op(fire_rating_required="")))[0].message
    ru = _failed(await _run(OpeningFireRatingRule(), _op(fire_rating_required=""), locale="ru"))[0].message
    assert "EI 90" in en and "EI 90" in ru
    assert ru != en


def test_registered_under_rule_set() -> None:
    register_openings_validation_rules()
    ids = {r.rule_id for r in rule_registry.get_rules_for_sets([OPENINGS_RULE_SET])}
    assert {
        "openings.size_required",
        "openings.size_plausible",
        "openings.fire_rating_on_rated_host",
        "openings.decision_documented",
        "openings.not_overdue",
    } <= ids
