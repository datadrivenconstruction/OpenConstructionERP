"""Prices are written back into the client's own workbook (T05-02)."""

from __future__ import annotations

import io
import uuid

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from app.modules.boq.exporters.source_workbook import fill_source_workbook
from app.modules.boq.models import Position


def _pos(ordinal: str, qty: str, rate: str, total: str, text: str = "Work") -> Position:
    return Position(
        id=uuid.uuid4(),
        boq_id=uuid.uuid4(),
        ordinal=ordinal,
        description=text,
        unit="m2",
        quantity=qty,
        unit_rate=rate,
        total=total,
        sort_order=0,
    )


def _client_workbook() -> bytes:
    wb = Workbook()
    cover = wb.active
    cover.title = "Cover"
    cover["A1"] = "Tender for Mr. Client"
    sheet = wb.create_sheet("Bill")
    sheet.append(["Pos", "Description", "Unit", "Qty", "Unit price", "Total"])
    sheet.append(["01.001", "Screed", "m2", 10, None, None])
    sheet.append(["01.002", "Plaster", "m2", 5, None, "=D3*E3"])
    sheet.append(["09.999", "Not in the bill", "m2", 1, None, None])
    sheet["B2"].font = Font(bold=True, color="FF0000")
    sheet.column_dimensions["B"].width = 42
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_prices_land_in_the_clients_layout():
    bill = [_pos("01.001", "12", "7.5", "90"), _pos("01.002", "5", "3", "15")]
    data, stats = fill_source_workbook(_client_workbook(), bill)
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Cover", "Bill"]
    assert wb["Cover"]["A1"].value == "Tender for Mr. Client"
    bill_sheet = wb["Bill"]
    assert (bill_sheet["D2"].value, bill_sheet["E2"].value, bill_sheet["F2"].value) == (12, 7.5, 90)
    assert bill_sheet["E3"].value == 3
    assert bill_sheet["F3"].value == "=D3*E3"  # the client's own formula survives
    assert bill_sheet["E4"].value is None  # a row the bill does not know stays empty
    assert bill_sheet["B2"].font.bold and bill_sheet.column_dimensions["B"].width == 42
    assert stats["matched"] == 2 and stats["unmatched"] == 0


def test_a_bill_with_no_row_in_the_file_is_refused():
    with pytest.raises(ValueError, match="no_matching_rows"):
        fill_source_workbook(_client_workbook(), [_pos("77.7", "1", "1", "1")])


def test_not_a_workbook_is_refused():
    with pytest.raises(ValueError, match="unreadable_workbook"):
        fill_source_workbook(b"not a workbook", [_pos("01.001", "1", "1", "1")])
