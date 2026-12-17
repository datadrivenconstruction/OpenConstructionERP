# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The draw actions resolve feature ids, snapped points and symbol seeds; nothing is guessed."""

from __future__ import annotations

import pytest

from app.modules.erp_chat.actions import labels, registry
from app.modules.erp_chat.actions.base import ActionValidationError
from app.modules.erp_chat.actions.takeoff_draw import (
    TakeoffDrawAreaSpec,
    TakeoffDrawPolylineSpec,
    TakeoffPlaceCountsSpec,
)
from app.modules.erp_chat.tools import TOOL_PERMISSIONS
from app.modules.takeoff.scale_math import ppu_from_ratio

PPM = ppu_from_ratio(96)
SQUARE = [{"x": 0, "y": 0}, {"x": 216, "y": 0}, {"x": 216, "y": 216}, {"x": 0, "y": 216}]  # 24 ft at 1/8"
FEATURES = {
    "L1": {"kind": "outline", "points": SQUARE},
    "S1": {"kind": "segment", "points": SQUARE[:2]},
    "C1": {"kind": "symbols", "count": 3, "points": [{"x": 10, "y": 10}, {"x": 30, "y": 10}, {"x": 50, "y": 10}]},
}
VERTS = [(p["x"], p["y"]) for p in SQUARE]
SEGS = list(zip(VERTS, VERTS[1:] + VERTS[:1], strict=True))


def _never(seed):  # noqa: ANN001, ANN202
    raise AssertionError("no symbol search expected")


def _shapes(spec, args):  # noqa: ANN001, ANN202
    return spec._shapes_from(args, FEATURES, VERTS, SEGS, 6.0, _never, PPM, "pdf_pt")


def test_an_outline_id_becomes_an_area_in_square_metres() -> None:
    [shape] = _shapes(TakeoffDrawAreaSpec(), {"feature_ids": ["l1"]})
    assert shape["type"] == "area" and shape["source"] == "L1"
    assert shape["value"] == pytest.approx((24 * 0.3048) ** 2, rel=1e-6)
    assert shape["confidence"] == 0.85  # axis rectangle


def test_an_outline_as_polyline_is_its_closed_perimeter() -> None:
    [shape] = _shapes(TakeoffDrawPolylineSpec(), {"feature_ids": ["L1"]})
    assert shape["type"] == "polyline" and len(shape["points"]) == 5
    assert shape["value"] == pytest.approx(4 * 24 * 0.3048, rel=1e-6)


def test_unknown_or_wrong_kind_ids_are_refused_not_guessed() -> None:
    with pytest.raises(ActionValidationError) as unknown:
        _shapes(TakeoffDrawAreaSpec(), {"feature_ids": ["L1", "L7"]})
    assert unknown.value.code == "unknown_feature" and "L7" in str(unknown.value.params)
    with pytest.raises(ActionValidationError) as kind:
        _shapes(TakeoffDrawAreaSpec(), {"feature_ids": ["S1"]})
    assert kind.value.code == "feature_kind_mismatch"


def test_points_are_snapped_and_points_in_empty_paper_are_refused() -> None:
    [shape] = _shapes(TakeoffDrawAreaSpec(), {"points": [{"x": 2, "y": 1}, {"x": 214, "y": 3}, {"x": 215, "y": 214}]})
    assert shape["points"][0] == {"x": 0.0, "y": 0.0} and shape["confidence"] > 0.7
    with pytest.raises(ActionValidationError) as off:
        _shapes(TakeoffDrawAreaSpec(), {"points": [{"x": 500, "y": 500}, {"x": 600, "y": 500}, {"x": 600, "y": 600}]})
    assert off.value.code == "points_off_drawing"


def test_counts_come_from_a_symbol_group_or_an_example() -> None:
    [group] = _shapes(TakeoffPlaceCountsSpec(), {"feature_ids": ["C1"]})
    assert group["type"] == "count" and group["value"] == 3
    hits = TakeoffPlaceCountsSpec()._shapes_from(
        {"like_symbol": {"x": 10, "y": 10}},
        FEATURES,
        VERTS,
        SEGS,
        6.0,
        lambda seed: ([(1.0, 1.0), (2.0, 2.0)], 0.7),
        PPM,
        "pdf_pt",
    )
    assert hits[0]["count"] == 2 and hits[0]["confidence"] == 0.7


def test_an_uncalibrated_page_draws_without_values() -> None:
    [shape] = TakeoffDrawAreaSpec()._shapes_from(
        {"feature_ids": ["L1"]}, FEATURES, VERTS, SEGS, 6.0, _never, None, "pdf_pt"
    )
    assert shape["value"] is None


def test_draw_tools_are_registered_proposals_with_labels_and_read_region_is_read_only() -> None:
    for action_type, tool in (
        ("takeoff.draw_area", "propose_draw_area"),
        ("takeoff.draw_polyline", "propose_draw_polyline"),
        ("takeoff.place_counts", "propose_place_counts"),
    ):
        spec = registry.get_spec(action_type)
        assert spec is not None and spec.tool_name == tool and spec.reversible
        assert labels.title_key(action_type) in labels.all_keys()
    for code in ("unknown_feature", "feature_kind_mismatch", "points_off_drawing", "nothing_to_draw"):
        assert code in labels.ERRORS
    assert "boq_position" in labels.FIELDS
    assert TOOL_PERMISSIONS["read_region"] == "read"
