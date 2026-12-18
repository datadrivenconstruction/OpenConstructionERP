# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A selected region: parsing and caps, clipping, injection into tools, images for the model."""

from __future__ import annotations

import base64

import pytest

from app.modules.erp_chat.regions import (
    MAX_REGION_ENTITIES,
    RegionRead,
    contains,
    dwg_entities_in,
    overlaps,
    pdf_features,
    region_record,
    render_region_block,
)
from app.modules.erp_chat.schemas import MAX_REGION_POINTS, ChatClientContext, ChatRegion
from app.modules.erp_chat.service import attach_image, strip_region
from app.modules.takeoff.scale_math import ppu_from_ratio

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()


def _region(**kw: object) -> ChatRegion:
    base = {"kind": "pdf", "doc_id": "d1", "page": 2, "space": "pdf_pt", "bbox": [100, 100, 300, 200]}
    return ChatRegion.model_validate({**base, **kw})


def test_a_well_formed_region_rides_in_the_client_context() -> None:
    ctx = ChatClientContext.model_validate(
        {"region": {"kind": "dwg", "doc_id": "x", "space": "dwg_world", "bbox": [0, 0, 5, 5]}}
    )
    assert ctx.region is not None and ctx.region.kind == "dwg"


@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "pdf", "space": "css_px", "bbox": [0, 0, 1, 1]},  # space does not match kind
        {"kind": "video", "space": "css_px", "bbox": [0, 0, 1, 1]},
        {"kind": "pdf", "space": "pdf_pt", "bbox": [5, 5, 1, 1]},  # empty box
        {"kind": "pdf", "space": "pdf_pt", "bbox": [0, 0]},
        "not a region",
    ],
)
def test_a_malformed_region_drops_without_refusing_the_message(bad: object) -> None:
    assert ChatClientContext.model_validate({"route": "/takeoff", "region": bad}).region is None


def test_polygon_snapshot_and_text_are_capped() -> None:
    lasso = [{"x": i, "y": i % 7} for i in range(1000)]
    region = _region(polygon=lasso, snapshot_png="data:image/png;base64," + PNG, text="x" * 9000)
    assert region.polygon is not None and len(region.polygon) == MAX_REGION_POINTS
    assert region.snapshot_png == PNG
    assert region.text is not None and len(region.text) == 4000
    assert _region(snapshot_png="A" * 900_000).snapshot_png is None
    assert _region(snapshot_png="<script>").snapshot_png is None
    assert _region(polygon=[{"x": 1, "y": 1}]).polygon is None


def test_the_stored_region_keeps_where_never_the_image() -> None:
    record = region_record(_region(snapshot_png=PNG, text="secret words"))
    assert "snapshot_png" not in record and "text" not in record
    assert record["had_snapshot"] is True and record["page"] == 2


def test_the_model_cannot_supply_a_region_and_tools_get_the_persons() -> None:
    mine = {"kind": "pdf", "doc_id": "d1"}
    assert strip_region({"page": 1, "_region": {"kind": "pdf", "doc_id": "other"}}, mine) == {
        "page": 1,
        "_region": mine,
    }
    assert strip_region({"page": 1, "_region": {"evil": True}}, None) == {"page": 1}
    assert strip_region("raw", mine) == "raw"


def test_clipping_by_rectangle_and_lasso() -> None:
    rect = _region()
    assert contains(rect, (150, 150)) and not contains(rect, (50, 150))
    lasso = _region(polygon=[{"x": 100, "y": 100}, {"x": 300, "y": 100}, {"x": 100, "y": 200}])
    assert contains(lasso, (120, 110)) and not contains(lasso, (290, 190))
    # A big room around the region overlaps it although none of its corners is inside.
    assert overlaps(rect, [(0, 0), (1000, 0), (1000, 1000), (0, 1000)])
    assert not overlaps(rect, [(400, 400), (500, 400), (500, 500)])


def test_dwg_region_keeps_every_overlapping_placed_entity() -> None:
    region = ChatRegion.model_validate({"kind": "dwg", "doc_id": "x", "space": "dwg_world", "bbox": [0, 0, 10, 10]})
    ents = [
        {"id": "in", "type": "LINE", "start": {"x": 1, "y": 1}, "end": {"x": 2, "y": 2}},
        {"id": "out", "type": "LINE", "start": {"x": 50, "y": 50}, "end": {"x": 60, "y": 60}},
        {"id": "member", "type": "LINE", "block": "DOOR", "start": {"x": 1, "y": 1}, "end": {"x": 2, "y": 2}},
        {"id": "ins", "type": "INSERT", "insert": {"x": 5, "y": 5}, "block_name": "DOOR"},
    ]
    assert [e["id"] for e in dwg_entities_in(region, ents)] == ["in", "ins"]
    many = [{"id": str(i), "type": "POINT", "start": {"x": 1, "y": 1}} for i in range(MAX_REGION_ENTITIES + 50)]
    # Counts and sums read this list, so it is never cut; only what the prompt lists is.
    assert len(dwg_entities_in(region, many)) == len(many)


def _path(*items: tuple) -> dict:
    return {"items": list(items)}


def test_pdf_features_number_outlines_segments_symbols_and_text_inside_the_region() -> None:
    ppm = ppu_from_ratio(96)
    room = _path(
        ("l", (110, 110), (290, 110)),
        ("l", (290, 110), (290, 190)),
        ("l", (290, 190), (110, 190)),
        ("l", (110, 190), (110, 110)),
    )
    far_room = _path(
        ("l", (500, 500), (700, 500)),
        ("l", (700, 500), (700, 600)),
        ("l", (700, 600), (500, 600)),
        ("l", (500, 600), (500, 500)),
    )
    wall = _path(("l", (100, 150), (260, 150)))
    symbols = [_path(("re", (120 + 20 * i, 120, 128 + 20 * i, 128))) for i in range(3)]
    words = [(150, 140, 170, 150, "LIVING"), (600, 540, 620, 550, "GARAGE")]
    features, kept = pdf_features(_region(), [room, far_room, wall, *symbols], words, ppm)
    kinds = {k: v["kind"] for k, v in features.items()}
    assert kinds["L1"] == "outline" and "L2" not in kinds  # the far room is outside
    assert features["L1"]["area_m2"] == pytest.approx(180 * 80 / ppm**2)
    assert kinds["S1"] == "segment"
    assert features["C1"]["count"] == 3
    assert [w["text"] for w in kept] == ["LIVING"] and features["T1"]["text"] == "LIVING"


def test_region_block_is_data_and_names_read_region() -> None:
    block = render_region_block(RegionRead(region=_region(), facts={"region_area": "577 sq ft", "empty": None}))
    assert "577 sq ft" in block and "read_region" in block and "empty" not in block


def test_an_image_goes_to_the_last_user_message_in_the_provider_shape() -> None:
    msgs = [{"role": "user", "content": "how big is this?"}]
    anth = attach_image("anthropic", msgs, PNG, "image/png")[-1]["content"]
    assert anth[0]["type"] == "image" and anth[0]["source"]["data"] == PNG and anth[1]["text"] == "how big is this?"
    oai = attach_image("openai", msgs, PNG, "image/jpeg")[-1]["content"]
    assert oai[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert attach_image("ollama", msgs, PNG, "image/png") == msgs
