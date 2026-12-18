# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A region of a 3D model is its element set; and a drawing without a scale is never guessed."""

from __future__ import annotations

import uuid

import pytest

from app.modules.erp_chat.actions.bim_sum_to_boq import region_scope
from app.modules.erp_chat.context_providers import ResolvedDocument, scale_unknown_line
from app.modules.erp_chat.regions import RegionRead, bim_region_facts, region_record, render_region_block
from app.modules.erp_chat.schemas import MAX_REGION_ELEMENTS, ChatClientContext, ChatDocumentContext, ChatRegion

MODEL = str(uuid.uuid4())


def _bim(**kw: object) -> ChatRegion:
    base = {"kind": "bim", "doc_id": MODEL, "space": "css_px", "bbox": [10, 10, 400, 300], "element_ids": ["a", "b"]}
    return ChatRegion.model_validate({**base, **kw})


# ── region of a model ───────────────────────────────────────────────────────


def test_a_model_region_carries_its_elements_without_duplicates() -> None:
    region = _bim(element_ids=["a", "b", "a", "", 7, "c"])
    assert region.element_ids == ["a", "b", "c"]
    capped = _bim(element_ids=[f"e{i}" for i in range(MAX_REGION_ELEMENTS + 50)])
    assert capped.element_ids is not None and len(capped.element_ids) == MAX_REGION_ELEMENTS


@pytest.mark.parametrize("ids", [None, [], ["", "  "]])
def test_a_model_region_without_elements_drops(ids: object) -> None:
    ctx = ChatClientContext.model_validate(
        {"region": {"kind": "bim", "doc_id": MODEL, "space": "css_px", "bbox": [0, 0, 5, 5], "element_ids": ids}}
    )
    assert ctx.region is None


def test_twelve_walls_and_slabs_are_counted_and_summed_in_project_units() -> None:
    # 8 walls of 2.5 m3 / 10 m2 each and 4 slabs of 12 m3 / 48 m2 each; one wall carries nothing.
    walls = [{"type": "IfcWall", "storey": "Level 1", "quantities": {"volume": 2.5, "area": 10.0}} for _ in range(7)]
    walls.append({"type": "IfcWall", "storey": "Level 1", "quantities": {}})
    slabs = [{"type": "IfcSlab", "storey": "Level 2", "quantities": {"volume": 12.0, "area": 48.0}} for _ in range(4)]
    facts = bim_region_facts(walls + slabs, requested=13, system="metric")
    assert facts["elements"] == 12 and facts["not_found"] == 1
    assert facts["by_type"] == {"IfcWall": 8, "IfcSlab": 4}
    # 7 x 2.5 + 4 x 12 = 65.5 m3; 7 x 10 + 4 x 48 = 262 m2
    assert facts["totals"]["volume"] == "65.5 m3 (11 of 12 elements)"
    assert facts["totals"]["area"] == "262 m2 (11 of 12 elements)"
    assert "length" not in facts["totals"]

    imperial = bim_region_facts(walls + slabs, requested=12, system="imperial")
    # 65.5 m3 = 85.67 cu yd; 262 m2 = 2,820 sq ft
    assert imperial["totals"]["volume"].startswith("85.7 cu yd")
    assert imperial["totals"]["area"].startswith("2,820 sq ft")


def test_the_model_region_prompt_limits_the_answer_to_those_elements() -> None:
    read = RegionRead(region=_bim(), facts={"where": "model Tower", "elements": 2, "totals": {"area": "20 m2"}})
    block = render_region_block(read)
    assert "only model elements in question" in block and "read_region" not in block


def test_the_stored_model_region_keeps_the_count_not_the_ids() -> None:
    record = region_record(_bim(element_ids=[f"e{i}" for i in range(300)]))
    assert record["element_count"] == 300 and "element_ids" not in record


def test_a_bim_sum_is_scoped_to_the_persons_region_and_keeps_it_for_apply() -> None:
    model = uuid.UUID(MODEL)
    ids = [str(uuid.uuid4()) for _ in range(3)]
    region = _bim(element_ids=[*ids, "not-a-uuid"]).model_dump()
    assert region_scope({"_region": region}, model) == [uuid.UUID(i) for i in ids]
    # A region of another model, or none at all, leaves the whole model.
    assert region_scope({"_region": region}, uuid.uuid4()) is None
    assert region_scope({}, model) is None
    # Apply rebuilds from the stored payload, which carries the same set.
    assert region_scope({"scope_element_ids": ids}, model) == [uuid.UUID(i) for i in ids]


# ── scale unknown: ask, never guess ─────────────────────────────────────────


def _doc(kind: str, facts: dict) -> ResolvedDocument:
    return ResolvedDocument(kind=kind, id="d", title="Sheet A-101", project_id=None, facts=facts)


def test_an_uncalibrated_pdf_page_asks_for_calibration() -> None:
    line = scale_unknown_line(
        _doc("pdf", {"page_scale": {"calibrated": False}}), ChatDocumentContext(kind="pdf", id="d")
    )
    assert line is not None and "not calibrated" in line and "propose_page_scale" in line
    calibrated = _doc("pdf", {"page_scale": {"calibrated": True, "scale": "1:100"}})
    assert scale_unknown_line(calibrated, ChatDocumentContext(kind="pdf", id="d")) is None


def test_the_viewer_saying_uncalibrated_is_enough() -> None:
    ctx = ChatDocumentContext(kind="pdf", id="d", calibration={"calibrated": False})
    assert scale_unknown_line(_doc("pdf", {}), ctx) is not None


@pytest.mark.parametrize(("units", "asks"), [(None, True), ("unitless", True), ("mm", False), ("ft", False)])
def test_a_dwg_without_declared_units_asks_to_confirm_them(units: str | None, asks: bool) -> None:
    line = scale_unknown_line(_doc("dwg", {"units": units}), ChatDocumentContext(kind="dwg", id="d"))
    assert (line is not None) is asks
