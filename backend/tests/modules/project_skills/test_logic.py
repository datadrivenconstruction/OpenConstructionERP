# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure project-skill logic: presets, rule checks and the token-budgeted context."""

from __future__ import annotations

import pytest

from app.core.project_skills import estimate_tokens
from app.modules.project_skills import logic


def _naming() -> dict:
    return next(s for s in logic.preset_skills("iso19650") if s["kind"] == "naming")


def test_every_preset_resolves_and_country_maps() -> None:
    keys = {p["key"] for p in logic.preset_names()}
    assert {"iso19650", "UK", "DE", "FR", "US", "RU", "KZ", "AE", "custom"} <= keys
    for key in keys:
        skills = logic.preset_skills(key)
        assert skills and len({s["key"] for s in skills}) == len(skills)
    assert logic.preset_for_country("gb") == "UK"
    assert logic.preset_for_country("BR") == logic.DEFAULT_PRESET
    with pytest.raises(KeyError):
        logic.preset_skills("nowhere")


def test_child_preset_replaces_parent_skill_by_key() -> None:
    us = {s["key"]: s for s in logic.preset_skills("US")}
    base = {s["key"]: s for s in logic.preset_skills("iso19650")}
    assert us["naming"]["rule"] != base["naming"]["rule"]
    assert us["naming"]["source"] == "US"


def test_template_examples_agree_with_their_rules() -> None:
    for preset in (p["key"] for p in logic.preset_names()):
        for skill in logic.preset_skills(preset):
            if skill["kind"] not in ("naming", "sheet_set", "status_codes"):
                continue
            for ex in skill.get("examples") or []:
                got = logic.try_skill(skill, ex["value"])
                assert bool(got.get("ok", got.get("complete"))) is bool(ex.get("valid", True)), (preset, ex)


def test_check_name_names_the_failing_field_and_suggests_only_a_valid_fix() -> None:
    rule = _naming()["rule"]
    assert logic.check_name(rule, "PRJ1-ABC-ZZ-01-DR-A-0001.pdf")["ok"]
    bad = logic.check_name(rule, "prj1_abc_zz_01_dr_a_0001.pdf")
    assert not bad["ok"] and bad["suggestion"] == "PRJ1-ABC-ZZ-01-DR-A-0001"
    wrong_type = logic.check_name(rule, "PRJ1-ABC-ZZ-01-XX-A-0001")
    assert [v["field"] for v in wrong_type["violations"]] == ["type"] and "suggestion" not in wrong_type
    short = logic.check_name(rule, "PRJ1-ABC")
    assert short["violations"][0]["code"] == "field_count"
    assert logic.check_name({}, "anything") == {"ok": True, "violations": [], "configured": False}


def test_sheets_and_status_checks() -> None:
    rule = {"required_sheets": [{"code": "A-101"}, "A-102", "A-201"]}
    got = logic.check_sheets(rule, ["a 101", "A-201", "A-900"])
    assert got["missing"] == ["A-102"] and got["extra"] == ["A-900"] and not got["complete"]
    status = next(s for s in logic.preset_skills("iso19650") if s["kind"] == "status_codes")["rule"]
    assert logic.check_status(status, "wip", "S2") == {
        "ok": False,
        "allowed": ["S0"],
        "configured": True,
        "suggestion": "S0",
    }
    assert logic.check_status(status, "shared", "s2")["ok"]
    assert logic.try_skill({"kind": "status_codes", "rule": status}, "published/S3")["ok"] is False


def test_context_fits_the_budget_and_puts_the_relevant_rule_first() -> None:
    skills = [{**s, "version": 1} for s in logic.preset_skills("iso19650")]
    full = logic.render_context(skills, "", 100_000)
    assert full.startswith(logic.CONTEXT_HEADER) and "Not shown here" not in full
    for budget in (120, 300, 600, 1500):
        text = logic.render_context(skills, "naming of a drawing file", budget)
        assert estimate_tokens(text) <= budget
    tight = logic.render_context(skills, "status code suitability", 400)
    assert "[status_codes v1]" in tight and "Not shown here" in tight
    assert logic.render_context(skills, "x", 10) == ""
    assert logic.render_context([], "x", 1000) == ""


def test_norms_are_found_by_words() -> None:
    norms = [s for s in logic.preset_skills("DE") if s["kind"] == "norms"]
    assert norms and logic.find_norms(norms, "", limit=3)
