# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Detector adapters: every one takes the sheet through the production path.

A detector registers here as ``name -> callable(ctx)``; other lanes add their
own (one-click area, line fitting) and score through :mod:`.metrics`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from app.modules.takeoff import recognize, scale_detect
from app.modules.takeoff.vector import symbols as symbol_search
from app.modules.takeoff.vector.extract import from_drawings
from app.modules.takeoff.vector.model import VectorPage


@dataclass
class SheetCtx:
    """One sheet read the way production reads it."""

    pdf: bytes
    truth: dict[str, Any]
    drawings: list[Any] = field(default_factory=list)
    text: str = ""
    page: VectorPage | None = None
    seconds_extract: float = 0.0


def load_sheet(pdf: bytes, truth: dict[str, Any]) -> SheetCtx:
    import time

    from app.core import pdf_reader

    t0 = time.perf_counter()
    doc = pdf_reader.open_pdf(pdf)
    try:
        pg = doc[0]
        drawings = pg.drawings()
        text = pg.text()
        w, h = pg.width, pg.height
    finally:
        doc.close()
    page = from_drawings(drawings, w, h)
    return SheetCtx(pdf, truth, drawings, text, page, time.perf_counter() - t0)


# ── symbols ─────────────────────────────────────────────────────────────────


def symbols_search(
    ctx: SheetCtx, seed_inst: dict[str, Any], *, mode: str = "box", params: symbol_search.SearchParams | None = None
):
    assert ctx.page is not None
    if mode == "click":
        seed = symbol_search.seed_from_click(ctx.page, seed_inst["x"], seed_inst["y"])
    else:
        seed = symbol_search.seed_from_box(ctx.page, tuple(seed_inst["bbox"]))
    if seed is None:
        return None, []
    res = symbol_search.find_symbols(ctx.page, seed, params)
    return res, [(h.x, h.y) for h in res.hits]


def symbols_baseline(ctx: SheetCtx, seed_inst: dict[str, Any]) -> list[tuple[float, float]]:
    """The shipped size-signature search, clicked at the seed centre."""
    out = recognize.find_similar_symbols(ctx.drawings, seed_inst["x"], seed_inst["y"])
    return [(h["x"], h["y"]) for h in out.get("hits", [])]


# ── scale ───────────────────────────────────────────────────────────────────


def scale_from_text(ctx: SheetCtx) -> int | None:
    best, _ = scale_detect.detect_best_scale([{"page": 1, "text": ctx.text}])
    return best.ratio if best else None


# ── areas and lengths (shipped detectors, the baseline for one-click work) ──


def areas_baseline(ctx: SheetCtx) -> list[dict[str, Any]]:
    ppm = ctx.truth["scale"]["pt_per_m"]
    out = []
    for c in recognize.recognize_candidates(ctx.drawings, ppm, max_candidates=500):
        if c.get("type") != "area":
            continue
        pts = c["points"]
        xs = [p["x"] for p in pts]
        ys = [p["y"] for p in pts]
        value = c.get("value")
        if value is None:
            continue
        out.append({"cx": sum(xs) / len(xs), "cy": sum(ys) / len(ys), "area_m2": float(value)})
    return out


def lengths_baseline(ctx: SheetCtx) -> list[float]:
    ppm = ctx.truth["scale"]["pt_per_m"]
    out = []
    for c in recognize.recognize_candidates(ctx.drawings, ppm, max_candidates=500):
        if c.get("type") == "distance" and c.get("value") is not None:
            out.append(float(c["value"]))
    return out


def clamp_deg(d: float) -> float:
    return d % 360.0 if math.isfinite(d) else 0.0
