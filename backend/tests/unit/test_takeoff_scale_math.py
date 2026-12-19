# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Scale and area correctness (RFC 38 R2, R5, R6, R8, R9): T1 and T3.

T1 draws a polygon of known real area at every preset scale and asserts the server
recompute lands within 0.1 %. T3 replays the stored points of the reported case:
the same polygon read 130 sq ft on the viewer's default ratio, 300 sq ft on a rough
two-click calibration and 375 sq ft on the drawing's own 1/4" = 1'-0" scale.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from app.modules.takeoff import scale_math as sm
from app.modules.takeoff.service import recompute_measurement_value, recompute_volume_value

SQ_FT_M2 = 0.3048**2

# Anonymised replay: the polygon geometry of the reported measurement, in PDF points.
_REPORT_POINTS = [
    (684.56, 817.38),
    (1020.14, 817.38),
    (1021.16, 848.64),
    (1012.76, 848.64),
    (1012.76, 920.52),
    (1017.92, 920.52),
    (1017.92, 946.86),
    (982.04, 946.86),
    (982.04, 1211.34),
    (684.56, 1211.04),
]
_DEFAULT_PPU = 100.0
_ROUGH_CALIBRATION_PPU = 66.16797659966576


def _rect(width_m: float, height_m: float, ppu: float) -> list[dict[str, float]]:
    w, h = width_m * ppu, height_m * ppu
    return [
        {"x": 10.0, "y": 10.0},
        {"x": 10.0 + w, "y": 10.0},
        {"x": 10.0 + w, "y": 10.0 + h},
        {"x": 10.0, "y": 10.0 + h},
    ]


def _area_sf(ppu: float) -> float:
    pts = [{"x": x, "y": y} for x, y in _REPORT_POINTS]
    m2 = recompute_measurement_value(
        measurement_type="area", points=pts, scale_pixels_per_unit=ppu, count_value=None, client_value=None
    )
    assert m2 is not None
    return m2 / SQ_FT_M2


@pytest.mark.parametrize("label", sorted(sm.PRESET_RATIOS))
def test_t1_polygon_of_known_area_at_every_preset(label: str) -> None:
    ppu = sm.ppu_from_ratio(sm.PRESET_RATIOS[label])
    imperial = '"' in label
    width_m, height_m = (30 * 0.3048, 20 * 0.3048) if imperial else (12.0, 8.0)
    got = recompute_measurement_value(
        measurement_type="area",
        points=_rect(width_m, height_m, ppu),
        scale_pixels_per_unit=ppu,
        count_value=None,
        client_value=None,
    )
    assert got is not None
    assert got == pytest.approx(width_m * height_m, rel=1e-3)
    if imperial:
        assert got / SQ_FT_M2 == pytest.approx(600.0, rel=1e-3)


def test_preset_table_covers_the_rfc_scales() -> None:
    arch = ['1/16" = 1\'-0"', '3/32" = 1\'-0"', '1/8" = 1\'-0"', '3/16" = 1\'-0"', '1/4" = 1\'-0"', '3/8" = 1\'-0"']
    arch += ['1/2" = 1\'-0"', '3/4" = 1\'-0"', '1" = 1\'-0"', '1 1/2" = 1\'-0"', '3" = 1\'-0"']
    eng = [f"1\" = {n}'" for n in (10, 20, 30, 40, 50, 60, 100)]
    for label in [*arch, *eng, "1:1", "1:5000"]:
        assert label in sm.PRESET_RATIOS, label
    # 1/4" per foot is exactly 18 points per foot.
    assert sm.ppu_from_ratio(sm.PRESET_RATIOS['1/4" = 1\'-0"']) * 0.3048 == pytest.approx(18.0, rel=1e-12)


def test_foot_to_metre_is_exact() -> None:
    assert sm.METERS_PER_FOOT == 0.3048
    assert pytest.approx(0.764554857984, rel=1e-12) == sm.CU_METERS_PER_CU_YARD


def test_t3_reported_case_replays_to_375_on_the_drawing_scale() -> None:
    drawing_ppu = sm.ppu_from_ratio(sm.PRESET_RATIOS['1/4" = 1\'-0"'])
    assert _area_sf(drawing_ppu) == pytest.approx(375.0, rel=0.02)
    # The two numbers the user saw before: the viewer default and a rough two-click calibration.
    assert _area_sf(_DEFAULT_PPU) == pytest.approx(130.8, abs=0.1)
    assert _area_sf(_ROUGH_CALIBRATION_PPU) == pytest.approx(298.7, abs=0.1)


def test_t3_a_rough_calibration_is_caught_by_the_check_dimension() -> None:
    # The calibrated ratio is 11.8 % off the drawing scale: far above the 1 % tolerance.
    drawing_ppu = sm.ppu_from_ratio(sm.PRESET_RATIOS['1/4" = 1\'-0"'])
    off_pct = abs(_ROUGH_CALIBRATION_PPU - drawing_ppu) / drawing_ppu * 100
    assert off_pct > sm.CHECK_TOLERANCE_PCT
    assert off_pct == pytest.approx(12.0, abs=0.5)


