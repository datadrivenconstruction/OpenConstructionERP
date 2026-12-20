"""A CSV exported from a bill reads back with the same texts, units and numbers."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace as NS

from app.modules.boq.importers.excel import ExcelImporter
from app.modules.boq.router import _render_boq_csv


def _pos(ordinal: str, description: str, unit: str, qty: str, rate: str) -> NS:
    return NS(
        ordinal=ordinal,
        description=description,
        unit=unit,
        quantity=qty,
        unit_rate=rate,
        total=Decimal(qty) * Decimal(rate),
        classification={},
        metadata={},
        cad_element_ids=[],
        source="",
        confidence=None,
        wbs_code="",
    )


def _structured() -> NS:
    sections = [
        NS(
            ordinal="01",
            description="Erdarbeiten Größe",
            positions=[
                _pos("01.001", "- Bodenklasse 3, Aushub Bäume", "m³", "12.5", "7.25"),
                _pos("01.002", "+ Zuschlag Ñandú", "ft²", "100.123456", "1.5"),
                _pos("01.003", "=Sonderposition", "m", "1", "2"),
            ],
        ),
        NS(ordinal="01.01", description="Unterkapitel", positions=[_pos("01.01.001", "@Titel", "kg", "3", "4")]),
    ]
    return NS(sections=sections, positions=[], direct_cost=Decimal("1"), markups=[], grand_total=Decimal("1"))


def test_the_export_starts_with_a_byte_order_mark() -> None:
    from app.modules.boq.router import _build_csv_export

    class _Service:
        async def get_boq_structured_for_export(self, boq_id, embed):  # noqa: ANN001, ANN201
            structured = _structured()
            structured.name = "Bill"
            structured.project_id = None
            return structured

        async def get_export_fx(self, boq_id):  # noqa: ANN001, ANN201
            return "EUR", {}

    built = asyncio.run(_build_csv_export(_Service(), None, None))  # type: ignore[arg-type]
    assert built.content.startswith(b"\xef\xbb\xbf")
    assert "Größe".encode() in built.content


def test_texts_that_start_like_a_formula_come_back_unchanged() -> None:
    raw = _render_boq_csv(_structured(), "EUR", {}).encode("utf-8-sig")
    imported = asyncio.run(ExcelImporter.parse(raw))
    by_ordinal = {p.ordinal: p for p in imported.positions}

    assert by_ordinal["01.001"].description == "- Bodenklasse 3, Aushub Bäume"
    assert by_ordinal["01.002"].description == "+ Zuschlag Ñandú"
    assert by_ordinal["01.003"].description == "=Sonderposition"
    assert by_ordinal["01.01.001"].description == "@Titel"
    assert by_ordinal["01.001"].unit == "m³"
    assert by_ordinal["01.002"].unit == "ft²"
    assert by_ordinal["01.002"].quantity == 100.123456
    assert by_ordinal["01"].description == "Erdarbeiten Größe"


def test_a_text_that_just_starts_with_an_apostrophe_is_kept() -> None:
    raw = b"Pos.,Description,Unit,Quantity,Unit Rate\n1,'Hand' work,m,1,1\n"
    imported = asyncio.run(ExcelImporter.parse(raw))
    assert imported.positions[0].description == "'Hand' work"


def test_the_markup_lines_fx_appendix_and_footer_do_not_come_back_as_sections() -> None:
    structured = _structured()
    structured.markups = [NS(name="Overhead 10%", amount=Decimal("27.98")), NS(name="VAT 19%", amount=Decimal("58.48"))]
    raw = _render_boq_csv(structured, "EUR", {"USD": "0.92"}).encode("utf-8-sig")
    imported = asyncio.run(ExcelImporter.parse(raw))

    assert [(p.ordinal, p.is_section) for p in imported.positions] == [
        ("01", True),
        ("01.001", False),
        ("01.002", False),
        ("01.003", False),
        ("01.01", True),
        ("01.01.001", False),
    ]


def test_a_heading_without_ordinal_before_the_direct_cost_line_stays_a_section() -> None:
    raw = b"Pos.,Description,Unit,Quantity,Unit Rate\n,Earthworks,,,\n1,Excavation,m3,10,7.25\n"
    imported = asyncio.run(ExcelImporter.parse(raw))
    assert [(p.description, p.is_section) for p in imported.positions] == [("Earthworks", True), ("Excavation", False)]

def test_split_material_and_labour_rates_add_up_without_float_noise() -> None:
    raw = b"Pos.,Description,Unit,Quantity,Material rate,Labour rate\n1,Plaster,m2,100,12.10,7.20\n"
    line = asyncio.run(ExcelImporter.parse(raw)).positions[0]
    # 12.10 + 7.20 in float is 19.299999999999997, which a CSV export then wrote out as such.
    assert repr(line.unit_rate) == "19.3"

