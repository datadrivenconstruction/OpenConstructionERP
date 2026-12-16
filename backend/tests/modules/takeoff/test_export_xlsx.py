"""XLSX export: structure, figures, units never mixed, provenance, injection safety."""

from __future__ import annotations

import io

from openpyxl import load_workbook

from app.modules.takeoff.export_xlsx import SHEETS, UNASSIGNED, build_workbook
from tests.modules.takeoff._export_fixtures import make, rect


def _wb(ms, **kw):
    return load_workbook(
        io.BytesIO(build_workbook(ms, project_name="Tower A", scope="all sheets", generated_by="qa", **kw))
    )


def _rows(ws):
    return [list(r) for r in ws.iter_rows(values_only=True)]


def _sample():
    return [
        make(
            "area",
            group="Slab",
            value=100.0,
            points=rect(0, 0, 10, 10),
            meta={"floor": "L1", "room": "Hall", "wastage_pct": 10},
            linked="p1",
        ),
        make(
            "area",
            group="Slab",
            value=5.0,
            points=rect(0, 0, 5, 5),
            deduction=True,
            meta={"floor": "L1", "room": "Hall"},
        ),
        make(
            "area", group="Slab", value=40.0, points=rect(0, 0, 5, 5), meta={"floor": "L2"}, page=2, annotation="Office"
        ),
        make("distance", group="Walls", value=30.0, points=[(0, 0), (9, 0)], meta={"floor": "L1", "room": "Hall"}),
        make("count", group="Doors", value=4, count=4, points=[(1, 1)], meta={"floor": "L1", "room": "Hall"}),
        make("text", group="Notes", value=None, points=[(1, 1)]),
        make(
            "area",
            group="Imported",
            value=12.0,
            source="table_import",
            meta={"measured_outside": True, "import": {"file_name": "r.csv", "row": 7, "source_text": "12 m2"}},
        ),
    ]


def test_sheets_and_headers() -> None:
    wb = _wb(_sample(), boq_positions={"p1": {"ordinal": "01.01", "description": "Concrete slab", "unit": "m2"}})
    assert tuple(wb.sheetnames) == SHEETS
    assert [c.value for c in wb["Summary"][10]][:6] == ["Condition", "Type", "Unit", "Measured", "Deductions", "Net"]
    assert wb["Summary"]["A1"].value == "Tower A"
    for ws in wb.worksheets:
        assert ws.freeze_panes is not None


def test_summary_net_is_gross_minus_deductions_per_unit() -> None:
    ws = _wb(_sample())["Summary"]
    rows = {(r[0], r[1], r[2]): r for r in _rows(ws)[10:] if r[0] and r[1]}
    slab = rows[("Slab", "area", "m²")]
    assert (slab[3], slab[4], slab[5], slab[6]) == (150.0, 5.0, 145.0, 3)  # 100 m2 with 10 % wastage counts as 110
    assert rows[("Walls", "distance", "m")][5] == 30.0
    assert rows[("Doors", "count", "pcs")][5] == 4.0
    totals = {r[2]: r[5] for r in _rows(ws) if r[0] == "Net total"}
    assert totals == {"m²": 157.0, "m": 30.0, "pcs": 4.0}  # 145 + 12 imported; units never summed together
    assert not any(r[0] == "Notes" for r in _rows(ws))  # annotations are not quantities


def test_wastage_and_link_flow_into_materials() -> None:
    wb = _wb(_sample(), boq_positions={"p1": {"ordinal": "01.01", "description": "Concrete slab", "unit": "m2"}})
    rows = {(r[0], r[1]): r for r in _rows(wb["Materials"])[1:]}
    slab = rows[("Slab", "m²")]
    assert slab[4] == "varies" or slab[4] in (0.0, 10.0)
    assert slab[7] == "01.01" and slab[8].startswith("Concrete")
    # order quantity: 100*1.1 + 40 - 5 deduction
    assert slab[6] == 145.0


def test_floor_room_pivot_and_unassigned_bucket() -> None:
    ws = _wb(_sample())["Floor x Room"]
    header = [c.value for c in ws[1]]
    assert header[:2] == ["Floor", "Room"] and "Slab (m²)" in header and "Doors (pcs)" in header
    by = {(r[0], r[1]): dict(zip(header, r, strict=False)) for r in _rows(ws)[1:] if r[0]}
    assert by[("L1", "Hall")]["Slab (m²)"] == 105.0  # 100 + 10 % wastage - 5
    assert by[("L1", "Hall")]["Walls (m)"] == 30.0
    assert by[("L2", "Office")]["Slab (m²)"] == 40.0  # room falls back to the area's annotation
    assert by[(UNASSIGNED, UNASSIGNED)]["Imported (m²)"] == 12.0


def test_by_sheet_has_drawing_provenance() -> None:
    ws = _wb(_sample())["By sheet"]
    rows = _rows(ws)[1:]
    assert any(r[0] == "A-101.pdf" and r[1] == 2 and r[2] == "A-101" and r[4] == "B" for r in rows)


def test_audit_trail_lists_every_row_with_provenance() -> None:
    ms = _sample()
    ws = _wb(ms)["Audit trail"]
    rows = _rows(ws)
    header = rows[0]
    assert len(rows) - 1 == len(ms)  # annotations included: it is the full record
    idx = {h: i for i, h in enumerate(header)}
    imp = next(r for r in rows[1:] if r[idx["Source"]] == "table_import")
    assert imp[idx["Measured outside"]] == "yes" and imp[idx["Import file"]] == "r.csv" and imp[idx["Import row"]] == 7
    manual = rows[1]
    assert manual[idx["Scale source"]] == "manual_calibration" and manual[idx["Created by"]] == "u1"
    assert manual[idx["ID"]] == ms[0].id


def test_formula_injection_is_neutralised() -> None:
    ms = [make("area", group='=HYPERLINK("http://x")', value=1.0, points=rect(0, 0, 1, 1), annotation="+cmd|calc")]
    wb = _wb(ms)
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            for v in row:
                if isinstance(v, str):
                    assert not v.startswith(("=", "+", "@")), v


def test_empty_export_still_valid() -> None:
    wb = _wb([])
    assert tuple(wb.sheetnames) == SHEETS


def test_many_conditions_overflow_to_detail_sheet() -> None:
    ms = [
        make("area", group=f"G{i:02d}", value=1.0, points=rect(0, 0, 1, 1), meta={"floor": "L1", "room": "R"})
        for i in range(55)
    ]
    wb = _wb(ms)
    assert len([c for c in wb["Floor x Room"][1] if c.value]) == 2 + 40
    assert len(_rows(wb["Floor x Room detail"])) == 56
