"""An exported bill read into another bill keeps resources, breakdowns and classification."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace as NS

from app.modules.boq.importers.excel import ExcelImporter
from app.modules.boq.router import _render_boq_csv

_META = {
    "currency": "EUR",
    "resources": [
        {"name": "Bagger 20t", "type": "equipment", "unit": "h", "quantity": 0.5, "unit_rate": 95.0},
        {"name": "Baggerführer", "type": "labor", "unit": "h", "quantity": 0.5, "unit_rate": 41.5},
    ],
    "quantity_breakdown": [{"label": "Achse A", "value": 4.5}, {"label": "Achse B", "value": 8}],
}


def _structured() -> NS:
    pos = NS(
        ordinal="01.001",
        description="Aushub",
        unit="m³",
        quantity="12.5",
        unit_rate="7.25",
        total=Decimal("90.625"),
        classification={"din276": "311", "code": "311"},
        metadata=_META,
        cad_element_ids=[],
        source="",
        confidence=None,
        wbs_code="",
    )
    section = NS(ordinal="01", description="Erdarbeiten", positions=[pos])
    return NS(sections=[section], positions=[], direct_cost=Decimal("1"), markups=[], grand_total=Decimal("1"))


def _import(raw: bytes):  # noqa: ANN202
    return asyncio.run(ExcelImporter.parse(raw))


def test_resources_and_breakdown_survive_export_then_import() -> None:
    imported = _import(_render_boq_csv(_structured(), "EUR", {}).encode("utf-8-sig"))
    line = next(p for p in imported.positions if p.ordinal == "01.001")

    assert line.metadata["resources"] == _META["resources"]
    assert line.metadata["quantity_breakdown"] == _META["quantity_breakdown"]
    assert line.metadata["currency"] == "EUR"
    assert line.classification["din276"] == "311"
    assert "import_row_index" in line.metadata


def test_a_broken_metadata_cell_is_reported_and_the_line_still_imports() -> None:
    raw = b"Pos.,Description,Unit,Quantity,Unit Rate,Metadata JSON\n1,Wall,m2,2,3,{not json\n2,Slab,m2,1,1,[1]\n"
    imported = _import(raw)

    assert [p.description for p in imported.positions] == ["Wall", "Slab"]
    assert "resources" not in imported.positions[0].metadata
    assert sum("Metadata JSON" in str(w.get("message")) for w in imported.warnings) == 2


def test_source_confidence_wbs_and_cad_ids_come_back() -> None:
    structured = _structured()
    line = structured.sections[0].positions[0]
    line.source, line.confidence, line.wbs_code = "ai_takeoff", 0.82, "WBS-1.2"
    line.cad_element_ids = ["guid-a", "guid-b"]
    imported = _import(_render_boq_csv(structured, "EUR", {}).encode("utf-8-sig"))
    got = next(p for p in imported.positions if p.ordinal == "01.001")

    assert (got.source, got.confidence) == ("ai_takeoff", 0.82)
    assert got.cad_element_ids == ["guid-a", "guid-b"]
    assert got.metadata["wbs_code"] == "WBS-1.2"


def test_a_foreign_source_column_is_not_taken_for_ours() -> None:
    raw = b"Pos.,Description,Unit,Quantity,Unit Rate,Source,Confidence\n1,Wall,m2,2,3,DIN 276 table,high\n"
    got = _import(raw).positions[0]

    assert got.source == "excel_import" and got.confidence is None
    assert any("Confidence" in str(w.get("message")) for w in _import(raw).warnings)


def test_every_exported_source_is_one_the_position_schema_accepts() -> None:
    from app.modules.boq.importers.excel import EXPORTED_SOURCES
    from app.modules.boq.schemas import PositionCreate

    for value in EXPORTED_SOURCES:
        PositionCreate(
            boq_id="00000000-0000-0000-0000-000000000001",
            ordinal="1",
            description="x",
            unit="m",
            quantity=1,
            source=value,
        )
