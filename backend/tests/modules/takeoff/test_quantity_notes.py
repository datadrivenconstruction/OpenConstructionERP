"""Quantities written on the drawing: parser and positioned extraction."""

from __future__ import annotations

import pytest

from app.modules.takeoff.quantity_notes import extract_quantity_notes, notes_from_words, to_display
from tests._pdf_samples import build_pdf


def _text(x: float, y: float, s: str, size: int = 10) -> str:
    return f"BT /F1 {size} Tf {x} {y} Td ({s}) Tj ET\n"


def _words(*items: tuple[float, float, str]) -> list[tuple[float, float, float, float, str]]:
    out = []
    for x, y, line in items:
        for word in line.split(" "):
            out.append((x, y, x + 6 * len(word), y + 10, word))
            x += 6 * len(word) + 3
    return out


@pytest.mark.parametrize(
    ("line", "desc", "qty", "unit"),
    [
        ("DRIVEWAY 375 SF", "DRIVEWAY", 375.0, "ft2"),
        ("PATIO 484 SQ FT", "PATIO", 484.0, "ft2"),
        ("15 LF RETAINING WALL", "RETAINING WALL", 15.0, "ft"),
        ("LANDSCAPE LIGHTING: 6 EA", "LANDSCAPE LIGHTING", 6.0, "pcs"),
        ("Rasen 120 m²", "Rasen", 120.0, "m2"),
        ("Bordstein 42,5 lfm", "Bordstein", 42.5, "m"),
        ("Leuchten 8 Stk", "Leuchten", 8.0, "pcs"),
        ("TOPSOIL 1,250 CY", "TOPSOIL", 1250.0, "yd3"),
        ("Fill 12 cu yd", "Fill", 12.0, "yd3"),
        ("LAWN 2,400 sq.ft", "LAWN", 2400.0, "ft2"),
        ("Concrete 3.5 m3", "Concrete", 3.5, "m3"),
    ],
)
def test_note_on_one_line(line: str, desc: str, qty: float, unit: str) -> None:
    notes = notes_from_words(1, _words((100, 100, line)))
    assert len(notes) == 1
    n = notes[0]
    assert (n.description, n.quantity, n.unit) == (desc, qty, unit)
    assert n.confidence == 0.9


@pytest.mark.parametrize("line", ["SCALE 1:100", "12'-6\"", "WALL 3.50 m", "SHEET A-101", "DATE 12.05.2026"])
def test_dimensions_and_labels_are_not_quantities(line: str) -> None:
    assert notes_from_words(1, _words((100, 100, line))) == []


def test_description_from_the_line_above() -> None:
    notes = notes_from_words(1, _words((100, 100, "FRONT LAWN"), (100, 113, "1,200 SF")))
    assert len(notes) == 1
    assert notes[0].description == "FRONT LAWN"
    assert notes[0].confidence == 0.75


def test_far_apart_text_on_one_baseline_stays_separate() -> None:
    notes = notes_from_words(1, _words((50, 100, "PATIO 484 SF"), (500, 100, "DECK 200 SF")))
    assert [(n.description, n.quantity) for n in notes] == [("PATIO", 484.0), ("DECK", 200.0)]


def test_si_value_for_comparison() -> None:
    (n,) = notes_from_words(1, _words((0, 0, "DRIVEWAY 375 SF")))
    assert n.kind == "area"
    assert n.si_value == pytest.approx(375 * 0.09290304)


def test_rotation_maps_to_displayed_space() -> None:
    # Unrotated 612x792; a point near the unrotated top-left lands bottom-left on a 270 page.
    assert to_display((10, 20, 30, 40), 270, 612, 792) == (20, 582, 40, 602)
    assert to_display((10, 20, 30, 40), 90, 612, 792) == (752, 10, 772, 30)
    assert to_display((10, 20, 30, 40), 0, 612, 792) == (10, 20, 30, 40)


def test_pdf_page_with_notes() -> None:
    pdf = build_pdf(
        [
            {"content": _text(72, 700, "DRIVEWAY 375 SF") + _text(300, 400, "15 LF RETAINING WALL")},
            {"content": _text(72, 700, "GENERAL NOTES")},
        ]
    )
    pages = extract_quantity_notes(pdf)
    assert [p["page"] for p in pages] == [1]
    notes = pages[0]["notes"]
    assert {(n["description"], n["quantity"], n["unit"]) for n in notes} == {
        ("DRIVEWAY", 375.0, "ft2"),
        ("RETAINING WALL", 15.0, "ft"),
    }
    drive = next(n for n in notes if n["description"] == "DRIVEWAY")
    x0, y0, x1, y1 = drive["bbox"]
    # "375 SF" starts right of "DRIVEWAY" and sits about 92 pt below the top edge.
    assert 100 < x0 < x1 < 220
    assert 80 < y0 < y1 < 100


