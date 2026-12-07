# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Seeded synthetic floor-plan sheets with the answer known by construction.

``generate(seed, preset)`` draws a PDF with reportlab (byte-stable for a seed)
and returns it together with a truth dict: rooms, walls, symbol instances (with
rotation, mirror and size), dimensions and the sheet scale. All truth
coordinates are PDF points in unrotated top-left page space, the same space
the production reader returns.
"""

from __future__ import annotations

import io
import math
import random
from dataclasses import dataclass, field, replace
from typing import Any

from reportlab.pdfgen import canvas

from . import symbols_lib as sl

SHEETS = {"A3": (1190.55, 841.89), "A1": (2383.94, 1683.78), "ARCH_D": (2592.0, 1728.0)}
PT_PER_M_AT_1 = 72.0 / 0.0254


@dataclass(frozen=True)
class Preset:
    name: str
    sheet: str = "A3"
    units: str = "metric"
    ratio: int = 100
    rotate: int = 0  # whole sheet rotated by 0/90/180/270 degrees clockwise
    sigma: float = 0.0  # vertex jitter, points
    any_angle: bool = False  # symbols at any rotation, else multiples of 90
    mirror_prob: float = 0.3
    split_prob: float = 0.0  # a stroke drawn as two pieces
    dup_prob: float = 0.0  # a symbol drawn twice
    merge_prob: float = 0.0  # a symbol's strokes drawn as one path
    clutter: int = 0
    hatch: bool = False
    touch: float = 0.0  # share of symbols placed touching a wall
    overdraw: int = 0  # long thin lines crossing symbols
    multiscale: bool = False
    room_polys: bool = True
    legend: bool = True
    multi_view: bool = False
    fillers: int = 0  # extra short segments, for the huge-sheet preset
    n_classes: int = 5
    lookalikes: bool = True
    scale_style: int = -1  # -1: plain; >=0: variant text; -2: no scale text at all
    tags: tuple[str, ...] = field(default_factory=tuple)


PRESETS: dict[str, Preset] = {
    "clean": Preset("clean", tags=("clean",)),
    "rot90": Preset("rot90", rotate=90, tags=("rotated_sheet",)),
    "rot270_any": Preset("rot270_any", rotate=270, any_angle=True, tags=("rotated_sheet", "any_angle")),
    "any_angle": Preset("any_angle", any_angle=True, mirror_prob=0.5, tags=("any_angle", "mirror")),
    "noise": Preset("noise", any_angle=True, sigma=0.12, tags=("noise", "any_angle")),
    "noise_hard": Preset("noise_hard", any_angle=True, sigma=0.2, split_prob=0.3, tags=("noise", "split")),
    "clutter": Preset("clutter", clutter=140, hatch=True, overdraw=14, any_angle=True, tags=("clutter", "hatch")),
    "touching": Preset("touching", touch=0.5, any_angle=False, tags=("touching",)),
    "split_dup": Preset(
        "split_dup", split_prob=0.5, dup_prob=0.3, merge_prob=0.4, sigma=0.05, tags=("split", "dup", "merge")
    ),
    "imperial": Preset("imperial", sheet="ARCH_D", units="imperial", ratio=48, any_angle=True, tags=("imperial",)),
    "multiscale": Preset("multiscale", multiscale=True, any_angle=True, tags=("multiscale",)),
    "busy": Preset(
        "busy",
        clutter=90,
        hatch=True,
        touch=0.3,
        overdraw=8,
        sigma=0.1,
        split_prob=0.2,
        any_angle=True,
        multi_view=True,
        tags=("clutter", "touching", "noise", "multi_view"),
    ),
    "a1_dense": Preset(
        "a1_dense", sheet="A1", ratio=50, clutter=60, hatch=True, any_angle=True, n_classes=6, tags=("a1",)
    ),
    "walls_only": Preset("walls_only", room_polys=False, hatch=True, any_angle=True, tags=("walls_only", "hatch")),
    "scale_de": Preset("scale_de", scale_style=0, ratio=50, multi_view=True, tags=("scale_variant",)),
    "scale_spaced": Preset("scale_spaced", scale_style=1, ratio=200, tags=("scale_variant",)),
    "scale_imp": Preset(
        "scale_imp", sheet="ARCH_D", units="imperial", ratio=96, scale_style=0, tags=("scale_variant", "imperial")
    ),
    "scale_none": Preset("scale_none", scale_style=-2, tags=("scale_absent",)),
    "huge": Preset("huge", sheet="A1", ratio=50, fillers=120_000, clutter=60, any_angle=True, tags=("huge",)),
}


@dataclass
class Scene:
    seed: int
    preset: str
    pdf: bytes
    truth: dict[str, Any]


# ── geometry helpers ────────────────────────────────────────────────────────


def _rot(theta: float, x: float, y: float) -> tuple[float, float]:
    c, s = math.cos(theta), math.sin(theta)
    return c * x - s * y, s * x + c * y


class _Sheet:
    """reportlab canvas in top-left coordinates with an optional whole-sheet rotation."""

    def __init__(self, w: float, h: float, rotate: int, rng: random.Random, sigma: float) -> None:
        self.w, self.h, self.rotate, self.rng, self.sigma = w, h, rotate, rng, sigma
        self.pw, self.ph = (h, w) if rotate in (90, 270) else (w, h)
        self.buf = io.BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=(self.pw, self.ph), invariant=1, pageCompression=0)
        self.c.translate(0, self.ph)
        self.c.scale(1, -1)

    def T(self, x: float, y: float) -> tuple[float, float]:
        if self.rotate == 90:
            return self.h - y, x
        if self.rotate == 180:
            return self.w - x, self.h - y
        if self.rotate == 270:
            return y, self.w - x
        return x, y

    def _j(self, p: tuple[float, float], sigma: float) -> tuple[float, float]:
        x, y = self.T(*p)
        if sigma > 0:
            x += self.rng.gauss(0, sigma)
            y += self.rng.gauss(0, sigma)
        return x, y

    def path(
        self, ops: list, *, closed: bool, fill: bool, width: float, sigma: float = 0.0, stroke: bool = True
    ) -> None:
        c = self.c
        pth = c.beginPath()
        for op in ops:
            if op[0] == "M":
                pth.moveTo(*self._j(op[1], sigma))
            elif op[0] == "L":
                pth.lineTo(*self._j(op[1], sigma))
            else:
                a, b, p = (self._j(q, sigma) for q in op[1:4])
                pth.curveTo(a[0], a[1], b[0], b[1], p[0], p[1])
        if closed:
            pth.close()
        c.setLineWidth(width)
        c.setStrokeColorRGB(0, 0, 0)
        c.setFillColorRGB(0, 0, 0)
        c.drawPath(pth, stroke=1 if stroke else 0, fill=1 if fill else 0)

    def line(self, a, b, width: float = 0.3, sigma: float = 0.0) -> None:
        self.path([("M", a), ("L", b)], closed=False, fill=False, width=width, sigma=sigma)

    def text(self, x: float, y: float, s: str, size: float = 8.0, bold: bool = False) -> None:
        c = self.c
        tx, ty = self.T(x, y)
        c.saveState()
        c.translate(tx, ty)
        c.scale(1, -1)
        c.rotate(-self.rotate)
        c.setFillColorRGB(0, 0, 0)
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.drawString(0, 0, s)
        c.restoreState()

    def finish(self) -> bytes:
        self.c.showPage()
        self.c.save()
        return self.buf.getvalue()


# ── plan layout ─────────────────────────────────────────────────────────────


def _bsp(rng: random.Random, x: float, y: float, w: float, h: float, rooms: list, cuts: list, depth: int = 0) -> None:
    min_side = 3.2
    can_v, can_h = w >= 2 * min_side, h >= 2 * min_side
    if (not can_v and not can_h) or (depth > 0 and w <= 7.5 and h <= 7.5 and rng.random() < 0.6):
        rooms.append((x, y, w, h))
        return
    vertical = can_v and (not can_h or w >= h)
    if vertical:
        sx = x + rng.uniform(min_side, w - min_side)
        cuts.append(("v", sx, y, y + h))
        _bsp(rng, x, y, sx - x, h, rooms, cuts, depth + 1)
        _bsp(rng, sx, y, x + w - sx, h, rooms, cuts, depth + 1)
    else:
        sy = y + rng.uniform(min_side, h - min_side)
        cuts.append(("h", sy, x, x + w))
        _bsp(rng, x, y, w, sy - y, rooms, cuts, depth + 1)
        _bsp(rng, x, sy, w, y + h - sy, rooms, cuts, depth + 1)


def _fmt_dim(metres: float, units: str) -> str:
    if units == "metric":
        return f"{round(metres * 1000):,}".replace(",", " ")
    inches = round(metres / 0.0254)
    return f"{inches // 12}'-{inches % 12}\""


def _scale_label(preset: Preset) -> tuple[str, int]:
    if preset.scale_style == -2:
        return "", preset.ratio
    if preset.units == "metric":
        variants = [f"M 1:{preset.ratio}", f"Scale 1 : {preset.ratio}", f"SCALE 1:{preset.ratio}"]
        return variants[preset.scale_style] if preset.scale_style >= 0 else variants[2], preset.ratio
    table = {48: '1/4" = 1\'-0"', 96: '1/8" = 1\'-0"', 24: '1/2" = 1\'-0"'}
    base = table[preset.ratio]
    variants = [f"SCALE: {base.replace(' ', '')}", f"SCALE: {base}"]
    return variants[preset.scale_style] if preset.scale_style >= 0 else variants[1], preset.ratio


# ── generator ───────────────────────────────────────────────────────────────


def generate(seed: int, preset: Preset | str = "clean") -> Scene:  # noqa: C901
    """Draw one sheet. Deterministic for ``(seed, preset)``."""
    if isinstance(preset, str):
        preset = PRESETS[preset]
    rng = random.Random(f"{preset.name}:{seed}")
    W, H = SHEETS[preset.sheet]
    sh = _Sheet(W, H, preset.rotate, rng, preset.sigma)
    ppm = PT_PER_M_AT_1 / preset.ratio  # points per metre on paper
    T = sh.T

    # Plan region and building footprint (metres, origin top-left of region).
    margin = 50.0
    tb_w = 210.0 if preset.sheet == "A3" else 300.0
    reg_x0, reg_y0 = margin + 30, margin + 40
    reg_x1, reg_y1 = W - tb_w - margin, H - margin - 70
    max_w, max_h = (reg_x1 - reg_x0) / ppm, (reg_y1 - reg_y0) / ppm
    bw = min(max_w * 0.92, rng.uniform(16, 34))
    bh = min(max_h * 0.92, rng.uniform(11, 22))
    bx0 = reg_x0 + (reg_x1 - reg_x0 - bw * ppm) / 2
    by0 = reg_y0 + (reg_y1 - reg_y0 - bh * ppm) / 2

    def P(mx: float, my: float) -> tuple[float, float]:
        return bx0 + mx * ppm, by0 + my * ppm

    rooms_m: list[tuple[float, float, float, float]] = []
    cuts: list[tuple[str, float, float, float]] = []
    _bsp(rng, 0.0, 0.0, bw, bh, rooms_m, cuts)
    t_ext, t_int = 0.30, 0.15

    # Walls: exterior ring + partitions, split at door gaps.
    door_w = 0.9
    walls: list[dict[str, Any]] = []
    doors: list[dict[str, Any]] = []
    wall_pieces: list[tuple[tuple[float, float], tuple[float, float], float]] = []

    def add_wall(a: tuple[float, float], b: tuple[float, float], t: float, with_doors: bool) -> None:
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        walls.append(
            {"p0": list(map(float, T(*P(*a)))), "p1": list(map(float, T(*P(*b)))), "length_m": length, "thickness_m": t}
        )
        cuts_at: list[float] = []
        if with_doors and length > 2.6:
            for _ in range(1 if length < 6 else 2):
                if rng.random() < 0.85:
                    s = rng.uniform(1.0, length - 1.0 - door_w)
                    if all(abs(s - o) > door_w + 0.8 for o in cuts_at):
                        cuts_at.append(s)
        cuts_at.sort()
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        pos = 0.0
        for s in cuts_at:
            wall_pieces.append(((a[0] + ux * pos, a[1] + uy * pos), (a[0] + ux * s, a[1] + uy * s), t))
            pos = s + door_w
            hinge_left = rng.random() < 0.5
            gap0 = (a[0] + ux * s, a[1] + uy * s)
            gap1 = (a[0] + ux * (s + door_w), a[1] + uy * (s + door_w))
            doors.append(
                {"gap0": gap0, "gap1": gap1, "hinge_left": hinge_left, "mirror": rng.random() < 0.5, "dir": (ux, uy)}
            )
        wall_pieces.append(((a[0] + ux * pos, a[1] + uy * pos), b, t))

    add_wall((0, 0), (bw, 0), t_ext, False)
    add_wall((bw, 0), (bw, bh), t_ext, False)
    add_wall((bw, bh), (0, bh), t_ext, False)
    add_wall((0, bh), (0, 0), t_ext, False)
    for kind, pos, lo, hi in cuts:
        if kind == "v":
            add_wall((pos, lo), (pos, hi), t_int, True)
        else:
            add_wall((lo, pos), (hi, pos), t_int, True)

    # Draw walls as double lines with a small jitter.
    wsig = preset.sigma * 0.5
    for a, b, t in wall_pieces:
        ln = math.hypot(b[0] - a[0], b[1] - a[1])
        if ln < 1e-6:
            continue
        nx, ny = -(b[1] - a[1]) / ln, (b[0] - a[0]) / ln
        for sgn in (-1, 1):
            o = sgn * t / 2
            sh.line(P(a[0] + nx * o, a[1] + ny * o), P(b[0] + nx * o, b[1] + ny * o), 0.5, wsig)

    # Rooms: interior rectangle by construction (walls centred on room borders).
    rooms_truth = []
    for i, (x, y, w, h) in enumerate(rooms_m):
        ins = [
            t_ext / 2 if x <= 1e-9 else t_int / 2,
            t_ext / 2 if y <= 1e-9 else t_int / 2,
            t_ext / 2 if abs(x + w - bw) < 1e-9 else t_int / 2,
            t_ext / 2 if abs(y + h - bh) < 1e-9 else t_int / 2,
        ]
        ix0, iy0, ix1, iy1 = x + ins[0], y + ins[1], x + w - ins[2], y + h - ins[3]
        poly = [T(*P(ix0, iy0)), T(*P(ix1, iy0)), T(*P(ix1, iy1)), T(*P(ix0, iy1))]
        rooms_truth.append(
            {
                "id": f"R{i + 1}",
                "polygon": [list(map(float, p)) for p in poly],
                "area_m2": (ix1 - ix0) * (iy1 - iy0),
                "perimeter_m": 2 * ((ix1 - ix0) + (iy1 - iy0)),
                "bbox_m": [ix0, iy0, ix1, iy1],
            }
        )
        if preset.room_polys:
            pts = [P(ix0, iy0), P(ix1, iy0), P(ix1, iy1), P(ix0, iy1)]
            sh.path([("M", pts[0]), *[("L", q) for q in pts[1:]]], closed=True, fill=False, width=0.2)
        cx, cy = P((ix0 + ix1) / 2, (iy0 + iy1) / 2)
        sh.text(cx - 14, cy + 3, f"ROOM {i + 1}", 6.5)
        if preset.hatch and rng.random() < 0.35:
            _hatch(sh, P(ix0, iy0), P(ix1, iy1), 4.0)

    # Door symbols.
    classes_all = [k for k in sl.SHAPES if k != "door"]
    rng.shuffle(classes_all)
    chosen: list[str] = []
    for k in classes_all:
        if len(chosen) >= preset.n_classes:
            break
        if k in chosen:
            continue
        chosen.append(k)
        if (
            preset.lookalikes
            and k in sl.LOOKALIKES
            and sl.LOOKALIKES[k] not in chosen
            and len(chosen) < preset.n_classes
        ):
            chosen.append(sl.LOOKALIKES[k])
    symbols: dict[str, dict[str, Any]] = {"door": {"instances": [], "ignore": [], "u": door_w * ppm}}
    for k in chosen:
        symbols[k] = {"instances": [], "ignore": [], "u": rng.uniform(5.5, 9.0)}

    def draw_symbol(
        cls: str,
        ox: float,
        oy: float,
        theta: float,
        mirror: bool,
        u: float,
        *,
        ignore: bool = False,
        sigma: float | None = None,
    ) -> dict[str, Any]:
        sig = preset.sigma if sigma is None else sigma
        shape = sl.SHAPES[cls]
        mx = -1.0 if mirror else 1.0

        def tp(p):
            x, y = _rot(theta, mx * p[0] * u, p[1] * u)
            return (ox + x, oy + y)

        width = rng.uniform(0.25, 0.5)
        merged = rng.random() < preset.merge_prob and len({bool(f) for _, _, _, f in shape}) == 1
        repeats = 2 if rng.random() < preset.dup_prob else 1
        for _ in range(repeats):
            pieces: list[tuple[list, bool, bool]] = []
            for _, segs, closed, fill in shape:
                ops: list = []
                prev = None
                for s in segs:
                    if s[0] == "M":
                        ops.append(("M", tp(s[1])))
                        prev = s[1]
                    elif s[0] == "L":
                        q = s[1]
                        if prev is not None and rng.random() < preset.split_prob:
                            mid = ((prev[0] + q[0]) / 2, (prev[1] + q[1]) / 2)
                            ops.append(("L", tp(mid)))
                            pieces.append((ops, False, False))
                            ops = [("M", tp(mid)), ("L", tp(q))]
                        else:
                            ops.append(("L", tp(q)))
                        prev = q
                    else:
                        ops.append(("C", tp(s[1]), tp(s[2]), tp(s[3])))
                        prev = s[3]
                pieces.append((ops, closed, fill))
            if merged:
                allops = [o for ops, _, _ in pieces for o in ops]
                sh.path(allops, closed=False, fill=any(f for _, _, f in pieces), width=width, sigma=sig)
            else:
                for ops, closed, fill in pieces:
                    sh.path(ops, closed=closed, fill=fill, width=width, sigma=sig)
        pts = sl.local_points(shape)
        lx0, lx1 = min(p[0] for p in pts), max(p[0] for p in pts)
        ly0, ly1 = min(p[1] for p in pts), max(p[1] for p in pts)
        cen = tp(((lx0 + lx1) / 2, (ly0 + ly1) / 2))
        corners = [tp(p) for p in ((lx0, ly0), (lx1, ly0), (lx1, ly1), (lx0, ly1))]
        ex = [T(*q) for q in corners]
        cx, cy = T(*cen)
        diag = math.hypot((lx1 - lx0) * u, (ly1 - ly0) * u)
        return {
            "x": cx,
            "y": cy,
            "diag": diag,
            "u": u,
            "rot_deg": (math.degrees(theta) + preset.rotate) % 360.0,
            "mirror": mirror,
            "bbox": [min(p[0] for p in ex), min(p[1] for p in ex), max(p[0] for p in ex), max(p[1] for p in ex)],
            "ignore": ignore,
        }

    # Doors.
    for d in doors:
        ux, uy = d["dir"]
        hinge = d["gap0"] if d["hinge_left"] else d["gap1"]
        sgn = 1.0 if d["hinge_left"] else -1.0
        ang = math.atan2(uy * sgn, ux * sgn)
        theta = ang + (math.pi if d["mirror"] else 0.0)
        ox, oy = P(*hinge)
        inst = draw_symbol("door", ox, oy, theta, d["mirror"], door_w * ppm)
        symbols["door"]["instances"].append(inst)

    # Free-standing symbols.
    occupied: list[tuple[float, float, float]] = [(*P(*d["gap0"]), 2.0 * door_w * ppm) for d in doors]
    wall_lines = [(P(*a), P(*b), t * ppm / 2) for a, b, t in wall_pieces]

    def near_wall(x: float, y: float) -> float:
        best = 1e9
        for a, b, hw in wall_lines:
            vx, vy = b[0] - a[0], b[1] - a[1]
            L2 = vx * vx + vy * vy or 1.0
            t = max(0.0, min(1.0, ((x - a[0]) * vx + (y - a[1]) * vy) / L2))
            best = min(best, math.hypot(x - a[0] - t * vx, y - a[1] - t * vy) - hw)
        return best

    for cls in chosen:
        u0 = symbols[cls]["u"]
        n = rng.randint(6, 16)
        placed = 0
        tries = 0
        while placed < n and tries < 2500:
            tries += 1
            u = u0 * (1.0 + rng.uniform(-0.03, 0.03))
            if preset.multiscale and rng.random() < 0.4:
                u = u0 * rng.choice([0.7, 1.45])
            touch = rng.random() < preset.touch
            x, y = P(rng.uniform(0.6, bw - 0.6), rng.uniform(0.6, bh - 0.6))
            reach = 2.0 * u
            d = near_wall(x, y)
            if touch:
                # Slide towards the nearest wall until the symbol rim touches its face.
                if d > 4 * u or d < 0:
                    continue
                best = min(wall_lines, key=lambda w: abs(_dist_seg(x, y, w)))
                nx, ny = _normal_to(x, y, best)
                x, y = x - nx * (d - reach * 0.6), y - ny * (d - reach * 0.6)
            elif d < reach * 1.3:
                continue
            if any(math.hypot(x - ox, y - oy) < r + reach * 1.2 for ox, oy, r in occupied):
                continue
            theta = math.radians(rng.uniform(0, 360)) if preset.any_angle else math.radians(90 * rng.randint(0, 3))
            mirror = rng.random() < preset.mirror_prob
            inst = draw_symbol(cls, x, y, theta, mirror, u)
            inst["scale"] = u / u0
            symbols[cls]["instances"].append(inst)
            occupied.append((x, y, reach))
            placed += 1
    for cls, rec in symbols.items():
        for inst in rec["instances"]:
            inst.setdefault("scale", 1.0)

    # Distractor clutter: random strokes away from symbols.
    for _ in range(preset.clutter):
        x, y = P(rng.uniform(0.3, bw - 0.3), rng.uniform(0.3, bh - 0.3))
        if any(math.hypot(x - ox, y - oy) < r + 8 for ox, oy, r in occupied):
            continue
        kind = rng.random()
        if kind < 0.5:
            a = rng.uniform(0, math.tau)
            ln = rng.uniform(3, 25)
            sh.line((x, y), (x + ln * math.cos(a), y + ln * math.sin(a)), 0.3, preset.sigma)
        elif kind < 0.8:
            r = rng.uniform(1.5, 6)
            sh.path(sl.circle(x, y, r)[1], closed=True, fill=False, width=0.3)
        else:
            s = rng.uniform(2, 9)
            sh.path(
                [("M", (x, y)), ("L", (x + s, y)), ("L", (x + s, y + s)), ("L", (x, y + s))],
                closed=True,
                fill=False,
                width=0.3,
            )
    # Long thin lines (dimension/leader/gridline style) crossing the plan, some across symbols.
    all_inst = [i for rec in symbols.values() for i in rec["instances"] if rec is not symbols["door"]]
    for k in range(preset.overdraw):
        if all_inst and rng.random() < 0.8:
            tgt = rng.choice(all_inst)
            a = rng.uniform(0, math.pi)
            Lh = rng.uniform(40, 120)
            c0 = _untransform(sh, tgt["x"], tgt["y"])
            sh.line(
                (c0[0] - Lh * math.cos(a), c0[1] - Lh * math.sin(a)),
                (c0[0] + Lh * math.cos(a), c0[1] + Lh * math.sin(a)),
                0.2,
            )
        else:
            sh.line(P(0, rng.uniform(0, bh)), P(bw, rng.uniform(0, bh)), 0.2)

    # Dimensions along the south side.
    dims = []
    xs = sorted({0.0, bw, *[c[1] for c in cuts if c[0] == "v"]})
    ydim = by0 + bh * ppm + 26
    for a, b in zip(xs[:-1], xs[1:], strict=True):
        pa, pb = P(a, bh), P(b, bh)
        sh.line((pa[0], ydim), (pb[0], ydim), 0.3)
        for p in (pa, pb):
            sh.line((p[0], p[1] + 4), (p[0], ydim + 4), 0.2)
            sh.line((p[0] - 2.5, ydim + 2.5), (p[0] + 2.5, ydim - 2.5), 0.5)
        label = _fmt_dim(b - a, preset.units)
        sh.text((pa[0] + pb[0]) / 2 - 8, ydim - 3, label, 6.5)
        dims.append(
            {
                "p0": list(map(float, T(pa[0], ydim))),
                "p1": list(map(float, T(pb[0], ydim))),
                "value_m": b - a,
                "text": label,
            }
        )

    # Title block, legend, scale labels.
    tbx = W - tb_w - margin + 10
    sh.path(
        [
            ("M", (margin - 10, margin - 10)),
            ("L", (W - margin + 10, margin - 10)),
            ("L", (W - margin + 10, H - margin + 10)),
            ("L", (margin - 10, H - margin + 10)),
        ],
        closed=True,
        fill=False,
        width=1.0,
    )
    sh.path([("M", (tbx, margin - 10)), ("L", (tbx, H - margin + 10))], closed=False, fill=False, width=0.8)
    label, ratio = _scale_label(preset)
    sh.text(tbx + 10, H - margin - 40, f"GROUND FLOOR PLAN   {label}".rstrip(), 8, True)
    sh.text(tbx + 10, H - margin - 24, f"SHEET A-{100 + seed % 100}   REV {seed % 7}   2026-12-07", 7)
    if preset.multi_view:
        sh.text(tbx + 10, H - margin - 100, "DETAIL A   1:20", 7)
        sh.text(tbx + 10, H - margin - 86, "SECTION B-B   1:50", 7)
    sh.text(reg_x0, reg_y0 - 12, "FLOOR PLAN", 9, True)
    if preset.legend:
        ly = margin + 20
        sh.text(tbx + 10, ly, "LEGEND", 8, True)
        for cls in chosen:
            ly += 26
            inst = draw_symbol(cls, tbx + 30, ly, 0.0, False, symbols[cls]["u"], ignore=True, sigma=0.0)
            symbols[cls]["ignore"].append(inst)
            sh.text(tbx + 60, ly + 3, cls.upper().replace("_", " "), 6.5)

    sh.text(reg_x0, H - margin + 2, f"BUILDING {bw:.1f} x {bh:.1f} m", 6)

    # Filler segments for the huge preset (hatch-like terrain lines, outside the building).
    if preset.fillers:
        _fillers(
            sh,
            rng,
            preset.fillers,
            (margin, margin, tbx - 10, H - margin),
            (bx0 - 30, by0 - 30, bx0 + bw * ppm + 30, by0 + bh * ppm + 60),
        )

    pdf = sh.finish()
    page_scale = ppm
    truth: dict[str, Any] = {
        "scene_id": f"{preset.name}-{seed}",
        "seed": seed,
        "preset": preset.name,
        "tags": list(preset.tags),
        "license": "own",
        "page": {"w": sh.pw, "h": sh.ph, "rotate_sheet_deg": preset.rotate},
        "scale": {
            "ratio": ratio,
            "text": label,
            "text_present": bool(label),
            "units": preset.units,
            "pt_per_m": page_scale,
        },
        "rooms": rooms_truth,
        "walls": walls,
        "wall_length_m": sum(w["length_m"] for w in walls),
        "symbols": symbols,
        "dimensions": dims,
    }
    return Scene(seed, preset.name, pdf, truth)


def _dist_seg(x: float, y: float, w) -> float:
    a, b, hw = w
    vx, vy = b[0] - a[0], b[1] - a[1]
    L2 = vx * vx + vy * vy or 1.0
    t = max(0.0, min(1.0, ((x - a[0]) * vx + (y - a[1]) * vy) / L2))
    return math.hypot(x - a[0] - t * vx, y - a[1] - t * vy) - hw


def _normal_to(x: float, y: float, w) -> tuple[float, float]:
    a, b, _ = w
    vx, vy = b[0] - a[0], b[1] - a[1]
    L2 = vx * vx + vy * vy or 1.0
    t = max(0.0, min(1.0, ((x - a[0]) * vx + (y - a[1]) * vy) / L2))
    dx, dy = x - a[0] - t * vx, y - a[1] - t * vy
    d = math.hypot(dx, dy) or 1.0
    return -dx / d, -dy / d  # unit vector pointing from the point to the wall


def _untransform(sh: _Sheet, x: float, y: float) -> tuple[float, float]:
    """Inverse of the sheet rotation (truth page space back to scene space)."""
    if sh.rotate == 90:
        return y, sh.h - x
    if sh.rotate == 180:
        return sh.w - x, sh.h - y
    if sh.rotate == 270:
        return sh.w - y, x
    return x, y


def _hatch(sh: _Sheet, p0, p1, step: float) -> None:
    x0, y0 = p0
    x1, y1 = p1
    w, h = x1 - x0, y1 - y0
    k = -h
    while k < w:
        ax, ay = max(k, 0.0), max(-k, 0.0)
        run = min(w - ax, h - ay)
        if run > 0.5:
            sh.line((x0 + ax, y0 + ay), (x0 + ax + run, y0 + ay + run), 0.15)
        k += step


def _fillers(sh: _Sheet, rng: random.Random, n: int, area, hole) -> None:
    ax0, ay0, ax1, ay1 = area
    per = 60
    for _ in range(n // per):
        x, y = rng.uniform(ax0, ax1), rng.uniform(ay0, ay1)
        if hole[0] < x < hole[2] and hole[1] < y < hole[3]:
            continue
        ops = [("M", (x, y))]
        for _ in range(per):
            x += rng.uniform(-4, 4)
            y += rng.uniform(-4, 4)
            ops.append(("L", (x, y)))
        sh.path(ops, closed=False, fill=False, width=0.15)


def with_overrides(preset: Preset, **kw: Any) -> Preset:
    return replace(preset, **kw)
