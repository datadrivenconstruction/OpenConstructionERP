"""Linework diff between two revisions of a sheet and per-measurement change status (pure, no DB, no IO).

A measurement is only as good as the drawing under it. This module compares the
vector linework of two revisions of one sheet and tells, for every measurement
of the old revision, whether the lines it was traced along are still there:

* ``unchanged``: the linework under it is intact, nothing new crossed it.
* ``affected``: part of it changed (a wall was shortened, a partition appeared
  inside the room, an edge was redrawn); re-measure is suggested.
* ``moved``: the same linework is now somewhere else; a translated copy is
  proposed.
* ``removed``: the linework it followed is gone.

Everything here is a *proposal*. Nothing writes; the caller turns proposals
into reviewable measurements.

Coordinates are page space: the viewer's space at scale 1 (PDF points, origin
top-left, y down, page rotation applied). Segments are ``(x1, y1, x2, y2)``.
Matching is by coverage along a line within a tolerance that scales with the
page diagonal, never by segment identity, so a re-exported sheet whose lines
were split or merged differently still matches.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

Seg = tuple[float, float, float, float]
Pt = tuple[float, float]

UNCHANGED = "unchanged"
AFFECTED = "affected"
MOVED = "moved"
REMOVED = "removed"

BASIS_LINEWORK = "linework"
#: The measurement was not traced along any vector line, so the diff cannot vouch for it.
BASIS_NONE = "none"

ACTION_KEEP = "keep"
ACTION_MOVE = "move"
ACTION_REMEASURE = "remeasure"
ACTION_REMOVE = "remove"

#: Hard cap on emitted change pieces; ``truncated`` is set when it bites.
MAX_PIECES = 20000


@dataclass(frozen=True, slots=True)
class DiffParams:
    """Tolerances. ``tol`` and ``band`` are floored absolutely and scale with the page diagonal."""

    tol_abs: float = 0.6
    tol_rel: float = 0.0004
    angle_deg: float = 2.0
    #: How far from a measured edge a line may sit and still count as the line it was traced along.
    band_abs: float = 3.0
    band_rel: float = 0.004
    #: A measured edge counts as parallel to a line within this angle (hand clicks are not exact).
    edge_angle_deg: float = 10.0
    #: Changed linework shorter than this fraction of the diagonal is ignored near an edge.
    min_change_rel: float = 0.003
    #: Interior changes of an area must total this fraction of the diagonal to matter.
    interior_rel: float = 0.02
    #: Less than this share of a measurement's boundary on vector lines means "not verifiable".
    min_support_ratio: float = 0.25
    #: Lost share of supported boundary: below keep_ratio the change is noise, from remove_ratio it is gone.
    keep_ratio: float = 0.03
    remove_ratio: float = 0.85
    #: A translation must re-cover this share of the old support to count as a move.
    move_ratio: float = 0.85
    #: Search radius of a local move, as a fraction of the diagonal.
    move_radius_rel: float = 0.08
    shift_votes_min: int = 3


def _len(s: Seg) -> float:
    return math.hypot(s[2] - s[0], s[3] - s[1])


def page_diagonal(segs: list[Seg], fallback: float = 1000.0) -> float:
    """Diagonal of the linework extent, or ``fallback`` for an empty sheet."""
    if not segs:
        return fallback
    xs = [v for s in segs for v in (s[0], s[2])]
    ys = [v for s in segs for v in (s[1], s[3])]
    d = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
    return d if d > 0 else fallback


def clean_segments(segs: list[Any], min_len: float = 1e-6) -> list[Seg]:
    """Drop degenerate and non-finite segments, coerce to float tuples."""
    out: list[Seg] = []
    for s in segs:
        try:
            a, b, c, d = (float(v) for v in s[:4])
        except (TypeError, ValueError, IndexError):
            continue
        if not all(math.isfinite(v) for v in (a, b, c, d)):
            continue
        if math.hypot(c - a, d - b) <= min_len:
            continue
        out.append((a, b, c, d))
    return out


def transform_segments(segs: list[Seg], scale: float, dx: float, dy: float) -> list[Seg]:
    """``new = scale * old + (dx, dy)`` applied to every segment."""
    return [(scale * a + dx, scale * b + dy, scale * c + dx, scale * d + dy) for a, b, c, d in segs]


class SegmentIndex:
    """Uniform-grid index over segments for near-line queries."""

    def __init__(self, segs: list[Seg], cell: float) -> None:
        self.segs = segs
        self.cell = max(cell, 1e-6)
        self.grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        step = self.cell * 0.5
        for idx, s in enumerate(segs):
            for ij in self._cells(s, step):
                self.grid[ij].append(idx)

    def _cells(self, s: Seg, step: float) -> set[tuple[int, int]]:
        length = _len(s)
        n = max(1, math.ceil(length / step))
        n = min(n, 20000)
        cells: set[tuple[int, int]] = set()
        c = self.cell
        for k in range(n + 1):
            t = k / n
            cells.add((math.floor((s[0] + (s[2] - s[0]) * t) / c), math.floor((s[1] + (s[3] - s[1]) * t) / c)))
        return cells

    def near(self, s: Seg) -> set[int]:
        """Candidate segment ids in or next to the cells ``s`` crosses."""
        out: set[int] = set()
        for i, j in self._cells(s, self.cell * 0.5):
            for di in (-1, 0, 1):
                for dj in (-1, 0, 1):
                    got = self.grid.get((i + di, j + dj))
                    if got:
                        out.update(got)
        return out

    def near_point(self, p: Pt, radius: float) -> set[int]:
        r = max(1, math.ceil(radius / self.cell))
        i0, j0 = math.floor(p[0] / self.cell), math.floor(p[1] / self.cell)
        out: set[int] = set()
        for di in range(-r, r + 1):
            for dj in range(-r, r + 1):
                got = self.grid.get((i0 + di, j0 + dj))
                if got:
                    out.update(got)
        return out


def _merge_intervals(iv: list[tuple[float, float]], gap: float) -> list[tuple[float, float]]:
    """Union of intervals, bridging gaps up to ``gap``."""
    if not iv:
        return []
    iv = sorted(iv)
    out = [iv[0]]
    for a, b in iv[1:]:
        if a <= out[-1][1] + gap:
            if b > out[-1][1]:
                out[-1] = (out[-1][0], b)
        else:
            out.append((a, b))
    return out


def covered_intervals(
    s: Seg,
    index: SegmentIndex,
    tol: float,
    angle_deg: float,
    *,
    max_dist: float | None = None,
) -> list[tuple[float, float]]:
    """Parts of ``s`` (as distances from its start) lying along indexed near-parallel lines.

    A line counts when it is within ``angle_deg`` of ``s`` and its endpoints sit
    within ``max_dist`` (default ``tol``) of the infinite line through ``s``.
    """
    length = _len(s)
    ux, uy = (s[2] - s[0]) / length, (s[3] - s[1]) / length
    limit = tol if max_dist is None else max_dist
    sin_a = math.sin(math.radians(angle_deg))
    spans: list[tuple[float, float]] = []
    for ci in index.near(s):
        c = index.segs[ci]
        clen = _len(c)
        cx, cy = (c[2] - c[0]) / clen, (c[3] - c[1]) / clen
        if abs(ux * cy - uy * cx) > sin_a:
            continue
        d1 = abs((c[0] - s[0]) * uy - (c[1] - s[1]) * ux)
        d2 = abs((c[2] - s[0]) * uy - (c[3] - s[1]) * ux)
        if d1 > limit or d2 > limit:
            continue
        t1 = (c[0] - s[0]) * ux + (c[1] - s[1]) * uy
        t2 = (c[2] - s[0]) * ux + (c[3] - s[1]) * uy
        lo, hi = max(0.0, min(t1, t2)), min(length, max(t1, t2))
        if hi > lo:
            spans.append((lo, hi))
    return _merge_intervals(spans, 2 * tol)


def _piece(s: Seg, lo: float, hi: float) -> Seg:
    length = _len(s)
    ux, uy = (s[2] - s[0]) / length, (s[3] - s[1]) / length
    return (s[0] + ux * lo, s[1] + uy * lo, s[0] + ux * hi, s[1] + uy * hi)


def _uncovered(s: Seg, covered: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    length = _len(s)
    gaps: list[tuple[float, float]] = []
    pos = 0.0
    for a, b in covered:
        if a - pos > 2 * tol:
            gaps.append((pos, a))
        pos = max(pos, b)
    if length - pos > 2 * tol:
        gaps.append((pos, length))
    return gaps


@dataclass(slots=True)
class LineworkDiff:
    """Pieces of linework present only in the old revision (removed) or only in the new (added)."""

    removed: list[Seg] = field(default_factory=list)
    added: list[Seg] = field(default_factory=list)
    old_length: float = 0.0
    new_length: float = 0.0
    kept_old_length: float = 0.0
    tol: float = 0.0
    truncated: bool = False

    @property
    def identical(self) -> bool:
        return not self.removed and not self.added

    def as_dict(self, *, limit: int = 5000) -> dict[str, Any]:
        """JSON shape for the overlay (pieces rounded to 0.01, capped at ``limit`` per side)."""
        r3 = lambda segs: [[round(v, 2) for v in s] for s in segs[:limit]]  # noqa: E731
        return {
            "removed": r3(self.removed),
            "added": r3(self.added),
            "removed_count": len(self.removed),
            "added_count": len(self.added),
            "old_length": round(self.old_length, 2),
            "new_length": round(self.new_length, 2),
            "kept_length": round(self.kept_old_length, 2),
            "tolerance": round(self.tol, 3),
            "truncated": self.truncated or len(self.removed) > limit or len(self.added) > limit,
        }


def _one_sided(segs: list[Seg], other: SegmentIndex, tol: float, angle: float, out: list[Seg]) -> tuple[float, float]:
    total = kept = 0.0
    for s in segs:
        length = _len(s)
        total += length
        cov = covered_intervals(s, other, tol, angle)
        if not cov:
            gaps = [(0.0, length)] if length > 2 * tol else []
        else:
            gaps = _uncovered(s, cov, tol)
        lost = sum(b - a for a, b in gaps)
        kept += length - lost
        for a, b in gaps:
            if len(out) >= MAX_PIECES:
                break
            out.append(_piece(s, a, b))
    return total, kept


def diff_linework(
    old: list[Seg], new: list[Seg], params: DiffParams | None = None, *, diag: float | None = None
) -> LineworkDiff:
    """What was removed from and added to a sheet between two revisions.

    ``old`` must already be mapped into the new revision's space.
    """
    p = params or DiffParams()
    diag = diag or page_diagonal(old + new)
    tol = max(p.tol_abs, p.tol_rel * diag)
    cell = max(4 * tol, diag / 256)
    result = LineworkDiff(tol=tol)
    new_idx, old_idx = SegmentIndex(new, cell), SegmentIndex(old, cell)
    total, kept = _one_sided(old, new_idx, tol, p.angle_deg, result.removed)
    result.old_length, result.kept_old_length = total, kept
    result.new_length, _ = _one_sided(new, old_idx, tol, p.angle_deg, result.added)
    result.truncated = len(result.removed) >= MAX_PIECES or len(result.added) >= MAX_PIECES
    return result


def shift_candidates(
    old: list[Seg],
    new: list[Seg],
    tol: float,
    *,
    sample: int = 400,
    top: int = 6,
) -> list[tuple[float, float, int]]:
    """Translations that could map ``old`` linework onto ``new``, best first: ``(dx, dy, votes)``.

    Long lines of equal length and direction vote for the offset between them;
    offsets are binned at twice the tolerance and each bin pools its neighbours.
    """
    if not old or not new:
        return []
    a = sorted(old, key=_len, reverse=True)[:sample]
    b = sorted(new, key=_len, reverse=True)[:sample]
    q = max(2 * tol, 1e-6)
    bins: dict[tuple[int, int], list[tuple[float, float]]] = defaultdict(list)

    def norm(s: Seg) -> tuple[Seg, float, float]:
        # Canonical direction: left to right, then top to bottom.
        if (s[2], s[3]) < (s[0], s[1]):
            s = (s[2], s[3], s[0], s[1])
        length = _len(s)
        return s, (s[2] - s[0]) / length, (s[3] - s[1]) / length

    nb = [(*norm(s), _len(s)) for s in b]
    for s in a:
        sa, ax, ay = norm(s)
        la = _len(sa)
        for sb, bx, by, lb in nb:
            if abs(la - lb) > max(0.01 * la, 2 * tol):
                continue
            if abs(ax * by - ay * bx) > 0.0349 or ax * bx + ay * by < 0:
                continue
            dx, dy = sb[0] - sa[0], sb[1] - sa[1]
            bins[(round(dx / q), round(dy / q))].append((dx, dy))
    pooled = sorted(
        ([v for di in (-1, 0, 1) for dj in (-1, 0, 1) for v in bins.get((k[0] + di, k[1] + dj), [])] for k in bins),
        key=len,
        reverse=True,
    )
    out: list[tuple[float, float, int]] = []
    for votes in pooled:
        cand = (sum(v[0] for v in votes) / len(votes), sum(v[1] for v in votes) / len(votes), len(votes))
        if all(math.hypot(cand[0] - o[0], cand[1] - o[1]) > 3 * q for o in out):
            out.append(cand)
        if len(out) >= top:
            break
    return out


def estimate_shift(
    old: list[Seg],
    new: list[Seg],
    tol: float,
    *,
    sample: int = 400,
    min_votes: int = 3,
) -> tuple[float, float, int]:
    """The best global translation of ``old`` onto ``new``: ``(dx, dy, votes)``; ``(0, 0, votes)`` below ``min_votes``."""
    cands = shift_candidates(old, new, tol, sample=sample, top=1)
    if not cands or cands[0][2] < min_votes:
        return 0.0, 0.0, cands[0][2] if cands else 0
    return cands[0]


def _point_seg_dist(p: Pt, s: Seg) -> float:
    dx, dy = s[2] - s[0], s[3] - s[1]
    den = dx * dx + dy * dy
    t = 0.0 if den == 0 else max(0.0, min(1.0, ((p[0] - s[0]) * dx + (p[1] - s[1]) * dy) / den))
    return math.hypot(p[0] - (s[0] + t * dx), p[1] - (s[1] + t * dy))


def _in_polygon(p: Pt, ring: list[Pt]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > p[1]) != (yj > p[1]) and p[0] < (xj - xi) * (p[1] - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def _xy_points(points: Any) -> list[Pt]:
    out: list[Pt] = []
    for p in points or []:
        try:
            if isinstance(p, dict):
                out.append((float(p["x"]), float(p["y"])))
            else:
                out.append((float(p[0]), float(p[1])))
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    return out


_CLOSED = {"area", "volume"}


def measurement_edges(mtype: str | None, pts: list[Pt], count_radius: float) -> list[Seg]:
    """The segments a measurement was traced along. Counts become a small cross at each point."""
    if mtype == "count":
        r = count_radius
        return [seg for x, y in pts for seg in ((x - r, y, x + r, y), (x, y - r, x, y + r))]
    if len(pts) < 2:
        return []
    edges = [(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]) for i in range(len(pts) - 1)]
    if mtype in _CLOSED and len(pts) >= 3:
        edges.append((pts[-1][0], pts[-1][1], pts[0][0], pts[0][1]))
    return clean_segments(edges)


def _support(edges: list[Seg], index: SegmentIndex, band: float, angle: float) -> list[list[tuple[float, float]]]:
    """Per edge, the intervals backed by near-parallel linework within ``band``."""
    return [covered_intervals(e, index, band / 2, angle, max_dist=band) for e in edges]


def _total(iv: list[list[tuple[float, float]]]) -> float:
    return sum(b - a for edge in iv for a, b in edge)


def _kept(
    edges: list[Seg], old_sup: list[list[tuple[float, float]]], new_idx: SegmentIndex, band: float, angle: float
) -> float:
    """Length of the old support that the new linework still backs."""
    kept = 0.0
    for e, sup in zip(edges, old_sup, strict=True):
        if not sup:
            continue
        new_sup = covered_intervals(e, new_idx, band / 2, angle, max_dist=band)
        for a, b in sup:
            for c, d in new_sup:
                lo, hi = max(a, c), min(b, d)
                if hi > lo:
                    kept += hi - lo
    return kept


def _clusters(pieces: list[Seg], gap: float, limit: int = 8) -> list[list[float]]:
    """Bounding boxes ``[x0, y0, x1, y1]`` of nearby changed pieces, for UI highlights."""
    boxes: list[list[float]] = []
    for s in pieces:
        b = [min(s[0], s[2]), min(s[1], s[3]), max(s[0], s[2]), max(s[1], s[3])]
        for e in boxes:
            if b[0] <= e[2] + gap and b[2] >= e[0] - gap and b[1] <= e[3] + gap and b[3] >= e[1] - gap:
                e[0], e[1], e[2], e[3] = min(e[0], b[0]), min(e[1], b[1]), max(e[2], b[2]), max(e[3], b[3])
                break
        else:
            boxes.append(b)
    boxes.sort(key=lambda e: -((e[2] - e[0]) + (e[3] - e[1])))
    return [[round(v, 2) for v in e] for e in boxes[:limit]]


@dataclass(slots=True)
class MeasurementChange:
    """Verdict on one measurement of the old revision."""

    measurement_id: str
    status: str
    basis: str
    action: str
    reason: str
    confidence: float
    lost_ratio: float = 0.0
    supported_length: float = 0.0
    added_near: float = 0.0
    removed_near: float = 0.0
    interior_changed: float = 0.0
    shift: tuple[float, float] | None = None
    points_after: list[dict[str, float]] = field(default_factory=list)
    regions: list[list[float]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """JSON shape of the API."""
        return {
            "measurement_id": self.measurement_id,
            "status": self.status,
            "basis": self.basis,
            "action": self.action,
            "reason": self.reason,
            "confidence": round(self.confidence, 3),
            "lost_ratio": round(self.lost_ratio, 3),
            "supported_length": round(self.supported_length, 2),
            "added_near": round(self.added_near, 2),
            "removed_near": round(self.removed_near, 2),
            "interior_changed": round(self.interior_changed, 2),
            "shift": [round(self.shift[0], 3), round(self.shift[1], 3)] if self.shift else None,
            "points_after": self.points_after,
            "regions": self.regions,
        }


def _linework_around(index: SegmentIndex, pts: list[Pt], radius: float, cap: int = 60) -> list[Seg]:
    """Old linework within ``radius`` of count markers: the symbol the marker stands on."""
    found: dict[int, float] = {}
    for pt in pts:
        for i in index.near_point(pt, radius):
            d = _point_seg_dist(pt, index.segs[i])
            if d <= radius and d < found.get(i, 1e18):
                found[i] = d
    return [index.segs[i] for i in sorted(found, key=lambda k: found[k])[:cap]]


def _near_boundary(mid: Pt, edges: list[Seg], band: float) -> bool:
    return any(_point_seg_dist(mid, e) <= band for e in edges)


def _best_move(
    edges: list[Seg],
    old_sup: list[list[tuple[float, float]]],
    old_idx: SegmentIndex,
    added_idx: SegmentIndex,
    added: list[Seg],
    band: float,
    radius: float,
    p: DiffParams,
    supported: float,
) -> tuple[float, float, float, int] | None:
    """Translation that re-covers the old support with *added* linework: ``(dx, dy, ratio, candidates)``.

    Landing on ink that is new in this revision (not on ink that was already
    there) is what separates a wall that moved from a wall that merely has a
    twin somewhere else on the sheet.
    """
    if not added:
        return None
    local_old: list[Seg] = []
    seen: set[int] = set()
    for e in edges:
        for i in old_idx.near(e):
            if i not in seen:
                seen.add(i)
                local_old.append(old_idx.segs[i])
    if not local_old:
        return None
    xs = [v for e in edges for v in (e[0], e[2])]
    ys = [v for e in edges for v in (e[1], e[3])]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    reach = radius + max(max(xs) - min(xs), max(ys) - min(ys))
    local_new = [s for s in added if math.hypot((s[0] + s[2]) / 2 - cx, (s[1] + s[3]) / 2 - cy) <= reach]
    passing: list[tuple[float, float, float]] = []
    for dx, dy, votes in shift_candidates(local_old, local_new, band / 2, sample=200, top=5):
        dist = math.hypot(dx, dy)
        if votes < 1 or dist <= band or dist > radius:
            continue
        moved = [(e[0] + dx, e[1] + dy, e[2] + dx, e[3] + dy) for e in edges]
        ratio = _kept(moved, old_sup, added_idx, band, p.edge_angle_deg) / supported if supported > 0 else 0.0
        if ratio >= p.move_ratio:
            passing.append((dx, dy, ratio))
    if not passing:
        return None
    # The nearest landing is the likelier one; several equally good landings make the proposal ambiguous.
    dx, dy, ratio = min(passing, key=lambda c: math.hypot(c[0], c[1]))
    return dx, dy, ratio, len(passing)


def classify_measurements(
    old: list[Seg],
    new: list[Seg],
    diff: LineworkDiff,
    measurements: list[dict[str, Any]],
    params: DiffParams | None = None,
    *,
    diag: float | None = None,
) -> list[MeasurementChange]:
    """Status of each measurement against a linework diff.

    ``measurements``: ``{"id", "type", "points": [{x, y}]}`` in the old
    revision's page space (already mapped to the new space when the sheets were
    aligned with a transform; pass the transformed points).
    """
    p = params or DiffParams()
    diag = diag or page_diagonal(old + new)
    tol = diff.tol or max(p.tol_abs, p.tol_rel * diag)
    band = max(p.band_abs, p.band_rel * diag)
    cell = max(4 * tol, band * 2, diag / 256)
    old_idx, new_idx = SegmentIndex(old, cell), SegmentIndex(new, cell)
    added_idx = SegmentIndex(diff.added, cell)
    min_change = p.min_change_rel * diag
    radius = p.move_radius_rel * diag
    results: list[MeasurementChange] = []

    changed = [(s, "removed") for s in diff.removed] + [(s, "added") for s in diff.added]
    changed_mid = [((s[0] + s[2]) / 2, (s[1] + s[3]) / 2, _len(s), kind, s) for s, kind in changed]

    for m in measurements:
        mid = str(m.get("id"))
        mtype = m.get("type")
        pts = _xy_points(m.get("points"))
        if mtype == "count":
            edges = _linework_around(old_idx, pts, max(4 * band, 0.01 * diag))
        else:
            edges = measurement_edges(mtype, pts, count_radius=0.0)
        if not edges:
            results.append(MeasurementChange(mid, UNCHANGED, BASIS_NONE, ACTION_KEEP, "no_geometry", 0.0))
            continue
        sup = _support(edges, old_idx, band, p.edge_angle_deg)
        perimeter = sum(_len(e) for e in edges)
        supported = _total(sup)
        ring = pts if mtype in _CLOSED and len(pts) >= 3 else None

        # Changed linework near the boundary and inside the area.
        added_near = removed_near = interior = 0.0
        touched: list[Seg] = []
        for x, y, ln, kind, seg in changed_mid:
            if ln < min_change * 0.25:
                continue
            if _near_boundary((x, y), edges, band):
                if kind == "added":
                    added_near += ln
                else:
                    removed_near += ln
                touched.append(seg)
            elif ring is not None and _in_polygon((x, y), ring):
                interior += ln
                touched.append(seg)

        basis = BASIS_LINEWORK if perimeter > 0 and supported / perimeter >= p.min_support_ratio else BASIS_NONE
        kept = _kept(edges, sup, new_idx, band, p.edge_angle_deg) if supported > 0 else 0.0
        lost_ratio = 0.0 if supported <= 0 else max(0.0, 1.0 - kept / supported)
        regions = _clusters(touched, band)
        common = {
            "lost_ratio": lost_ratio,
            "supported_length": supported,
            "added_near": added_near,
            "removed_near": removed_near,
            "interior_changed": interior,
            "regions": regions,
        }

        if basis == BASIS_LINEWORK and lost_ratio >= p.keep_ratio:
            move = (
                _best_move(edges, sup, old_idx, added_idx, diff.added, band, radius, p, supported)
                if lost_ratio > 0.3
                else None
            )
            if move is not None:
                dx, dy, ratio, n_cand = move
                after = [{"x": round(x + dx, 3), "y": round(y + dy, 3)} for x, y in pts]
                results.append(
                    MeasurementChange(
                        mid,
                        MOVED,
                        basis,
                        ACTION_MOVE,
                        "linework_moved" if n_cand == 1 else "linework_moved_ambiguous",
                        min(0.95, 0.5 + ratio / 2) if n_cand == 1 else 0.5,
                        shift=(dx, dy),
                        points_after=after,
                        **common,
                    )
                )
                continue
            if lost_ratio >= p.remove_ratio:
                results.append(MeasurementChange(mid, REMOVED, basis, ACTION_REMOVE, "linework_gone", 0.9, **common))
                continue
            results.append(
                MeasurementChange(
                    mid, AFFECTED, basis, ACTION_REMEASURE, "linework_changed", 0.5 + 0.4 * lost_ratio, **common
                )
            )
            continue

        if added_near >= min_change or interior >= p.interior_rel * diag:
            reason = "linework_added" if added_near >= min_change else "interior_changed"
            results.append(
                MeasurementChange(
                    mid, AFFECTED, basis, ACTION_REMEASURE, reason, 0.6 if basis == BASIS_LINEWORK else 0.4, **common
                )
            )
            continue

        if basis == BASIS_NONE:
            results.append(MeasurementChange(mid, UNCHANGED, BASIS_NONE, ACTION_KEEP, "unverifiable", 0.3, **common))
        else:
            results.append(
                MeasurementChange(mid, UNCHANGED, BASIS_LINEWORK, ACTION_KEEP, "linework_intact", 0.95, **common)
            )
    return results


def analyze_page(
    old: list[Any],
    new: list[Any],
    measurements: list[dict[str, Any]],
    *,
    transform: tuple[float, float, float] | None = None,
    auto_shift: bool = True,
    params: DiffParams | None = None,
) -> dict[str, Any]:
    """Full page analysis: align, diff, classify.

    ``transform`` is ``(scale, dx, dy)`` mapping old space onto new space (from
    anchors). Without it, and with ``auto_shift``, a global translation is
    estimated from the linework itself, so a revision exported with a shifted
    origin does not report the whole sheet as changed. ``measurements`` are in
    old space; ``points_after`` come back in new space.
    """
    p = params or DiffParams()
    o, n = clean_segments(old), clean_segments(new)
    diag = page_diagonal(n or o)
    tol = max(p.tol_abs, p.tol_rel * diag)
    scale, dx, dy, votes = 1.0, 0.0, 0.0, 0
    if transform is not None:
        scale, dx, dy = transform
    elif auto_shift and o and n:
        dx, dy, votes = estimate_shift(o, n, tol, min_votes=p.shift_votes_min)
        if (dx, dy) != (0.0, 0.0):
            # Keep the shift only when it really improves the overlap.
            base = diff_linework(o, n, p, diag=diag)
            shifted = diff_linework(transform_segments(o, 1.0, dx, dy), n, p, diag=diag)
            if shifted.kept_old_length <= base.kept_old_length * 1.02:
                dx = dy = 0.0
    o_mapped = transform_segments(o, scale, dx, dy) if (scale, dx, dy) != (1.0, 0.0, 0.0) else o
    diff = diff_linework(o_mapped, n, p, diag=diag)
    mapped_ms = []
    for m in measurements:
        pts = [{"x": scale * x + dx, "y": scale * y + dy} for x, y in _xy_points(m.get("points"))]
        mapped_ms.append({**m, "points": pts})
    verdicts = classify_measurements(o_mapped, n, diff, mapped_ms, p, diag=diag)
    for v, m in zip(verdicts, mapped_ms, strict=True):
        if not v.points_after:  # the sheet-level alignment still applies when the measurement itself stayed put
            v.points_after = [{"x": round(x, 3), "y": round(y, 3)} for x, y in _xy_points(m["points"])]
    return {
        "vector": bool(o and n),
        "transform": {"scale": scale, "dx": round(dx, 3), "dy": round(dy, 3), "votes": votes},
        "diff": diff,
        "changes": verdicts,
        "diagonal": diag,
    }
