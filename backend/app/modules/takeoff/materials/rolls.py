# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Roll goods: lay strips over a region, optimise the seam layout, buy whole rolls.

Strips of the roll width run along a chosen direction. The first-seam offset
(and, if asked, the direction) is searched so the order needs the fewest rolls,
then avoids sliver strips, then has the shortest visible seam. Strip pieces are
cut from rolls with offcut reuse (exact bin packing for small jobs, first-fit
decreasing beyond that). Everything is in metres; a caller converts from the
sheet scale first.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.modules.takeoff.materials import geom
from app.modules.takeoff.materials.errors import MaterialsError

Reuse = Literal["none", "sequential", "optimal"]
_EXACT_LIMIT = 14
_EXACT_NODE_BUDGET = 300_000
_OFFSET_SAMPLES = 16
_MAX_STRIPS = 5000


@dataclass(frozen=True)
class RollSpec:
    width: float
    length: float
    overlap: float = 0.0  # lateral lap between neighbouring strips
    trim: float = 0.0  # allowance added to each cut end
    pattern_repeat: float = 0.0  # piece lengths round up to a multiple (pattern match)
    min_strip_width: float = 0.0  # narrower covered strips are reported as slivers

    def validate(self) -> None:
        for name in ("width", "length"):
            v = getattr(self, name)
            if not (math.isfinite(v) and v > 0):
                raise MaterialsError("non_positive_value", f"roll {name} must be > 0")
        for name in ("overlap", "trim", "pattern_repeat", "min_strip_width"):
            v = getattr(self, name)
            if not (math.isfinite(v) and v >= 0):
                raise MaterialsError("negative_value", f"roll {name} must be >= 0")
        if self.overlap >= self.width:
            raise MaterialsError("overlap_too_large", "overlap must be smaller than the roll width")
        if self.pattern_repeat > self.length:
            raise MaterialsError("repeat_too_large", "pattern repeat is longer than the roll")
        if 2 * self.trim >= self.length:
            raise MaterialsError("trim_too_large", "trim leaves no usable roll length")


@dataclass
class Piece:
    id: int
    strip: int
    part: int  # sub-piece index when a strip is longer than a roll
    length: float
    net_length: float  # covered extent without trim/repeat/lap allowances
    roll: int = -1
    start: float = 0.0


def _roll_up(value: float, step: float) -> float:
    return math.ceil(value / step - 1e-9) * step if step > 0 else value


def _pack(lengths: list[float], cap: float, mode: Reuse) -> tuple[list[int], int, bool]:
    """Assign items to rolls. Returns (roll index per item, rolls, exact)."""
    n = len(lengths)
    if n == 0:
        return [], 0, True
    if mode == "none":
        return list(range(n)), n, True
    if mode == "sequential":
        out, rem, r = [], -1.0, -1
        for ln in lengths:
            if r >= 0 and ln <= rem + 1e-9:
                rem -= ln
            else:
                r += 1
                rem = cap - ln
            out.append(r)
        return out, r + 1, True
    order = sorted(range(n), key=lambda i: -lengths[i])
    # first-fit decreasing as the incumbent
    bins: list[float] = []
    assign = [0] * n
    for i in order:
        for b, rem in enumerate(bins):
            if lengths[i] <= rem + 1e-9:
                bins[b] -= lengths[i]
                assign[i] = b
                break
        else:
            bins.append(cap - lengths[i])
            assign[i] = len(bins) - 1
    best, best_assign = len(bins), assign
    lower = math.ceil(sum(lengths) / cap - 1e-9)
    if best == lower:
        return best_assign, best, True
    if n > _EXACT_LIMIT:
        return best_assign, best, False

    sizes = [lengths[i] for i in order]
    nodes = 0
    exhausted = True
    cur = [0] * n
    rem: list[float] = []

    def dfs(k: int) -> None:
        nonlocal best, best_assign, nodes, exhausted
        if best == lower:
            return
        nodes += 1
        if nodes > _EXACT_NODE_BUDGET:
            exhausted = False
            return
        if k == n:
            if len(rem) < best:
                best = len(rem)
                best_assign = [0] * n
                for pos, i in enumerate(order):
                    best_assign[i] = cur[pos]
            return
        seen: set[float] = set()
        for b in range(len(rem)):
            r = round(rem[b], 9)
            if sizes[k] <= rem[b] + 1e-9 and r not in seen:
                seen.add(r)
                rem[b] -= sizes[k]
                cur[k] = b
                dfs(k + 1)
                rem[b] += sizes[k]
        if len(rem) + 1 < best:
            rem.append(cap - sizes[k])
            cur[k] = len(rem) - 1
            dfs(k + 1)
            rem.pop()

    dfs(0)
    return best_assign, best, exhausted


