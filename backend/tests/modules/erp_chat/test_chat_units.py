# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Units in chat answers and proposal cards: the project's system and the calibrated scale."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.modules.dwg_takeoff.units import effective_unit_factor, max_span_of, metres_per_raw, unit_factor_to_metres
from app.modules.erp_chat.context_providers import dwg_measurement_facts, pdf_page_facts
from app.modules.erp_chat.drawing_tools import select_entities
from app.modules.erp_chat.prompts import build_context_block
from app.modules.erp_chat.tools import TOOL_HANDLER_MAP, TOOL_PERMISSIONS
from app.modules.erp_chat.units import (
    fmt_quantity,
    px_per_metre,
    ratio_of,
    scale_label,
    to_project_units,
)
from app.modules.takeoff.scale_math import ppu_from_ratio

EIGHTH_INCH = ppu_from_ratio(96)  # 1/8" = 1'-0" in PDF points per metre


def test_an_imperial_area_reads_in_square_feet() -> None:
    value, unit = to_project_units(53.6, "area", "imperial")
    assert unit == "sq ft"
    assert round(value) == 577
    assert to_project_units(53.6, "area", "metric") == (53.6, "m2")
    assert to_project_units(10, "distance", "imperial")[1] == "ft"
    assert fmt_quantity(53.6, "area", "imperial") == "577 sq ft"
    assert fmt_quantity(3, "count", "imperial") == "3 ea"


def test_a_scale_stored_in_feet_is_converted_to_points_per_metre() -> None:
    per_foot = EIGHTH_INCH * 0.3048
    assert px_per_metre({"pixelsPerUnit": per_foot, "unitLabel": "ft"}) == pytest.approx(EIGHTH_INCH)
    assert px_per_metre({"pixelsPerUnit": EIGHTH_INCH, "unitLabel": "m"}) == pytest.approx(EIGHTH_INCH)
    assert px_per_metre({"pixelsPerUnit": 0}) is None
    assert px_per_metre(None) is None


def test_the_eighth_inch_scale_is_named_as_printed() -> None:
    assert ratio_of(EIGHTH_INCH) == pytest.approx(96)
    assert scale_label(EIGHTH_INCH, "imperial") == '1/8" = 1\'-0"'
    assert scale_label(ppu_from_ratio(240), "imperial") == "1\" = 20'"
    assert scale_label(ppu_from_ratio(100), "metric") == "1:100"


def test_units_round_trip_a_room_at_one_eighth_inch() -> None:
    # A 24 ft x 24.04 ft room drawn at 1/8" = 1'-0": 3 in x 3.005 in of paper.
    w_pt, h_pt = 3 * 72, 3.005 * 72
    area_m2 = (w_pt * h_pt) / (EIGHTH_INCH**2)
    value, unit = to_project_units(area_m2, "area", "imperial")
    assert unit == "sq ft"
    assert value == pytest.approx(24 * 24.04, rel=1e-6)


def test_pdf_page_facts_speak_the_project_system() -> None:
    totals = {("area", "Driveway"): [53.6, 2.0]}
    imperial = pdf_page_facts(EIGHTH_INCH, totals, "imperial")
    assert imperial["page_scale"]["calibrated"] is True
    assert imperial["page_scale"]["scale"] == '1/8" = 1\'-0"'
    assert imperial["measured_on_page"] == ["area Driveway: 577 sq ft (2)"]
    uncalibrated = pdf_page_facts(None, totals, "imperial")
    assert uncalibrated["page_scale"]["calibrated"] is False


def test_dwg_facts_apply_scale_and_unit_factor_like_the_viewer() -> None:
    # A 10 ft x 10 ft square drawn in inches at 1:1: raw 14,400 sq in.
    ann = SimpleNamespace(
        measurement_value=14400.0,
        measurement_unit="m\u00b2",
        annotation_type="area",
        scale_override=None,
        text="Slab",
        layer_name="A",
        linked_boq_position_id=None,
    )
    facts = dwg_measurement_facts([ann], denominator=1.0, unit_factor=0.0254, system="imperial")
    assert facts["measurement_totals"] == {"area sq ft": "100 (1)"}
    raw = dwg_measurement_facts([ann])
    assert raw["measurement_totals"] == {"area m\u00b2": "14400 (1)"}


@pytest.mark.parametrize(
    ("units", "factor"),
    [
        ("mm", 0.001),
        ("cm", 0.01),
        ("m", 1.0),
        ("km", 1000.0),
        ("inches", 0.0254),
        ("in", 0.0254),
        ("feet", 0.3048),
        ("ft", 0.3048),
        ("miles", 1609.344),
        ("unitless", 1.0),
        (None, 1.0),
        ("parsec", 1.0),
    ],
)
def test_dwg_unit_factor_matches_measurement_ts(units: str | None, factor: float) -> None:
    assert unit_factor_to_metres(units) == factor


