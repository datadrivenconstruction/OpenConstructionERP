"""Position thumbnails in the BOQ PDF, the XLSX sheet and the offer PDF, without a database (issue #601)."""

from __future__ import annotations

import io
import uuid
import zipfile
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from PIL import Image

from app.modules.boq.pdf_export import generate_boq_pdf
from app.modules.boq.position_images import ImageBlob

DOC = uuid.uuid4()


def _blob(size: tuple[int, int] = (60, 30)) -> ImageBlob:
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buf, "JPEG")
    return ImageBlob(buf.getvalue(), "image/jpeg", *size)


def _boq(image_id: uuid.UUID | None) -> Any:
    position = SimpleNamespace(
        id=uuid.uuid4(),
        boq_id=uuid.uuid4(),
        ordinal="4.2",
        description="Flagstone patio",
        unit="m2",
        quantity=Decimal("10"),
        unit_rate=Decimal("5"),
        total=Decimal("50"),
        image_document_id=image_id,
    )
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="Patio",
        description="",
        status="draft",
        currency="USD",
        sections=[
            SimpleNamespace(
                id=uuid.uuid4(), ordinal="4", description="Sec", positions=[position], subtotal=position.total
            )
        ],
        positions=[],
        direct_cost=position.total,
        markups=[],
        net_total=position.total,
        grand_total=position.total,
    )


def _pdf(boq: Any, blobs: Any) -> bytes:
    return generate_boq_pdf(boq, project_name="Patio", currency="USD", prepared_by="E", image_blobs=blobs)


def test_pdf_embeds_thumbnail_only_when_blob_given() -> None:
    boq = _boq(DOC)
    with_img = _pdf(boq, {DOC: _blob()})
    assert b"/Subtype /Image" in with_img
    assert b"/Subtype /Image" not in _pdf(boq, None)
    assert b"/Subtype /Image" not in _pdf(boq, {})
    assert b"/Subtype /Image" not in _pdf(_boq(None), {DOC: _blob()})


def test_pdf_thumbnail_keeps_aspect_ratio() -> None:
    from app.modules.boq.pdf_export import THUMB_MAX, position_thumbnail

    img = position_thumbnail({DOC: _blob((80, 20))}, SimpleNamespace(image_document_id=DOC))
    assert abs(img.drawWidth - THUMB_MAX) < 0.01 and abs(img.drawHeight - THUMB_MAX / 4) < 0.01


def test_pdf_skips_unreadable_image() -> None:
    bad = ImageBlob(b"not an image", "image/jpeg", 1, 1)
    assert b"/Subtype /Image" not in _pdf(_boq(DOC), {DOC: bad})


def _media(data: bytes) -> list[str]:
    return [n for n in zipfile.ZipFile(io.BytesIO(data)).namelist() if n.startswith("xl/media/")]


def test_xlsx_image_column_only_with_images() -> None:
    from openpyxl import load_workbook

    from app.modules.boq.router import _render_boq_xlsx

    def sheet(image_id: uuid.UUID | None, blobs: Any) -> bytes:
        boq = _boq(image_id)
        pos = boq.sections[0].positions[0]
        flat = SimpleNamespace(
            id=boq.id, name="Patio", project_id=boq.project_id, positions=[pos], grand_total=pos.total, currency="USD"
        )
        pos.parent_id = None
        pos.metadata = {}
        pos.version = 0
        pos.classification = {}
        pos.confidence = None
        pos.source = "manual"
        pos.cad_element_ids = []
        pos.validation_status = "pending"
        return _render_boq_xlsx(
            flat, boq, custom_columns=[], project_line=None, base_ccy="USD", fx_map={}, image_blobs=blobs
        )

    on = sheet(DOC, {DOC: _blob()})
    assert _media(on)
    ws = load_workbook(io.BytesIO(on)).worksheets[0]
    assert [c.value for row in ws.iter_rows() for c in row if c.value == "Image"] == ["Image"]
    off = sheet(DOC, None)
    assert not _media(off)
    assert not _media(sheet(None, {DOC: _blob()}))


def test_offer_pdf_prints_line_picture_from_frozen_line() -> None:
    from app.modules.offers import pdf as offer_pdf
    from app.modules.offers import pricing

    items = [
        {
            "kind": "item",
            "ordinal": "1",
            "description": "Flagstone",
            "unit": "m2",
            "quantity": "2",
            "unit_rate": "5",
            "role": "base",
            "section": "",
            "image_document_id": str(DOC),
        }
    ]
    composed = pricing.compose(items, currency="EUR")
    assert composed["lines"][0]["image_document_id"] == str(DOC)
    data = {
        "lines": composed["lines"],
        "totals": composed["totals"],
        "locale": "en",
        "customer": {"name": "A"},
        "currency": "EUR",
        "texts": {},
        "pack": {},
        "number": "1",
        "revision": 1,
        "schedule": [],
        "instalments": [],
        "options": {},
    }
    with_img, _ = offer_pdf.render_offer(data, image_blobs={str(DOC): _blob()})
    without, _ = offer_pdf.render_offer(data)
    assert b"/Subtype /Image" in with_img and b"/Subtype /Image" not in without


def test_simple_pdf_prints_section_picture_only_when_given() -> None:
    from app.modules.boq.pdf_export import generate_boq_pdf_simple

    boq = _boq(None)
    section_id = boq.sections[0].id

    def simple(blobs: Any, fallback: Any) -> bytes:
        return generate_boq_pdf_simple(
            boq, project_name="Patio", currency="USD", image_blobs=blobs, image_fallback=fallback
        )

    assert b"/Subtype /Image" in simple({DOC: _blob()}, {section_id: DOC})
    assert b"/Subtype /Image" not in simple(None, None)
    assert b"/Subtype /Image" not in simple({DOC: _blob()}, {})
