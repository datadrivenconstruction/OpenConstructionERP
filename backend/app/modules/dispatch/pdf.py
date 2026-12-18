# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Printable daily plan: one section per foreman, one row per card. Text is escaped."""

from __future__ import annotations

import html
import io
from datetime import date
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.core.pdf_fonts import BODY_FONT, BOLD_FONT, pdf_style_for_text, register_pdf_fonts
from app.core.regional_format import format_day

register_pdf_fonts()

_BODY = ParagraphStyle("DispBody", fontName=BODY_FONT, fontSize=9, leading=11)
_HEAD = ParagraphStyle("DispHead", fontName=BOLD_FONT, fontSize=14, leading=18, spaceAfter=4)
_TH = ParagraphStyle("DispTh", fontName=BOLD_FONT, fontSize=9, leading=11)


def _p(text: Any, style: ParagraphStyle = _BODY) -> Paragraph:
    rendered = "" if text is None else str(text)
    return Paragraph(html.escape(rendered, quote=True), pdf_style_for_text(style, rendered))


_TABLE_STYLE = TableStyle(
    [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9ca3af")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]
)


def _doc(buf: io.BytesIO, title: str) -> SimpleDocTemplate:
    return SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title=title,
    )


def _foreman_label(plan: dict[str, Any]) -> str:
    name = plan.get("foreman") or "No foreman"
    phone = plan.get("foreman_phone")
    return f"{name} ({phone})" if phone else str(name)


def _day(value: date, country: str | None) -> str:
    return format_day(value, country)


def render_daily_plan(day: date, plans: list[dict[str, Any]], country: str | None = None) -> bytes:
    """A4 landscape PDF, a page per foreman so each one can be handed out."""
    buf = io.BytesIO()
    doc = _doc(buf, f"Daily plan {_day(day, country)}")
    story: list[Any] = []
    if not plans:
        story.append(_p(f"Daily plan {_day(day, country)}", _HEAD))
        story.append(_p("Nothing is dispatched for this day."))
    for i, plan in enumerate(plans):
        if i:
            story.append(PageBreak())
        story.append(_p(f"Daily plan {_day(day, country)}: {_foreman_label(plan)}", _HEAD))
        story.append(Spacer(1, 3 * mm))
        rows: list[list[Any]] = [[_p(h, _TH) for h in ("Start", "Where", "Who / what", "Operator", "Phone", "Notes")]]
        for ln in plan.get("lines") or []:
            rows.append(
                [
                    _p(ln.get("start_time")),
                    _p(ln.get("location")),
                    _p(ln.get("who_or_what")),
                    _p(ln.get("operator")),
                    _p(ln.get("phones")),
                    _p(ln.get("notes")),
                ]
            )
        table = Table(rows, colWidths=[16 * mm, 45 * mm, 80 * mm, 32 * mm, 55 * mm, 45 * mm], repeatRows=1)
        table.setStyle(_TABLE_STYLE)
        story.append(table)
    doc.build(story)
    return buf.getvalue()


def render_weekly_plan(days: list[tuple[date, list[dict[str, Any]]]], country: str | None = None) -> bytes:
    """A4 landscape PDF, a page per day with every foreman's lines in one table."""
    buf = io.BytesIO()
    first, last = days[0][0], days[-1][0]
    span = f"{_day(first, country)} to {_day(last, country)}"
    doc = _doc(buf, f"Weekly plan {span}")
    story: list[Any] = []
    for i, (day, plans) in enumerate(days):
        if i:
            story.append(PageBreak())
        story.append(_p(f"Weekly plan {span}: {day.strftime('%A')} {_day(day, country)}", _HEAD))
        story.append(Spacer(1, 3 * mm))
        lines = [(plan, ln) for plan in plans for ln in plan.get("lines") or []]
        if not lines:
            story.append(_p("Nothing is dispatched for this day."))
            continue
        rows: list[list[Any]] = [
            [_p(h, _TH) for h in ("Foreman", "Start", "Where", "Who / what", "Operator", "Phone", "Notes")]
        ]
        for plan, ln in lines:
            rows.append(
                [
                    _p(_foreman_label(plan)),
                    _p(ln.get("start_time")),
                    _p(ln.get("location")),
                    _p(ln.get("who_or_what")),
                    _p(ln.get("operator")),
                    _p(ln.get("phones")),
                    _p(ln.get("notes")),
                ]
            )
        table = Table(rows, colWidths=[38 * mm, 15 * mm, 38 * mm, 62 * mm, 28 * mm, 45 * mm, 33 * mm], repeatRows=1)
        table.setStyle(_TABLE_STYLE)
        story.append(table)
    doc.build(story)
    return buf.getvalue()
