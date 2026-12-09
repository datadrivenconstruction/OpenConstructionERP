# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Small planar-geometry kit shared by the layout optimisers and the stitcher."""

from __future__ import annotations

import math
from collections.abc import Sequence

from app.modules.takeoff.materials.errors import MaterialsError

Point = tuple[float, float]
EPS = 1e-9
MAX_VERTICES = 20000
_SELF_INTERSECT_LIMIT = 400


def as_points(raw: Sequence[Sequence[float]], what: str = "polygon") -> list[Point]:
    """Coerce to a list of finite float pairs; rejects NaN/inf and malformed rows."""
    if len(raw) > MAX_VERTICES:
        raise MaterialsError("too_many_vertices", f"{what} has more than {MAX_VERTICES} vertices")
    out: list[Point] = []
    for row in raw:
        try:
            x, y = float(row[0]), float(row[1])
        except (TypeError, ValueError, IndexError, KeyError) as exc:
            raise MaterialsError("invalid_point", f"{what} contains a malformed point") from exc
        if not (math.isfinite(x) and math.isfinite(y)):
            raise MaterialsError("invalid_point", f"{what} contains a non-finite coordinate")
        out.append((x, y))
    return out


def signed_area(poly: Sequence[Point]) -> float:
    s = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return s / 2.0


def area(poly: Sequence[Point]) -> float:
    return abs(signed_area(poly))


def perimeter(poly: Sequence[Point], closed: bool = True) -> float:
    n = len(poly)
    end = n if closed else n - 1
    return sum(math.dist(poly[i], poly[(i + 1) % n]) for i in range(end))


def rotate(pts: Sequence[Point], deg: float, origin: Point = (0.0, 0.0)) -> list[Point]:
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    ox, oy = origin
    return [(ox + (x - ox) * c - (y - oy) * s, oy + (x - ox) * s + (y - oy) * c) for x, y in pts]


def bbox(pts: Sequence[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _seg_cross(a: Point, b: Point, c: Point, d: Point) -> bool:
    def orient(p: Point, q: Point, r: Point) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return (o1 * o2 < -EPS) and (o3 * o4 < -EPS)


def validate_polygon(raw: Sequence[Sequence[float]], what: str = "polygon") -> list[Point]:
    """A usable region: >= 3 distinct finite vertices, non-zero area, no proper self-crossing."""
    pts = as_points(raw, what)
    if len(pts) > 1 and math.dist(pts[0], pts[-1]) < EPS:
        pts = pts[:-1]
    if len(pts) < 3:
        raise MaterialsError("polygon_too_small", f"{what} needs at least 3 vertices")
    if area(pts) < EPS:
        raise MaterialsError("polygon_degenerate", f"{what} has zero area")
    n = len(pts)
    if n <= _SELF_INTERSECT_LIMIT:
        for i in range(n):
            for j in range(i + 2, n):
                if i == 0 and j == n - 1:
                    continue
                if _seg_cross(pts[i], pts[(i + 1) % n], pts[j], pts[(j + 1) % n]):
                    raise MaterialsError("polygon_self_intersects", f"{what} crosses itself")
    return pts


def clip_convex(subject: Sequence[Point], clip: Sequence[Point]) -> list[Point]:
    """Sutherland-Hodgman: ``subject`` clipped to the convex ``clip`` polygon (area is exact)."""
    if signed_area(clip) < 0:
        clip = list(reversed(clip))
    out = list(subject)
    n = len(clip)
    for i in range(n):
        if not out:
            break
        a, b = clip[i], clip[(i + 1) % n]
        inp, out = out, []
        prev = inp[-1]

        def side(p: Point, a: Point = a, b: Point = b) -> float:
            return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])

        for cur in inp:
            sc, sp = side(cur), side(prev)
            if sc >= -EPS:
                if sp < -EPS:
                    out.append(_line_hit(prev, cur, sp, sc))
                out.append(cur)
            elif sp >= -EPS:
                out.append(_line_hit(prev, cur, sp, sc))
            prev = cur
    return out


def _line_hit(p: Point, q: Point, sp: float, sq: float) -> Point:
    t = sp / (sp - sq)
    return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)


def rect(x0: float, y0: float, x1: float, y1: float) -> list[Point]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def band_slabs(
    poly: Sequence[Point], v1: float, v2: float
) -> tuple[list[float], list[list[tuple[float, float, float, float]]]]:
    """Split the band ``v1 <= y <= v2`` into slabs between vertex heights.

    Returns the slab boundaries and, per slab, the inside chords as
    ``(lo at slab start, hi at slab start, lo at slab end, hi at slab end)``.
    """
    n = len(poly)
    cuts = {v1, v2}
    for _, y in poly:
        if v1 + EPS < y < v2 - EPS:
            cuts.add(y)
    ys = sorted(cuts)
    edges = [(poly[i], poly[(i + 1) % n]) for i in range(n) if abs(poly[i][1] - poly[(i + 1) % n][1]) > EPS]

    def u_at(e: tuple[Point, Point], y: float) -> float:
        (x1, y1), (x2, y2) = e
        return x1 + (x2 - x1) * (y - y1) / (y2 - y1)

    slabs: list[list[tuple[float, float, float, float]]] = []
    for a, b in zip(ys, ys[1:], strict=False):
        if b - a < EPS:
            slabs.append([])
            continue
        m = (a + b) / 2
        hit = [e for e in edges if min(e[0][1], e[1][1]) < m < max(e[0][1], e[1][1])]
        hit.sort(key=lambda e: u_at(e, m))
        slabs.append(
            [
                (u_at(hit[k], a), u_at(hit[k + 1], a), u_at(hit[k], b), u_at(hit[k + 1], b))
                for k in range(0, len(hit) - 1, 2)
            ]
        )
    return ys, slabs


