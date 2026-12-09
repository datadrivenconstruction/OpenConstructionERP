"""Table import: reading CSV/XLSX, header and column detection, row parsing."""

from __future__ import annotations

import io
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.modules.takeoff import table_import as ti

D = Decimal


def _csv(text: str, name: str = "report.csv") -> ti.SheetTable:
    return ti.read_tables(name, text.encode("utf-8"))[0]


def _auto(sheet: ti.SheetTable, **over) -> tuple[ti.ImportMapping, ti.ParseResult]:
    hdr = ti.detect_header_row(sheet.rows)
    cols = ti.suggest_columns(sheet, hdr)
    mapping = ti.ImportMapping(header_row=hdr, columns={c.index: c.role for c in cols if c.role != "ignore"})
    for k, v in over.items():
        setattr(mapping, k, v)
    return mapping, ti.parse_rows(sheet, mapping)


def test_metric_report_with_preamble_and_totals() -> None:
    sheet = _csv(
        "Project X markup report\n"
        "Exported 2026-01-01\n"
        "\n"
        "Subject,Type,Page,Length (m),Area (m2),Count,Comment\n"
        "Walls,Polyline,1,12.5,,,north\n"
        "Slab,Polygon,1,,45.25,,\n"
        "Doors,Count,2,,,8,\n"
        "Total,,,12.5,45.25,8,\n"
    )
    mapping, res = _auto(sheet)
    assert mapping.header_row == 4
    roles = set(mapping.columns.values())
    assert {"condition", "type", "page", "length", "area", "count", "label"} <= roles
    ok = [r for r in res.rows if r.status in ("ok", "warning")]
    assert [(r.type, r.value, r.condition, r.page) for r in ok] == [
        ("distance", D("12.5"), "Walls", 1),
        ("area", D("45.25"), "Slab", 1),
        ("count", D("8"), "Doors", 2),
    ]
    assert any(i.code == "total_row" for r in res.rows for i in r.issues)  # the total is not imported
    assert res.stats["totals"] == {"length": "12.5", "area": "45.25", "volume": "0", "count": "8"}


def test_european_decimals_and_units_in_cells() -> None:
    sheet = _csv("Name;Quantity\nFloor;1 234,50 m2\nBeams;12,75 m\nFill;3,5 m3\nSockets;24 Stk\n")
    _mapping, res = _auto(sheet)
    got = {r.condition or r.label: (r.type, r.value) for r in res.rows}
    assert got["Floor"] == ("area", D("1234.50"))
    assert got["Beams"] == ("distance", D("12.75"))
    assert got["Fill"] == ("volume", D("3.5"))
    assert got["Sockets"] == ("count", D("24"))


def test_feet_inches_column_converted_to_metres() -> None:
    sheet = _csv('Class,Length\nCurb,"125\' 6 1/2"""\nWall,"10\'-0"""\n')
    _m, res = _auto(sheet)
    vals = [r.value for r in res.rows]
    assert vals[0] == D("1506.5") * D("0.0254")
    assert vals[1] == D("120") * D("0.0254")
    assert all(r.source_unit == "ft" for r in res.rows)


def test_header_unit_and_default_unit_are_flagged_correctly() -> None:
    sheet = _csv("Condition,Area (sf)\nRoof,1000\nDeck,250.5\n")
    _m, res = _auto(sheet)
    assert res.rows[0].value == D("1000") * D("0.3048") ** 2
    assert res.rows[0].unit_assumed is False  # the header said sf
    # no unit anywhere: the wizard default applies and is flagged
    sheet = _csv("Condition,Area\nRoof,1000\n")
    m = ti.ImportMapping(header_row=1, columns={0: "condition", 1: "area"}, default_units={"area": "sf"})
    res = ti.parse_rows(sheet, m)
    assert res.rows[0].unit_assumed is True
    assert res.rows[0].status == "warning"
    assert res.rows[0].value == D("1000") * D("0.3048") ** 2


def test_ambiguous_thousands_is_reported_and_overridable() -> None:
    sheet = _csv("Condition,Quantity (m)\nA,1.234\nB,5.678\n")
    mapping, res = _auto(sheet)
    assert res.stats["ambiguous_columns"], "1.234 / 5.678 alone cannot decide the convention"
    assert res.rows[0].value == D("1.234")
    mapping.decimal_style = "comma"
    res2 = ti.parse_rows(sheet, mapping)
    assert res2.rows[0].value == D("1234")
    assert not res2.stats["ambiguous_columns"]


def test_bad_rows_are_reported_not_dropped_silently() -> None:
    sheet = _csv(
        "Condition,Quantity,Unit\nOK,5,m\nBad,abc,m\nUnknown,5,parsecs\nNeg,-3,m2\nZero,0,m\nFrac,2.5,pcs\nNoUnit,7,\n"
    )
    _m, res = _auto(sheet)
    by = {r.condition: r for r in res.rows}
    assert by["OK"].status == "ok"
    assert by["Bad"].status == "error" and by["Bad"].issues[0].code == "bad_number"
    assert by["Unknown"].status == "error" and by["Unknown"].issues[0].code == "unit_unknown"
    assert by["Neg"].status == "error" and by["Neg"].issues[0].code == "negative_value"
    assert by["Zero"].status == "skipped"
    assert by["Frac"].status == "error" and by["Frac"].issues[0].code == "count_fraction"
    assert by["NoUnit"].status == "error" and by["NoUnit"].issues[0].code == "unit_missing"


