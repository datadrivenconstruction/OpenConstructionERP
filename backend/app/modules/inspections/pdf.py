# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Printable inspection log. Same columns as the Excel export; all text is escaped."""

from __future__ import annotations

import html
import io
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.core.pdf_fonts import BODY_FONT, BOLD_FONT, pdf_style_for_text, register_pdf_fonts

register_pdf_fonts()

HEADERS = (
    "Inspection #",
    "Title",
    "Type",
    "Inspector",
    "Date",
    "Location",
    "Status",
    "Result",
    "Checklist (pass/fail)",
)
MAX_ROWS = 5000  # a PDF of tens of thousands of rows is unreadable; use the Excel export for those

_BODY = ParagraphStyle("InspBody", fontName=BODY_FONT, fontSize=8, leading=10)
_HEAD = ParagraphStyle("InspHead", fontName=BOLD_FONT, fontSize=14, leading=18, spaceAfter=4)
_TH = ParagraphStyle("InspTh", fontName=BOLD_FONT, fontSize=8, leading=10)


def _p(text: Any, style: ParagraphStyle = _BODY) -> Paragraph:
    rendered = "" if text is None else str(text)
    return Paragraph(html.escape(rendered, quote=True), pdf_style_for_text(style, rendered))


def render_inspections_pdf(rows: list[list[object]]) -> bytes:
    """A4 landscape table of inspections, header row repeated on every page."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
        title="Inspections",
    )
    story: list[Any] = [_p("Inspections", _HEAD), Spacer(1, 2 * mm)]
    if not rows:
        story.append(_p("No inspections."))
    else:
        shown = rows[:MAX_ROWS]
        table_rows: list[list[Any]] = [[_p(h, _TH) for h in HEADERS]]
        table_rows.extend([_p(v) for v in r] for r in shown)
        table = Table(
            table_rows,
            colWidths=[26 * mm, 62 * mm, 28 * mm, 34 * mm, 22 * mm, 36 * mm, 22 * mm, 18 * mm, 28 * mm],
            repeatRows=1,
        )
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9ca3af")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ]
            )
        )
        story.append(table)
        if len(rows) > MAX_ROWS:
            story.append(Spacer(1, 2 * mm))
            story.append(_p(f"Showing the first {MAX_ROWS} of {len(rows)} inspections. Use the Excel export for all."))
    doc.build(story)
    return buf.getvalue()
