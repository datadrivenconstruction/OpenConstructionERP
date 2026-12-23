"""Marked-up PDF: vector overlays merged onto the original sheets.

The source pages are kept byte-for-byte (vector content, text layer and
bookmarks survive); each marked page gets a transparent reportlab overlay with
the measurement shapes, quantity labels and a per-sheet legend with totals, and
a summary page is appended. Nothing is rasterised.

Measurement points live in viewer space: PDF points at scale 1, origin top-left,
the page /Rotate applied, relative to the visible box. :func:`viewport_mapper`
inverts that for the four rotations so a shape lands exactly where the user drew
it, and labels are counter-rotated so they read upright on a rotated sheet.
"""

from __future__ import annotations

import io
import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal

from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import Color, HexColor
from reportlab.pdfgen import canvas

from app.core.pdf_fonts import pdf_font_for_text
from app.modules.takeoff.export_model import (
    ExportMeasurement,
    aggregate,
    centroid,
    fmt_qty,
    path_midpoint,
    pretty_unit,
    quantity,
)

Mapper = Callable[[float, float], tuple[float, float]]


@dataclass
class PdfOptions:
    labels: bool = True
    legend: bool = True
    summary_page: bool = True
    only_marked_pages: bool = False
    fill_opacity: float = 0.28


@dataclass
class PdfReport:
    pages_total: int = 0
    pages_marked: int = 0
    pages_written: int = 0
    drawn: int = 0
    skipped_no_geometry: int = 0
    skipped_annotations: int = 0
    skipped_out_of_range: int = 0
    per_sheet: dict[int, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "pages_total": self.pages_total,
            "pages_marked": self.pages_marked,
            "pages_written": self.pages_written,
            "drawn": self.drawn,
            "skipped_no_geometry": self.skipped_no_geometry,
            "skipped_annotations": self.skipped_annotations,
            "skipped_out_of_range": self.skipped_out_of_range,
        }


def viewport_mapper(x0: float, y0: float, x1: float, y1: float, rotation: int) -> Mapper:
    """Map viewer coordinates (top-left origin, rotation applied) to PDF user space.

    ``(x0, y0, x1, y1)`` is the visible box in user space. Derived from how a
    page rotated clockwise by ``rotation`` is displayed, checked in the tests
    against a real renderer on all four rotations.
    """
    rot = rotation % 360
    if rot == 0:
        return lambda vx, vy: (x0 + vx, y1 - vy)
    if rot == 90:
        return lambda vx, vy: (x0 + vy, y0 + vx)
    if rot == 180:
        return lambda vx, vy: (x1 - vx, y0 + vy)
    if rot == 270:
        return lambda vx, vy: (x1 - vy, y1 - vx)
    raise ValueError(f"unsupported page rotation {rotation}")


def viewport_size(width: float, height: float, rotation: int) -> tuple[float, float]:
    return (height, width) if rotation % 180 else (width, height)


def page_geometry(page) -> tuple[tuple[float, float, float, float], int]:  # noqa: ANN001
    box = page.cropbox if page.cropbox is not None else page.mediabox
    x0, y0, x1, y1 = (float(box.left), float(box.bottom), float(box.right), float(box.top))
    rot = int(page.get("/Rotate", 0) or 0) % 360
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), rot


