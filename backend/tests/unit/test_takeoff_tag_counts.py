"""Text-tag counts, schedule reading and reconciliation on a synthetic planting plan."""

from __future__ import annotations

import io
import re
import time
from decimal import Decimal

import pytest

from app.core import pdf_reader
from app.modules.takeoff import recognize, tag_counts

reportlab = pytest.importorskip("reportlab")
from reportlab.pdfgen import canvas  # noqa: E402

PAGE_W, PAGE_H = 842, 595


def _plant(c: canvas.Canvas, x: float, y: float, tag: str) -> None:
    c.circle(x, y, 8, stroke=1, fill=0)
    c.setFont("Helvetica", 7)
    c.drawString(x + 10, y - 2, tag)


def _planting_pdf() -> bytes:
    """Page 1: 5 AC-3, 3 QR-1 and a schedule; page 2: 2 more AC-3."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(PAGE_W, PAGE_H))
    for i in range(5):
        _plant(c, 80 + i * 60, 450, "AC-3")
    for i in range(3):
        _plant(c, 80 + i * 60, 350, "QR-1")
    c.setFont("Helvetica", 8)
    x0, y = 560, 520
    for col, head in zip((0, 60, 130, 180, 260), ("SYMBOL", "QUANTITY", "SIZE", "BOTANICAL", "COMMON"), strict=True):
        c.drawString(x0 + col, y, head)
    rows = [("AC-3", "5", "45L", "Acer campestre", "Field maple"), ("QR-1", "4", "60L", "Quercus robur", "Oak")]
    rows.append(("BX-2", "2", "10L", "Buxus", "Box"))
    for r in rows:
        y -= 12
        for col, val in zip((0, 60, 130, 180, 260), r, strict=True):
            c.drawString(x0 + col, y, val)
    c.showPage()
    for i in range(2):
        _plant(c, 100 + i * 80, 300, "AC-3")
    c.showPage()
    c.save()
    return buf.getvalue()


@pytest.fixture(scope="module")
def pages() -> list[tuple[int, list]]:
    pdf = pdf_reader.open_pdf(_planting_pdf())
    try:
        return [(i + 1, pdf[i].words()) for i in range(pdf.page_count)]
    finally:
        pdf.close()


def test_schedule_is_read_from_the_page(pages):
    schedule = tag_counts.parse_schedule_words(pages[0][1])
    assert [(r.code, r.quantity) for r in schedule.rows] == [
        ("AC-3", Decimal(5)),
        ("QR-1", Decimal(4)),
        ("BX-2", Decimal(2)),
    ]
    assert "Acer campestre" in schedule.rows[0].description
    assert schedule.bbox is not None


def test_literal_tag_counts_across_pages_skip_the_schedule(pages):
    schedule = tag_counts.parse_schedule_words(pages[0][1])
    pat = tag_counts.compile_tag_pattern("AC-3", regex=False)
    counts = tag_counts.count_text_tags(pages, pat, exclude_boxes={1: schedule.bbox})
    assert [(c.tag, c.count) for c in counts] == [("AC-3", 7)]
    assert {p["page"] for p in counts[0].positions} == {1, 2}


def test_default_pattern_gives_per_tag_subtotals(pages):
    schedule = tag_counts.parse_schedule_words(pages[0][1])
    pat = tag_counts.compile_tag_pattern("", regex=False)
    counts = tag_counts.count_text_tags(pages, pat, exclude_boxes={1: schedule.bbox})
    assert {c.tag: c.count for c in counts} == {"AC-3": 7, "QR-1": 3}


def test_reconcile_flags_differences(pages):
    schedule = tag_counts.parse_schedule_words(pages[0][1])
    counts = tag_counts.count_text_tags(
        pages[:1], tag_counts.compile_tag_pattern("", regex=False), exclude_boxes={1: schedule.bbox}
    )
    rows = {r["code"]: r for r in tag_counts.reconcile(counts, schedule)}
    assert rows["AC-3"]["status"] == "match"
    assert rows["QR-1"]["status"] == "under"
    assert rows["QR-1"]["difference"] == "-1"
    assert rows["BX-2"]["status"] == "not_on_drawing"


def test_reconcile_reports_codes_missing_from_schedule():
    counts = [tag_counts.TagCount(tag="L1", count=4)]
    rows = tag_counts.reconcile(counts, tag_counts.Schedule(rows=[]))
    assert rows[0]["status"] == "not_in_schedule"


def test_schedule_rows_from_a_spreadsheet():
    rows = [
        ["Plant schedule", None, None],
        ["Symbol", "Botanical", "Qty"],
        ["ac-3", "Acer campestre", 5],
        ["QR-1", "Quercus robur", "1,5"],
        [None, None, None],
    ]
    schedule = tag_counts.parse_schedule_rows(rows)
    assert [(r.code, r.quantity) for r in schedule.rows] == [("AC-3", Decimal(5)), ("QR-1", Decimal("1.5"))]


def test_named_code_group_groups_tag_variants():
    words = [(10, 10, 30, 17, "AC"), (32, 10, 40, 17, "3"), (100, 10, 125, 17, "AC-3")]
    pat = tag_counts.compile_tag_pattern(r"(?P<code>AC)[- ]?3", regex=True)
    counts = tag_counts.count_text_tags([(1, words)], pat)
    assert [(c.tag, c.count) for c in counts] == [("AC", 2)]


def test_bad_regex_is_a_value_error():
    with pytest.raises(ValueError, match="invalid_pattern"):
        tag_counts.compile_tag_pattern("([", regex=True)


def test_dense_sheet_stays_bounded():
    words = [(x0, y0, x1, y1, f"L{i % 7}") for i, (x0, y0, x1, y1, _) in enumerate(_grid(6000))]
    start = time.monotonic()
    counts = tag_counts.count_text_tags([(1, words)], re.compile(r"\bL\d\b"))
    assert sum(c.count for c in counts) == 6000
    assert time.monotonic() - start < 5.0


def _grid(n: int):
    for i in range(n):
        x, y = (i % 100) * 8.0, (i // 100) * 9.0
        yield (x, y, x + 6.0, y + 7.0, "")


def test_symbol_signature_matches_on_another_page():
    pdf = pdf_reader.open_pdf(_planting_pdf())
    try:
        first = pdf[0].drawings()
        second = pdf[1].drawings()
    finally:
        pdf.close()
    # Clicked AC-3 symbol at (80, 450) in PDF user space = (80, 145) top-left.
    res = recognize.find_similar_symbols(first, 80, PAGE_H - 450)
    assert len(res["hits"]) == 8
    assert res["seed"]["verts"] >= 4
    hits = recognize.find_symbols_like(second, res["seed"])
    assert len(hits) == 2
    assert not any(h["is_seed"] for h in hits)


def test_a_pattern_that_can_hang_the_worker_is_refused() -> None:
    for hostile in (r"(A+)+$", r"(\w*)*x", r"(?:[A-Z]+\d*)+!"):
        with pytest.raises(ValueError, match="invalid_pattern"):
            tag_counts.compile_tag_pattern(hostile, regex=True)
    for usual in (
        tag_counts.DEFAULT_TAG_PATTERN,
        r"(?<![\w-])(?:AC-1|AC-12)(?![\w-])",
        r"W\d{1,3}[A-Z]?",
        r"[A-Z]+-\d+",
    ):
        assert tag_counts.compile_tag_pattern(usual, regex=True)
