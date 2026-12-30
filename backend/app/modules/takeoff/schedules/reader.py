# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""PDF text layer and vector marks into ``geometry.Page`` records.

The only module here that imports a PDF library. Coordinates leave this file in
the displayed orientation of the page (rotation applied, crop box origin
removed), origin top-left, in points, so the viewer can paint them with a plain
scale. A page that carries no text layer comes back with no words and
``source == "text"``; the OCR lane supplies words through ``page_from_words``.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterable, Iterator
from typing import Any

from app.modules.takeoff.schedules.geometry import Box, Page, Segment, Shape, Word, quantize_angle

# Primitive budget per page, the same idea as the takeoff upload's density guard.
OBJECT_BUDGET = 400_000
_MAX_SHAPE_SIDE = 80.0  # points: a tag bubble or a door-swing arc is small


def page_from_words(
    number: int,
    width: float,
    height: float,
    words: Iterable[Word],
    *,
    segments: Iterable[Segment] = (),
    shapes: Iterable[Shape] = (),
    source: str = "ocr",
) -> Page:
    """Build a page from an external reader (OCR, a CAD sheet), so scans use the same pipeline."""
    return Page(number, width, height, list(words), list(segments), list(shapes), source)


def _chars_to_words(chars: list[dict[str, Any]], ox: float, oy: float) -> list[Word]:
    """Group characters into words per reading direction."""
    groups: dict[int, list[dict[str, Any]]] = {}
    for ch in chars:
        m = ch.get("matrix") or (1, 0, 0, 1, 0, 0)
        a, b = float(m[0]), float(m[1])
        if a == 0 and b == 0:
            continue
        ang = quantize_angle(math.degrees(math.atan2(b, a)))
        if ang is None:
            continue
        groups.setdefault(ang, []).append(ch)
    words: list[Word] = []
    for ang, items in groups.items():
        # Order along the reading direction inside each line; the key is the line coordinate then the run coordinate.
        def key(ch: dict[str, Any], ang: int = ang) -> tuple[float, float]:
            x0, x1, t, bt = ch["x0"] - ox, ch["x1"] - ox, ch["top"] - oy, ch["bottom"] - oy
            cx, cy = (x0 + x1) / 2, (t + bt) / 2
            if ang == 0:
                return (round(cy, 0), cx)
            if ang == 180:
                return (round(cy, 0), -cx)
            if ang == 90:
                return (round(cx, 0), -cy)
            return (round(cx, 0), cy)

        run: list[dict[str, Any]] = []
        prev: dict[str, Any] | None = None

        def flush(run: list[dict[str, Any]], ang: int = ang) -> None:
            text = "".join(c["text"] for c in run).strip()
            if not text:
                return
            x0 = min(c["x0"] for c in run) - ox
            x1 = max(c["x1"] for c in run) - ox
            t = min(c["top"] for c in run) - oy
            bt = max(c["bottom"] for c in run) - oy
            size = max(float(c.get("size") or 0) for c in run)
            words.append(Word(text, Box(x0, t, x1, bt), ang, size))

        for ch in sorted(items, key=key):
            if ch["text"].isspace():
                flush(run)
                run = []
                prev = None
                continue
            if prev is not None:
                size = max(float(prev.get("size") or 0), float(ch.get("size") or 0), 1.0)
                # distance along the reading direction between the end of prev and the start of ch
                if ang in (0, 180):
                    same_line = abs((prev["top"] + prev["bottom"]) - (ch["top"] + ch["bottom"])) <= size
                    gap = (ch["x0"] - prev["x1"]) if ang == 0 else (prev["x0"] - ch["x1"])
                else:
                    same_line = abs((prev["x0"] + prev["x1"]) - (ch["x0"] + ch["x1"])) <= size
                    gap = (prev["top"] - ch["bottom"]) if ang == 90 else (ch["top"] - prev["bottom"])
                if not same_line or gap > 0.32 * size:
                    flush(run)
                    run = []
            run.append(ch)
            prev = ch
        flush(run)
    return words


