# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The payment application as a workbook: a summary sheet and a continuation sheet.

Same payload as the PDF. Amounts are numbers and every figure that follows from
another is a formula, so an accountant can check the application by changing a
cell. Three inputs stay as values because they come from the claim and not from
the sheet: line 1, line 7, and retainage per line, which the retention rules
worked out and no flat rate reproduces.

Rows are written in their final position and the letterhead is one line of
text, so no formula across the two sheets depends on rows moved afterwards.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.core.company_profile import read_company_profile
from app.core.money import minor_units
from app.core.regional_format import excel_date_number_format, sheet_date_pattern
from app.modules.us_pack.aia_wording import CHANGE_ROWS, NOTARY_KEYS, SIGNATURE_KEYS, change_rows, date_pattern, tr

SUMMARY_SHEET = "Summary"
CONTINUATION_SHEET = "Continuation"

_THIN = Side(style="thin", color="9CA3AF")
_BOX = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_LINE = Border(bottom=_THIN)
_HEAD_FILL = PatternFill("solid", fgColor="1F2937")
_FOOT_FILL = PatternFill("solid", fgColor="F3F4F6")
_BOLD = Font(bold=True)
_WRAP = Alignment(wrap_text=True, vertical="top")

#: Column letter and string key of the heading, and the column width.
_COLUMNS: tuple[tuple[str, str, float], ...] = (
    ("A", "col_item", 10),
    ("B", "col_description", 46),
    ("C", "col_scheduled", 18),
    ("D", "col_previous", 18),
    ("E", "col_this_period", 18),
    ("F", "col_stored", 18),
    ("G", "col_total_completed", 18),
    ("%", "", 10),
    ("H", "col_balance", 18),
    ("I", "col_retainage", 18),
    ("", "col_retainage_work", 18),
    ("", "col_retainage_stored", 18),
)
_HEADER_ROW = 4


def _text(ws: Any, row: int, column: int, value: Any) -> Any:
    """Write what a person typed as text, never as a formula (see ``app.core.xlsx_text``)."""
    cell = ws.cell(row=row, column=column, value=str(value) if value not in (None, "") else None)
    if cell.value is not None:
        cell.data_type = "s"
        cell.quotePrefix = cell.value[:1] in ("=", "+", "-", "@")
    return cell


def _number(value: Any) -> Decimal | None:
    return None if value in (None, "") else Decimal(str(value))


def _money_format(currency: str) -> str:
    places = minor_units(currency)
    return "#,##0" + ("." + "0" * places if places else "")


def _write_continuation(ws: Any, app: dict[str, Any], money: str, locale: str | None) -> int:
    """Write the continuation sheet and return its totals row."""
    ws["A1"] = tr(locale, "continuation_sheet")
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = f"{tr(locale, 'application_no')} {app.get('application_number') or ''}".strip()
    for index, (letter, key, width) in enumerate(_COLUMNS, start=1):
        if letter == "%":
            heading = "%\n(G/C)"
        else:
            heading = f"{letter}\n{tr(locale, key)}" if letter else tr(locale, key)
        cell = ws.cell(row=_HEADER_ROW, column=index, value=heading)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = _HEAD_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="left" if index < 3 else "right")
        ws.column_dimensions[get_column_letter(index)].width = width

    row = _HEADER_ROW
    for line in app.get("lines") or []:
        row += 1
        # The row for money no schedule line carries has no scheduled value, so
        # its percent and balance stay empty rather than reading zero.
        scheduled = _number(line.get("scheduled_value"))
        _text(ws, row, 1, line.get("item_number"))
        _text(ws, row, 2, line.get("description")).alignment = _WRAP
        ws.cell(row=row, column=3, value=scheduled)
        ws.cell(row=row, column=4, value=_number(line.get("previous_value")))
        ws.cell(row=row, column=5, value=_number(line.get("this_period_value")))
        ws.cell(row=row, column=6, value=_number(line.get("materials_stored")))
        ws.cell(row=row, column=7, value=f"=D{row}+E{row}+F{row}")
        if scheduled is not None:
            ws.cell(row=row, column=8, value=f"=IF(C{row}>0,G{row}/C{row},0)")
            ws.cell(row=row, column=9, value=f"=C{row}-G{row}")
        on_stored = _number(line.get("retainage_stored_materials")) or Decimal("0")
        on_work = _number(line.get("retainage_completed_work"))
        if on_work is None:
            on_work = (_number(line.get("retainage")) or Decimal("0")) - on_stored
        ws.cell(row=row, column=10, value=f"=K{row}+L{row}")
        ws.cell(row=row, column=11, value=on_work)
        ws.cell(row=row, column=12, value=on_stored)

    total = row + 1
    ws.cell(row=total, column=2, value=tr(locale, "grand_total"))
    for index in (3, 4, 5, 6, 7, 9, 10, 11, 12):
        letter = get_column_letter(index)
        formula = f"=SUM({letter}{_HEADER_ROW + 1}:{letter}{row})" if row > _HEADER_ROW else 0
        ws.cell(row=total, column=index, value=formula)
    for r in range(_HEADER_ROW, total + 1):
        for index in range(1, len(_COLUMNS) + 1):
            cell = ws.cell(row=r, column=index)
            cell.border = _BOX
            if r > _HEADER_ROW and index > 2:
                cell.number_format = "0.00%" if index == 8 else money
            if r == total:
                cell.font = _BOLD
                cell.fill = _FOOT_FILL
    ws.freeze_panes = ws.cell(row=_HEADER_ROW + 1, column=3)
    ws.print_title_rows = f"{_HEADER_ROW}:{_HEADER_ROW}"
    return total


