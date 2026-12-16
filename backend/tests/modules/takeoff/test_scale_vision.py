# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Vision-model scale signal: contract, rotation, multi-detail sheets, merge into the decision."""

from __future__ import annotations

import base64
import io
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from app.core import pdf_reader
from app.modules.takeoff import scale_detect, scale_vision
from tests._pdf_samples import build_pdf

# 36 x 24 in landscape sheet, stored portrait-unrotated would be the usual
# scanner output; here the content is drawn unrotated and /Rotate 270 turns it.
W, H = 2592, 1728


def _sheet(rotate: int = 0) -> bytes:
    content = (
        'BT /F1 40 Tf 2000 100 Td (SCALE: 1/8" = 1\'-0") Tj ET\n'
        'BT /F1 40 Tf 100 1500 Td (DETAIL A 1/4" = 1\'-0") Tj ET\n'
        "0 0 0 RG 4 w 300 300 m 1500 300 l S\n"
    )
    page = {"content": content, "mediabox": (0, 0, W, H)}
    if rotate:
        page["rotate"] = rotate
    return build_pdf([page])


def _word_box(pg, token: str):
    return next(w[:4] for w in pg.words() if w[4] == token)


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_word_boxes_map_onto_their_ink_in_display_space(rotate: int) -> None:
    pdf = pdf_reader.open_pdf(_sheet(rotate))
    try:
        pg = pdf[0]
        assert pg.rotation == rotate
        box = scale_vision.box_to_display(_word_box(pg, "SCALE:"), W, H, rotate)
        r = pg.rect
        assert 0 <= box[0] < box[2] <= r.width
        assert 0 <= box[1] < box[3] <= r.height
        img = pg.render(dpi=36)
        k = 36 / 72
        im = Image.frombytes("RGB", (img.width, img.height), img.samples).convert("L")
        crop = im.crop((int(box[0] * k), int(box[1] * k), int(box[2] * k) + 1, int(box[3] * k) + 1))
        assert min(crop.getdata()) < 128, "the display box must cover the rendered text"
    finally:
        pdf.close()


def test_rotated_page_image_is_in_display_orientation() -> None:
    pdf = pdf_reader.open_pdf(_sheet(270))
    try:
        pg = pdf[0]
        assert (pg.rect.width, pg.rect.height) == (H, W)
        png = base64.b64decode(scale_vision.page_image_b64(pg))
    finally:
        pdf.close()
    im = Image.open(io.BytesIO(png))
    full_h = round(scale_vision.FULL_PAGE_MAX_PX)
    # Top panel is the portrait page (taller than wide), title block below it.
    assert im.height > full_h
    assert im.width < full_h


def test_text_layer_of_rotated_sheet_still_reads_both_scales() -> None:
    pdf = pdf_reader.open_pdf(_sheet(270))
    try:
        text = pdf[0].text()
    finally:
        pdf.close()
    ratios = {c.ratio for c in scale_detect.detect_scales_in_text(text, 1)}
    assert {48, 96} <= ratios


def test_reply_contract_is_strict() -> None:
    assert scale_vision.parse_reply("1:100") is None
    r = scale_vision.parse_reply(
        {
            "scale_text": "1:100",
            "ratio": True,
            "unit_system": "furlong",
            "nts": "yes",
            "confidence": 7,
            "details": [
                {"label": "A", "scale_text": "1:20", "ratio": 20, "bbox": [0.1, 0.1, 0.05, 0.3]},
                {"label": "B", "scale_text": "1:50", "ratio": 50, "bbox": [0.1, 0.1, 0.4, 1.2]},
                {"label": "C", "scale_text": "1:5", "ratio": 5, "bbox": [0.1, 0.1, 0.4, 0.4]},
                "junk",
            ],
        }
    )
    assert r is not None
    assert r.ratio is None and r.unit_system is None and r.nts is False
    assert r.confidence == 1.0
    assert [d.label for d in r.details] == ["C"]


async def _read(reply) -> tuple:
    call = AsyncMock(return_value=(json.dumps(reply), 120))
    return await scale_vision.read_page_scale("x", call, 1)


@pytest.mark.asyncio
async def test_two_detail_scales_ask_instead_of_picking_one() -> None:
    reading, signals = await _read(
        {
            "scale_text": None,
            "ratio": None,
            "unit_system": "imperial",
            "nts": False,
            "scale_bar": False,
            "confidence": 0.9,
            "details": [
                {"label": "PLAN", "scale_text": '1/8" = 1\'-0"', "ratio": 96, "bbox": [0.0, 0.0, 0.6, 1.0]},
                {"label": "DETAIL A", "scale_text": '1/4" = 1\'-0"', "ratio": 48, "bbox": [0.6, 0.0, 1.0, 0.5]},
            ],
        }
    )
    assert reading is not None
    assert all(s.kind == "ai_vision" and s.confidence <= scale_vision.MAX_CONFIDENCE for s in signals)
    page = {"page": 1, "text": 'SCALE: 1/8" = 1\'-0"\nDETAIL A 1/4" = 1\'-0"'}
    decision, _r, _s = scale_detect.analyze_document([page], page=1, extra_signals=signals)
    assert decision.decision == "ask"
    assert decision.reason == "multiple_views"
    assert {c.ratio for c in decision.choices} == {48, 96}
    assert any("ai_vision" in c.kinds for c in decision.choices)


