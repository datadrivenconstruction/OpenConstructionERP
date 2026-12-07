# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Symbol shapes used by the synthetic corpus, in a unit local frame.

A shape is a list of ops: ``("path", [segments], closed, fill)`` where each
segment is ``("M", p)``, ``("L", p)`` or ``("C", c1, c2, p)``. ``LOOKALIKES``
names pairs that share an outline but differ inside, the hard negatives.
"""

from __future__ import annotations

import math

K = 0.5522847498


def circle(cx: float, cy: float, r: float, *, fill: bool = False, ry: float | None = None):
    ry = r if ry is None else ry
    segs = [
        ("M", (cx + r, cy)),
        ("C", (cx + r, cy + K * ry), (cx + K * r, cy + ry), (cx, cy + ry)),
        ("C", (cx - K * r, cy + ry), (cx - r, cy + K * ry), (cx - r, cy)),
        ("C", (cx - r, cy - K * ry), (cx - K * r, cy - ry), (cx, cy - ry)),
        ("C", (cx + K * r, cy - ry), (cx + r, cy - K * ry), (cx + r, cy)),
    ]
    return ("path", segs, True, fill)


def line(x0: float, y0: float, x1: float, y1: float):
    return ("path", [("M", (x0, y0)), ("L", (x1, y1))], False, False)


def poly(pts, *, closed: bool = True, fill: bool = False):
    segs = [("M", pts[0]), *[("L", p) for p in pts[1:]]]
    return ("path", segs, closed, fill)


def arc(cx: float, cy: float, r: float, a0_deg: float, a1_deg: float):
    """Circular arc split into beziers of at most 90 degrees."""
    n = max(1, math.ceil(abs(a1_deg - a0_deg) / 90.0))
    step = math.radians(a1_deg - a0_deg) / n
    a = math.radians(a0_deg)
    segs = [("M", (cx + r * math.cos(a), cy + r * math.sin(a)))]
    t = 4.0 / 3.0 * math.tan(step / 4.0)
    for _ in range(n):
        b = a + step
        p0 = (cx + r * math.cos(a), cy + r * math.sin(a))
        p3 = (cx + r * math.cos(b), cy + r * math.sin(b))
        c1 = (p0[0] - t * r * math.sin(a), p0[1] + t * r * math.cos(a))
        c2 = (p3[0] + t * r * math.sin(b), p3[1] - t * r * math.cos(b))
        segs.append(("C", c1, c2, p3))
        a = b
    return ("path", segs, False, False)


SHAPES: dict[str, list] = {
    "light": [circle(0, 0, 1), line(-1, 0, 1, 0), line(0, -1, 0, 1)],
    "light_diag": [circle(0, 0, 1), line(-1, 0, 1, 0)],
    "socket": [circle(0, 0, 0.8), line(0.8, 0, 1.6, 0), line(1.6, -0.55, 1.6, 0.55)],
    "switch": [circle(0, 0, 0.45, fill=True), line(0.45, 0, 1.5, 0.9), line(1.5, 0.9, 1.9, 0.6)],
    "column": [poly([(-1, -1), (1, -1), (1, 1), (-1, 1)], fill=True)],
    "column_hollow": [poly([(-1, -1), (1, -1), (1, 1), (-1, 1)])],
    "sprinkler": [circle(0, 0, 1), circle(0, 0, 0.3, fill=True)],
    "sprinkler_hollow": [circle(0, 0, 1), circle(0, 0, 0.3)],
    "wc": [
        poly([(-0.9, -1.4), (0.9, -1.4), (0.9, -0.5), (-0.9, -0.5)]),
        circle(0, 0.35, 0.8, ry=1.05),
    ],
    "door": [line(0, 0, 0, 1), arc(0, 0, 1, 90, 0)],
    "triangle": [poly([(-1, -0.8), (1, -0.8), (0, 1)], fill=True)],
    "triangle_hollow": [poly([(-1, -0.8), (1, -0.8), (0, 1)])],
    "chiral": [poly([(-0.6, -1), (-0.6, 1), (0.9, 1)], closed=False), line(-0.6, 0, 0.4, 0)],
}

LOOKALIKES = {
    "light": "light_diag",
    "light_diag": "light",
    "column": "column_hollow",
    "column_hollow": "column",
    "sprinkler": "sprinkler_hollow",
    "sprinkler_hollow": "sprinkler",
    "triangle": "triangle_hollow",
    "triangle_hollow": "triangle",
}


def local_points(shape: list, per_curve: int = 12) -> list[tuple[float, float]]:
    """Dense points of a shape's ink in local space (for bbox / truth centre)."""
    out: list[tuple[float, float]] = []
    for _, segs, _closed, _fill in shape:
        cur = (0.0, 0.0)
        for s in segs:
            if s[0] == "M":
                cur = s[1]
                out.append(cur)
            elif s[0] == "L":
                cur = s[1]
                out.append(cur)
            else:
                c1, c2, p = s[1], s[2], s[3]
                for i in range(1, per_curve + 1):
                    t = i / per_curve
                    mt = 1 - t
                    out.append(
                        (
                            mt**3 * cur[0] + 3 * mt**2 * t * c1[0] + 3 * mt * t**2 * c2[0] + t**3 * p[0],
                            mt**3 * cur[1] + 3 * mt**2 * t * c1[1] + 3 * mt * t**2 * c2[1] + t**3 * p[1],
                        )
                    )
                cur = p
    return out
