# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Table normalisation, number parsing, workbook round trip and diff of document tables."""

from __future__ import annotations

import io
from decimal import Decimal

import pytest

from app.modules.document_tables.diff import diff_is_empty, diff_tables, summarise
from app.modules.document_tables.readers import read_csv_grid, read_xlsx_grids
from app.modules.document_tables.tables import (
    decide_decimal_mark,
    non_numeric_cells,
    normalise_table,
    number_token,
    parse_cell_number,
)
from app.modules.document_tables.workbook import build_workbook, read_workbook

# ── Numbers ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "mark", "expected"),
    [
        ("1 234,56", ",", Decimal("1234.56")),
        ("1 234,56", ",", Decimal("1234.56")),
        ("1 234,56", None, Decimal("1234.56")),
        ("1,234.56", ".", Decimal("1234.56")),
        ("1.234,56", ",", Decimal("1234.56")),
        ("1.234,56", None, Decimal("1234.56")),
        ("12,5", None, Decimal("12.5")),
        ("1.234", ",", Decimal("1234")),
        ("1.234", ".", Decimal("1.234")),
        ("€ 2.500,00", None, Decimal("2500.00")),
        ("-3,5", None, Decimal("-3.5")),
    ],
)
def test_parse_cell_number(raw: str, mark: str | None, expected: Decimal) -> None:
    assert parse_cell_number(raw, mark) == expected


@pytest.mark.parametrize("raw", ["01.02.003", "12.03.2024", "007", "C30/37", "n/a", "12 m2"])
def test_ordinals_dates_and_text_are_not_numbers(raw: str) -> None:
    assert number_token(raw) is None


def test_ambiguous_column_resolved_by_its_own_cells() -> None:
    # "1.234" alone is ambiguous; "2.345,50" in the same column proves comma decimals.
    assert decide_decimal_mark(["1.234", "2.345,50"]) == ","
    assert decide_decimal_mark(["1,234", "2,345.50"]) == "."
    assert decide_decimal_mark(["1.234"], hint=".") == "."
    assert decide_decimal_mark(["1234"]) is None


# ── Normalise ──────────────────────────────────────────────────────────────

GRID = [
    ["Door schedule", "", "", "", ""],
    ["Pos.", "Description", "Unit", "Qty", "Rate"],
    ["01.01", "Door D1 900x2100", "pcs", "12", "1.250,00"],
    ["01.02", "Door D2 1000x2100", "pcs", "4", "1.480,50"],
    ["", "", "", "", ""],
    ["01.03", "Frame", "m", "1.234", "45,5"],
]


def test_normalise_detects_header_units_and_numbers() -> None:
    table = normalise_table(GRID, index=0, page=1)
    assert table["title"] == "Door schedule"
    assert [c["header"] for c in table["columns"]] == ["Pos.", "Description", "Unit", "Qty", "Rate"]
    kinds = [c["kind"] for c in table["columns"]]
    assert kinds == ["text", "text", "unit", "number", "number"]
    assert table["columns"][4]["decimal_mark"] == ","
    assert len(table["rows"]) == 3
    assert table["rows"][0]["cells"] == ["01.01", "Door D1 900x2100", "pcs", "12", "1250"]
    assert table["rows"][1]["cells"][4] == "1480.5"
    # Ordinals stay text.
    assert table["rows"][2]["cells"][0] == "01.03"


def test_merged_two_level_header_is_combined() -> None:
    grid = [
        ["Item", "Dimensions", "", "Qty"],
        ["", "Width", "Height", ""],
        ["W1", "1200", "1500", "3"],
    ]
    table = normalise_table(grid)
    assert [c["header"] for c in table["columns"]] == ["Item", "Dimensions / Width", "Dimensions / Height", "Qty"]
    assert table["rows"][0]["cells"] == ["W1", "1200", "1500", "3"]


def test_empty_table_and_non_numeric_cells_flagged() -> None:
    assert normalise_table([["", ""], [None, " "]])["warnings"] == ["empty_table"]
    grid = [["Item", "Qty"], ["a", "1"], ["b", "2"], ["c", "3"], ["d", "tbd"]]
    table = normalise_table(grid)
    assert table["columns"][1]["kind"] == "number"
    assert non_numeric_cells(table) == [("r4", "Qty", "tbd")]


