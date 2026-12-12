"""The PDF section summary shows a sub-chapter under its chapter, and keeps every character."""

from __future__ import annotations

import io
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pypdf

from app.modules.boq.pdf_export import _build_styles, _section_summary_table, generate_boq_pdf, section_depths

LONG = "Стена из кирпича, Größe über 30 cm, Excavación año " + "очень длинный текст " * 40 + "ENDMARK"


def _section(ordinal: str, description: str, subtotal: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(), ordinal=ordinal, description=description, positions=[], subtotal=Decimal(subtotal)
    )


def _position(ordinal: str, description: str, unit: str, total: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        ordinal=ordinal,
        description=description,
        unit=unit,
        quantity=Decimal("10"),
        unit_rate=Decimal(total) / 10,
        total=Decimal(total),
        metadata={},
    )


def test_depth_follows_the_dotted_ordinals() -> None:
    sections = [
        _section("01", "A", "5"),
        _section("01.01", "B", "2"),
        _section("01.01.01", "C", "1"),
        _section("02", "D", "1"),
    ]

    assert [section_depths(sections)[id(s)] for s in sections] == [0, 1, 2, 0]


def test_a_sub_chapter_is_indented_in_the_summary() -> None:
    sections = [_section("01", "Parent", "300"), _section("01.01", "Child", "200")]
    bill = SimpleNamespace(sections=sections, positions=[])
    labels = {"section": "S", "description": "D", "items": "I", "subtotal": "Sub:", "other_positions": "O"}

    table = _section_summary_table(bill, "EUR", _build_styles(), labels, 400)
    parent_cell, child_cell = table._cellvalues[1][1], table._cellvalues[2][1]

    assert parent_cell.style.leftIndent == 0
    assert child_cell.style.leftIndent > 0


def test_long_mixed_script_text_is_printed_whole() -> None:
    parent = _section("01", "Parent", "300")
    parent.positions = [_position("01.001", LONG, "m3", "100")]
    child = _section("01.01", "Child", "200")
    child.positions = [_position("01.01.001", "Nested", "ft2", "200")]
    bill = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        name="B",
        description="",
        status="draft",
        sections=[parent, child],
        positions=[],
        direct_cost=Decimal("300"),
        markups=[],
        net_total=Decimal("300"),
        grand_total=Decimal("300"),
    )

    pdf = generate_boq_pdf(bill, "Proj", "EUR", "me", measurement_system="imperial", locale="de")
    text = "".join(page.extract_text() for page in pypdf.PdfReader(io.BytesIO(pdf)).pages)
    flat = "".join(text.split())

    assert "ENDMARK" in flat
    assert "Größe" in text and "Стена" in text and "año" in text
    assert "300,00EUR" in flat


def test_a_sub_chapter_header_is_indented_in_the_positions_table() -> None:
    from app.modules.boq.pdf_export import _build_boq_table

    parent, child = _section("01", "Parent", "300"), _section("01.01", "Child", "200")
    bill = SimpleNamespace(
        sections=[parent, child],
        positions=[],
        markups=[],
        direct_cost=Decimal("300"),
        net_total=Decimal("300"),
        grand_total=Decimal("300"),
    )

    table = _build_boq_table(bill, "EUR", _build_styles(), country_code="IE", base_currency="EUR", fx_rates={})[0]
    headers = {
        row[0].text: row[0] for row in table._cellvalues if hasattr(row[0], "style") and row[0].text in ("01", "01.01")
    }

    assert headers["01"].style.leftIndent == 0
    assert headers["01.01"].style.leftIndent > 0
