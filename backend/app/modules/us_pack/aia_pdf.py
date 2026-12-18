# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""AIA G702/G703 payment-application PDF (US/CA/AU only).

Renders a two-part document:

* the summary face: parties and dates, lines 1 to 9, the change order summary,
  signatures, notary block (US) and certification, and
* the continuation sheet (one row per schedule-of-values line with the
  previous / this-period / stored / total / balance / retainage columns).

The line numbering and the column letters are the ones contracts refer to. The
layout and every sentence are this platform's own (:mod:`.aia_wording`): the
published AIA forms are copyrighted and nothing of them is copied. The PDF is
Unicode-safe via :mod:`app.core.pdf_fonts` (DejaVu Sans), so currency symbols
and accented names render rather than showing empty boxes.

The render function takes the dict produced by
``ContractsService.build_aia_application`` so all arithmetic stays in the pure,
unit-tested builders and the PDF layer only formats.

Eligibility is gated on the project's country and not on the contract's
currency: ``is_aia_eligible`` resolves US, CA or AU from the project, while the
currency is a free ISO code the contract carries. A US project may therefore
run a contract denominated in something other than dollars, so how many digits
an amount keeps is asked of ``app.core.money`` rather than assumed to be two.
"""

# Copyright 2024-2026 OpenEstimate Contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import html
import io
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import CondPageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.core.app_branding import read_branding
from app.core.company_profile import read_company_profile
from app.core.money import minor_units, money_quantum
from app.core.pdf_branding import branded_doc_metadata, branded_header_logo, branded_letterhead
from app.core.pdf_fonts import (
    BODY_FONT,
    BOLD_FONT,
    pdf_style_for_text,
    pdf_table_paragraph_rows,
    register_pdf_fonts,
)
from app.core.regional_format import format_date, sheet_date_pattern
from app.modules.us_pack.aia_wording import (
    CERTIFIER_STATEMENT,
    CONTRACTOR_STATEMENT,
    NOTARY_LINES,
    NOTICE,
    SIGNATURE_LINES,
    TITLE,
    change_rows,
)

register_pdf_fonts()

PLACEHOLDER = "-"

_SIDE_MARGIN = 14 * mm

#: The largest amount a continuation sheet column must hold on one line: a
#: contract sum just under a hundred million, which is where the grand total
#: row puts it.
_G703_WIDEST_AMOUNT = "99999999.99"
#: The continuation sheet's cell font size. The cell styles and the width
#: measurement both read it, so the two cannot disagree.
_G703_FONT_SIZE = 7
#: Horizontal cell padding on the continuation sheet, in points. Half
#: reportlab's default, which across ten columns is 21mm the figures can use.
_G703_CELL_PAD = 3.0

#: The padding SimpleDocTemplate's frame keeps on every side, in points. The
#: letterhead is laid out to the width inside it and the fit check measures the
#: height inside it.
_FRAME_PADDING = 6.0

#: The money columns of the continuation sheet, each footed in its totals row.
_G703_MONEY_COLUMNS = (
    "scheduled_value",
    "previous_value",
    "this_period_value",
    "materials_stored",
    "total_completed_stored",
    "balance_to_finish",
    "retainage",
)


def _amount(value: Any, currency: str = "") -> str:
    """Format a money value as ``1,234,567.89``, in its currency's own units.

    How many digits follow the separator is a question about the currency, not
    about the form, and :func:`app.core.money.minor_units` is the one place
    that knows. The continuation sheet calls this directly because its columns
    are too narrow to repeat the code on every row, and its figures still have
    to agree with the face that does carry it. A blank or unregistered code
    takes the registry's own two-decimal default rather than a guess made here.
    """
    try:
        d = Decimal(str(value)) if value not in (None, "") else Decimal("0")
        if not d.is_finite():
            d = Decimal("0")
    except (InvalidOperation, ValueError, TypeError):
        d = Decimal("0")
    code = (currency or "").strip().upper()
    return f"{d.quantize(money_quantum(code), rounding=ROUND_HALF_UP):,.{minor_units(code)}f}"


def _dec_amount(value: Any) -> Decimal:
    """Coerce a row's money value to Decimal so a column can be added up."""
    try:
        d = Decimal(str(value)) if value not in (None, "") else Decimal("0")
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")
    return d if d.is_finite() else Decimal("0")


