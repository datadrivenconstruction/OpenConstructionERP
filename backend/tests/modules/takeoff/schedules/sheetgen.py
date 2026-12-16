# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Generates drawing sheets with known tables, so extraction is checked against what was drawn.

Every drawn cell records its rectangle in displayed page space (top-left origin, points), through the
same translate/rotate the PDF gets, so a test can compare an extracted citation box with the truth,
including on rotated tables and rotated pages.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from reportlab.pdfgen import canvas

PAGE_W, PAGE_H = 1190.0, 842.0  # A3 landscape in points


@dataclass
class Placed:
    """Where a piece of text really is (displayed page space, top-left origin)."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float


@dataclass
class Sheet:
    path: Path
    cells: dict[tuple[int, int, int], Placed] = field(default_factory=dict)  # (table, r, c) -> Placed
    tags: list[Placed] = field(default_factory=list)
    pages: int = 1


class Pen:
    """Canvas wrapper that tracks one affine transform (translate then rotate) to report page-space boxes."""

    def __init__(
        self,
        c: canvas.Canvas,
        page_h: float,
        tx: float = 0,
        ty: float = 0,
        deg: float = 0,
        page_rotate: int = 0,
        crop: tuple[float, float, float, float] | None = None,
    ) -> None:
        self.c, self.page_h, self.tx, self.ty = c, page_h, tx, ty
        self.th = math.radians(deg)
        self.page_rotate = page_rotate
        self.crop = crop

    def to_page(self, lx: float, ly: float) -> tuple[float, float]:
        """Local (y up) point to displayed page space (y down)."""
        x = self.tx + lx * math.cos(self.th) - ly * math.sin(self.th)
        y = self.ty + lx * math.sin(self.th) + ly * math.cos(self.th)
        y = self.page_h - y
        if self.crop:  # displayed page starts at the crop box corner
            x -= self.crop[0]
            y -= PAGE_H - self.crop[3]
        w = (self.crop[2] - self.crop[0]) if self.crop else PAGE_W
        h = (self.crop[3] - self.crop[1]) if self.crop else PAGE_H
        if self.page_rotate == 90:
            x, y = h - y, x
        elif self.page_rotate == 180:
            x, y = w - x, h - y
        elif self.page_rotate == 270:
            x, y = y, w - x
        return x, y

    def box(self, lx0: float, ly0: float, lx1: float, ly1: float) -> tuple[float, float, float, float]:
        pts = [self.to_page(x, y) for x, y in ((lx0, ly0), (lx1, ly0), (lx0, ly1), (lx1, ly1))]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return min(xs), min(ys), max(xs), max(ys)

    def __enter__(self) -> Pen:
        self.c.saveState()
        self.c.translate(self.tx, self.ty)
        self.c.rotate(math.degrees(self.th))
        return self

    def __exit__(self, *exc: object) -> None:
        self.c.restoreState()


def draw_table(
    pen: Pen,
    sheet: Sheet,
    index: int,
    x: float,
    y_top: float,
    col_w: list[float],
    rows: list[list[str]],
    *,
    row_h: float = 16.0,
    merges: tuple[tuple[int, int, int, int], ...] = (),
    ruled: bool = True,
    caption: str | None = None,
    font: str = "Helvetica",
    size: float = 8.0,
    align: str = "left",
) -> None:
    """Draw a table in the pen's local frame; (x, y_top) is its top-left corner, y up."""
    c = pen.c
    merged_into: dict[tuple[int, int], tuple[int, int, int, int]] = {}
    for r0, c0, rs, cs in merges:
        for r in range(r0, r0 + rs):
            for cc in range(c0, c0 + cs):
                merged_into[(r, cc)] = (r0, c0, rs, cs)
    xs = [x]
    for w in col_w:
        xs.append(xs[-1] + w)
    ys = [y_top - i * row_h for i in range(len(rows) + 1)]
    c.setFont(font, size)
    if caption:
        c.setFont(font + "-Bold" if font == "Helvetica" else font, size + 2)
        c.drawString(x, y_top + 6, caption)
        c.setFont(font, size)
    if ruled:
        c.setLineWidth(0.6)
        for r in range(len(rows) + 1):
            for cc in range(len(col_w)):
                # a horizontal edge is absent inside a merged block
                top = merged_into.get((r - 1, cc)) if r > 0 else None
                bot = merged_into.get((r, cc)) if r < len(rows) else None
                if top is not None and top == bot:
                    continue
                c.line(xs[cc], ys[r], xs[cc + 1], ys[r])
        for cc in range(len(col_w) + 1):
            for r in range(len(rows)):
                left = merged_into.get((r, cc - 1)) if cc > 0 else None
                right = merged_into.get((r, cc)) if cc < len(col_w) else None
                if left is not None and left == right:
                    continue
                c.line(xs[cc], ys[r], xs[cc], ys[r + 1])
    for r, row in enumerate(rows):
        for cc, text in enumerate(row):
            m = merged_into.get((r, cc))
            if m is not None and (m[0], m[1]) != (r, cc):
                continue
            rs, cs = (m[2], m[3]) if m else (1, 1)
            x0, x1 = xs[cc], xs[cc + cs]
            y1, y0 = ys[r], ys[r + rs]
            if not text:
                continue
            lines = text.split("\n")
            tw = max(c.stringWidth(t, font, size) for t in lines)
            th = size * 1.15 * len(lines)
            if align == "center" or m:
                tx = (x0 + x1) / 2 - tw / 2
            else:
                tx = x0 + 3
            ty_first = (y0 + y1) / 2 + th / 2 - size * 0.85
            for k, t in enumerate(lines):
                c.drawString(tx, ty_first - k * size * 1.15, t)
            bx0, by0, bx1, by1 = pen.box(
                tx, ty_first - (len(lines) - 1) * size * 1.15 - size * 0.2, tx + tw, ty_first + size * 0.8
            )
            sheet.cells[(index, r, cc)] = Placed(text, bx0, by0, bx1, by1)