def _write_summary(ws: Any, app: dict[str, Any], money: str, total_row: int, locale: str | None) -> None:
    document = app.get("document") or {}
    summary = app.get("summary") or {}
    cert = app.get("certification") or {}
    country = document.get("country_code") or ""
    date_format = excel_date_number_format(date_pattern(locale, sheet_date_pattern(country)))
    for letter, width in zip("ABCD", (46, 26, 26, 26), strict=True):
        ws.column_dimensions[letter].width = width

    row = 1
    legal_name = str(read_company_profile().get("legal_name") or "")
    if legal_name:
        _text(ws, row, 1, legal_name).font = _BOLD
        row += 1
    ws.cell(row=row, column=1, value=tr(locale, "title")).font = Font(bold=True, size=14)
    ws.cell(row=row + 1, column=1, value=tr(locale, "notice")).font = Font(size=9, color="6B7280")
    row += 3

    def day(value: Any) -> date | str:
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            return str(value or "")

    facts: list[tuple[str, Any]] = [
        (tr(locale, "project"), " ".join(p for p in (document.get("project_code"), document.get("project_name")) if p)),
        (tr(locale, "project_address"), document.get("project_address")),
        (tr(locale, "owner"), document.get("owner")),
        (tr(locale, "contractor"), document.get("contractor")),
        (tr(locale, "architect"), document.get("architect")),
        (
            tr(locale, "contract"),
            " ".join(p for p in (document.get("contract_code"), document.get("contract_title")) if p),
        ),
        (tr(locale, "contract_date"), day(document.get("contract_date"))),
        (tr(locale, "application_no"), str(app.get("application_number") or "")),
        (tr(locale, "application_date"), day(app.get("claim_date"))),
        (tr(locale, "period_from"), day(app.get("period_start"))),
        (tr(locale, "period_to"), day(app.get("period_end"))),
        (tr(locale, "currency"), app.get("currency") or ""),
    ]
    for label, value in facts:
        ws.cell(row=row, column=1, value=label).font = _BOLD
        cell = ws.cell(row=row, column=2, value=value) if isinstance(value, date) else _text(ws, row, 2, value)
        cell.alignment = Alignment(horizontal="left", wrap_text=True, vertical="top")
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=4)
        if isinstance(value, date):
            cell.number_format = date_format
        for column in (2, 3, 4):
            ws.cell(row=row, column=column).border = _LINE
        row += 1

    # ── Lines 1 to 9 ─────────────────────────────────────────────────────
    row += 1
    first = row
    # Line 5 is followed by its two parts, so the offsets are not the numbers.
    at = {name: first + offset for offset, name in enumerate(("1", "2", "3", "4", "5", "5a", "5b", "6", "7", "8", "9"))}
    changes_head = at["9"] + 4
    change_total = changes_head + len(CHANGE_ROWS) + 1
    sheet = f"{CONTINUATION_SHEET}!"
    lines: list[tuple[str, Any]] = [
        (tr(locale, "line_1"), _number(summary.get("original_contract_sum")) or Decimal("0")),
        (tr(locale, "line_2"), f"=B{change_total + 1}"),
        (tr(locale, "line_3"), f"=B{at['1']}+B{at['2']}"),
        (tr(locale, "line_4"), f"={sheet}G{total_row}"),
        (tr(locale, "line_5"), f"=B{at['5a']}+B{at['5b']}"),
        ("   " + tr(locale, "line_5a"), f"={sheet}K{total_row}"),
        ("   " + tr(locale, "line_5b"), f"={sheet}L{total_row}"),
        (tr(locale, "line_6"), f"=B{at['4']}-B{at['5']}"),
        (
            tr(locale, "line_7"),
            _number(summary.get("previous_certificates_total")) or Decimal("0"),
        ),
        (tr(locale, "line_8"), f"=MAX(0,B{at['6']}-B{at['7']})"),
        (tr(locale, "line_9"), f"=B{at['3']}-B{at['6']}"),
        (tr(locale, "schedule_less_line3"), f"={sheet}C{total_row}-B{at['3']}"),
    ]
    for label, value in lines:
        head = ws.cell(row=row, column=1, value=label)
        cell = ws.cell(row=row, column=2, value=value)
        cell.number_format = money
        head.border = cell.border = _BOX
        if label == tr(locale, "line_8"):
            head.font = cell.font = _BOLD
            head.fill = cell.fill = _FOOT_FILL
        row += 1

    # ── Change orders ────────────────────────────────────────────────────
    row = changes_head
    for column, heading in enumerate(
        (tr(locale, "change_orders"), tr(locale, "additions"), tr(locale, "deductions")), start=1
    ):
        cell = ws.cell(row=row, column=column, value=heading)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = _HEAD_FILL
        cell.border = _BOX
        cell.alignment = Alignment(horizontal="right" if column > 1 else "left")
    for label, additions, deductions in change_rows(app, locale):
        row += 1
        for column, value in enumerate((label, additions, deductions), start=1):
            cell = ws.cell(row=row, column=column, value=value)
            cell.border = _BOX
            cell.number_format = money
    row += 1
    ws.cell(row=row, column=1, value=tr(locale, "totals"))
    for letter, column in (("B", 2), ("C", 3)):
        ws.cell(row=row, column=column, value=f"=SUM({letter}{changes_head + 1}:{letter}{row - 1})")
    ws.cell(row=row + 1, column=1, value=tr(locale, "net_change"))
    ws.cell(row=row + 1, column=2, value=f"=B{row}-C{row}")
    for r in (row, row + 1):
        for column in (1, 2, 3):
            cell = ws.cell(row=r, column=column)
            cell.border = _BOX
            cell.font = _BOLD
            cell.number_format = money
    row += 3

    # ── Statements, signatures and certification ─────────────────────────
    def paragraph(text: str, height: float) -> None:
        nonlocal row
        ws.cell(row=row, column=1, value=text).alignment = _WRAP
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)
        ws.row_dimensions[row].height = height
        row += 1

    def blanks(labels: tuple[str, ...]) -> None:
        nonlocal row
        for label in labels:
            ws.cell(row=row, column=1, value=label)
            ws.cell(row=row, column=2).border = _LINE
            ws.row_dimensions[row].height = 20
            row += 1
        row += 1

    ws.cell(row=row, column=1, value=tr(locale, "contractor")).font = _BOLD
    row += 1
    paragraph(tr(locale, "contractor_statement"), 48)
    blanks(tuple(tr(locale, k) for k in SIGNATURE_KEYS))
    if country == "US":
        ws.cell(row=row, column=1, value=tr(locale, "notary")).font = _BOLD
        row += 1
        blanks(tuple(tr(locale, k) for k in NOTARY_KEYS))

    ws.cell(row=row, column=1, value=tr(locale, "certification")).font = _BOLD
    row += 1
    paragraph(tr(locale, "certifier_statement"), 48)
    recorded: list[tuple[str, Any]] = [
        (tr(locale, "certified_by"), cert.get("certified_by")),
        (tr(locale, "certified_on"), day(cert.get("certified_at"))),
    ]
    for label, key in ((tr(locale, "architect_certified"), "architect"), (tr(locale, "owner_certified"), "owner")):
        if cert.get(f"{key}_certified_by"):
            recorded.append(
                (label, " ".join(str(v) for v in (cert[f"{key}_certified_by"], cert.get(f"{key}_certified_at")) if v))
            )
    recorded.append((tr(locale, "amount_certified"), _number(cert.get("certified_amount"))))
    if cert.get("submitted_amount") not in (None, ""):
        recorded.append((tr(locale, "amount_submitted"), _number(cert["submitted_amount"])))
        recorded.append((tr(locale, "reduction_reason"), cert.get("reduction_reason")))
    for label, value in recorded:
        ws.cell(row=row, column=1, value=label).font = _BOLD
        typed = isinstance(value, date | Decimal)
        cell = ws.cell(row=row, column=2, value=value) if typed else _text(ws, row, 2, value)
        cell.border = _LINE
        cell.alignment = Alignment(horizontal="left")
        cell.number_format = date_format if isinstance(value, date) else money
        row += 1
    row += 1
    blanks(tuple(tr(locale, k) for k in SIGNATURE_KEYS))


def render_aia_application_xlsx(app: dict[str, Any], locale: str | None = None) -> bytes:
    """Write the payment application ``app`` as a workbook, its labels and dates in ``locale``.

    ``app`` is the structure ``ContractsService.build_form_application`` returns.
    """
    money = _money_format(str(app.get("currency") or ""))
    workbook = Workbook()
    summary = workbook.active
    summary.title = SUMMARY_SHEET
    continuation = workbook.create_sheet(CONTINUATION_SHEET)
    total_row = _write_continuation(continuation, app, money, locale)
    _write_summary(summary, app, money, total_row, locale)
    for sheet, orientation in ((summary, "portrait"), (continuation, "landscape")):
        sheet.page_setup.orientation = orientation
        sheet.page_setup.paperSize = sheet.PAPERSIZE_LETTER
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
    # openpyxl stores no results beside the formulas; ask for them on opening.
    workbook.calculation.fullCalcOnLoad = True
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


__all__ = ["render_aia_application_xlsx"]