def _money(value: Any, currency: str = "") -> str:
    """The same figure with its currency code in front, for the G702 face."""
    body = _amount(value, currency)
    return f"{currency} {body}".strip() if currency else body


def _pct(value: Any) -> str:
    try:
        d = Decimal(str(value)) if value not in (None, "") else Decimal("0")
    except (InvalidOperation, ValueError, TypeError):
        d = Decimal("0")
    return f"{d.quantize(Decimal('0.01'))}%"


def _amount_or_blank(value: Any, currency: str = "") -> str:
    """A continuation sheet amount that may have no answer: None prints nothing.

    Only for column C and column H, which are None on the row carrying money no
    schedule line carries. An empty cell says there is no answer; a zero says
    the answer is zero. :func:`_amount` keeps reading None as zero, which is
    right for every other figure on the form.
    """
    return "" if value is None else _amount(value, currency)


def _pct_or_blank(value: Any) -> str:
    """The percent column, empty on a row with no scheduled value to measure it against."""
    return "" if value is None else _pct(value)


def _txt(value: Any) -> str:
    """Format a value for a plain string table cell.

    Deliberately does not escape, and the difference from :func:`_safe_para`
    below is the kind of cell rather than the caller. A plain string in a table
    cell is drawn straight to the canvas and never parsed as markup, so escaping
    here does not protect anything, it puts the entity on the page: a party
    named ``R&D Tower`` printed as ``R&amp;D Tower`` on the certificate. A
    Paragraph is parsed, which is why the helper that builds one does escape.
    """
    if value in (None, ""):
        return PLACEHOLDER
    return str(value)


def _safe_para(text: Any, style: ParagraphStyle) -> Paragraph:
    """Build a Paragraph cell, escaped and faced for the text it carries.

    The face is chosen from the raw string rather than the escaped one. Escaping
    only ever adds ASCII, so the two cannot disagree about which face is needed,
    and asking the raw string keeps the question about what a party wrote.

    Every table in this document is built from Paragraphs, so this is the only
    kind of cell here and a table command naming a font, a size, a colour or an
    alignment would not be obeyed by any of them.
    """
    raw = "" if text is None else str(text)
    return Paragraph(html.escape(raw), pdf_style_for_text(style, raw))


def _g703_column_widths(frame_width: float, currency: str = "", largest: Decimal | None = None) -> list[float]:
    """Continuation sheet column widths, summing to ``frame_width``.

    The widths used to be fixed at 278mm on a sheet with 247mm inside its
    margins, so the table ran to within a millimetre of both paper edges and a
    printer clipped the item numbers and the retainage. Scaling them down
    evenly is not enough on its own: the materials stored column then drops
    below 9,999,999.99, and reportlab breaks a word too long for its column in
    two, which on this form means a figure printed across two lines.

    So every money column is as wide as the widest realistic amount, measured
    in the totals row's bold in this currency's own digits, plus its padding.
    Item and percent keep the widths the form always gave them and the
    description takes what is left, which on Letter is slightly more than it
    had before.
    """
    figure = max(Decimal(_G703_WIDEST_AMOUNT), largest or Decimal("0"))
    # A bigger job takes its width from the description, down to a readable rest.
    widest = stringWidth(_amount(figure, currency), BOLD_FONT, _G703_FONT_SIZE)
    money = min(widest + 2 * _G703_CELL_PAD, (frame_width - 2 * 16 * mm - 34 * mm) / 7)
    item = percent = 16 * mm
    description = frame_width - item - percent - 7 * money
    return [item, description, money, money, money, money, money, percent, money, money]


def _logo_configured() -> bool:
    """Whether the header band will carry a logo: the document logo, else the app logo."""
    return bool(read_company_profile().get("document_logo_data_url") or read_branding().get("logo_data_url"))


def _stacked_height(flowables: list[Any], width: float) -> float:
    """The height the flowables take stacked in one frame, spacing included.

    Spacing is summed rather than collapsed the way a frame collapses it, so
    this errs towards "does not fit", which is the safe side for a form that
    must stay on one sheet.
    """
    total = 0.0
    for flowable in flowables:
        _, height = flowable.wrap(width, 1e6)
        total += height + flowable.getSpaceBefore() + flowable.getSpaceAfter()
    return total