def title_block(c: canvas.Canvas, number: str, title: str, rev: str = "B", scale: str = "1:100") -> None:
    x0, y0 = PAGE_W - 260, 20
    c.setLineWidth(0.8)
    c.rect(x0, y0, 240, 110)
    c.line(x0, y0 + 60, x0 + 240, y0 + 60)
    c.setFont("Helvetica", 6)
    c.drawString(x0 + 5, y0 + 100, "SHEET TITLE")
    c.drawString(x0 + 5, y0 + 50, "SHEET NUMBER")
    c.drawString(x0 + 130, y0 + 50, "REVISION")
    c.drawString(x0 + 5, y0 + 20, "SCALE")
    c.setFont("Helvetica-Bold", 12)
    c.drawString(x0 + 5, y0 + 80, title)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(x0 + 5, y0 + 30, number)
    c.setFont("Helvetica", 12)
    c.drawString(x0 + 130, y0 + 30, f"REV {rev}")
    c.drawString(x0 + 50, y0 + 8, scale)


def apply_rotation(path: Path, rotate: int) -> None:
    """Set /Rotate on every page of a finished PDF (the page keeps its media box, as a real rotated sheet does)."""
    if not rotate:
        return
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(str(path))
    writer = PdfWriter()
    for pg in reader.pages:
        pg.rotate(rotate)
        writer.add_page(pg)
    with path.open("wb") as fh:
        writer.write(fh)


def new_pdf(path: Path, *, rotate: int = 0, crop: tuple[float, float, float, float] | None = None) -> canvas.Canvas:
    c = canvas.Canvas(str(path), pagesize=(PAGE_W, PAGE_H))
    if crop:
        c.setCropBox(crop)
    return c


# ── Ready-made sheets ───────────────────────────────────────────────────────


def table_sheet(
    path: Path,
    rows: list[list[str]],
    col_w: list[float],
    *,
    caption: str | None,
    number: str = "A-601",
    title: str = "SCHEDULES",
    merges: tuple[tuple[int, int, int, int], ...] = (),
    ruled: bool = True,
    rotate_table: int = 0,
    page_rotate: int = 0,
    font: str = "Helvetica",
    row_h: float = 16.0,
    crop: tuple[float, float, float, float] | None = None,
) -> Sheet:
    """One sheet holding one table (table index 0) and a title block."""
    sheet = Sheet(path)
    c = new_pdf(path, crop=crop)
    title_block(c, number, title)
    if rotate_table:
        pen = Pen(c, PAGE_H, tx=140, ty=120, deg=rotate_table, page_rotate=page_rotate, crop=crop)
    else:
        pen = Pen(c, PAGE_H, tx=60, ty=PAGE_H - 140, page_rotate=page_rotate, crop=crop)
    with pen:
        draw_table(
            pen, sheet, 0, 0, 0, col_w, rows, ruled=ruled, caption=caption, merges=merges, font=font, row_h=row_h
        )
    c.showPage()
    c.save()
    apply_rotation(path, page_rotate)
    return sheet