@pytest.mark.asyncio
async def test_vision_alone_is_never_prefilled() -> None:
    _reading, signals = await _read({"scale_text": "1:100", "ratio": 100, "confidence": 0.99, "details": []})
    decision, _r, _s = scale_detect.analyze_document([{"page": 1, "text": ""}], page=1, extra_signals=signals)
    assert decision.decision == "ask"
    assert decision.choices[0].kinds == ["ai_vision"]


@pytest.mark.asyncio
async def test_vision_agreeing_with_the_note_strengthens_it() -> None:
    _reading, signals = await _read({"scale_text": "1:100", "ratio": 100, "confidence": 0.8, "details": []})
    page = {"page": 1, "text": "PLAN 1:100"}
    decision, _r, _s = scale_detect.analyze_document([page], page=1, extra_signals=signals)
    assert decision.choices[0].ratio == 100
    assert "ai_vision" in decision.choices[0].kinds


@pytest.mark.asyncio
async def test_provider_failure_or_garbage_gives_no_signal() -> None:
    boom = AsyncMock(side_effect=RuntimeError("quota"))
    assert await scale_vision.read_page_scale("x", boom, 1) == (None, [])
    junk = AsyncMock(return_value=("I think it is about 1:100", 5))
    assert (await scale_vision.read_page_scale("x", junk, 1))[1] == []


@pytest.mark.asyncio
async def test_service_skips_vision_without_provider_and_says_so(monkeypatch) -> None:
    from app.modules.takeoff.service import TakeoffService

    svc = TakeoffService.__new__(TakeoffService)
    doc = SimpleNamespace(id=uuid.uuid4(), analysis={}, page_data=[{"page": 1, "text": "no scale here"}])
    svc.repo = SimpleNamespace(get_by_id=AsyncMock(return_value=doc))
    quiet = await svc.detect_scale_from_text(str(uuid.uuid4()), page=1)
    assert quiet["notes"] == []
    out = await svc.detect_scale_from_text(str(uuid.uuid4()), page=1, vision_requested=True)
    assert out["notes"] == ["no_ai_provider"]
    assert out["vision"] is None


@pytest.mark.asyncio
async def test_service_merges_the_vision_reading(monkeypatch, tmp_path) -> None:
    from app.modules.takeoff import service as service_mod
    from app.modules.takeoff.service import TakeoffService

    pdf_path = tmp_path / "sheet.pdf"
    pdf_path.write_bytes(_sheet(270))
    monkeypatch.setattr(service_mod, "_find_existing_takeoff_pdf", lambda _doc_id: pdf_path)
    svc = TakeoffService.__new__(TakeoffService)
    doc = SimpleNamespace(id=uuid.uuid4(), analysis={}, page_data=[{"page": 1, "text": ""}])
    svc.repo = SimpleNamespace(get_by_id=AsyncMock(return_value=doc), update_fields=AsyncMock())
    reply = {"scale_text": '1/8" = 1\'-0"', "ratio": 96, "unit_system": "imperial", "confidence": 0.8, "details": []}
    call = AsyncMock(return_value=(json.dumps(reply), 90))
    out = await svc.detect_scale_from_text(str(uuid.uuid4()), page=1, vision_call=call, vision_requested=True)
    assert out["vision"]["ratio"] == 96
    assert out["decision"]["choices"][0]["kinds"] == ["ai_vision"]
    assert out["decision"]["decision"] == "ask"
    image_arg = call.await_args.args[2]
    assert Image.open(io.BytesIO(base64.b64decode(image_arg))).height > scale_vision.FULL_PAGE_MAX_PX

    assert out["vision"]["cached"] is False
    # Paid once: the second request reads the stored reading, even without a provider.
    again = await svc.detect_scale_from_text(str(uuid.uuid4()), page=1, vision_call=None, vision_requested=True)
    assert call.await_count == 1
    assert again["vision"]["cached"] is True
    assert again["decision"]["choices"][0]["kinds"] == ["ai_vision"]
    # A changed file is a different key.
    pdf_path.write_bytes(_sheet(0))
    fresh = await svc.detect_scale_from_text(str(uuid.uuid4()), page=1, vision_call=call, vision_requested=True)
    assert call.await_count == 2
    assert fresh["vision"]["cached"] is False