def render_aia_application_pdf(app: dict[str, Any]) -> bytes:
    """Render the AIA G702 + G703 application dict to PDF bytes.

    ``app`` is the structure returned by ``ContractsService.build_aia_application``.
    """
    page_width, _ = landscape(letter)
    frame_width = page_width - 2 * _SIDE_MARGIN - 2 * _FRAME_PADDING
    letterhead = branded_letterhead(frame_width, doc_type="pay_application")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(letter),
        leftMargin=_SIDE_MARGIN,
        rightMargin=_SIDE_MARGIN,
        # The header logo hangs down to about 16mm from the top edge, so a
        # branded form starts its body at 18mm or the G703 header row repeated
        # on every continuation page is drawn against it. A workspace with no
        # logo and no letterhead keeps the 14mm the form always had, and with
        # it every coordinate of the applications it has already issued.
        topMargin=18 * mm if letterhead is not None or _logo_configured() else 14 * mm,
        bottomMargin=14 * mm,
        title="Application for Payment (G702/G703 line order)",
        **branded_doc_metadata(),
    )

    base = getSampleStyleSheet()
    h1 = ParagraphStyle(
        "AIAH1", parent=base["Heading1"], fontName=BOLD_FONT, fontSize=14, alignment=TA_CENTER, spaceAfter=2
    )
    h2 = ParagraphStyle("AIAH2", parent=base["Heading2"], fontName=BOLD_FONT, fontSize=10, spaceBefore=0, spaceAfter=3)
    body = ParagraphStyle("AIABody", parent=base["Normal"], fontName=BODY_FONT, fontSize=8, leading=10)
    note = ParagraphStyle("AIANote", parent=body, alignment=TA_CENTER, textColor=colors.HexColor("#4b5563"))
    small = ParagraphStyle("AIASmall", parent=body, fontSize=7.5, leading=9, spaceAfter=3)
    cell = ParagraphStyle("AIACell", parent=body, fontSize=_G703_FONT_SIZE, leading=9)
    cell_r = ParagraphStyle("AIACellR", parent=cell, alignment=TA_RIGHT)
    cell_l = ParagraphStyle("AIACellL", parent=cell, alignment=TA_LEFT)
    # The continuation sheet's header row sits on a near black fill, so its
    # cells carry the white the table's TEXTCOLOR command used to ask for and
    # could not deliver.
    head_l = ParagraphStyle("AIAHeadL", parent=cell_l, fontName=BOLD_FONT, textColor=colors.white)
    head_r = ParagraphStyle("AIAHeadR", parent=cell_r, fontName=BOLD_FONT, textColor=colors.white)
    foot_l = ParagraphStyle("AIAFootL", parent=cell_l, fontName=BOLD_FONT)
    foot_r = ParagraphStyle("AIAFootR", parent=cell_r, fontName=BOLD_FONT)
    # The G702 tables above. A bold label column, a right aligned money column
    # and a bold total row were table commands until these cells became
    # Paragraphs, which no table command can reach.
    label = ParagraphStyle("AIALabel", parent=body, fontName=BOLD_FONT)
    value = ParagraphStyle("AIAValue", parent=body)
    money = ParagraphStyle("AIAMoney", parent=body, alignment=TA_RIGHT)
    money_total = ParagraphStyle("AIAMoneyTotal", parent=money, fontName=BOLD_FONT)

    def _label_columns(*columns: int):
        """Draw the named columns as bold labels and everything else as values."""

        def choose(_row_index: int, col_index: int):
            return label if col_index in columns else None

        return choose

    # Line 8, current payment due, which the form prints in bold. Its row
    # follows the two retainage sub-lines 5a and 5b.
    payment_due_row = 9

    def _summary_face(row_index: int, col_index: int):
        """The payment due line is bold; every other money cell is a plain value."""
        if row_index == payment_due_row:
            return money_total if col_index == 1 else label
        return money if col_index == 1 else None

    currency = str(app.get("currency") or "")
    summary = app.get("summary", {}) or {}
    cert = app.get("certification", {}) or {}
    lines = app.get("lines", []) or []

    document = app.get("document") or {}
    country = str(document.get("country_code") or "")

    def _day(value: Any) -> str:
        """A stored ISO day in the project country's order, as stored when it is not one."""
        try:
            return format_date(date.fromisoformat(str(value)[:10]), pattern=sheet_date_pattern(country))
        except ValueError:
            return str(value or "")

    grid = [
        ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
        ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 1.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]

    story: list[Any] = []
    story.append(Paragraph(TITLE, h1))
    story.append(Paragraph(NOTICE, note))
    story.append(Spacer(1, 2 * mm))

    # ── Who, what and when ─────────────────────────────────────────────
    # Every cell is a Paragraph: a bare string is drawn through
    # canvas.drawString, which neither wraps nor shapes. A fact nobody has
    # recorded keeps its label beside an empty cell, to be filled in by hand.
    project = " ".join(str(p) for p in (document.get("project_code"), document.get("project_name")) if p)
    contract = " ".join(str(p) for p in (document.get("contract_code"), document.get("contract_title")) if p)
    header_rows = [
        ["Project", project, "Application No.", _txt(app.get("application_number"))],
        [
            "Project address",
            str(document.get("project_address") or ""),
            "Application date",
            _day(app.get("claim_date")),
        ],
        ["Owner", str(document.get("owner") or ""), "Period from", _day(app.get("period_start"))],
        ["Contractor", str(document.get("contractor") or ""), "Period to", _day(app.get("period_end"))],
        [
            "Architect / engineer",
            str(document.get("architect") or ""),
            "Contract date",
            _day(document.get("contract_date")),
        ],
        ["Contract", contract, "Currency", _txt(currency or PLACEHOLDER)],
    ]
    header_tbl = Table(
        pdf_table_paragraph_rows(header_rows, value, style_for=_label_columns(0, 2)),
        colWidths=[36 * mm, frame_width - 106 * mm, 30 * mm, 40 * mm],
    )
    header_tbl.setStyle(TableStyle(grid))
    story.append(header_tbl)
    story.append(Spacer(1, 3 * mm))

    # ── Lines 1..9, beside the change order summary ────────────────────
    summary_rows = [
        ["1. Original contract sum", _money(summary.get("original_contract_sum"), currency)],
        ["2. Net change by change orders", _money(summary.get("change_orders_net"), currency)],
        ["3. Contract sum to date (1 + 2)", _money(summary.get("contract_sum_to_date"), currency)],
        ["4. Total completed and stored to date", _money(summary.get("total_completed_stored"), currency)],
        ["5. Retainage", _money(summary.get("retainage"), currency)],
        ["\u00a0\u00a0\u00a0a. of completed work", _money(summary.get("retainage_completed_work"), currency)],
        ["\u00a0\u00a0\u00a0b. of stored material", _money(summary.get("retainage_stored_materials"), currency)],
        ["6. Total earned less retainage (4 - 5)", _money(summary.get("total_earned_less_retainage"), currency)],
        ["7. Less previous certificates for payment", _money(summary.get("previous_certificates_total"), currency)],
        ["8. Current payment due", _money(summary.get("current_payment_due"), currency)],
        ["9. Balance to finish including retainage", _money(summary.get("balance_to_finish"), currency)],
    ]
    gutter = 4 * mm
    half = (frame_width - gutter) / 2
    summary_tbl = Table(
        pdf_table_paragraph_rows(summary_rows, value, style_for=_summary_face),
        colWidths=[half - 44 * mm, 44 * mm],
    )
    summary_tbl.setStyle(
        TableStyle([*grid, ("BACKGROUND", (0, payment_due_row), (-1, payment_due_row), colors.whitesmoke)])
    )

    changes = change_rows(app)
    additions = sum((row[1] for row in changes), Decimal("0"))
    deductions = sum((row[2] for row in changes), Decimal("0"))
    change_table_rows = [
        ["Change orders", "Additions", "Deductions"],
        *([name, _amount(plus, currency), _amount(minus, currency)] for name, plus, minus in changes),
        ["Totals", _amount(additions, currency), _amount(deductions, currency)],
        ["Net change (line 2)", _amount(additions - deductions, currency), ""],
    ]

    def _change_face(row_index: int, col_index: int):
        if row_index in (0, len(change_table_rows) - 2, len(change_table_rows) - 1):
            return money_total if col_index else label
        return money if col_index else None

    change_tbl = Table(
        pdf_table_paragraph_rows(change_table_rows, value, style_for=_change_face),
        colWidths=[half - 66 * mm, 33 * mm, 33 * mm],
    )
    change_tbl.setStyle(TableStyle([*grid, ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke)]))
    beside: list[Any] = [change_tbl]
    difference = _dec_amount(summary.get("schedule_difference"))
    if difference:
        # A schedule that does not add up to line 3 says so on the face.
        beside += [
            Spacer(1, 2 * mm),
            _safe_para(
                f"The schedule of values adds up to {_money(summary.get('schedule_of_values_total'), currency)}, "
                f"{_money(difference, currency)} from line 3.",
                label,
            ),
        ]

    def _side_by_side(left: list[Any], right: list[Any]) -> Table:
        pair = Table([[left, "", right]], colWidths=[half, gutter, half])
        pair.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )
        return pair

    story.append(_side_by_side([summary_tbl], beside))
    story.append(Spacer(1, 3 * mm))

    # ── Statements, signatures, notary and certification ───────────────
    def _blank_lines(labels: tuple[str, ...]) -> Table:
        lines_tbl = Table(
            [[_safe_para(text, value), ""] for text in labels],
            colWidths=[44 * mm, half - 44 * mm],
            rowHeights=[5.6 * mm] * len(labels),
        )
        lines_tbl.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                    ("LINEBELOW", (1, 0), (1, -1), 0.5, colors.grey),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
                ]
            )
        )
        return lines_tbl

    contractor_side: list[Any] = [
        Paragraph("Contractor", h2),
        _safe_para(CONTRACTOR_STATEMENT, small),
        _blank_lines(SIGNATURE_LINES),
    ]
    if country == "US":
        contractor_side += [Spacer(1, 1.5 * mm), _blank_lines(NOTARY_LINES)]

    cert_rows = [["Certified by", str(cert.get("certified_by") or ""), _day(cert.get("certified_at"))]]
    for name, key in (("Architect certified", "architect"), ("Owner certified", "owner")):
        if cert.get(f"{key}_certified_by"):
            cert_rows.append([name, str(cert[f"{key}_certified_by"]), _day(cert.get(f"{key}_certified_at"))])
    # Blank until certified: a zero would read as a certificate for nothing.
    certified = cert.get("certified_amount")
    cert_rows.append(["Amount certified", "" if certified in (None, "") else _money(certified, currency), ""])
    cert_tbl = Table(
        pdf_table_paragraph_rows(cert_rows, value, style_for=_label_columns(0)),
        colWidths=[36 * mm, half - 60 * mm, 24 * mm],
    )
    cert_tbl.setStyle(TableStyle(grid))
    certifier_side: list[Any] = [
        Paragraph("Certification", h2),
        _safe_para(CERTIFIER_STATEMENT, small),
        cert_tbl,
        Spacer(1, 1 * mm),
        _blank_lines(SIGNATURE_LINES),
    ]
    story.append(_side_by_side(contractor_side, certifier_side))
    story.append(Spacer(1, 4 * mm))

    # ── Letterhead ─────────────────────────────────────────────────────
    # The G702 face is the sheet the owner and the architect sign, so it has
    # to stay on one page. The firm's letterhead goes above it only when the
    # two fit together, measured rather than assumed because certifier names
    # and a three line address both vary. When they do not fit, the legal name
    # takes one line instead and the logo moves to the header band, where it
    # costs the form no height at all.
    if letterhead is not None:
        if _stacked_height([letterhead, *story], frame_width) <= doc.height - 2 * _FRAME_PADDING:
            story.insert(0, letterhead)
        else:
            letterhead = None
            legal_name = read_company_profile().get("legal_name", "")
            if legal_name:
                story.insert(0, _safe_para(legal_name, label))

    # ── G703 continuation sheet ────────────────────────────────────────
    # With a letterhead above the face, the space left under the certification
    # held the continuation heading and not one row, which printed the heading
    # alone at the foot of the page. Room for the heading, the column header
    # and a couple of rows, or the continuation sheet starts on a page of its own.
    story.append(CondPageBreak(30 * mm))
    story.append(Paragraph("Continuation sheet", h2))
    story.append(Spacer(1, 2 * mm))

    head = [
        _safe_para("A\nItem", head_l),
        _safe_para("B\nDescription of work", head_l),
        _safe_para("C\nScheduled value", head_r),
        _safe_para("D\nFrom previous", head_r),
        _safe_para("E\nThis period", head_r),
        _safe_para("F\nStored", head_r),
        _safe_para("G\nTotal completed", head_r),
        _safe_para("%\n(G/C)", head_r),
        _safe_para("H\nBalance to finish", head_r),
        _safe_para("I\nRetainage", head_r),
    ]
    data: list[list[Any]] = [head]
    for ln in lines:
        data.append(
            [
                _safe_para(ln.get("item_number"), cell_l),
                _safe_para(ln.get("description"), cell_l),
                Paragraph(_amount_or_blank(ln.get("scheduled_value"), currency), cell_r),
                Paragraph(_amount(ln.get("previous_value"), currency), cell_r),
                Paragraph(_amount(ln.get("this_period_value"), currency), cell_r),
                Paragraph(_amount(ln.get("materials_stored"), currency), cell_r),
                Paragraph(_amount(ln.get("total_completed_stored"), currency), cell_r),
                Paragraph(_pct_or_blank(ln.get("percent_complete")), cell_r),
                Paragraph(_amount_or_blank(ln.get("balance_to_finish"), currency), cell_r),
                Paragraph(_amount(ln.get("retainage"), currency), cell_r),
            ]
        )

    # Totals row: each figure is the total of the column it sits under, added
    # up from the rows above it. It used to take C from line 3 and H from line
    # 9, two figures of the face that are not those columns: line 3 is the
    # contract sum, which is the column C total only while the sheet lists
    # every SoV line, and line 9 carries the retainage that column H leaves
    # out, so the sheet printed a balance to finish 6,000 above its own rows.
    #
    # A cell with no answer is left out of its column's total on purpose, not
    # read as a zero that happens to add nothing. Only C and H have such cells,
    # on the row for money no schedule line carries. The C total is therefore
    # the schedule's, as it was when that row printed a zero. The H total is the
    # balance left on the schedule lines, higher than the placeholder's by that
    # row's G, and it no longer equals the C total less the G total on a sheet
    # carrying the row: the gap is that row's G, which has no balance to finish.
    totals = {
        key: sum((_dec_amount(ln.get(key)) for ln in lines if ln.get(key) is not None), Decimal("0"))
        for key in _G703_MONEY_COLUMNS
    }

    def _column_total(key: str) -> str:
        return _amount(totals[key], currency)

    data.append(
        [
            Paragraph("", foot_l),
            _safe_para("Grand total", foot_l),
            Paragraph(_column_total("scheduled_value"), foot_r),
            Paragraph(_column_total("previous_value"), foot_r),
            Paragraph(_column_total("this_period_value"), foot_r),
            Paragraph(_column_total("materials_stored"), foot_r),
            Paragraph(_column_total("total_completed_stored"), foot_r),
            Paragraph("", foot_r),
            Paragraph(_column_total("balance_to_finish"), foot_r),
            Paragraph(_column_total("retainage"), foot_r),
        ]
    )

    # The sign of a deduction takes room as a digit does, so a negative figure
    # is measured as ten times its size.
    largest = max((-value * 10 if value < 0 else value for value in totals.values()), default=Decimal("0"))
    col_widths = _g703_column_widths(frame_width, currency, largest)
    # Every cell here is already a Paragraph, so the shaping and font command
    # helpers this table used to call had nothing to act on and were removed.
    # The TEXTCOLOR and FONTNAME commands that used to sit here had nothing to
    # act on either, which is the part that was not harmless: the header row
    # asked for white bold text on a #1f2937 fill and got black regular,
    # because a table command cannot reach a flowable. The white and the weight
    # now live on head_l and head_r, and the totals row's weight on foot_l and
    # foot_r, where a Paragraph reads them.
    g703_tbl = Table(data, colWidths=col_widths, repeatRows=1)
    g703_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
                ("BACKGROUND", (0, -1), (-1, -1), colors.whitesmoke),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
                ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                ("LEFTPADDING", (0, 0), (-1, -1), _G703_CELL_PAD),
                ("RIGHTPADDING", (0, 0), (-1, -1), _G703_CELL_PAD),
            ]
        )
    )
    story.append(g703_tbl)

    def _first_page(canvas: Any, page_doc: Any) -> None:
        # A letterhead already carries the logo; the header copy would print it twice.
        if letterhead is None:
            branded_header_logo(canvas, page_doc)

    doc.build(story, onFirstPage=_first_page, onLaterPages=branded_header_logo)
    return buf.getvalue()


__all__ = ["render_aia_application_pdf"]
