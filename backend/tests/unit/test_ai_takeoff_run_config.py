"""AI takeoff: richer profiles, run scope, calibration, overrides and the review checks."""

from __future__ import annotations

import pytest

from app.modules.takeoff import ai_profiles as pm
from app.modules.takeoff import ai_run_config as rc


def _landscape() -> pm.RecognitionProfile:
    return pm.profile_from_dict(pm.LANDSCAPE.to_dict())


# ── profiles ────────────────────────────────────────────────────────────────


def test_trade_profiles_ship_and_validate() -> None:
    for key in ("landscape", "building", "concrete", "roofing", "flooring", "drywall", "electrical"):
        assert pm.validate_profile(pm.BUILTIN_PROFILES[key]) == [], key


def test_new_profile_fields_survive_export_and_import() -> None:
    prof = _landscape()
    prof.unit_system = "imperial"
    prof.deductions = False
    prof.min_area_m2 = 0.5
    prof.default_boq_group = "Hardscape"
    prof.layer_keywords = ["L-HARD"]
    prof.ignore_patterns = ["existing"]
    prof.model = "some-model"
    prof.temperature = 0.1
    prof.classes[0].hatch_patterns = ["ANSI31"]
    prof.classes[0].symbol = "PL"
    prof.classes[0].boq_section = "02 Paving"
    ok, bad = pm.parse_import(pm.export_profiles([prof]))
    assert bad == {}
    back = ok[0]
    assert (back.unit_system, back.deductions, back.min_area_m2, back.default_boq_group) == (
        "imperial",
        False,
        0.5,
        "Hardscape",
    )
    assert back.classes[0].hatch_patterns == ["ANSI31"]
    assert back.classes[0].symbol == "PL"
    assert back.model == "some-model"


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ({"extract": ["areas"]}, "extract_invalid"),
        ({"unit_system": "cubits"}, "unit_system_invalid"),
        ({"temperature": 2}, "temperature_out_of_range"),
        ({"min_area_m2": -1}, "min_area_negative"),
    ],
)
def test_bad_profile_values_are_named(raw: dict, code: str) -> None:
    doc = {**pm.LANDSCAPE.to_dict(), **raw}
    assert code in pm.validate_profile(pm.profile_from_dict(doc))


def test_target_units_follow_the_unit_system() -> None:
    drive = _landscape().class_by_key("driveway")
    wall = _landscape().class_by_key("wall")
    lights = _landscape().class_by_key("lighting")
    assert drive.target_unit("imperial") == "CY"  # has a default depth, so a volume
    assert wall.target_unit("imperial") == "LF"
    assert lights.target_unit("imperial") == "EA"
    assert wall.target_unit("metric") == "m"


# ── scope and calibration ───────────────────────────────────────────────────


def test_pages_in_scope() -> None:
    assert rc.resolve_pages("current", current=2, selected=None, page_count=9) == [2]
    assert rc.resolve_pages("all", current=1, selected=None, page_count=3) == [1, 2, 3]
    assert rc.resolve_pages("selected", current=1, selected=[5, 3, 4], page_count=9) == [3, 4, 5]
    with pytest.raises(rc.RunConfigError) as exc:
        rc.resolve_pages("selected", current=1, selected=[12], page_count=9)
    assert exc.value.code == "page_out_of_range"


def test_parse_pages_reads_ranges() -> None:
    assert rc.parse_pages("3-5, 8") == [3, 4, 5, 8]
    assert rc.parse_pages("2 to 4") == [2, 3, 4]


def test_an_uncalibrated_page_refuses_the_run_and_names_it() -> None:
    with pytest.raises(rc.RunConfigError) as exc:
        rc.resolve_scales([1, 2, 3], manual={1: 28.0}, printed_ratios={}, use_printed=True, require_calibration=True)
    assert exc.value.code == "pages_uncalibrated"
    assert exc.value.params["pages"] == [2, 3]


def test_the_printed_scale_calibrates_a_page_when_allowed() -> None:
    scales = rc.resolve_scales(
        [1, 2], manual={1: 28.0}, printed_ratios={2: 100}, use_printed=True, require_calibration=True
    )
    assert scales[1] == 28.0
    assert scales[2] == pytest.approx(28.3465, rel=1e-4)
    with pytest.raises(rc.RunConfigError):
        rc.resolve_scales([2], manual={}, printed_ratios={2: 100}, use_printed=False, require_calibration=True)


def test_calibration_can_be_made_optional() -> None:
    assert rc.resolve_scales([4], manual={}, printed_ratios={}, use_printed=True, require_calibration=False) == {
        4: None
    }


# ── overrides and prompt ────────────────────────────────────────────────────


def test_overrides_set_depth_unit_and_add_a_count_item() -> None:
    eff = rc.apply_overrides(
        _landscape(),
        {
            "classes": {
                "pavers": {"default_depth_m": 0.2032, "unit": "SF"},
                "path lights": {"geometry": "count"},
            },
            "ignore_patterns": ["existing hardscape"],
            "instructions": "count only new fixtures",
        },
    )
    walkway = eff.class_by_key("walkway")  # "pavers" is a walkway synonym
    assert walkway.default_depth_m == 0.2032
    assert walkway.unit == "SF"
    assert eff.class_by_key("path_lights").geometry == "count"
    assert "existing hardscape" in eff.ignore_patterns
    assert "count only new fixtures" in eff.prompt
    assert pm.LANDSCAPE.class_by_key("walkway").default_depth_m == 0.1  # the stored profile is untouched


