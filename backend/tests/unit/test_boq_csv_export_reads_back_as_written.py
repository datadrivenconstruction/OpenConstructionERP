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

        async def project_for_boq(self, boq_id):  # noqa: ANN001, ANN201
            return None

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


def _markup(name: str, kind: str, pct: str, amount: str, category: str = "overhead") -> NS:
    return NS(
        name=name,
        markup_type=kind,
        percentage=Decimal(pct),
        fixed_amount=Decimal(amount) if kind == "fixed" else Decimal("0"),
        amount=Decimal(amount),
        category=category,
        apply_to="direct_cost",
        is_active=True,
    )


class _MarkupService:
    def __init__(self, existing: list[object]) -> None:
        self.existing = existing
        self.added: list[object] = []

    async def list_markups(self, boq_id: object) -> list[object]:
        return self.existing

    async def add_markup(self, boq_id: object, data: object) -> None:
        self.added.append(data)


def _reimported_markups(existing: list[object]) -> list[object]:
    from app.modules.boq.router import _persist_imported_markups

    structured = _structured()
    structured.markups = [
        _markup("Site overhead 8%", "percentage", "8", "22.38"),
        _markup("Insurance", "fixed", "0", "150.00"),
        _markup("VAT 19%", "percentage", "19", "84.25", category="tax"),
    ]
    raw = _render_boq_csv(structured, "EUR", {"USD": "0.92"}).encode("utf-8-sig")
    imported = asyncio.run(ExcelImporter.parse(raw))
    service = _MarkupService(existing)
    errors: list[dict[str, object]] = []
    asyncio.run(_persist_imported_markups(None, imported, service=service, errors=errors))  # type: ignore[arg-type]
    assert errors == []
    return service.added


def test_a_new_bill_gets_the_exported_markups_back_as_markups() -> None:
    added = _reimported_markups([])
    assert [(m.name, m.markup_type, m.percentage, m.fixed_amount, m.category) for m in added] == [
        ("Site overhead 8%", "percentage", 8.0, Decimal("0"), "overhead"),
        ("Insurance", "fixed", 0.0, Decimal("150"), "overhead"),
        ("VAT 19%", "percentage", 19.0, Decimal("0"), "tax"),
    ]


def test_a_bill_that_has_markups_keeps_them_and_gets_no_second_stack() -> None:
    assert _reimported_markups([object()]) == []


def test_an_older_export_without_definitions_brings_the_amount_back_as_fixed() -> None:
    from app.modules.boq.router import _persist_imported_markups

    raw = (
        b"Pos.,Description,Unit,Quantity,Unit Rate,Total\n"
        b"1,Excavation,m3,10,7.25,72.5\n"
        b",Direct Cost,,,,72.5\n"
        b",  Overhead 10%,,,,7.25\n"
        b",Grand Total,,,,79.75\n"
    )
    imported = asyncio.run(ExcelImporter.parse(raw))
    service = _MarkupService([])
    asyncio.run(_persist_imported_markups(None, imported, service=service, errors=[]))  # type: ignore[arg-type]
    assert [(m.name, m.markup_type, m.fixed_amount) for m in service.added] == [
        ("Overhead 10%", "fixed", Decimal("7.25"))
    ]