def test_pdf_page_rotated_270() -> None:
    # Text drawn along -y in unrotated space reads upright once the page turns 270.
    content = "BT /F1 10 Tf 0 -1 1 0 300 500 Tm (PATIO 484 SQ FT) Tj ET\n"
    pdf = build_pdf([{"content": content, "rotate": 270}])
    pages = extract_quantity_notes(pdf)
    assert len(pages) == 1
    page = pages[0]
    assert (page["width"], page["height"]) == (792, 612)
    (note,) = page["notes"]
    assert (note["description"], note["quantity"], note["unit"]) == ("PATIO", 484.0, "ft2")
    x0, y0, x1, y1 = note["bbox"]
    assert 0 <= x0 < x1 <= 792
    assert 0 <= y0 < y1 <= 612
    assert x1 - x0 > y1 - y0  # reads horizontally on screen


@pytest.mark.parametrize(
    ("line", "qty", "unit"),
    [
        ("DRIVEWAY 375 SQF", 375.0, "ft2"),
        ("DRIVEWAY 375 SQFT", 375.0, "ft2"),
        ("DRIVEWAY 375 SQ. FT.", 375.0, "ft2"),
        ("DRIVEWAY 375 S.F.", 375.0, "ft2"),
        ("DRIVEWAY 1120 SQF", 1120.0, "ft2"),
        ("SOD 40 SY", 40.0, "yd2"),
        ("SOD 40 SQ YD", 40.0, "yd2"),
        ("MULCH 6 C.Y.", 6.0, "yd3"),
        ("EDGING 120 L.F.", 120.0, "ft"),
        ("EDGING 120 LIN FT", 120.0, "ft"),
        ("BOULDERS 4 EACH", 4.0, "pcs"),
        ("BOULDERS 4 PCS", 4.0, "pcs"),
        ("Rasen 120 m2", 120.0, "m2"),
        ("Rasen 120 qm", 120.0, "m2"),
    ],
)
def test_unit_spellings(line: str, qty: float, unit: str) -> None:
    (n,) = notes_from_words(1, _words((100, 100, line)))
    assert (n.quantity, n.unit) == (qty, unit)


def test_description_from_the_line_below() -> None:
    notes = notes_from_words(1, _words((100, 100, "375 SQF"), (100, 113, "DRIVEWAY CONCRETE")))
    assert [(n.description, n.quantity) for n in notes] == [("DRIVEWAY CONCRETE", 375.0)]


def test_number_and_unit_on_two_lines() -> None:
    notes = notes_from_words(1, _words((100, 87, "DRIVEWAY"), (100, 100, "375"), (100, 113, "SQF")))
    assert [(n.description, n.quantity, n.unit) for n in notes] == [("DRIVEWAY", 375.0, "ft2")]


def test_pdf_page_rotated_270_label_above_sqf() -> None:
    # Label run and quantity run, one line apart on screen once the page turns 270.
    content = (
        "BT /F1 10 Tf 0 -1 1 0 300 500 Tm (DEMO \\(E\\) DRIVEWAY CONCRETE) Tj ET\n"
        "BT /F1 10 Tf 0 -1 1 0 288 500 Tm (375 SQF) Tj ET\n"
    )
    pdf = build_pdf([{"content": _text(72, 700, "GENERAL NOTES")}, {"content": content, "rotate": 270}])
    (page,) = extract_quantity_notes(pdf)
    assert page["page"] == 2
    (note,) = page["notes"]
    assert (note["description"], note["quantity"], note["unit"]) == ("DEMO (E) DRIVEWAY CONCRETE", 375.0, "ft2")


def test_label_stacked_over_two_lines() -> None:
    notes = notes_from_words(1, _words((100, 87, "DEMO (E) DRIVEWAY"), (100, 100, "CONCRETE"), (100, 113, "375 SQF")))
    assert [n.description for n in notes] == ["DEMO (E) DRIVEWAY CONCRETE"]