def test_company_instructions_reach_the_takeoff_prompt() -> None:
    eff = rc.compose_prompt(_landscape(), "hardscape, softscape; quantities in SF/LF/CY/EA")
    assert "quantities in SF/LF/CY/EA" in eff.prompt


def test_only_keeps_the_named_items() -> None:
    eff = rc.apply_overrides(_landscape(), {"only": ["lawn"]})
    assert [c.key for c in eff.classes] == ["lawn"]


# ── candidate filters ───────────────────────────────────────────────────────

_SQ = [{"x": 0, "y": 0}, {"x": 10, "y": 0}, {"x": 10, "y": 10}, {"x": 0, "y": 10}]


def test_filters_follow_the_profile_and_the_region() -> None:
    prof = _landscape()
    prof.ignore_patterns = ["existing"]
    prof.min_area_m2 = 1.0
    prof.deductions = False
    assert rc.keep_candidate({"type": "area", "value": 5, "points": _SQ}, prof, None)
    assert not rc.keep_candidate({"type": "area", "value": 0.5, "points": _SQ}, prof, None)
    assert not rc.keep_candidate({"type": "area", "value": 5, "label": "Existing paving", "points": _SQ}, prof, None)
    assert not rc.keep_candidate({"type": "area", "value": 5, "deduction": True, "points": _SQ}, prof, None)
    assert not rc.keep_candidate({"type": "area", "value": 5, "points": _SQ}, prof, [100, 100, 200, 200])
    prof.extract = ["count"]
    assert not rc.keep_candidate({"type": "distance", "value": 5, "points": _SQ}, prof, None)


# ── review ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [("375 SF", (375.0, "SF")), ("PAVERS 1,250 sq ft", (1250.0, "SF")), ("12.5 m²", (12.5, "m2")), ("8 mm", None)],
)
def test_labels_read_from_the_drawing(text: str, expected: tuple | None) -> None:
    assert rc.read_label(text) == expected


def test_a_difference_over_two_percent_is_flagged() -> None:
    lawn = _landscape().class_by_key("lawn")
    lawn.default_depth_m = None
    # 34.84 m2 = 375.0 SF; 36 m2 = 387.5 SF, 3.3 % over the label.
    ok = rc.review_fields(
        value_metric=34.84, kind="area", cls=lawn, unit_system="imperial", drawing_text="375 SF", tolerance_pct=2
    )
    assert ok["unit"] == "SF"
    assert ok["quantity"] == pytest.approx(375.0, abs=0.1)
    assert ok["drawing_label"] == "375 SF"
    assert ok["label_flag"] is False
    off = rc.review_fields(
        value_metric=36.0, kind="area", cls=lawn, unit_system="imperial", drawing_text="375 SF", tolerance_pct=2
    )
    assert off["label_flag"] is True
    assert off["label_diff_pct"] == pytest.approx(3.33, abs=0.05)


def test_text_inside_a_region_is_read_in_order() -> None:
    words = [(2, 2, 4, 3, "375"), (5, 2, 7, 3, "SF"), (50, 50, 60, 55, "far")]
    assert rc.text_inside(_SQ, words) == "375 SF"


def test_candidates_group_by_item_with_totals_and_flags() -> None:
    groups = rc.group_candidates(
        [
            {"class_key": "lawn", "group_name": "Lawn", "quantity": 100.0, "unit": "SF", "label_flag": True},
            {"class_key": "lawn", "group_name": "Lawn", "quantity": 50.5, "unit": "SF"},
            {"class_key": "wall", "group_name": "Wall", "quantity": 20.0, "unit": "LF"},
        ]
    )
    lawn = next(g for g in groups if g["key"] == "lawn")
    assert (lawn["total"], lawn["flagged"], len(lawn["items"])) == (150.5, 1, 2)


_TRADES = (
    "demolition", "earthworks", "roads_paving", "concrete", "masonry", "steel", "roofing", "facades_openings",
    "drywall", "flooring", "painting", "electrical", "plumbing", "hvac", "fire_protection", "site_utilities",
    "irrigation", "fencing", "pools_water", "solar_pv", "low_voltage", "fit_out", "landscape", "building",
)  # fmt: skip


@pytest.mark.parametrize("key", _TRADES)
def test_every_trade_profile_validates_and_reports_in_both_unit_systems(key: str) -> None:
    prof = pm.BUILTIN_PROFILES[key]
    assert pm.validate_profile(prof) == []
    assert prof.discipline
    for cls in prof.classes:
        metric, imperial = cls.target_unit("metric"), cls.target_unit("imperial")
        assert metric in ("m2", "m", "m3", "pcs"), (key, cls.key)
        assert imperial in ("SF", "LF", "CY", "EA"), (key, cls.key)


def test_volume_classes_report_cubic_units() -> None:
    slab = pm.BUILTIN_PROFILES["concrete"].class_by_key("slab")
    assert (slab.target_unit("metric"), slab.target_unit("imperial")) == ("m3", "CY")
    assert pm.BUILTIN_PROFILES["electrical"].class_by_key("fixture").symbol == "L"
