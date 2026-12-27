# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The printable specification sheet of one release (#603).

``sheet_data`` decides what is on the paper, as plain data; ``render_sheet`` only lays it out. The lines
come from the frozen snapshot of the release, never from the live requirements. The BOQ links are live, so
the sheet carries the date they were read. Nothing here has a price, a rate, a quantity or a total.
"""

from __future__ import annotations

import io
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from app.core.document_forms_i18n import REGISTER_UNRENDERABLE
from app.core.i18n import locale_candidates
from app.core.regional_format import format_day
from app.modules.engineering_brief.messages import translate as brief_text
from app.modules.requirement_spec.messages import translate

OUTCOME_KEYS = ("pass", "fail", "waived", "pending", "unverified")


def sheet_data(
    *,
    snapshot: Mapping[str, Any],
    version_no: int,
    released_at: datetime,
    released_by: str,
    note: str,
    superseded_by: int | None,
    stale: bool,
    verifications: Iterable[Mapping[str, Any]],
    links: Mapping[str, list[dict[str, Any]]],
    links_as_of: datetime,
) -> dict[str, Any]:
    """What the sheet of one release says.

    Args:
        snapshot: The frozen ``{"article", "lines"}`` of the release.
        superseded_by: The version in force now when this one is superseded, else ``None``.
        stale: The live specification has moved away from this (current) release.
        verifications: Records of this release only, oldest first; the newest per requirement counts.
        links: Linked BOQ items per requirement id; suggestions nobody confirmed are left out here.
        links_as_of: When the links were read.
    """
    article = snapshot.get("article") or {}
    latest = {str(v["requirement_id"]): v for v in verifications}
    lines: list[dict[str, Any]] = []
    items: dict[str, dict[str, str]] = {}
    outcome_of: dict[str, str] = {}
    for line in snapshot.get("lines") or []:
        rid = str(line["requirement_id"])
        proof = latest.get(rid) or {}
        outcome_of[rid] = str(proof.get("outcome") or "unverified")
        linked = [i for i in links.get(rid, []) if i.get("confirmed", True)]
        for item in linked:
            items.setdefault(item["position_id"], {k: item[k] for k in ("ordinal", "description", "unit", "boq_name")})
        lines.append(
            {
                **{k: v for k, v in line.items() if k != "requirement_id"},
                "outcome": outcome_of[rid],
                "verified_by_method": str(proof.get("method") or ""),
                "measured": str(proof.get("actual_value") or ""),
                "boq_codes": [i["ordinal"] for i in linked],
            }
        )
    counts = dict.fromkeys(OUTCOME_KEYS, 0)
    for outcome in outcome_of.values():
        counts[outcome] += 1
    return {
        "article_code": str(article.get("code") or ""),
        "article_title": str(article.get("title") or ""),
        "attributes": article.get("attributes") or {},
        "version_no": version_no,
        "released_at": released_at,
        "released_by": released_by,
        "note": note,
        "superseded_by": superseded_by,
        "stale": stale,
        "lines": lines,
        "counts": counts,
        "boq_items": list(items.values()),
        "links_as_of": links_as_of,
    }


def _join(*parts: Any) -> str:
    return " ".join(str(p) for p in parts if str(p or "").strip())


def _attribute_text(name: str, value: Any) -> str:
    if isinstance(value, Mapping):
        value = _join(value.get("value"), value.get("unit"))
    return f"{name}: {value}"


def render_sheet(
    data: Mapping[str, Any],
    *,
    project_name: str,
    country: str | None = None,
    page_size: tuple[float, float] | None = None,
    locale: str = "en",
) -> bytes:
    """Lay the sheet out as a landscape PDF, with the superseded notice on every page."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.core.pdf_branding import (
        branded_doc_metadata,
        branded_footer,
        branded_header_footer,
        branded_letterhead,
        build_with_page_count,
        draw_furniture_line,
    )
    from app.core.pdf_fonts import BODY_FONT, BOLD_FONT, pdf_markup, pdf_style_for_text, register_pdf_fonts

    register_pdf_fonts()
    if locale_candidates(locale)[-1] in REGISTER_UNRENDERABLE:
        locale = "en"

    def tr(key: str, **params: object) -> str:
        return translate(f"requirement_spec.sheet.{key}", locale=locale, **params)

    def brief(key: str) -> str:
        return brief_text(f"engineering_brief.{key}", locale=locale)

    body = ParagraphStyle("RsBody", fontName=BODY_FONT, fontSize=8.5, leading=11)
    bold = ParagraphStyle("RsBold", parent=body, fontName=BOLD_FONT)
    title = ParagraphStyle("RsTitle", parent=bold, fontSize=15, leading=19, spaceAfter=2 * mm)
    heading = ParagraphStyle("RsHeading", parent=bold, fontSize=10.5, leading=14, spaceBefore=5 * mm, spaceAfter=2 * mm)
    alert = ParagraphStyle("RsAlert", parent=bold, textColor=colors.HexColor("#b45309"), spaceAfter=2 * mm)

    def p(text: Any, style: ParagraphStyle = body) -> Paragraph:
        value = str(text or "")
        fitted = pdf_style_for_text(style, value, base=style.fontName)
        return Paragraph(pdf_markup(value, style, base=style.fontName), fitted)

    page = landscape(page_size or A4)
    side = 14 * mm
    width = page[0] - 2 * side

    def grid(head: list[str], rows: list[list[str]], shares: list[float]) -> Table:
        table = Table(
            [[p(h, bold) for h in head], *[[p(c) for c in row] for row in rows]],
            colWidths=[width * s for s in shares],
            repeatRows=1,
            # A long item wording may be taller than the space left on the page.
            splitInRow=1,
        )
        table.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#bbbbbb")),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eeeeee")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        return table

    def requirement(line: Mapping[str, Any]) -> str:
        return _join(
            f"{line['entity']} · {line['attribute']}:",
            brief(f"constraint.{line['constraint_type']}"),
            line["constraint_value"],
            line["unit"],
        )

    def applies(line: Mapping[str, Any]) -> str:
        label = tr(f"selector_{line['selector_kind']}")
        return (
            label if line["selector_kind"] == "any" or not line["selector_ref"] else f"{label}: {line['selector_ref']}"
        )

    def proof(line: Mapping[str, Any]) -> str:
        method = line["verified_by_method"] or line["verification_method"]
        detail = _join(brief(f"verification.{method}") if method else "", line["measured"])
        state = tr(f"outcome_{line['outcome']}")
        return f"{state} ({detail})" if detail else state

    story: list[Any] = []
    letterhead = branded_letterhead(width)
    if letterhead is not None:
        story.append(letterhead)
    name = _join(data["article_code"], data["article_title"])
    story.append(p(f"{tr('title')}: {name}", title))
    if data["stale"]:
        story.append(p(tr("stale"), alert))
    facts = [
        [brief("export.project"), project_name, tr("released_on"), format_day(data["released_at"], country)],
        [brief("export.version"), str(data["version_no"]), tr("released_by"), data["released_by"] or "-"],
    ]
    meta = Table(
        [[p(a, bold), p(b), p(c, bold), p(d)] for a, b, c, d in facts],
        colWidths=[width * s for s in (0.13, 0.42, 0.15, 0.30)],
    )
    meta.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story.append(meta)
    if data["note"]:
        story.append(p(data["note"]))
    if data["attributes"]:
        story.append(p("; ".join(_attribute_text(k, v) for k, v in data["attributes"].items())))
    story.append(Spacer(1, 3 * mm))
    story.append(
        grid(
            [
                brief("export.col_requirement"),
                tr("applies_to"),
                tr("source"),
                brief("export.col_verification"),
                tr("boq_title"),
            ],
            [
                [requirement(x), applies(x), x["source_ref"], proof(x), ", ".join(c for c in x["boq_codes"] if c)]
                for x in data["lines"]
            ],
            [0.37, 0.16, 0.16, 0.18, 0.13],
        )
    )
    counts = data["counts"]
    story += [
        Spacer(1, 2 * mm),
        p(
            " · ".join(
                f"{tr(f'outcome_{k}')}: {counts[k]}"
                for k in OUTCOME_KEYS
                if counts[k] or k in ("pass", "fail", "unverified")
            )
        ),
        p(tr("boq_title"), heading),
    ]
    if data["boq_items"]:
        story += [
            grid(
                [brief("export.col_code"), tr("wording"), brief("export.col_unit")],
                [[i["ordinal"], i["description"], i["unit"]] for i in data["boq_items"]],
                [0.15, 0.75, 0.10],
            ),
            Spacer(1, 2 * mm),
        ]
    else:
        story.append(p(tr("boq_none")))
    story.append(p(tr("boq_as_of", date=format_day(data["links_as_of"], country))))

    def furniture(canvas: Any, doc: Any) -> None:
        if letterhead is not None and doc.page == 1:
            branded_footer(canvas, doc)
        else:
            branded_header_footer(canvas, doc)
        if data["superseded_by"] is not None:
            canvas.saveState()
            canvas.setFillColor(colors.HexColor("#b91c1c"))
            text = tr("superseded", version=data["superseded_by"])
            draw_furniture_line(
                canvas,
                text,
                x=page[0] - side,
                y=page[1] - 21 * mm,
                size=11,
                color="#b91c1c",
                align="right",
                base=BOLD_FONT,
            )
            canvas.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=page,
        leftMargin=side,
        rightMargin=side,
        topMargin=24 * mm,
        bottomMargin=18 * mm,
        **{**branded_doc_metadata(), "title": f"{name} v{data['version_no']}"},
    )
    doc.country = country
    build_with_page_count(doc, story, onFirstPage=furniture, onLaterPages=furniture)
    return buf.getvalue()
