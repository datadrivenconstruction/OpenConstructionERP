"""A bill for bidders re-saved by a web spreadsheet (xlsx or csv) still imports and compares."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from openpyxl import load_workbook

from app.modules.tendering.workbooks import BidderLine, render_bidder_xlsx
from app.modules.tendering.xlsx_import import _decimal, check_rows, parse_bidder_xlsx

_IDS = [str(uuid4()) for _ in range(3)]


def _bill() -> bytes:
    lines = [
        BidderLine(True, "01", "Earthworks", "", Decimal("0"), str(uuid4())),
        BidderLine(False, "01.010", "Dig", "m3", Decimal("1234.5"), _IDS[0]),
        BidderLine(False, "01.020", "Backfill", "m3", Decimal("10"), _IDS[1]),
        BidderLine(False, "01.030", "Haul", "t", Decimal("2000"), _IDS[2]),
    ]
    return render_bidder_xlsx(
        lines, project_name="P", package_name="Pkg", currency="USD", deadline="", locale="en", country_code="US"
    )


def _priceable() -> dict:
    qty = {_IDS[0]: "1234.5", _IDS[1]: "10", _IDS[2]: "2000"}
    return {pid: SimpleNamespace(quantity=q, description=pid, ordinal=pid[:4]) for pid, q in qty.items()}


def _sheets_resave(data: bytes, prices: list[object], *, strings: bool = True) -> bytes:
    """What a web spreadsheet writes back: no protection or hidden column, text numbers, extra sheet."""
    wb = load_workbook(io.BytesIO(data))
    ws = wb.active
    ws.protection.sheet = False
    ws.column_dimensions["H"].hidden = False
    ws.data_validations.dataValidation = []
    ws.merged_cells.ranges = set()
    label = {ws.cell(row=r, column=1).value: r for r in range(1, 12)}
    ws.cell(row=label["Bidder"], column=2, value="Acme Ltd")
    ws.cell(row=label["Date"], column=2, value="12/17/2026")
    rows = [r for r in range(5, ws.max_row + 1) if ws.cell(row=r, column=8).value in _IDS]
    for r, price in zip(rows, prices, strict=True):
        ws.cell(row=r, column=5, value=price)
        if strings:
            ws.cell(row=r, column=4, value=f"{ws.cell(row=r, column=4).value:,}")
    wb.create_sheet("Sheet2")
    out = io.BytesIO()
    wb.save(out)
    return _inline_strings(out.getvalue())


def _inline_strings(data: bytes) -> bytes:
    """Rewrite shared strings as inline strings, as some web exports do."""
    src = zipfile.ZipFile(io.BytesIO(data))
    if "xl/sharedStrings.xml" not in src.namelist():
        return data
    sst = src.read("xl/sharedStrings.xml").decode()
    items = [re.sub(r"<[^>]+>", "", m) for m in re.findall(r"<si>(.*?)</si>", sst, re.S)]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in src.namelist():
            body = src.read(name)
            if name.startswith("xl/worksheets/sheet"):
                text = body.decode()
                text = re.sub(
                    r'<c ([^>]*?)t="s"([^>]*)><v>(\d+)</v></c>',
                    lambda m: f'<c {m.group(1)}t="inlineStr"{m.group(2)}><is><t>{items[int(m.group(3))]}</t></is></c>',
                    text,
                )
                body = text.encode()
            if name in ("docProps/core.xml", "docProps/app.xml"):
                continue
            dst.writestr(name, body)
    return out.getvalue()


def _take(data: bytes):
    sheet = parse_bidder_xlsx(data, "US")
    return sheet, check_rows(sheet.rows, _priceable())


def test_plain_numeric_prices_survive_a_web_resave():
    sheet, (checks, prices, _, missing) = _take(_sheets_resave(_bill(), [10.5, 20, 3], strings=False))
    assert sheet.bidder == "Acme Ltd"
    assert str(sheet.bid_date) == "2026-12-17"
    assert prices == {_IDS[0]: Decimal("10.5"), _IDS[1]: Decimal("20"), _IDS[2]: Decimal("3")}
    assert not missing


def test_text_prices_with_symbols_and_separators_are_read():
    sheet, (checks, prices, _, _) = _take(_sheets_resave(_bill(), ["$1,234.50", " USD 20.00 ", "1,000"]))
    assert [c.issues for c in checks] == [[], [], []], checks
    assert prices == {_IDS[0]: Decimal("1234.50"), _IDS[1]: Decimal("20.00"), _IDS[2]: Decimal("1000")}


def test_text_quantities_with_thousand_separators_still_match_the_bill():
    _, (checks, _, _, _) = _take(_sheets_resave(_bill(), [1, 2, 3]))
    assert all("quantity_changed" not in c.issues for c in checks)


def test_extra_leading_empty_sheet_is_skipped():
    wb = load_workbook(io.BytesIO(_sheets_resave(_bill(), [1, 2, 3], strings=False)))
    wb.move_sheet("Sheet2", offset=-1)
    out = io.BytesIO()
    wb.save(out)
    _, (_, prices, _, _) = _take(out.getvalue())
    assert len(prices) == 3


def test_a_sheet_without_dimension_info_is_read_whole():
    data = _sheets_resave(_bill(), [1, 2, 3], strings=False)
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            body = src.read(name)
            if name == "xl/worksheets/sheet1.xml":
                body = re.sub(rb"<dimension[^>]*/>", b"", body)
            dst.writestr(name, body)
    _, (_, prices, _, _) = _take(out.getvalue())
    assert len(prices) == 3


def test_csv_export_of_the_sheet_is_read():
    wb = load_workbook(io.BytesIO(_sheets_resave(_bill(), ["$1,234.50", "20", "3"], strings=False)))
    ws = wb.worksheets[0]
    buf = io.StringIO()
    writer = csv.writer(buf)
    for row in ws.iter_rows(values_only=True):
        writer.writerow(["" if v is None else v for v in row])
    sheet, (_, prices, _, _) = _take(buf.getvalue().encode("utf-8-sig"))
    assert sheet.bidder == "Acme Ltd"
    assert prices[_IDS[0]] == Decimal("1234.50")
    assert len(prices) == 3


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("$1,234.50", "1234.50"),
        ("1,234.50", "1234.50"),
        ("1.234,50", "1234.50"),
        ("1234,5", "1234.5"),
        ("EUR 12", "12"),
        ("12 €", "12"),
        ("(5.00)", "-5.00"),
        ("-5", "-5"),
        ("abc", None),
        ("1,234", "1234"),
        ("0,125", "0.125"),
        (12.5, "12.5"),
    ],
)
def test_decimal_reads_what_a_web_sheet_writes(raw, expected):
    got = _decimal(raw)
    assert (str(got) if got is not None else None) == expected