def find_unicode_font() -> str | None:
    """A TTF with Cyrillic and Latin-extended glyphs, or None when the machine has none."""
    import os

    cands = [
        os.environ.get("TAKEOFF_TEST_FONT", ""),
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans.ttf",
        "/Library/Fonts/Arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ]
    for p in cands:
        if p and Path(p).is_file():
            return p
    return None


def register_unicode_font() -> str | None:
    p = find_unicode_font()
    if not p:
        return None
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if "TkUni" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("TkUni", p))
    return "TkUni"


DOOR_HEADER_METRIC = ["MARK", "TYPE", "WIDTH", "HEIGHT", "MATERIAL", "FIRE RATING", "HARDWARE SET", "QTY"]
DOOR_ROWS_METRIC = [
    ["D01", "Single flush", "900", "2100", "Solid core timber", "EI30", "HW-1", "12"],
    ["D02", "Single flush", "1000", "2100", "Solid core timber", "EI60", "HW-2", "4"],
    ["D03", "Double leaf", "1800", "2100", "Steel", "EI90", "HW-3", "2"],
    ["D04", "Sliding glazed", "2400", "2400", "Aluminium", "", "HW-4", "1"],
]
DOOR_COLS = [44.0, 90.0, 46.0, 46.0, 110.0, 62.0, 78.0, 34.0]

# window schedule in feet and inches, two-level header ("SIZE" over W and H), no rules
WINDOW_ROWS_IMPERIAL = [
    ["MARK", "TYPE", "SIZE", "", "GLAZING", "SILL HT"],
    ["", "", "W", "H", "", ""],
    ["W1", "Fixed", "3'-0\"", "4'-0\"", "Double low-e", "3'-0\""],
    ["W2", "Casement", "2'-6 1/2\"", "5'-0\"", "Double low-e", "2'-8\""],
    ["W3", "Slider", "6'-0\"", "4'-0\"", "Triple", "3'-0\""],
]
WINDOW_COLS = [44.0, 80.0, 60.0, 60.0, 100.0, 60.0]
WINDOW_MERGES = ((0, 2, 1, 2), (0, 0, 2, 1), (0, 1, 2, 1), (0, 4, 2, 1), (0, 5, 2, 1))

HARDWARE_ROWS = [
    ["SET", "ITEM", "QTY", "FINISH"],
    ["HW-1", "Butt hinge", "3", "SS"],
    ["", "Lockset", "1", "SS"],
    ["", "Door closer", "1", "SIL"],
    ["HW-2", "Butt hinge", "3", "SS"],
    ["", "Lockset", "1", "SS"],
    ["", "Door closer", "1", "SIL"],
    ["", "Panic bar", "1", "SIL"],
    ["HW-3", "Pivot hinge", "2", "BRZ"],
    ["", "Flush bolt", "2", "BRZ"],
]
HARDWARE_COLS = [60.0, 120.0, 40.0, 60.0]
HARDWARE_MERGES = ((1, 0, 3, 1), (4, 0, 4, 1), (8, 0, 2, 1))

FINISH_ROWS = [
    ["ROOM NO", "ROOM NAME", "FLOOR FINISH", "WALL FINISH", "CEILING FINISH", "BASE"],
    ["LEVEL 1", "", "", "", "", ""],
    ["101", "Lobby", "Porcelain tile", "Paint P1", "Gypsum board", "Tile"],
    ["102", "Office", "Carpet tile", "Paint P1", "Acoustic tile", "Rubber"],
    ["LEVEL 2", "", "", "", "", ""],
    ["201", "Open office", "Carpet tile", "Paint P2", "Acoustic tile", "Rubber"],
    ["202", "WC", "Porcelain tile", "Ceramic tile", "Moisture board", "Tile"],
]
FINISH_COLS = [56.0, 90.0, 100.0, 90.0, 100.0, 60.0]
FINISH_MERGES = ((1, 0, 1, 6), (4, 0, 1, 6))


