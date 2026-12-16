# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Sheet goods: tiles and boards laid on a region, with a cut list and offcut reuse.

The layout is a grid (or running bond) of ``width x height`` units with a joint
gap, at a chosen angle. Units entirely inside the region are whole; the rest are
cut. Cut pieces are cut from fresh units or from the leftover of an earlier cut
(guillotine cuts only, so every reuse is physically possible). The layout origin
is searched for the fewest units, then the fewest sliver cuts.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.modules.takeoff.materials import geom
from app.modules.takeoff.materials.errors import MaterialsError

Pattern = Literal["grid", "running"]
_MAX_CELLS = 400_000
_MIN_LEFTOVER = 0.02  # leftovers narrower than 2 cm are not reusable
_ORIGIN_SAMPLES = 4


@dataclass(frozen=True)
class SheetSpec:
    width: float
    height: float
    gap: float = 0.0
    pattern: Pattern = "grid"
    stagger: float = 0.5  # running bond: row shift as a fraction of the pitch
    min_cut: float = 0.0  # cut pieces narrower than this are reported as slivers
    allow_rotate_offcuts: bool = False  # plain units may be turned to fit; patterned/grained may not
    waste_pct: float = 0.0  # breakage reserve on top of the layout count
    units_per_box: int = 1

    def validate(self) -> None:
        for name in ("width", "height"):
            v = getattr(self, name)
            if not (math.isfinite(v) and v > 0):
                raise MaterialsError("non_positive_value", f"unit {name} must be > 0")
        for name in ("gap", "min_cut", "waste_pct"):
            v = getattr(self, name)
            if not (math.isfinite(v) and v >= 0):
                raise MaterialsError("negative_value", f"{name} must be >= 0")
        if self.pattern not in ("grid", "running"):
            raise MaterialsError("invalid_value", "pattern must be grid or running")
        if not (0 <= self.stagger < 1):
            raise MaterialsError("invalid_value", "stagger must be in [0, 1)")
        if self.units_per_box < 1:
            raise MaterialsError("invalid_value", "units_per_box must be >= 1")
        if self.gap >= min(self.width, self.height):
            raise MaterialsError("gap_too_large", "joint gap must be smaller than the unit")


def _cells(
    poly: list[geom.Point], holes: list[list[geom.Point]], spec: SheetSpec, ox: float, oy: float
) -> tuple[int, list[dict[str, Any]]]:
    """Whole-unit count and cut pieces for one origin, in the layout frame."""
    a, b, g = spec.width, spec.height, spec.gap
    px, py = a + g, b + g
    xmin, ymin, xmax, ymax = geom.bbox(poly)
    j0 = math.floor((ymin - oy) / py)
    j1 = math.ceil((ymax - oy) / py)
    if (j1 - j0 + 1) * (math.ceil((xmax - xmin) / px) + 2) > _MAX_CELLS:
        raise MaterialsError("too_many_units", "the layout needs an unreasonable number of units")
    full_area = a * b
    whole = 0
    cuts: list[dict[str, Any]] = []
    for j in range(j0, j1 + 1):
        y0 = oy + j * py
        y1 = y0 + b
        shift = (j % 2) * spec.stagger * px if spec.pattern == "running" else 0.0
        lo_y, hi_y = max(y0, ymin), min(y1, ymax)
        if hi_y - lo_y < geom.EPS:
            continue
        ys, slabs = geom.band_slabs(poly, lo_y, hi_y)
        full_rows = abs(y1 - y0 - (hi_y - lo_y)) < geom.EPS and abs(y0 - lo_y) < geom.EPS
        row_lo = min((min(c[0], c[2]) for s in slabs for c in s), default=None)
        row_hi = max((max(c[1], c[3]) for s in slabs for c in s), default=None)
        if row_lo is None or row_hi is None:
            continue
        i0 = math.floor((row_lo - ox - shift) / px)
        i1 = math.ceil((row_hi - ox - shift) / px)
        for i in range(i0, i1 + 1):
            x0 = ox + shift + i * px
            x1 = x0 + a
            if x1 <= row_lo + geom.EPS or x0 >= row_hi - geom.EPS:
                continue
            inside = full_rows and all(
                any(max(c[0], c[2]) <= x0 + geom.EPS and x1 <= min(c[1], c[3]) + geom.EPS for c in s) for s in slabs
            )
            if inside and not holes:
                whole += 1
                continue
            clipped = geom.clip_convex(poly, geom.rect(x0, y0, x1, y1))
            if len(clipped) < 3:
                continue
            outer = geom.area(clipped)
            if outer < 1e-7:
                continue
            net = outer
            for h in holes:
                hc = geom.clip_convex(h, geom.rect(x0, y0, x1, y1))
                if len(hc) >= 3:
                    net -= geom.area(hc)
            if net < 1e-7:
                continue
            if abs(net - full_area) < 1e-7:
                whole += 1
                continue
            cx0, cy0, cx1, cy1 = geom.bbox(clipped)
            cuts.append(
                {"i": i, "j": j, "w": cx1 - cx0, "h": cy1 - cy0, "area": net, "poly": clipped, "origin": (cx0, cy0)}
            )
    return whole, cuts


