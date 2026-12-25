"""The offer PDF keeps numbers whole, headings with their lines and prints percentages plainly."""

from __future__ import annotations

import io

from pypdf import PdfReader

from app.modules.offers import pdf as offer_pdf
from app.modules.offers import pricing


def _item(ordinal: str, description: str, section: str = "") -> dict:
    return {
        "kind": "item",
        "ordinal": ordinal,
        "description": description,
        "unit": "m2",
        "quantity": "2",
        "unit_rate": "5",
        "role": "base",
        "section": section,
    }


def _data(items: list[dict], *, locale: str = "en", instalments: list[dict] | None = None) -> dict:
    composed = pricing.compose(items, currency="EUR", instalments=instalments or [])
    return {
        "lines": composed["lines"],
        "totals": composed["totals"],
        "schedule": composed["schedule"],
        "locale": locale,
        "customer": {"name": "A"},
        "currency": "EUR",
        "texts": {},
        "pack": {},
        "number": "7",
        "revision": "A",
        "options": {},
    }


def _pages(data: dict) -> list[str]:
    content, _ = offer_pdf.render_offer(data)
    return [page.extract_text() for page in PdfReader(io.BytesIO(content)).pages]


def test_a_long_position_number_stays_on_one_line() -> None:
    text = "\n".join(_pages(_data([_item("01.01.0010", "Flagstone")])))
    assert "01.01.0010" in text


def test_a_section_heading_never_ends_a_page() -> None:
    for filler in range(20, 56):
        items = [_item(str(i), f"Filler {i}") for i in range(filler)]
        items += [
            {"kind": "section", "ordinal": "9", "description": "Roofing works", "level": 0},
            _item("9.1", "Zinc flashing", "9"),
        ]
        for page in _pages(_data(items)):
            assert ("Roofing works" in page.split("Subtotal")[0]) <= ("Zinc flashing" in page), filler


def test_schedule_percentages_have_no_trailing_zeros() -> None:
    rows = [
        {"code": "1", "name": "Deposit", "kind": "deposit", "percent": "30.0000", "due": {"type": "signing"}},
        {"code": "2", "name": "Final", "kind": "final", "percent": "70.0000", "due": {"type": "acceptance"}},
    ]
    text = "\n".join(_pages(_data([_item("1", "Flagstone")], locale="fr", instalments=rows)))
    assert "30,0000" not in text and "70,0000" not in text
    # A renderer may give a table row as one line or one line per cell.
    words = text.split()
    assert "30" in words and "70" in words