def page_sizes(pdf_bytes: bytes) -> dict[int, tuple[float, float]]:
    """Displayed size (PDF points) of every page, rotation applied."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    out: dict[int, tuple[float, float]] = {}
    for i, page in enumerate(reader.pages, start=1):
        (x0, y0, x1, y1), rot = page_geometry(page)
        out[i] = viewport_size(x1 - x0, y1 - y0, rot)
    return out


def _font(text: str, bold: bool = False) -> str:
    return pdf_font_for_text(text, bold=bold, base="Helvetica-Bold" if bold else "Helvetica")


def _label_text(m: ExportMeasurement) -> str:
    q = quantity(m)
    text = fmt_qty(*q) if q else ""
    if m.is_deduction:
        text = f"-{text}"
    return f"{m.annotation}: {text}" if m.annotation and text else (m.annotation or text)


def _draw_text_box(c: canvas.Canvas, x: float, y: float, text: str, size: float, color: Color, rotation: int) -> None:
    if not text:
        return
    face = _font(text, bold=True)
    w = c.stringWidth(text, face, size)
    pad = size * 0.3
    c.saveState()
    c.translate(x, y)
    c.rotate(rotation)  # keep the label upright on a rotated page
    c.setFillColor(Color(1, 1, 1, alpha=0.88))
    c.setStrokeColor(color)
    c.setLineWidth(size * 0.06)
    c.roundRect(-w / 2 - pad, -size * 0.35 - pad, w + 2 * pad, size + 2 * pad, size * 0.25, stroke=1, fill=1)
    c.setFillColor(color)
    c.setFont(face, size)
    c.drawString(-w / 2, -size * 0.25, text)
    c.restoreState()


def _draw_measurement(
    c: canvas.Canvas, m: ExportMeasurement, to_user: Mapper, size: float, rotation: int, opt: PdfOptions
) -> bool:
    pts = [to_user(*p) for p in m.points]
    color = HexColor(m.color)
    line = max(size * 0.16, 0.8)
    c.setStrokeColor(color)
    c.setLineWidth(line)
    label_at: tuple[float, float]
    if m.type in ("area", "volume"):
        if len(pts) < 3:
            return False
        path = c.beginPath()
        path.moveTo(*pts[0])
        for p in pts[1:]:
            path.lineTo(*p)
        path.close()
        if m.is_deduction:
            c.setDash(size * 0.6, size * 0.4)
            c.drawPath(path, stroke=1, fill=0)
            c.setDash()
        else:
            c.setFillColor(color)
            c.setFillAlpha(opt.fill_opacity)
            c.setStrokeAlpha(1)
            c.drawPath(path, stroke=0, fill=1)
            c.setFillAlpha(1)
            c.drawPath(path, stroke=1, fill=0)
        label_at = centroid(pts)
    elif m.type in ("distance", "polyline"):
        if len(pts) < 2:
            return False
        path = c.beginPath()
        path.moveTo(*pts[0])
        for p in pts[1:]:
            path.lineTo(*p)
        c.drawPath(path, stroke=1, fill=0)
        label_at = path_midpoint(pts)
    elif m.type == "count":
        if not pts:
            return False
        c.setFillColor(color)
        for p in pts:
            c.setFillAlpha(0.35)
            c.circle(p[0], p[1], size * 0.55, stroke=0, fill=1)
            c.setFillAlpha(1)
            c.circle(p[0], p[1], size * 0.55, stroke=1, fill=0)
            c.circle(p[0], p[1], size * 0.12, stroke=0, fill=1)
        label_at = (pts[0][0] + size * 1.2, pts[0][1] + size * 1.2)
    else:
        return False
    if opt.labels:
        _draw_text_box(c, label_at[0], label_at[1], _label_text(m), size, color, rotation)
    return True


def _legend_rows(page_ms: list[ExportMeasurement]) -> list[tuple[str, str, str]]:
    """(colour, condition, totals) for the conditions on one sheet."""
    aggs = aggregate(page_ms, lambda m, unit: (m.group_name, unit))
    colors: dict[str, str] = {}
    for m in page_ms:
        colors.setdefault(m.group_name, m.color)
    by_group: dict[str, list[str]] = defaultdict(list)
    for (g, unit), a in sorted(aggs.items(), key=lambda kv: (kv[0][0].lower(), kv[0][1])):
        by_group[g].append(fmt_qty(a.net, unit))
    return [(colors.get(g, "#2563EB"), g, ", ".join(v)) for g, v in by_group.items()]


def _draw_legend(
    c: canvas.Canvas,
    rows: list[tuple[str, str, str]],
    to_user: Mapper,
    vw: float,
    vh: float,
    size: float,
    rotation: int,
    title: str,
) -> None:
    if not rows:
        return
    rows = rows[:14]
    line_h = size * 1.5
    face, bold = _font("Ag"), _font("Ag", bold=True)
    texts = [f"{g}  {tot}" for _c, g, tot in rows]
    width = max(max(c.stringWidth(t, face, size) for t in texts), c.stringWidth(title, bold, size)) + size * 3.2
    height = line_h * (len(rows) + 1) + size
    margin = size * 1.2
    # lower-left of the viewer rectangle, drawn through the mapper so it follows the rotation
    c.saveState()
    ox, oy = to_user(margin, vh - margin)
    c.translate(ox, oy)
    c.rotate(rotation)
    c.setFillColor(Color(1, 1, 1, alpha=0.92))
    c.setStrokeColor(HexColor("#9CA3AF"))
    c.setLineWidth(size * 0.06)
    c.roundRect(0, 0, width, height, size * 0.4, stroke=1, fill=1)
    c.setFillColor(HexColor("#111827"))
    c.setFont(bold, size)
    c.drawString(size * 0.8, height - line_h, title)
    for i, (color, _g, _t) in enumerate(rows):
        y = height - line_h * (i + 2)
        c.setFillColor(HexColor(color))
        c.rect(size * 0.8, y, size * 1.1, size * 0.9, stroke=0, fill=1)
        c.setFillColor(HexColor("#111827"))
        c.setFont(_font(texts[i]), size)
        c.drawString(size * 2.3, y + size * 0.1, texts[i])
    c.restoreState()
    _ = vw


def build_marked_pdf(
    source: bytes,
    measurements: list[ExportMeasurement],
    options: PdfOptions | None = None,
    *,
    title: str = "Takeoff",
) -> tuple[bytes, PdfReport]:
    """Overlay ``measurements`` onto ``source`` and return the new PDF plus a report."""
    opt = options or PdfOptions()
    reader = PdfReader(io.BytesIO(source))
    writer = PdfWriter()
    report = PdfReport(pages_total=len(reader.pages))

    by_page: dict[int, list[ExportMeasurement]] = defaultdict(list)
    for m in measurements:
        if m.is_annotation:
            report.skipped_annotations += 1
        elif not m.points:
            report.skipped_no_geometry += 1
        elif not 1 <= m.page <= len(reader.pages):
            report.skipped_out_of_range += 1
        else:
            by_page[m.page].append(m)

    for idx, page in enumerate(reader.pages, start=1):
        ms = by_page.get(idx, [])
        if not ms and opt.only_marked_pages:
            continue
        # pypdf merges only into pages the writer owns.
        written = writer.add_page(page)
        if ms:
            (x0, y0, x1, y1), rot = page_geometry(page)
            vw, vh = viewport_size(x1 - x0, y1 - y0, rot)
            to_user = viewport_mapper(x0, y0, x1, y1, rot)
            diag = math.hypot(vw, vh)
            size = max(7.0, min(24.0, diag / 260))
            buf = io.BytesIO()
            mb = page.mediabox
            c = canvas.Canvas(buf, pagesize=(float(mb.right) - float(mb.left), float(mb.top) - float(mb.bottom)))
            c.translate(-float(mb.left), -float(mb.bottom))
            drawn = 0
            # areas first so lines and counts stay visible on top of fills
            for m in sorted(ms, key=lambda m: 0 if m.type in ("area", "volume") else 1):
                if _draw_measurement(c, m, to_user, size, rot, opt):
                    drawn += 1
            if opt.legend:
                _draw_legend(c, _legend_rows(ms), to_user, vw, vh, size, rot, f"{title}  p.{idx}")
            c.showPage()
            c.save()
            buf.seek(0)
            written.merge_page(PdfReader(buf).pages[0])
            report.drawn += drawn
            report.pages_marked += 1
            report.per_sheet[idx] = drawn
        report.pages_written += 1

    if opt.summary_page:
        for p in PdfReader(io.BytesIO(_summary_pdf(measurements, report, title))).pages:
            writer.add_page(p)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue(), report


def _summary_pdf(measurements: list[ExportMeasurement], report: PdfReport, title: str) -> bytes:
    """Appended summary: conditions with colour and totals, then per-sheet totals."""
    real = [m for m in measurements if not m.is_annotation]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(595.0, 842.0))
    left, top, bottom = 48.0, 794.0, 56.0
    state = {"y": top}

    def need(h: float) -> None:
        if state["y"] - h < bottom:
            c.showPage()
            state["y"] = top

    def text(s: str, x: float, y: float, size: float = 9, bold: bool = False, color: str = "#111827") -> None:
        c.setFillColor(HexColor(color))
        c.setFont(_font(s, bold), size)
        c.drawString(x, y, s[:110])

    text(f"{title}: takeoff summary", left, state["y"], 16, True)
    state["y"] -= 22
    text(
        f"{len(real)} measurements, {report.drawn} drawn on {report.pages_marked} sheet(s)",
        left,
        state["y"],
        9,
        color="#6B7280",
    )
    state["y"] -= 26

    text("Conditions", left, state["y"], 11, True)
    state["y"] -= 16
    aggs = aggregate(real, lambda m, unit: (m.group_name, unit))
    colors: dict[str, str] = {}
    for m in real:
        colors.setdefault(m.group_name, m.color)
    for (g, unit), a in sorted(aggs.items(), key=lambda kv: (kv[0][0].lower(), kv[0][1])):
        need(16)
        c.setFillColor(HexColor(colors.get(g, "#2563EB")))
        c.rect(left, state["y"] - 1, 9, 9, stroke=0, fill=1)
        text(g, left + 16, state["y"])
        text(f"{fmt_qty(a.net, unit)}", left + 300, state["y"])
        text(f"{a.rows} rows", left + 430, state["y"], 8, color="#6B7280")
        state["y"] -= 14

    state["y"] -= 14
    need(30)
    text("By sheet", left, state["y"], 11, True)
    state["y"] -= 16
    pages: dict[int, list[ExportMeasurement]] = defaultdict(list)
    for m in real:
        pages[m.page].append(m)
    for page in sorted(pages):
        sums: dict[str, Decimal] = defaultdict(Decimal)
        for (_g, unit), a in aggregate(pages[page], lambda m, unit: (m.group_name, unit)).items():
            sums[unit] += a.net
        need(16)
        text(f"Sheet {page}", left, state["y"], 9, True)
        text(", ".join(fmt_qty(v, u) for u, v in sorted(sums.items())), left + 70, state["y"])
        state["y"] -= 14

    outside = sum(1 for m in real if not m.points)
    if outside:
        state["y"] -= 10
        need(16)
        text(
            f"{outside} quantities were measured outside the viewer and have no shape on a sheet; they are included above.",
            left,
            state["y"],
            8,
            color="#B45309",
        )
    _ = pretty_unit
    c.showPage()
    c.save()
    return buf.getvalue()
