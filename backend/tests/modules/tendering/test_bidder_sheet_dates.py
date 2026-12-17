"""Dates in the bill for bidders follow the project's country and read back from a re-saved sheet."""

from __future__ import annotations

import io
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from app.core.regional_format import parse_sheet_date
from app.modules.tendering.workbooks import BidderLine, render_bidder_xlsx
from app.modules.tendering.xlsx_import import parse_bidder_xlsx

_NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


def _render(country: str | None) -> bytes:
    lines = [BidderLine(False, "01", "Dig", "m3", Decimal("10"), str(uuid4()))]
    return render_bidder_xlsx(
        lines,
        project_name="P",
        package_name="Pkg",
        currency="USD",
        deadline="2026-12-31",
        locale="en",
        exported_at=_NOW,
        country_code=country,
    )


def _bid_date_cell(ws):
    row = next(r for r in range(1, 15) if ws.cell(row=r, column=1).value == "Date")
    return ws.cell(row=row, column=2)


def _header_text(data: bytes) -> str:
    ws = load_workbook(io.BytesIO(data)).active
    return " ".join(str(c.value) for row in ws.iter_rows(max_row=ws.max_row) for c in row if c.value)


@pytest.mark.parametrize(
    ("country", "fmt", "today", "due"),
    [
        ("US", "mm/dd/yyyy", "12/17/2026", "12/31/2026"),
        ("DE", "dd.mm.yyyy", "17.12.2026", "31.12.2026"),
        (None, "yyyy-mm-dd", "2026-12-17", "2026-12-31"),
    ],
)
def test_export_dates_follow_the_project_country(country, fmt, today, due):
    data = _render(country)
    ws = load_workbook(io.BytesIO(data)).active
    assert _bid_date_cell(ws).number_format == fmt
    text = _header_text(data)
    assert today in text
    assert due in text


def test_bid_date_round_trips_through_a_filled_sheet():
    wb = load_workbook(io.BytesIO(_render("US")))
    ws = wb.active
    _bid_date_cell(ws).value = date(2026, 12, 17)
    out = io.BytesIO()
    wb.save(out)
    assert parse_bidder_xlsx(out.getvalue(), "US").bid_date == date(2026, 12, 17)


@pytest.mark.parametrize(
    ("raw", "country", "expected"),
    [
        ("12/17/2026", "DE", date(2026, 12, 17)),
        ("17.12.2026", "US", date(2026, 12, 17)),
        ("2026-12-17", None, date(2026, 12, 17)),
        ("2026-12-17T00:00:00", None, date(2026, 12, 17)),
        ("03/04/2026", "US", date(2026, 3, 4)),
        ("03/04/2026", "DE", date(2026, 4, 3)),
        (46373, None, date(2026, 12, 17)),
        ("46373", None, date(2026, 12, 17)),
        (datetime(2026, 12, 17, 8, 0), None, date(2026, 12, 17)),
        ("31/02/2026", "DE", None),
        ("soon", "US", None),
        (None, "US", None),
    ],
)
def test_sheet_dates_parse_from_every_spreadsheet_form(raw, country, expected):
    assert parse_sheet_date(raw, country) == expected
