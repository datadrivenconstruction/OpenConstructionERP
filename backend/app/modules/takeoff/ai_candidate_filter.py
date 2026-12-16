# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Drop AI takeoff candidates that are not drawn work before anything is stored.

A vector page carries much more closed geometry than takeoff items: boxes around words, hatch
and border paths, the title block frame, the same path painted twice. Each rule below names
one such source; the run record keeps the count per rule so the reviewer sees what was dropped.
Quantities stay metric-canonical (stored values are m, m2); thresholds are set per unit system
so an imperial project gets round imperial minimums.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SQFT_PER_M2 = 10.7639104
FT_PER_M = 3.28083990

REASONS = ("text_box", "tiny", "duplicate", "too_complex", "page_frame", "unclassified")


@dataclass
class FilterConfig:
    """Thresholds; areas in m2 and lengths in m (the stored unit)."""

    min_area_m2: float = 0.5
    min_length_m: float = 0.3
    max_vertices: int = 2000
    # Share of a candidate's box covered by word boxes above which it is a text box.
    text_cover: float = 0.3
    # A candidate spanning this share of both page sides is a border or title block frame.
    frame_span: float = 0.85
    keep_unclassified: bool = False

    @classmethod
    def for_units(cls, unit_system: str | None, **overrides: Any) -> FilterConfig:
        """Defaults in the project's unit system: 5 sq ft / 1 ft imperial, 0.5 m2 / 0.3 m metric."""
        cfg = cls()
        if unit_system == "imperial":
            cfg.min_area_m2 = 5.0 / SQFT_PER_M2
            cfg.min_length_m = 1.0 / FT_PER_M
        for k, v in overrides.items():
            if v is not None and hasattr(cfg, k):
                setattr(cfg, k, type(getattr(cfg, k))(v))
        return cfg


def _bbox(points: list[dict[str, float]]) -> tuple[float, float, float, float]:
    xs = [p["x"] for p in points]
    ys = [p["y"] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _text_cover(box: tuple[float, float, float, float], words: list[tuple[float, float, float, float, str]]) -> float:
    area = max((box[2] - box[0]) * (box[3] - box[1]), 1e-9)
    covered = sum(_overlap(box, (w[0], w[1], w[2], w[3])) for w in words)
    return min(1.0, covered / area)


def _key(c: dict[str, Any]) -> tuple:
    pts = frozenset((round(p["x"] * 2) / 2, round(p["y"] * 2) / 2) for p in c.get("points") or [])
    return (c.get("type"), pts)


def filter_candidates(
    candidates: list[dict[str, Any]],
    *,
    words: list[tuple[float, float, float, float, str]],
    page_w: float | None,
    page_h: float | None,
    has_classes: bool,
    config: FilterConfig,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return the kept candidates and ``{"total", "kept", "dropped": {reason: n}}``."""
    kept: list[dict[str, Any]] = []
    dropped = dict.fromkeys(REASONS, 0)
    seen: set[tuple] = set()
    for c in candidates:
        reason = _reason(c, words, page_w, page_h, has_classes, config)
        if reason is None:
            k = _key(c)
            if k in seen:
                reason = "duplicate"
            else:
                seen.add(k)
        if reason is None:
            kept.append(c)
        else:
            dropped[reason] += 1
    stats = {
        "total": len(candidates),
        "kept": len(kept),
        "dropped": {k: v for k, v in dropped.items() if v},
    }
    return kept, stats


def _reason(
    c: dict[str, Any],
    words: list[tuple[float, float, float, float, str]],
    page_w: float | None,
    page_h: float | None,
    has_classes: bool,
    cfg: FilterConfig,
) -> str | None:
    pts = c.get("points") or []
    kind = c.get("type")
    if has_classes and not c.get("class_key") and not cfg.keep_unclassified:
        return "unclassified"
    if kind == "count" or not pts:
        return None
    if len(pts) > cfg.max_vertices:
        return "too_complex"
    box = _bbox(pts)
    if (
        page_w
        and page_h
        and (box[2] - box[0]) >= cfg.frame_span * page_w
        and (box[3] - box[1]) >= cfg.frame_span * page_h
    ):
        return "page_frame"
    if kind == "area" and words and _text_cover(box, words) >= cfg.text_cover:
        return "text_box"
    value = c.get("value")
    if value is not None:
        if kind == "area" and float(value) < cfg.min_area_m2:
            return "tiny"
        if kind == "distance" and float(value) < cfg.min_length_m:
            return "tiny"
    return None