def _split(rw: float, rh: float, w: float, h: float) -> list[tuple[float, float]]:
    """Leftover rectangles after cutting a ``w x h`` piece from the corner of ``rw x rh``."""
    opt1 = [(rw - w, rh), (w, rh - h)]
    opt2 = [(rw, rh - h), (rw - w, h)]
    best = max((opt1, opt2), key=lambda o: max(x * y for x, y in o))
    return [(x, y) for x, y in best if x >= _MIN_LEFTOVER and y >= _MIN_LEFTOVER]


def _assign_cuts(cuts: list[dict[str, Any]], spec: SheetSpec) -> tuple[int, list[tuple[float, float]]]:
    """Cut pieces -> units drawn from stock, reusing leftovers. Mutates ``source`` on each cut."""
    a, b = spec.width, spec.height
    pool: list[tuple[float, float]] = []
    fresh = 0
    for c in sorted(cuts, key=lambda c: -(c["w"] * c["h"])):
        w, h = c["w"], c["h"]
        if w > a + 1e-9 or h > b + 1e-9:
            # an oversized cut (angle makes the piece longer than a unit) cannot come from one unit
            raise MaterialsError("cut_exceeds_unit", "a cut piece is larger than one unit; check the gap and angle")
        pick = None
        for k, (rw, rh) in enumerate(pool):
            for rot in (False, True) if spec.allow_rotate_offcuts else (False,):
                pw, ph = (h, w) if rot else (w, h)
                if pw <= rw + 1e-9 and ph <= rh + 1e-9 and (pick is None or rw * rh < pick[1] * pick[2]):
                    pick = (k, rw, rh, pw, ph)
        if pick:
            k, rw, rh, pw, ph = pick
            pool.pop(k)
            pool += _split(rw, rh, pw, ph)
            c["source"] = "offcut"
        else:
            fresh += 1
            pool += _split(a, b, w, h)
            c["source"] = "new"
    return fresh, pool


def _evaluate(
    poly: list[geom.Point], holes: list[list[geom.Point]], spec: SheetSpec, ox: float, oy: float
) -> dict[str, Any]:
    whole, cuts = _cells(poly, holes, spec, ox, oy)
    fresh, pool = _assign_cuts(cuts, spec)
    slivers = sum(1 for c in cuts if spec.min_cut > 0 and min(c["w"], c["h"]) < spec.min_cut - 1e-9)
    return {
        "whole": whole, "cuts": cuts, "fresh": fresh, "pool": pool, "slivers": slivers,
        "units": whole + fresh, "ox": ox, "oy": oy,
    }  # fmt: skip


def _origin_candidates(poly: list[geom.Point], spec: SheetSpec) -> list[tuple[float, float]]:
    xmin, ymin, xmax, ymax = geom.bbox(poly)
    px, py = spec.width + spec.gap, spec.height + spec.gap
    cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
    xs = [xmin, cx - spec.width / 2, cx - px / 2 - 0.0]
    ys = [ymin, cy - spec.height / 2, cy - py / 2]
    xs += [xmin + px * k / _ORIGIN_SAMPLES for k in range(1, _ORIGIN_SAMPLES)]
    ys += [ymin + py * k / _ORIGIN_SAMPLES for k in range(1, _ORIGIN_SAMPLES)]
    out: list[tuple[float, float]] = []
    seen: set[tuple[int, int]] = set()
    for x in xs:
        for y in ys:
            key = (round((x % px) * 1e6), round((y % py) * 1e6))
            if key not in seen:
                seen.add(key)
                out.append((x, y))
    return out


