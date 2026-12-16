"""The streaming XLSX reader must read exactly what the full reader reads."""

from __future__ import annotations

import io
from datetime import date, datetime, time

import openpyxl
import pytest

from app.modules.takeoff import table_import as ti
from app.modules.takeoff import xlsx_fast


def _workbook() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["Description", "Qty", "Unit", "When", "Flag", "Area"])
    ws.append(["Wall A", 12.5, "m2", datetime(2026, 3, 4, 10, 30), True, 7])
    ws.append(["  padded  ", -3, None, date(2026, 12, 7), False, 0.1])
    ws.append([])  # a fully empty row keeps its position
    ws.append(["Row after a gap", None, None, None, None, 1e-7])
    ws["H9"] = "far column"
    ws["A10"] = "=SUM(B2:B3)"  # no cached value when written by openpyxl
    ws["B11"] = time(8, 15)
    ws["A12"] = "x" * 40_000  # longer than the cell cap
    ws["C13"] = "ü ½ 日本"
    ws["F2"].number_format = '0.00 "m2"'
    ws["F3"].number_format = '0.00 "m2"'
    ws["B2"].number_format = '#,##0.0 "ft"'
    ws["A200"] = "wide"
    for col in range(1, 130):
        ws.cell(row=14, column=col, value=col)  # beyond the 120 column cap
    hidden = wb.create_sheet("Notes")
    hidden.append(["only", "notes"])
    hidden.sheet_state = "hidden"
    wb.create_sheet("Empty")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _shape(tables: list[ti.SheetTable]) -> list[tuple]:
    return [(t.name, t.rows, t.format_units, t.hidden) for t in tables]


def test_fast_reader_matches_the_full_reader(monkeypatch) -> None:
    data = _workbook()
    fast = ti.read_tables("w.xlsx", data)
    monkeypatch.setattr(xlsx_fast, "available", lambda: False)
    full = ti.read_tables("w.xlsx", data)
    assert _shape(fast) == _shape(full)
    # and the comparison is not vacuous
    assert fast[0].rows[0][:2] == ["Description", "Qty"]
    assert len(fast[0].rows[13]) == ti.MAX_COLS
    assert fast[0].format_units  # the unit literal in the number format was voted
    assert fast[1].hidden is True


def test_fast_path_is_actually_used(monkeypatch) -> None:
    calls = {"n": 0}
    real = xlsx_fast.read_workbook

    def spy(*a, **k):
        calls["n"] += 1
        return real(*a, **k)

    monkeypatch.setattr(xlsx_fast, "read_workbook", spy)
    ti.read_tables("w.xlsx", _workbook())
    assert calls["n"] == 1


def test_unsupported_workbook_falls_back_to_the_full_reader(monkeypatch) -> None:
    def refuse(*a, **k):
        raise xlsx_fast.FastXlsxUnsupported("strict namespace")

    data = _workbook()
    monkeypatch.setattr(xlsx_fast, "read_workbook", refuse)
    fallback = ti.read_tables("w.xlsx", data)
    monkeypatch.undo()
    assert _shape(fallback) == _shape(ti.read_tables("w.xlsx", data))


def test_row_cap_is_enforced_by_the_fast_reader(monkeypatch) -> None:
    monkeypatch.setattr(ti, "MAX_ROWS", 50)
    wb = openpyxl.Workbook()
    for i in range(80):
        wb.active.append([i])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(ti.ImportFileError) as exc:
        ti.read_tables("w.xlsx", buf.getvalue())
    assert exc.value.code == "too_many_rows"


def test_entities_in_shared_strings_are_not_expanded() -> None:
    import zipfile

    src = io.BytesIO(_workbook())
    out = io.BytesIO()
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(out, "w") as zout:
        for item in zin.infolist():
            body = zin.read(item.filename)
            if item.filename == "xl/sharedStrings.xml":
                body = body.replace(
                    b"<sst",
                    b'<!DOCTYPE sst [<!ENTITY secret SYSTEM "file:///etc/hostname">]><sst',
                    1,
                ).replace(b"Wall A", b"&secret;")
            zout.writestr(item, body)
    try:
        tables = ti.read_tables("w.xlsx", out.getvalue())
    except ti.ImportFileError:
        return  # refusing the file is fine
    cells = [c for t in tables for r in t.rows for c in r if isinstance(c, str)]
    assert "file:///etc/hostname" not in cells  # the entity is never fetched into a cell
    assert not any(
        c.strip() == c and c.isidentifier() and c == c.lower() and len(c) > 20 for c in cells if "x" * 5 not in c
    )
