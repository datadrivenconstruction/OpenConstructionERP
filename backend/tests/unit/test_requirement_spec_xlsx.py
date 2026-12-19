# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Requirement specification: reading an Excel source and saying why a row is refused, no database.

The cases are the ones a real specification workbook brings: a letterhead above the table, numbers typed as
numbers, blank lines, rows without a value, a file that is not a workbook at all.
"""

from __future__ import annotations

import io
from datetime import datetime

import pytest
from openpyxl import Workbook

from app.modules.requirement_spec import resolver
from app.modules.requirement_spec.errors import RequirementSpecError
from app.modules.requirement_spec.xlsx_source import MAX_ROWS, cell_text, read_xlsx


def _xlsx(
    rows: list[list[object]], *, sheet: str = "Spec", extra: dict[str, list[list[object]]] | None = None
) -> bytes:
    book = Workbook()
    ws = book.active
    ws.title = sheet
    for row in rows:
        ws.append(row)
    for name, more in (extra or {}).items():
        other = book.create_sheet(name)
        for row in more:
            other.append(row)
    buf = io.BytesIO()
    book.save(buf)
    return buf.getvalue()


HEADER = ["Part", "Property", "Operator", "Value", "Unit"]
COLUMNS = {
    "entity": "Part",
    "attribute": "Property",
    "constraint_type": "Operator",
    "constraint_value": "Value",
    "unit": "Unit",
}


def test_reads_header_rows_and_sheet_row_numbers_skipping_blank_lines():
    content = _xlsx([HEADER, ["Wall", "fire_rating", "min", 90, "min"], [None] * 5, ["Door", "width", "", 0.9, "m"]])
    parsed = read_xlsx(content, known_columns=COLUMNS.values())
    assert parsed.columns == HEADER
    assert parsed.header_row == 1
    assert parsed.rows[0] == {
        "Part": "Wall",
        "Property": "fire_rating",
        "Operator": "min",
        "Value": "90",
        "Unit": "min",
    }
    assert parsed.rows[1]["Value"] == "0.9"
    assert parsed.row_numbers == [2, 4]
    assert len(parsed.source_hash) == 64 and not parsed.truncated


def test_header_under_a_letterhead_is_found_by_the_profile_columns():
    content = _xlsx([["ACME Engineering"], ["Specification 12"], [], HEADER, ["Wall", "fire_rating", "min", 90, ""]])
    parsed = read_xlsx(content, known_columns=COLUMNS.values())
    assert parsed.header_row == 4
    assert parsed.row_numbers == [5]
    assert parsed.rows[0]["Part"] == "Wall"


def test_header_named_like_the_fields_needs_no_profile():
    content = _xlsx([["entity", "attribute", "constraint_value"], ["Wall", "u_value", "0.24"]])
    parsed = read_xlsx(content)
    assert parsed.rows == [{"entity": "Wall", "attribute": "u_value", "constraint_value": "0.24"}]


def test_a_named_sheet_is_read_and_an_unknown_one_is_refused():
    content = _xlsx([["cover"]], extra={"Requirements": [HEADER, ["Slab", "thickness", "min", 200, "mm"]]})
    parsed = read_xlsx(content, known_columns=COLUMNS.values(), sheet="Requirements")
    assert parsed.sheet == "Requirements" and parsed.sheets == ["Spec", "Requirements"]
    assert parsed.rows[0]["Value"] == "200"
    with pytest.raises(RequirementSpecError) as exc:
        read_xlsx(content, sheet="Missing")
    assert (exc.value.code, exc.value.status_code) == ("xlsx_sheet_not_found", 404)


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (b"entity,attribute\nwall,fire", "xlsx_unreadable"),
        (b"PK\x03\x04not really a zip", "xlsx_unreadable"),
    ],
)
def test_a_file_that_is_not_a_workbook_is_refused(content, code):
    with pytest.raises(RequirementSpecError) as exc:
        read_xlsx(content)
    assert exc.value.code == code


def test_an_empty_sheet_and_an_oversized_file_are_refused():
    with pytest.raises(RequirementSpecError) as exc:
        read_xlsx(_xlsx([]))
    assert exc.value.code == "xlsx_empty"
    with pytest.raises(RequirementSpecError) as exc:
        read_xlsx(b"PK\x03\x04" + b"\0" * (10 * 1024 * 1024))
    assert (exc.value.code, exc.value.status_code) == ("xlsx_too_large", 413)


def test_rows_past_the_ingest_limit_are_cut_and_flagged():
    content = _xlsx([["entity", "attribute", "constraint_value"], *[["w", "a", i] for i in range(MAX_ROWS + 3)]])
    parsed = read_xlsx(content)
    assert len(parsed.rows) == MAX_ROWS and parsed.truncated


@pytest.mark.parametrize(
    ("value", "text"),
    [(None, ""), (90.0, "90"), (0.24, "0.24"), (True, "true"), (datetime(2026, 1, 2), "2026-01-02"), (" F90 ", "F90")],
)
def test_cell_text_reads_like_the_csv_export(value, text):
    assert cell_text(value) == text


# ── why a row is refused ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("row", "problems"),
    [
        ({"Part": "Wall", "Property": "fire", "Operator": "min", "Value": "90"}, []),
        ({"Part": "", "Property": "fire", "Value": "90"}, ["entity_missing"]),
        ({"Part": "Wall", "Property": "", "Value": ""}, ["attribute_missing", "value_missing"]),
        ({"Part": "Wall", "Property": "fire", "Operator": "about", "Value": "90"}, ["operator_unknown"]),
        ({"Part": "Wall", "Property": "fire", "Operator": "exists"}, []),
        ({"Part": "W" * 256, "Property": "fire", "Value": "1"}, ["too_long"]),
        ({"Part": "Wall", "Property": "fire", "Value": "x" * 501}, ["too_long"]),
    ],
)
def test_row_problems_name_every_reason_a_row_cannot_become_a_requirement(row, problems):
    assert resolver.row_problems(COLUMNS, {}, row) == problems
    assert (resolver.draft_from_row(COLUMNS, {}, row) is None) == bool(problems)


def test_row_problems_codes_are_the_documented_set_and_defaults_fill_gaps():
    assert set(resolver.ROW_PROBLEMS) == {
        "entity_missing",
        "attribute_missing",
        "operator_unknown",
        "value_missing",
        "too_long",
    }
    assert resolver.row_problems(COLUMNS, {"entity": "Wall"}, {"Property": "fire", "Value": "90"}) == []