def band_pieces(poly: Sequence[Point], v1: float, v2: float) -> list[dict[str, float]]:
    """Connected pieces of ``poly`` inside the horizontal band ``v1 <= y <= v2``.

    Returns per piece ``lo``/``hi`` (extent along x) and ``area``. A concave
    region cut by the band can give several pieces; each must be cut on its own.
    """
    ys, slabs = band_slabs(poly, v1, v2)
    parent: dict[tuple[int, int], tuple[int, int]] = {}

    def find(k: tuple[int, int]) -> tuple[int, int]:
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for si, ivs in enumerate(slabs):
        for ii in range(len(ivs)):
            parent[(si, ii)] = (si, ii)
    for si in range(len(slabs) - 1):
        for ii, (_, _, lb, hb) in enumerate(slabs[si]):
            for jj, (la, ha, _, _) in enumerate(slabs[si + 1]):
                ov = min(hb, ha) - max(lb, la)
                tip = (hb - lb <= EPS and ha - la > EPS and la - EPS <= lb <= ha + EPS) or (
                    ha - la <= EPS and hb - lb > EPS and lb - EPS <= la <= hb + EPS
                )
                if ov > EPS or tip:
                    parent[find((si, ii))] = find((si + 1, jj))
    comps: dict[tuple[int, int], dict[str, float]] = {}
    for si, ivs in enumerate(slabs):
        h = ys[si + 1] - ys[si]
        for ii, (la, ha, lb, hb) in enumerate(ivs):
            c = comps.setdefault(find((si, ii)), {"lo": math.inf, "hi": -math.inf, "area": 0.0})
            c["lo"] = min(c["lo"], la, lb)
            c["hi"] = max(c["hi"], ha, hb)
            c["area"] += ((ha - la) + (hb - lb)) / 2 * h
    out = [c for c in comps.values() if c["area"] > EPS and c["hi"] - c["lo"] > EPS]
    out.sort(key=lambda c: c["lo"])
    return out


def band_chords(poly: Sequence[Point], v: float) -> list[tuple[float, float]]:
    """Inside intervals of ``poly`` along the horizontal line ``y == v`` (open-edge convention)."""
    n = len(poly)
    xs: list[float] = []
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        if (y1 <= v < y2) or (y2 <= v < y1):
            xs.append(x1 + (x2 - x1) * (v - y1) / (y2 - y1))
    xs.sort()
    return [(xs[k], xs[k + 1]) for k in range(0, len(xs) - 1, 2) if xs[k + 1] - xs[k] > EPS]


def clip_halfplane(poly: Sequence[Point], a: Point, b: Point, keep_left: bool = True) -> list[Point]:
    """Keep the part of ``poly`` on the left (or right) of the directed line ``a -> b``."""
    sign = 1.0 if keep_left else -1.0

    def side(p: Point) -> float:
        return sign * ((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]))

    out: list[Point] = []
    if not poly:
        return out
    prev = poly[-1]
    for cur in poly:
        sc, sp = side(cur), side(prev)
        if sc >= -EPS:
            if sp < -EPS:
                out.append(_line_hit(prev, cur, sp, sc))
            out.append(cur)
        elif sp >= -EPS:
            out.append(_line_hit(prev, cur, sp, sc))
        prev = cur
    return out


def segment_interval_in_convex(p: Point, q: Point, clip: Sequence[Point]) -> tuple[float, float] | None:
    """Parameter interval ``[t0, t1]`` of segment ``p -> q`` inside the convex ``clip`` (Cyrus-Beck)."""
    if signed_area(clip) < 0:
        clip = list(reversed(clip))
    t0, t1 = 0.0, 1.0
    dx, dy = q[0] - p[0], q[1] - p[1]
    n = len(clip)
    for i in range(n):
        a, b = clip[i], clip[(i + 1) % n]
        ex, ey = b[0] - a[0], b[1] - a[1]
        num = ex * (p[1] - a[1]) - ey * (p[0] - a[0])  # >= 0 means inside
        den = ex * dy - ey * dx
        if abs(den) < 1e-15:
            if num < -EPS:
                return None
            continue
        t = -num / den
        if den > 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1 + 1e-12:
            return None
    return (t0, t1) if t1 - t0 > -1e-12 else None