def test_csv_semicolon_and_xlsx_merged_cells() -> None:
    rows = read_csv_grid(b"Pos;Text;Menge\n1;Beton;1.234,5\n")
    assert rows[1] == ["1", "Beton", "1.234,5"]

    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Group", "", "Qty"])
    ws.append(["Walls", "W1", 3])
    ws.append(["", "W2", 4])
    ws.merge_cells("A2:A3")
    buf = io.BytesIO()
    wb.save(buf)
    (name, grid), *_ = read_xlsx_grids(buf.getvalue())
    assert grid[2][0] == "Walls"


# ── Workbook round trip and diff ───────────────────────────────────────────


def _table() -> dict:
    return normalise_table(GRID, index=0, page=1)


def test_unedited_round_trip_has_empty_diff() -> None:
    base = _table()
    content = build_workbook([base], set_id="abc", source_name="doors.pdf")
    set_id, tables = read_workbook(content, [base])
    assert set_id == "abc"
    diff = diff_tables(base, tables[0])
    assert diff_is_empty(diff), diff


def _edit(content: bytes, edit) -> bytes:  # noqa: ANN001
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(content))
    edit(wb[wb.sheetnames[0]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _header_row(ws) -> int:  # noqa: ANN001
    for row in ws.iter_rows():
        for cell in row:
            if cell.value == "_row":
                return cell.row
    raise AssertionError("no _row header")


def test_edited_workbook_diff_lists_changes() -> None:
    base = _table()
    content = build_workbook([base], set_id="abc", source_name="doors.pdf")

    def edit(ws) -> None:  # noqa: ANN001
        h = _header_row(ws)
        ws.cell(row=h + 1, column=4, value=14)  # Qty of 01.01: 12 -> 14
        ws.delete_rows(h + 2)  # drop 01.02
        ws.append(["01.04", "Threshold", "m", 6, 12.5, None])

    _, tables = read_workbook(_edit(content, edit), [base])
    diff = diff_tables(base, tables[0])
    assert diff["rows_changed"] == [{"id": "r1", "changes": [{"column": "Qty", "old": "12", "new": "14"}]}]
    assert [r["id"] for r in diff["rows_removed"]] == ["r2"]
    assert diff["rows_added"][0]["cells"]["Description"] == "Threshold"
    totals = summarise([diff])
    assert totals["rows_added"] == 1 and totals["rows_removed"] == 1 and totals["cells_changed"] == 1


def test_diff_without_row_ids_aligns_by_content() -> None:
    base = _table()
    upload = {
        "columns": base["columns"],
        "rows": [
            {"id": "", "cells": base["rows"][0]["cells"]},
            {"id": "", "cells": ["01.02", "Door D2 1000x2100", "pcs", "5", "1480.5"]},
            {"id": "", "cells": base["rows"][2]["cells"]},
        ],
    }
    diff = diff_tables(base, upload)
    assert diff["matched_by"] == "sequence"
    assert diff["unchanged"] == 2
    assert diff["rows_changed"][0]["changes"] == [{"column": "Qty", "old": "4", "new": "5"}]


def test_workbook_neutralises_formulas_and_round_trips() -> None:
    import openpyxl

    base = {
        "index": 0,
        "page": 1,
        "title": "T",
        "columns": [{"key": "c0", "header": "=cmd|' /C calc'!A0", "kind": "text"}],
        "rows": [{"id": "r1", "cells": ['=HYPERLINK("http://evil.example","x")']}],
    }
    content = build_workbook([base], set_id="abc", source_name="doors.pdf", brand=False)
    ws = openpyxl.load_workbook(io.BytesIO(content))["P1 T1"]
    assert all(cell.data_type != "f" for row in ws.iter_rows() for cell in row)
    assert ws["A2"].value == '\'=HYPERLINK("http://evil.example","x")'
    _, tables = read_workbook(content, [base])
    assert tables[0]["columns"][0]["header"] == base["columns"][0]["header"]
    assert tables[0]["rows"][0]["cells"] == base["rows"][0]["cells"]
