# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Turn ``PdfPage.drawings()`` output into a :class:`VectorPage`."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from . import geometry as geo
from .model import VectorPage

_JOIN_TOL = 1e-3


def _xy(p: Any) -> tuple[float, float]:
    return float(p[0]), float(p[1])


def _rect_pts(r: Any) -> list[tuple[float, float]]:
    x0, y0, x1, y1 = (float(v) for v in r)
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _rgb(c: Any) -> tuple[float, float, float]:
    try:
        if c is not None and len(c) == 3:
            return float(c[0]), float(c[1]), float(c[2])
        if c is not None and len(c) == 1:
            return (float(c[0]),) * 3
    except TypeError:
        pass
    return (0.0, 0.0, 0.0)


def from_drawings(drawings: list[Any], width: float = 0.0, height: float = 0.0) -> VectorPage:  # noqa: C901
    """Normalise a ``drawings()`` list: flatten curves, fit circles, collect fills."""
    seg_rows: list[tuple[float, float, float, float]] = []
    seg_path: list[int] = []
    seg_curve: list[bool] = []
    p_bbox: list[tuple[float, float, float, float]] = []
    p_w: list[float] = []
    p_fill: list[bool] = []
    p_stroke: list[bool] = []
    p_rgb: list[tuple[float, float, float]] = []
    circles: list[tuple[float, float, float, float, int]] = []
    fills: list[tuple[int, list[np.ndarray]]] = []

    for raw in drawings or []:
        get = raw.get if isinstance(raw, dict) else lambda k, d=None, r=raw: getattr(r, k, d)  # noqa: E731
        items = get("items")
        if not items:
            continue
        kind = str(get("type") or "s")
        filled, stroked = "f" in kind, "s" in kind
        row = len(p_bbox)
        subs: list[list[tuple[float, float]]] = []
        sub_curve: list[bool] = []
        cur: list[tuple[float, float]] = []
        cur_curve = False
        lo_x = lo_y = math.inf
        hi_x = hi_y = -math.inf

        def flush() -> None:
            nonlocal cur, cur_curve
            if len(cur) >= 2:
                subs.append(cur)
                sub_curve.append(cur_curve)
            cur, cur_curve = [], False

        def add_seg(a: tuple[float, float], b: tuple[float, float], curve: bool) -> None:
            seg_rows.append((a[0], a[1], b[0], b[1]))
            seg_path.append(row)
            seg_curve.append(curve)

        for it in items:
            op = it[0]
            if op == "l":
                a, b = _xy(it[1]), _xy(it[2])
                if cur and math.hypot(cur[-1][0] - a[0], cur[-1][1] - a[1]) > _JOIN_TOL:
                    flush()
                if not cur:
                    cur.append(a)
                cur.append(b)
                add_seg(a, b, False)
            elif op == "c":
                pts = geo.flatten_cubic(_xy(it[1]), _xy(it[2]), _xy(it[3]), _xy(it[4]))
                a = (float(pts[0, 0]), float(pts[0, 1]))
                if cur and math.hypot(cur[-1][0] - a[0], cur[-1][1] - a[1]) > _JOIN_TOL:
                    flush()
                if not cur:
                    cur.append(a)
                cur_curve = True
                for q0, q1 in zip(pts[:-1], pts[1:], strict=True):
                    add_seg((float(q0[0]), float(q0[1])), (float(q1[0]), float(q1[1])), True)
                cur.extend((float(x), float(y)) for x, y in pts[1:])
            elif op in ("re", "qu"):
                flush()
                if op == "re":
                    ring = _rect_pts(it[1])
                else:
                    q = it[1]
                    ring = [_xy(q.ul), _xy(q.ur), _xy(q.lr), _xy(q.ll)] if hasattr(q, "ul") else [_xy(p) for p in q]
                for k in range(4):
                    add_seg(ring[k], ring[(k + 1) % 4], False)
                subs.append([*ring, ring[0]])
                sub_curve.append(False)
        flush()
        for ring in subs:
            xs = [p[0] for p in ring]
            ys = [p[1] for p in ring]
            lo_x, hi_x = min(lo_x, min(xs)), max(hi_x, max(xs))
            lo_y, hi_y = min(lo_y, min(ys)), max(hi_y, max(ys))
        if not subs:
            continue
        p_bbox.append((lo_x, lo_y, hi_x, hi_y))
        p_w.append(float(get("width") or 0.0))
        p_fill.append(filled)
        p_stroke.append(stroked)
        p_rgb.append(_rgb(get("fill") if filled and not stroked else get("color") or get("fill")))
        if filled:
            polys = [np.asarray(s, dtype=np.float64) for s in subs if len(s) >= 3]
            if polys:
                fills.append((row, polys))
        for ring, curved in zip(subs, sub_curve, strict=True):
            if not curved:
                continue
            arr = np.asarray(ring, dtype=np.float64)
            fit = geo.fit_circle(arr)
            if fit is None:
                continue
            cx, cy, r, res = fit
            span = geo.arc_span_deg(arr, cx, cy)
            if r > 0.2 and res <= 0.03 * r + 0.05 and span >= 60.0:
                circles.append((cx, cy, r, span, row))

    seg = np.asarray(seg_rows, dtype=np.float64).reshape(-1, 4)
    keep = np.hypot(seg[:, 2] - seg[:, 0], seg[:, 3] - seg[:, 1]) > 1e-9
    page = VectorPage(
        width=float(width),
        height=float(height),
        seg=seg[keep],
        seg_path=np.asarray(seg_path, dtype=np.int32)[keep],
        seg_curve=np.asarray(seg_curve, dtype=bool)[keep],
        path_bbox=np.asarray(p_bbox, dtype=np.float64).reshape(-1, 4),
        path_width=np.asarray(p_w, dtype=np.float64),
        path_filled=np.asarray(p_fill, dtype=bool),
        path_stroked=np.asarray(p_stroke, dtype=bool),
        path_rgb=np.asarray(p_rgb, dtype=np.float64).reshape(-1, 3),
        circles=np.asarray(circles, dtype=np.float64).reshape(-1, 5),
        fills=fills,
    )
    if page.width <= 0 or page.height <= 0:
        _, _, x1, y1 = page.bounds()
        page.width, page.height = x1, y1
    return page


def extract_page(source: str | Path | bytes, page_index: int = 0) -> VectorPage:
    """Read one page of a PDF (path or bytes) into a :class:`VectorPage`."""
    from app.core import pdf_reader  # noqa: PLC0415 - heavy import kept lazy

    data = Path(source).read_bytes() if isinstance(source, (str, Path)) else bytes(source)
    pdf = pdf_reader.open_pdf(data)
    try:
        page = pdf[page_index]
        return from_drawings(page.drawings(), page.width, page.height)
    finally:
        pdf.close()