def _layout(poly: Sequence[geom.Point], spec: RollSpec, offset: float, reuse: Reuse) -> dict[str, Any]:
    """One concrete layout in the strip frame (strips run along +x)."""
    pitch = spec.width - spec.overlap
    _, vmin, _, vmax = geom.bbox(poly)
    s0 = vmin - offset
    n_strips = max(1, math.ceil((vmax - s0 - spec.width) / pitch - 1e-9) + 1)
    if n_strips > _MAX_STRIPS:
        raise MaterialsError("too_many_strips", "the region needs an unreasonable number of strips")
    pieces: list[Piece] = []
    strips: list[dict[str, Any]] = []
    slivers = 0
    cap = spec.length
    for k in range(n_strips):
        v1 = s0 + k * pitch
        v2 = v1 + spec.width
        comps = geom.band_pieces(poly, max(v1, vmin), min(v2, vmax))
        covered_w = 0.0
        for c in comps:
            ext = c["hi"] - c["lo"]
            need = _roll_up(ext + 2 * spec.trim, spec.pattern_repeat)
            parts = max(1, math.ceil((need - 1e-9) / cap)) if need > cap else 1
            if parts > 1:
                # each extra cross joint needs a lap along the strip
                need = _roll_up(ext + 2 * spec.trim + (parts - 1) * max(spec.overlap, 0.0), spec.pattern_repeat)
                parts = max(2, math.ceil((need - 1e-9) / cap))
            remaining = need
            for p in range(parts):
                ln = min(cap, remaining)
                pieces.append(Piece(len(pieces), k, p, ln, ext if parts == 1 else ln))
                remaining -= ln
            covered_w = max(covered_w, c["area"] / ext if ext > 0 else 0.0)
            strips.append(
                {"strip": k, "v1": v1, "v2": v2, "lo": c["lo"], "hi": c["hi"], "area": c["area"], "parts": parts}
            )
        if spec.min_strip_width > 0 and comps and covered_w < spec.min_strip_width - 1e-9:
            slivers += 1
    assign, rolls, exact = _pack([p.length for p in pieces], cap, reuse)
    used = [0.0] * rolls
    for p, r in zip(pieces, assign, strict=True):
        p.roll, p.start = r, used[r]
        used[r] += p.length
    # visible seams: lateral laps inside the region (middle of each lap)
    seams: list[dict[str, float]] = []
    seam_len = 0.0
    for k in range(1, n_strips):
        v = s0 + k * pitch + spec.overlap / 2
        for lo, hi in geom.band_chords(poly, v):
            seams.append({"v": v, "lo": lo, "hi": hi})
            seam_len += hi - lo
    return {
        "s0": s0, "n_strips": n_strips, "pieces": pieces, "strips": strips, "rolls": rolls, "used": used,
        "exact": exact, "slivers": slivers, "seams": seams, "seam_length": seam_len,
        "piece_length": sum(p.length for p in pieces),
    }  # fmt: skip


def _candidate_offsets(poly: Sequence[geom.Point], spec: RollSpec) -> list[float]:
    pitch = spec.width - spec.overlap
    vmin = min(p[1] for p in poly)
    cands = [0.0]
    cands += [pitch * i / _OFFSET_SAMPLES for i in range(1, _OFFSET_SAMPLES)]
    for _, y in poly:
        cands.append((vmin - y) % pitch)  # a strip starts on this vertex
        cands.append((vmin - y + spec.width) % pitch)  # a strip ends on this vertex
    out: list[float] = []
    for c in sorted(cands):
        c = 0.0 if abs(c - pitch) < 1e-9 else c
        if not out or abs(c - out[-1]) > 1e-9:
            out.append(c)
    return out


def _rotated_polygon(poly: list[geom.Point], direction_deg: float) -> list[geom.Point]:
    return geom.rotate(poly, -direction_deg)