def test_r6_holes_are_subtracted() -> None:
    outer = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)]
    hole = [(10.0, 10.0), (30.0, 10.0), (30.0, 30.0), (10.0, 30.0)]
    assert sm.net_area(outer, [hole]) == 10000.0 - 400.0
    got = recompute_measurement_value(
        measurement_type="area",
        points=[{"x": x, "y": y} for x, y in outer],
        scale_pixels_per_unit=10.0,
        count_value=None,
        client_value=None,
        holes=[hole],
    )
    assert got == pytest.approx(96.0)
    vol = recompute_volume_value(
        measurement_type="volume",
        points=[{"x": x, "y": y} for x, y in outer],
        scale_pixels_per_unit=10.0,
        depth=0.2,
        client_volume=None,
        holes=[hole],
    )
    assert vol == pytest.approx(19.2)


def test_r6_holes_never_make_the_area_negative() -> None:
    outer = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    big = [(-5.0, -5.0), (50.0, -5.0), (50.0, 50.0), (-5.0, 50.0)]
    assert sm.net_area(outer, [big]) == 0.0


def test_scale_id_is_stable_and_distinguishes_ratios() -> None:
    assert sm.scale_id(59.0551) == sm.scale_id(59.0551)
    assert sm.scale_id(59.0551) != sm.scale_id(66.168)
    assert sm.scale_id(None) is None
    assert sm.scale_id(0) is None


@pytest.mark.parametrize(
    ("text", "kind", "si"),
    [
        ("375 SF", "area", 375 * SQ_FT_M2),
        ("AREA = 1,250 sq ft", "area", 1250 * SQ_FT_M2),
        ("34.8 m2", "area", 34.8),
        ("120 LF", "length", 120 * 0.3048),
    ],
)
def test_r9_annotation_text_is_read(text: str, kind: str, si: float) -> None:
    q = sm.parse_annotation_quantity(text)
    assert q is not None
    assert q.kind == kind
    assert q.si_value == pytest.approx(si)


def test_r9_annotation_without_a_quantity_is_ignored() -> None:
    assert sm.parse_annotation_quantity("SCALE 1/4 = 1'-0") is None
    assert sm.parse_annotation_quantity("") is None


def test_r9_difference_above_two_percent_is_flagged() -> None:
    stated = 375 * SQ_FT_M2
    ok = sm.compare_to_annotation(380 * SQ_FT_M2, stated)
    assert ok is not None
    assert not ok.flagged
    bad = sm.compare_to_annotation(300 * SQ_FT_M2, stated)
    assert bad is not None
    assert bad.flagged
    assert bad.diff_pct == pytest.approx(-20.0)


def _row(**kw: object) -> SimpleNamespace:
    base = {"id": "m1", "type": "area", "page": 1, "measurement_value": None, "volume": None, "metadata_": {}}
    return SimpleNamespace(**{**base, **kw})


def test_validation_flags_an_uncalibrated_page_once() -> None:
    scales = {"byPage": {"2": {"pixelsPerUnit": 59.0551, "unitLabel": "m"}}, "defaultScale": {"pixelsPerUnit": 100}}
    rows = [_row(id="a", page=1), _row(id="b", page=1), _row(id="c", page=2), _row(id="d", type="count", page=3)]
    issues = sm.validate_document_scales(scales, rows)
    uncal = [i for i in issues if i["rule"] == "takeoff.scale.uncalibrated_page"]
    assert [i["page"] for i in uncal] == [1]
    assert uncal[0]["severity"] == "error"


def test_validation_flags_annotation_mismatch_only_above_two_percent() -> None:
    scales = {"byPage": {"1": {"pixelsPerUnit": 59.0551, "unitLabel": "m"}}}
    stated = {"drawing_annotation": {"text": "375 SF"}}
    good = _row(id="g", measurement_value=375.5 * SQ_FT_M2, metadata_=stated)
    bad = _row(id="b", measurement_value=300 * SQ_FT_M2, metadata_=stated)
    issues = sm.validate_document_scales(scales, [good, bad])
    assert [i["rule"] for i in issues] == ["takeoff.scale.annotation_mismatch"]
    assert issues[0]["measurement_id"] == "b"
    assert math.isclose(issues[0]["params"]["diff_pct"], -20.0, abs_tol=0.1)


@pytest.mark.parametrize(
    ("text", "si"),
    [
        ("1,5 m", 1.5),
        ("0,75 m", 0.75),
        ("1,250 SF", 1250 * 0.09290304),
        ("12,500.5 m2", 12500.5),
        ("375 SF", 375 * 0.09290304),
    ],
)
def test_annotation_reads_decimal_comma_and_thousands_group(text, si) -> None:
    got = sm.parse_annotation_quantity(text)
    assert got is not None
    assert got.si_value == pytest.approx(si)