def test_negative_area_becomes_deduction_when_asked() -> None:
    sheet = _csv("Condition,Area (m2)\nWall,100\nDoor,-2\n")
    mapping, _ = _auto(sheet)
    mapping.negative_as_deduction = True
    res = ti.parse_rows(sheet, mapping)
    assert [r.is_deduction for r in res.rows] == [False, True]
    assert res.rows[1].value == D("2")
    assert res.stats["totals"]["area"] == "98"  # net of the opening


def test_unit_dimension_mismatch_and_type_conflict() -> None:
    sheet = _csv("Condition,Length,Area\nX,5 m2,\n")
    m = ti.ImportMapping(header_row=1, columns={0: "condition", 1: "length"})
    res = ti.parse_rows(sheet, m)
    assert res.rows[0].status == "error" and res.rows[0].issues[0].code == "unit_dim_mismatch"
    sheet = _csv("Condition,Type,Quantity\nX,Polygon,5 m\n")
    m = ti.ImportMapping(header_row=1, columns={0: "condition", 1: "type", 2: "quantity"})
    assert ti.parse_rows(sheet, m).rows[0].issues[0].code == "type_unit_mismatch"


def test_fill_down_condition_and_floor() -> None:
    sheet = _csv("Condition,Level,Area (m2)\nSlab,L1,10\n,,20\n,L2,30\nWalls,,5\n")
    mapping, res = _auto(sheet)
    assert [(r.condition, r.floor) for r in res.rows] == [
        ("Slab", "L1"),
        ("Slab", "L1"),
        ("Slab", "L2"),
        ("Walls", "L2"),
    ]
    mapping.fill_down = False
    res = ti.parse_rows(sheet, mapping)
    assert res.rows[1].condition == "" and any(i.code == "no_condition" for i in res.rows[1].issues)


def test_area_with_length_column_keeps_perimeter() -> None:
    sheet = _csv("Subject,Area (m2),Length (m)\nRoom,20,18\n")
    _m, res = _auto(sheet)
    r = res.rows[0]
    assert r.type == "area" and r.value == D("20") and r.perimeter == D("18")


def test_xlsx_numbers_and_number_format_unit(tmp_path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Takeoff"
    ws.append(["Condition", "Qty"])
    ws.append(["Roof", 120.5])
    ws.append(["Gutter", 80])
    ws["B2"].number_format = '0.00 "m²"'
    ws["B3"].number_format = '0.00 "m"'
    ws2 = wb.create_sheet("Cover")
    ws2.append(["notes"])
    buf = io.BytesIO()
    wb.save(buf)
    tables = ti.read_tables("r.xlsx", buf.getvalue())
    assert {t.name for t in tables} == {"Takeoff", "Cover"}
    sheet = next(t for t in tables if t.name == "Takeoff")
    assert sheet.format_units  # a unit is carried by the cell format
    m = ti.ImportMapping(header_row=1, columns={0: "condition", 1: "quantity"})
    res = ti.parse_rows(sheet, m)
    assert res.rows[0].value == D("120.5")


def test_unsupported_and_corrupt_files() -> None:
    with pytest.raises(ti.ImportFileError) as e:
        ti.read_tables("x.xlsx", b"not a zip")
    assert e.value.code == "bad_xlsx"
    with pytest.raises(ti.ImportFileError) as e:
        ti.read_tables("x.pdf", b"%PDF-1.4")
    assert e.value.code == "unsupported_format"
    with pytest.raises(ti.ImportFileError) as e:
        ti.read_tables("x.csv", b"")
    assert e.value.code == "empty_file"
    with pytest.raises(ti.ImportFileError) as e:
        ti.read_tables("old.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 20)
    assert e.value.code == "legacy_xls"
    with pytest.raises(ti.ImportFileError) as e:
        ti.read_tables("big.csv", b"a" * (ti.MAX_FILE_BYTES + 1))
    assert e.value.code == "file_too_large"


def test_encodings_and_delimiters() -> None:
    cyr = "Раздел;Площадь (м2)\nПерегородки;12,5\n".encode("cp1251")
    sheet = ti.read_tables("r.csv", cyr)[0]
    assert sheet.rows[0][0] == "Раздел"
    mapping, res = _auto(sheet)
    assert res.rows[0].value == D("12.5") and res.rows[0].condition == "Перегородки"
    bom = "\ufeffName\tQty (m)\nWall\t3\n".encode("utf-8")
    assert ti.read_tables("r.tsv", bom)[0].rows[0] == ["Name", "Qty (m)"]
    u16 = "Name,Qty (m)\nWall,3\n".encode("utf-16")
    assert ti.read_tables("r.csv", u16)[0].rows[1] == ["Wall", "3"]


def test_digest_changes_with_mapping_and_rows() -> None:
    sheet = _csv("Condition,Area (m2)\nA,1\n")
    m, res = _auto(sheet)
    d1 = res.digest(m, "f" * 64)
    assert d1 == res.digest(m, "f" * 64)
    m2 = ti.ImportMapping.from_dict({**m.to_dict(), "negative_as_deduction": True})
    assert res.digest(m2, "f" * 64) != d1


def test_huge_sheet_parses_fast() -> None:
    lines = ["Condition,Area (m2),Page"] + [f"Room {i % 40},{i}.5,{i % 30 + 1}" for i in range(50_000)]
    sheet = _csv("\n".join(lines))
    _m, res = _auto(sheet)
    assert res.stats["importable"] == 50_000