def _segments_of(page: Any, ox: float, oy: float) -> Iterator[Segment]:
    for ln in page.lines:
        pts = ln.get("pts")
        if pts and len(pts) >= 2:
            for p, q in zip(pts, pts[1:], strict=False):
                yield Segment(p[0] - ox, p[1] - oy, q[0] - ox, q[1] - oy)
        else:
            yield Segment(ln["x0"] - ox, ln["top"] - oy, ln["x1"] - ox, ln["bottom"] - oy)
    for r in page.rects:
        x0, x1, t, b = r["x0"] - ox, r["x1"] - ox, r["top"] - oy, r["bottom"] - oy
        w, h = x1 - x0, b - t
        if w <= 0 and h <= 0:
            continue
        if min(w, h) <= 1.2:  # a filled hairline is a rule
            if w >= h:
                yield Segment(x0, (t + b) / 2, x1, (t + b) / 2)
            else:
                yield Segment((x0 + x1) / 2, t, (x0 + x1) / 2, b)
        else:  # an outlined box contributes its four edges
            yield Segment(x0, t, x1, t)
            yield Segment(x0, b, x1, b)
            yield Segment(x0, t, x0, b)
            yield Segment(x1, t, x1, b)


def _shape_of(c: dict[str, Any], ox: float, oy: float) -> Shape | None:
    x0, x1, t, b = c["x0"] - ox, c["x1"] - ox, c["top"] - oy, c["bottom"] - oy
    w, h = x1 - x0, b - t
    if w < 2 or h < 2 or max(w, h) > _MAX_SHAPE_SIDE:
        return None
    pts = c.get("pts") or []
    ratio = w / h if h else 0
    box = Box(x0, t, x1, b)
    if len(pts) >= 12 and 0.8 <= ratio <= 1.25:
        return Shape(box, "circle")
    if 5 <= len(pts) <= 8 and 0.7 <= ratio <= 1.4 and c.get("fill") is not None:
        return Shape(box, "polygon")
    if len(pts) >= 4 and ratio > 0.7 and ratio < 1.4:
        return Shape(box, "arc")
    return None


def read_pdf_pages(
    path: str,
    *,
    pages: Iterable[int] | None = None,
    max_pages: int | None = None,
    deadline: float | None = None,
) -> Iterator[Page]:
    """Yield one ``Page`` per sheet. Runs in the extraction worker, never on the event loop.

    A sheet not reached by ``deadline`` (``time.monotonic``) comes back empty with
    ``unread`` set, so a long set still returns what was read.
    """
    import pdfplumber

    wanted = set(pages) if pages is not None else None
    with pdfplumber.open(path) as pdf:
        total = len(pdf.pages)
        limit = total if max_pages is None else min(total, max_pages)
        for i in range(limit):
            number = i + 1
            if wanted is not None and number not in wanted:
                continue
            if deadline is not None and time.monotonic() > deadline:
                yield Page(number, 1.0, 1.0, [], [], [], unread="time")
                continue
            pg = pdf.pages[i]
            try:
                yield _read_page(pg, number)
            finally:
                pg.close() if hasattr(pg, "close") else None
                if hasattr(pg, "flush_cache"):
                    pg.flush_cache()


def _read_page(pg: Any, number: int) -> Page:
    # The viewer paints the crop box; pdfplumber's own bbox is the media box.
    cb = getattr(pg, "cropbox", None) or pg.bbox
    ox, oy = float(cb[0]), float(cb[1])
    width, height = float(cb[2]) - ox, float(cb[3]) - oy
    chars = pg.chars
    n_objects = len(chars) + len(pg.lines) + len(pg.rects) + len(pg.curves)
    dense = n_objects > OBJECT_BUDGET
    words = _chars_to_words(chars, ox, oy)
    segments: list[Segment] = []
    shapes: list[Shape] = []
    if not dense:
        segments = list(_segments_of(pg, ox, oy))
        for c in pg.curves:
            s = _shape_of(c, ox, oy)
            if s is not None:
                shapes.append(s)
        for r in pg.rects:
            w, h = r["x1"] - r["x0"], r["bottom"] - r["top"]
            if 4 <= w <= _MAX_SHAPE_SIDE and 4 <= h <= _MAX_SHAPE_SIDE:
                shapes.append(Shape(Box(r["x0"] - ox, r["top"] - oy, r["x1"] - ox, r["bottom"] - oy), "rect"))
    return Page(number, width, height, words, segments, shapes, "text", dense)