def test_an_unlabelled_large_drawing_reads_as_millimetres() -> None:
    entities = [{"type": "LINE", "start": {"x": 0, "y": 0}, "end": {"x": 12000, "y": 300}}]
    span = max_span_of(entities)
    assert span == 12000
    assert effective_unit_factor(None, span) == 0.001
    assert effective_unit_factor("feet", span) == 0.3048
    assert metres_per_raw(50, "mm", span) == pytest.approx(0.05)


def test_the_prompt_carries_the_imperial_units_rule() -> None:
    block = build_context_block(
        now=datetime(2026, 12, 17, tzinfo=UTC),
        project_id=uuid.uuid4(),
        project_name="Yard",
        measurement_system="imperial",
    )
    assert "sq ft" in block and "never in m2" in block


def test_highlight_selects_by_layer_block_group_and_ids() -> None:
    ents = [
        {"id": "1", "type": "INSERT", "layer": "A-DOOR", "block_name": "DOOR36"},
        {"id": "2", "type": "INSERT", "layer": "A-DOOR", "block_name": "DOOR30", "groups": ["G1"]},
        {"id": "3", "type": "LINE", "layer": "A-WALL"},
        {"id": "4", "type": "LINE", "layer": "A-DOOR", "block": "DOOR36"},  # block member, not on the sheet
    ]
    assert [e["id"] for e in select_entities(ents, layer="a-door")] == ["1", "2"]
    assert [e["id"] for e in select_entities(ents, block="DOOR36")] == ["1"]
    assert [e["id"] for e in select_entities(ents, group_id="g1")] == ["2"]
    assert [e["id"] for e in select_entities(ents, entity_ids=["3", "4"])] == ["3"]
    assert TOOL_PERMISSIONS["highlight_entities"] == "read"
    assert "highlight_entities" in TOOL_HANDLER_MAP


class _FakeSession:
    def __init__(self, doc: object) -> None:
        self.doc = doc

    async def get(self, _model: object, _id: object) -> object:
        return self.doc


@pytest.mark.asyncio
async def test_propose_shapes_ignores_model_geometry_and_shows_project_units(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.erp_chat.actions import takeoff_propose_shapes as mod
    from app.modules.erp_chat.actions.base import ActionContext
    from app.modules.erp_chat.context_providers import ProjectSettings
    from app.modules.takeoff.service import TakeoffService

    project = SimpleNamespace(id=uuid.uuid4())
    doc = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project.id,
        pages=2,
        filename="site.pdf",
        page_scales={"byPage": {"2": {"pixelsPerUnit": EIGHTH_INCH, "unitLabel": "m"}}},
    )
    side = 24 * 0.3048 * EIGHTH_INCH  # 24 ft in points
    detected = {
        "candidates": [
            {
                "type": "area",
                "points": [{"x": 0, "y": 0}, {"x": side, "y": 0}, {"x": side, "y": side}],
                "value": (24 * 0.3048) ** 2,
                "confidence": 0.9,
            },
        ]
    }
    seen: dict[str, object] = {}

    async def fake_recognize(self, doc_id, page, ppu, **kw):  # noqa: ANN001, ANN202
        seen["ppu"] = ppu
        return detected

    async def fake_project(ctx, args):  # noqa: ANN001, ANN202
        return project

    async def fake_settings(session, project_id):  # noqa: ANN001, ANN202
        return ProjectSettings(measurement_system="imperial")

    monkeypatch.setattr(TakeoffService, "recognize_candidates", fake_recognize)
    monkeypatch.setattr(mod, "resolve_project", fake_project)
    monkeypatch.setattr(mod, "project_settings", fake_settings)
    ctx = ActionContext(session=_FakeSession(doc), user_id=uuid.uuid4(), role="admin", project_id=project.id)
    invented = [{"id": "x", "type": "area", "points": [{"x": 0, "y": 0}], "value": 99999}]
    draft = await mod.TakeoffProposeShapesSpec().build(ctx, {"document_id": str(doc.id), "page": 2, "shapes": invented})
    assert [s["id"] for s in draft.payload["shapes"]] == ["s0"]  # the detector's, not the model's
    assert seen["ppu"] == pytest.approx(EIGHTH_INCH)
    total = next(f for f in draft.fields if f.key == "shape_total")
    assert total.unit == "sq ft" and total.value == pytest.approx(576.0)
    assert draft.shapes[0]["unit"] == "sq ft" and draft.shapes[0]["value_metric"] == pytest.approx(53.5, abs=0.1)
