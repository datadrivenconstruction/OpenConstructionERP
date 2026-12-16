"""Marked-up PDF: page set, rotation-correct vector overlay checked against a real renderer."""

from __future__ import annotations

import io

import pypdfium2 as pdfium
import pytest
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas

from app.modules.takeoff.export_pdf import PdfOptions, build_marked_pdf, page_sizes, viewport_mapper
from tests.modules.takeoff._export_fixtures import make, rect


def _source(pages: int = 2, size=(595.0, 842.0), rotate: int = 0, crop=None, media_origin=(0.0, 0.0)) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=size)
    for i in range(pages):
        c.drawString(72, 700, f"Sheet {i + 1} title block")
        c.showPage()
    c.save()
    reader = PdfReader(io.BytesIO(buf.getvalue()))
    w = PdfWriter()
    for page in reader.pages:
        if rotate:
            page.rotate(rotate)
        if crop:
            page.cropbox.lower_left = (crop[0], crop[1])
            page.cropbox.upper_right = (crop[2], crop[3])
        w.add_page(page)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def _render(pdf: bytes, page: int = 0):
    doc = pdfium.PdfDocument(pdf)
    bmp = doc[page].render(scale=1).to_pil().convert("RGB")
    doc.close()
    return bmp


def _is_red_tint(px) -> bool:
    r, g, b = px
    return r > 200 and g < r - 30 and b < r - 30 and not (r > 250 and g > 250)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_overlay_lands_where_the_user_drew_it_on_every_rotation(rotation: int) -> None:
    src = _source(rotate=rotation)
    vw, vh = page_sizes(src)[1]
    # a 100 x 60 pt box at viewer (150, 200); the viewer sees the rotated page
    shape = make("area", points=rect(150, 200, 100, 60), value=1.0, color="#FF0000")
    out, rep = build_marked_pdf(src, [shape], PdfOptions(labels=False, legend=False, summary_page=False))
    img = _render(out)
    assert img.size == (round(vw), round(vh))
    assert _is_red_tint(img.getpixel((200, 230)))  # centre of the box
    assert not _is_red_tint(img.getpixel((120, 230)))  # just left of it
    assert not _is_red_tint(img.getpixel((200, 290)))  # just below it
    assert rep.drawn == 1 and rep.pages_marked == 1


def test_cropbox_and_mediabox_offsets() -> None:
    src = _source(pages=1, crop=(100.0, 150.0, 500.0, 700.0))
    assert page_sizes(src)[1] == (400.0, 550.0)
    shape = make("area", points=rect(50, 60, 80, 40), value=1.0, color="#FF0000")
    out, _ = build_marked_pdf(src, [shape], PdfOptions(labels=False, legend=False, summary_page=False))
    img = _render(out)
    assert img.size == (400, 550)
    assert _is_red_tint(img.getpixel((90, 80)))
    assert not _is_red_tint(img.getpixel((90, 130)))


def test_mapper_inverts_for_each_rotation() -> None:
    for rot, expect in [(0, (10.0, 80.0)), (90, (20.0, 10.0)), (180, (90.0, 20.0)), (270, (80.0, 90.0))]:
        # box 0,0..100,100 (square keeps the arithmetic obvious), viewer point (10, 20)
        assert viewport_mapper(0, 0, 100, 100, rot)(10, 20) == expect, rot


def test_page_set_is_preserved_and_summary_appended() -> None:
    src = _source(pages=3)
    ms = [
        make("area", points=rect(10, 10, 50, 50), value=2.0, page=2),
        make("distance", points=[(0, 0), (80, 0)], value=3.0, page=2, group="Walls"),
    ]
    out, rep = build_marked_pdf(src, ms, PdfOptions())
    reader = PdfReader(io.BytesIO(out))
    assert len(reader.pages) == 4  # 3 sheets + summary
    assert (rep.pages_total, rep.pages_marked, rep.pages_written) == (3, 1, 3)
    text = reader.pages[1].extract_text()
    assert "Sheet 2 title block" in text  # original content survives
    assert "Slab" in text and "Walls" in text  # legend with the conditions
    assert "2.00" in text and "3.00" in text  # totals for the sheet
    assert "Slab" in reader.pages[3].extract_text()
    # untouched sheets keep their original content stream untouched
    src_reader = PdfReader(io.BytesIO(src))
    assert reader.pages[0].get_contents().get_data() == src_reader.pages[0].get_contents().get_data()


def test_only_marked_pages_and_report_of_skips() -> None:
    src = _source(pages=3)
    ms = [
        make("area", points=rect(10, 10, 50, 50), value=2.0, page=3),
        make("area", points=[], value=9.0, page=1, source="table_import"),
        make("text", points=[(1, 1)], value=None, page=1),
        make("area", points=rect(0, 0, 5, 5), value=1.0, page=99),
    ]
    out, rep = build_marked_pdf(src, ms, PdfOptions(only_marked_pages=True, summary_page=False))
    assert len(PdfReader(io.BytesIO(out)).pages) == 1
    assert (rep.skipped_no_geometry, rep.skipped_annotations, rep.skipped_out_of_range, rep.drawn) == (1, 1, 1, 1)


def test_unicode_labels_do_not_break_the_page() -> None:
    src = _source(pages=1)
    m = make("area", group="Перегородки Wände", points=rect(10, 10, 200, 100), value=2.0, annotation="Стена")
    out, _ = build_marked_pdf(src, [m])
    text = PdfReader(io.BytesIO(out)).pages[0].extract_text()
    assert "Перегородки" in text and "Стена" in text


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_label_reads_horizontally_on_every_rotation(rotation: int) -> None:
    src = _source(pages=1, rotate=rotation)
    # a deduction is outline only, so the white page shows the label box on its own around the centroid
    m = make("area", points=rect(100, 200, 400, 300), value=2.0, annotation="Hall", deduction=True, color="#FF0000")
    out, _ = build_marked_pdf(src, [m], PdfOptions(legend=False, summary_page=False))
    img = _render(out)
    xs, ys = [], []
    for x in range(240, 361):
        for y in range(320, 381):
            if img.getpixel((x, y)) != (255, 255, 255):
                xs.append(x)
                ys.append(y)
    assert xs, "label not found at the centroid"
    assert (max(xs) - min(xs)) > 2 * (max(ys) - min(ys))  # a horizontal box, not a vertical one


def test_large_sheet_with_thousands_of_shapes() -> None:
    import time

    src = _source(pages=1, size=(2384.0, 3370.0))
    ms = [
        make("area", group=f"G{i % 20}", points=rect(i % 80 * 28, i // 80 * 28, 20, 20), value=0.5) for i in range(4000)
    ]
    t0 = time.perf_counter()
    out, rep = build_marked_pdf(src, ms, PdfOptions(summary_page=False))
    assert rep.drawn == 4000 and time.perf_counter() - t0 < 30
    assert len(PdfReader(io.BytesIO(out)).pages) == 1
