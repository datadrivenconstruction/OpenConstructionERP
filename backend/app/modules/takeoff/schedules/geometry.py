# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Boxes and the reading frame.

All page coordinates are in the displayed orientation of the page, in points,
origin top-left, y down (what a viewer paints). Text can run along any of the
four right-angle directions; a table is always analysed in the frame in which
its text reads left to right, top to bottom, and mapped back afterwards.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Box:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    def union(self, other: Box) -> Box:
        return Box(min(self.x0, other.x0), min(self.y0, other.y0), max(self.x1, other.x1), max(self.y1, other.y1))

    def contains_point(self, x: float, y: float, pad: float = 0.0) -> bool:
        return self.x0 - pad <= x <= self.x1 + pad and self.y0 - pad <= y <= self.y1 + pad

    def intersects(self, other: Box) -> bool:
        return self.x0 < other.x1 and other.x0 < self.x1 and self.y0 < other.y1 and other.y0 < self.y1

    def inflate(self, pad: float) -> Box:
        return Box(self.x0 - pad, self.y0 - pad, self.x1 + pad, self.y1 + pad)

    def overlap_x(self, other: Box) -> float:
        return max(0.0, min(self.x1, other.x1) - max(self.x0, other.x0))

    def overlap_y(self, other: Box) -> float:
        return max(0.0, min(self.y1, other.y1) - max(self.y0, other.y0))


def union_all(boxes: Iterable[Box]) -> Box | None:
    out: Box | None = None
    for b in boxes:
        out = b if out is None else out.union(b)
    return out


@dataclass(frozen=True, slots=True)
class Word:
    """One run of text without a break, in page space."""

    text: str
    box: Box
    angle: int = 0  # visual counter-clockwise rotation of the baseline: 0, 90, 180, 270
    size: float = 0.0  # font height in points
    conf: float = 1.0  # 1.0 for a text layer, the recogniser's score for OCR


@dataclass(frozen=True, slots=True)
class Segment:
    """A straight stroke (rule line or the edge of a thin rectangle)."""

    x0: float
    y0: float
    x1: float
    y1: float


@dataclass(frozen=True, slots=True)
class Shape:
    """A closed or curved vector mark: a circle, hexagon, rectangle or arc."""

    box: Box
    kind: str  # "circle" | "polygon" | "rect" | "arc"


@dataclass(slots=True)
class Page:
    """Everything the pure layers need to know about one sheet."""

    number: int  # 1-based
    width: float
    height: float
    words: list[Word]
    segments: list[Segment]
    shapes: list[Shape]
    source: str = "text"  # "text" | "ocr"
    dense: bool = False  # the vector budget was hit; rulings were not read
    unread: str = ""  # why its tables could not all be read: "heavy", "time" or ""


_QUARTER = {0: 0, 90: 1, 180: 2, 270: 3}


def quantize_angle(deg: float, tol: float = 20.0) -> int | None:
    """Snap an angle to 0/90/180/270, or None when it is not close to one."""
    d = deg % 360.0
    best = min((0, 90, 180, 270, 360), key=lambda a: abs(d - a))
    if abs(d - best) > tol:
        return None
    return best % 360


class Frame:
    """Maps page space to the reading frame of text rotated by ``angle``."""

    __slots__ = ("angle", "_c", "_s")

    def __init__(self, angle: int) -> None:
        self.angle = angle % 360
        r = math.radians(self.angle)
        self._c = round(math.cos(r))
        self._s = round(math.sin(r))

    def point(self, x: float, y: float) -> tuple[float, float]:
        # reading direction (cos, -sin) in a y-down page; reading "down" (sin, cos)
        return x * self._c - y * self._s, x * self._s + y * self._c

    def inverse_point(self, u: float, v: float) -> tuple[float, float]:
        return u * self._c + v * self._s, -u * self._s + v * self._c

    def box(self, b: Box) -> Box:
        pts = [self.point(x, y) for x, y in ((b.x0, b.y0), (b.x1, b.y0), (b.x0, b.y1), (b.x1, b.y1))]
        us = [p[0] for p in pts]
        vs = [p[1] for p in pts]
        return Box(min(us), min(vs), max(us), max(vs))

    def inverse_box(self, b: Box) -> Box:
        pts = [self.inverse_point(u, v) for u, v in ((b.x0, b.y0), (b.x1, b.y0), (b.x0, b.y1), (b.x1, b.y1))]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return Box(min(xs), min(ys), max(xs), max(ys))

    def segment(self, s: Segment) -> Segment:
        a = self.point(s.x0, s.y0)
        b = self.point(s.x1, s.y1)
        return Segment(a[0], a[1], b[0], b[1])