def plan_rolls(
    polygon: Sequence[Sequence[float]],
    spec: RollSpec,
    direction_deg: float | None = 0.0,
    offset: float | None = None,
    reuse: Reuse = "optimal",
) -> dict[str, Any]:
    """Cover ``polygon`` (metres) with roll strips.

    ``direction_deg`` is the strip direction (0 = along +x, counter-clockwise);
    ``None`` tries 0, 90 and every edge direction of the region and keeps the
    best. ``offset`` pins the first-seam offset (0 <= offset < roll pitch);
    ``None`` searches it.
    """
    spec.validate()
    if reuse not in ("none", "sequential", "optimal"):
        raise MaterialsError("invalid_value", f"reuse must be none, sequential or optimal, got {reuse!r}")
    poly = geom.validate_polygon(polygon)
    pitch = spec.width - spec.overlap
    if offset is not None and not (math.isfinite(offset) and 0 <= offset < pitch):
        raise MaterialsError("invalid_offset", "offset must be within [0, roll pitch)")
    if direction_deg is not None and not math.isfinite(direction_deg):
        raise MaterialsError("invalid_value", "direction must be finite")

    if direction_deg is None:
        dirs = [0.0, 90.0]
        n = len(poly)
        for i in range(n):
            a = math.degrees(math.atan2(poly[(i + 1) % n][1] - poly[i][1], poly[(i + 1) % n][0] - poly[i][0])) % 180
            if all(abs(a - d) > 1e-6 for d in dirs):
                dirs.append(a)
        dirs = dirs[:24]
    else:
        dirs = [direction_deg % 180.0]

    net_area = geom.area(poly)
    best: tuple[tuple[float, ...], float, float, dict[str, Any]] | None = None
    tried = 0
    for d in dirs:
        rp = _rotated_polygon(poly, d)
        for off in [offset] if offset is not None else _candidate_offsets(rp, spec):
            lay = _layout(rp, spec, off, reuse)
            tried += 1
            score = (lay["rolls"], lay["slivers"], round(lay["seam_length"], 6), round(lay["piece_length"], 6), d, off)
            if best is None or score < best[0]:
                best = (score, d, off, lay)
    assert best is not None
    _, d, off, lay = best
    origin_frame = geom.rotate  # strip frame -> sheet frame is a rotation by +d

    def back(pt: geom.Point) -> list[float]:
        x, y = origin_frame([pt], d)[0]
        return [x, y]

    pieces: list[Piece] = lay["pieces"]
    strips_out = []
    for s in lay["strips"]:
        rect = [back((s["lo"], s["v1"])), back((s["hi"], s["v1"])), back((s["hi"], s["v2"])), back((s["lo"], s["v2"]))]
        strips_out.append({**s, "rect": rect})
    seams_out = [{"a": back((m["lo"], m["v"])), "b": back((m["hi"], m["v"]))} for m in lay["seams"]]
    rolls = lay["rolls"]
    roll_area = rolls * spec.length * spec.width
    cut_list = [
        {
            "roll": p.roll + 1,
            "strip": p.strip + 1,
            "part": p.part + 1,
            "start": round(p.start, 4),
            "length": round(p.length, 4),
        }
        for p in sorted(pieces, key=lambda q: (q.roll, q.start))
    ]
    offcuts = [round(spec.length - u, 4) for u in lay["used"]]
    return {
        "net_area": net_area,
        "direction_deg": d,
        "offset": off,
        "strip_count": lay["n_strips"],
        "rolls": rolls,
        "roll_area": roll_area,
        "waste_area": max(0.0, roll_area - net_area),
        "waste_pct": max(0.0, (roll_area - net_area) / net_area * 100) if net_area else 0.0,
        "cut_length_total": lay["piece_length"],
        "seam_length": lay["seam_length"],
        "sliver_strips": lay["slivers"],
        "packing_exact": lay["exact"],
        "layouts_tried": tried,
        "strips": strips_out,
        "seams": seams_out,
        "cut_list": cut_list,
        "offcuts": offcuts,
        "spec": {
            "width": spec.width,
            "length": spec.length,
            "overlap": spec.overlap,
            "trim": spec.trim,
            "pattern_repeat": spec.pattern_repeat,
            "min_strip_width": spec.min_strip_width,
        },
        "reuse": reuse,
        "polygon": [list(p) for p in poly],
        "trace": (
            f"{net_area:.3f} m2 net, strips {spec.width:g} m wide along {d:.1f} deg, first seam offset {off:.3f} m, "
            f"{lay['n_strips']} strip(s), {rolls} roll(s) of {spec.length:g} m ({reuse} offcut reuse)"
        ),
    }