def door_schedule_sheet(
    path: Path, *, ruled: bool = True, rotate_table: int = 0, page_rotate: int = 0, crop=None
) -> Sheet:
    return table_sheet(
        path,
        [DOOR_HEADER_METRIC, *DOOR_ROWS_METRIC],
        DOOR_COLS,
        caption="DOOR SCHEDULE",
        number="A-601",
        title="DOOR SCHEDULE",
        ruled=ruled,
        rotate_table=rotate_table,
        page_rotate=page_rotate,
        crop=crop,
    )


def _tag(
    c: canvas.Canvas,
    sheet: Sheet,
    text: str,
    cx: float,
    cy_up: float,
    *,
    shape: str | None = "circle",
    swing: bool = True,
) -> None:
    """A door or window tag with its enclosing mark and a swing arc; cy_up is measured from the bottom."""
    r = 9.0
    c.setLineWidth(0.7)
    if shape == "circle":
        c.circle(cx, cy_up, r)
    elif shape == "rect":
        c.rect(cx - r, cy_up - r * 0.7, 2 * r, 1.4 * r)
    c.setFont("Helvetica", 7)
    tw = c.stringWidth(text, "Helvetica", 7)
    c.drawString(cx - tw / 2, cy_up - 2.4, text)
    if swing:
        c.arc(cx + 14, cy_up - 12, cx + 38, cy_up + 12, 90, 90)
    sheet.tags.append(Placed(text, cx - tw / 2, PAGE_H - (cy_up + 5.6), cx + tw / 2, PAGE_H - (cy_up - 2.4)))


def project_set(path: Path) -> Sheet:
    """Three sheets: a plan with tags and references, schedules, and a details sheet."""
    sheet = Sheet(path, pages=3)
    c = new_pdf(path)
    # A-101: plan
    title_block(c, "A-101", "FIRST FLOOR PLAN")
    c.setFont("Helvetica", 9)
    c.rect(80, 200, 700, 440)
    c.drawString(90, 700, "FIRST FLOOR PLAN 1:100")
    plan_tags = [
        ("D01", 150, 300),
        ("D01", 300, 300),
        ("D01", 450, 300),
        ("D02", 200, 450),
        ("D02", 520, 450),
        ("D03", 650, 520),
    ]
    for text, x, y in plan_tags:
        _tag(c, sheet, text, x, y)
    for text, x, y in (("W1", 120, 600), ("W1", 400, 600), ("W2", 700, 330)):
        _tag(c, sheet, text, x, y, shape="rect", swing=False)
    c.setFont("Helvetica", 8)
    c.drawString(300, 560, "2100")  # a dimension
    c.drawString(330, 520, "D04 TO BE CONFIRMED ON SITE")  # a mark in running text: not a tag
    c.drawString(560, 250, "3/A-501")
    c.drawString(560, 230, "SEE SHEET A-601 FOR SCHEDULES")
    c.showPage()
    # A-601: schedules
    title_block(c, "A-601", "SCHEDULES")
    sh = Sheet(path)
    pen = Pen(c, PAGE_H, tx=60, ty=PAGE_H - 140)
    with pen:
        draw_table(pen, sh, 0, 0, 0, DOOR_COLS, [DOOR_HEADER_METRIC, *DOOR_ROWS_METRIC], caption="DOOR SCHEDULE")
    pen2 = Pen(c, PAGE_H, tx=60, ty=PAGE_H - 330)
    with pen2:
        draw_table(
            pen2, sh, 1, 0, 0, HARDWARE_COLS, HARDWARE_ROWS, caption="DOOR HARDWARE SCHEDULE", merges=HARDWARE_MERGES
        )
    sheet.cells.update(sh.cells)
    c.showPage()
    # A-501: details
    title_block(c, "A-501", "DOOR DETAILS")
    c.setFont("Helvetica", 9)
    c.drawString(100, 600, "DETAIL 3 - HEAD")
    c.showPage()
    c.save()
    return sheet
