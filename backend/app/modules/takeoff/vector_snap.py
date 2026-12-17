# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Snap proposed points onto the drawing's own geometry, on the server.

The model may name points in drawing space; they become a measurement only after each
one is moved to the nearest vertex (or, failing that, the nearest point on a segment) of
the drawing within a tolerance. The score says how much of the shape landed on real
geometry, so a shape drawn in empty paper scores low and is refused or flagged rather
than stored as if it were measured. The browser has its own snap for hand drawing
(``useVectorSnap``); this is the same idea for points that never passed a cursor.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

Pt = tuple[float, float]

#: Default reach of a snap in PDF points (about 2 mm on paper).
DEFAULT_TOLERANCE = 6.0
#: A segment hit counts a little less than a vertex hit.
SEGMENT_WEIGHT = 0.8


@dataclass(frozen=True)
class SnapResult:
    points: list[Pt]
    #: Per point: 1 on a vertex, up to 0.8 on a segment, 0 when nothing was within reach.
    scores: list[float]

    @property
    def score(self) -> float:
        """Mean of the point scores; 0 for no points."""
        return sum(self.scores) / len(self.scores) if self.scores else 0.0

    @property
    def snapped(self) -> int:
        return sum(1 for s in self.scores if s > 0)


def _nearest_on_segment(p: Pt, a: Pt, b: Pt) -> Pt:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 == 0:
        return a
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    return (a[0] + t * dx, a[1] + t * dy)


def snap_points(
    points: Iterable[Pt],
    vertices: list[Pt],
    segments: list[tuple[Pt, Pt]],
    *,
    tolerance: float = DEFAULT_TOLERANCE,
) -> SnapResult:
    """Each point onto the nearest vertex within ``tolerance``, else onto the nearest segment.

    A point nothing is near stays where it is with score 0.
    """
    out: list[Pt] = []
    scores: list[float] = []
    for p in points:
        best_v: tuple[float, Pt] | None = None
        for v in vertices:
            d = math.dist(p, v)
            if d <= tolerance and (best_v is None or d < best_v[0]):
                best_v = (d, v)
        if best_v is not None:
            out.append(best_v[1])
            scores.append(round(1.0 - 0.5 * best_v[0] / tolerance, 3))
            continue
        best_s: tuple[float, Pt] | None = None
        for a, b in segments:
            q = _nearest_on_segment(p, a, b)
            d = math.dist(p, q)
            if d <= tolerance and (best_s is None or d < best_s[0]):
                best_s = (d, q)
        if best_s is not None:
            out.append(best_s[1])
            scores.append(round(SEGMENT_WEIGHT * (1.0 - 0.5 * best_s[0] / tolerance), 3))
        else:
            out.append(p)
            scores.append(0.0)
    return SnapResult(points=out, scores=scores)


def geometry_of(primitives: Iterable[object]) -> tuple[list[Pt], list[tuple[Pt, Pt]]]:
    """Vertices and edges of recognize primitives (``kind``, ``points``), loops closed."""
    vertices: list[Pt] = []
    segments: list[tuple[Pt, Pt]] = []
    for prim in primitives:
        pts = [(float(x), float(y)) for x, y in getattr(prim, "points", [])]
        if not pts:
            continue
        vertices.extend(pts)
        segments.extend(zip(pts, pts[1:], strict=False))
        if getattr(prim, "kind", "") in ("rect", "loop") and len(pts) > 2:
            segments.append((pts[-1], pts[0]))
    return vertices, segments


def combined_confidence(*values: float | None) -> float:
    """The weakest of the given confidences (model, snap, detector); missing ones are ignored."""
    present = [max(0.0, min(1.0, float(v))) for v in values if v is not None]
    return round(min(present), 3) if present else 0.0