def plan_sheets(
    polygon: Sequence[Sequence[float]],
    spec: SheetSpec,
    angle_deg: float | None = 0.0,
    origin: tuple[float, float] | None = None,
    holes: Sequence[Sequence[Sequence[float]]] = (),
) -> dict[str, Any]:
    """Lay ``spec`` units over ``polygon`` (metres), minus ``holes`` (openings).

    ``angle_deg=None`` tries 0 and 45 degrees; ``origin=None`` searches the grid
    origin. Returns counts, the cut list and geometry for a preview.
    """
    spec.validate()
    poly = geom.validate_polygon(polygon)
    hole_polys = [geom.validate_polygon(h, "hole") for h in holes]
    if angle_deg is not None and not math.isfinite(angle_deg):
        raise MaterialsError("invalid_value", "angle must be finite")
    if origin is not None and not all(math.isfinite(v) for v in origin):
        raise MaterialsError("invalid_value", "origin must be finite")
    net_area = geom.area(poly) - sum(geom.area(h) for h in hole_polys)
    if net_area <= geom.EPS:
        raise MaterialsError("polygon_degenerate", "openings leave no area to cover")

    angles = [angle_deg % 180.0] if angle_deg is not None else [0.0, 45.0]
    best: tuple[tuple[float, ...], float, dict[str, Any]] | None = None
    tried = 0
    for ang in angles:
        rp = geom.rotate(poly, -ang)
        rh = [geom.rotate(h, -ang) for h in hole_polys]
        cands = [origin and tuple(geom.rotate([origin], -ang)[0])] if origin else _origin_candidates(rp, spec)
        for ox, oy in cands:  # type: ignore[misc]
            ev = _evaluate(rp, rh, spec, ox, oy)
            tried += 1
            score = (ev["units"], ev["slivers"], len(ev["cuts"]), ang, round(ox, 6), round(oy, 6))
            if best is None or score < best[0]:
                best = (score, ang, ev)
    assert best is not None
    _, ang, ev = best

    def back(pts: Sequence[geom.Point]) -> list[list[float]]:
        return [list(p) for p in geom.rotate(pts, ang)]

    spare = math.ceil(ev["units"] * (1 + spec.waste_pct / 100) - 1e-9)
    boxes = math.ceil(spare / spec.units_per_box)
    groups: Counter[tuple[float, float, str]] = Counter()
    for c in ev["cuts"]:
        groups[(round(c["w"], 3), round(c["h"], 3), c["source"])] += 1
    cut_list = [
        {"width": w, "height": h, "count": n, "source": src}
        for (w, h, src), n in sorted(groups.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    cut_pieces = [
        {"i": c["i"], "j": c["j"], "width": round(c["w"], 4), "height": round(c["h"], 4), "source": c["source"],
         "polygon": back(c["poly"])}
        for c in ev["cuts"]
    ]  # fmt: skip
    unit_area = spec.width * spec.height
    laid_area = ev["units"] * unit_area
    return {
        "net_area": net_area,
        "angle_deg": ang,
        "origin": back([(ev["ox"], ev["oy"])])[0],
        "whole_units": ev["whole"],
        "cut_pieces_count": len(ev["cuts"]),
        "units_from_stock_for_cuts": ev["fresh"],
        "units": ev["units"],
        "units_with_reserve": spare,
        "boxes": boxes,
        "sliver_cuts": ev["slivers"],
        "waste_area": max(0.0, laid_area - net_area),
        "waste_pct": max(0.0, (laid_area - net_area) / net_area * 100),
        "cut_list": cut_list,
        "cut_pieces": cut_pieces,
        "reusable_leftovers": len(ev["pool"]),
        "layouts_tried": tried,
        "grid": {
            "width": spec.width,
            "height": spec.height,
            "gap": spec.gap,
            "pattern": spec.pattern,
            "stagger": spec.stagger,
            "angle_deg": ang,
            "origin_layout": [ev["ox"], ev["oy"]],
        },
        "polygon": [list(p) for p in poly],
        "holes": [[list(p) for p in h] for h in hole_polys],
        "formula": "ceil(units * (1 + waste_pct / 100) / units_per_box)",
        "variables": {"units": ev["units"], "waste_pct": spec.waste_pct, "units_per_box": spec.units_per_box},
        "trace": (
            f"{net_area:.3f} m2 net, {spec.width:g} x {spec.height:g} m units at {ang:.1f} deg: "
            f"{ev['whole']} whole + {ev['fresh']} for {len(ev['cuts'])} cut(s) = {ev['units']} units"
        ),
    }
