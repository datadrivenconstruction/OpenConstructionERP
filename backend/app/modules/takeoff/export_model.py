"""Plain data model shared by the DXF, XLSX and PDF exporters.

The exporters never see the ORM: the service loads rows once, converts them to
:class:`ExportMeasurement` and hands plain objects to pure functions, which keeps
every format testable without a database.

``ExportMeasurement`` carries the attribute names the server's quantity rules
read (``type``, ``measurement_unit``, ``metadata_``, ``volume`` ...), so
:func:`quantity` reuses :func:`effective_takeoff_quantity` instead of
re-deriving wall height, slope, wastage and multiplier a second time.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.modules.takeoff.service import effective_takeoff_quantity

ANNOTATION_TYPES = frozenset({"cloud", "arrow", "text", "rectangle", "highlight"})
DEFAULT_COLOR = "#2563EB"
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


@dataclass
class ExportMeasurement:
    id: str
    document_id: str | None
    document_name: str
    page: int
    type: str
    group_name: str
    group_color: str | None
    annotation: str
    points: list[tuple[float, float]]
    measurement_value: float | None
    measurement_unit: str
    depth: float | None
    volume: float | None
    perimeter: float | None
    count_value: int | None
    is_deduction: bool
    scale_pixels_per_unit: float | None
    scale_source: str | None
    source: str
    review_status: str
    confidence: float | None
    created_by: str
    created_at: str
    drawing_number: str | None
    drawing_title: str | None
    drawing_revision: str | None
    linked_boq_position_id: str | None
    metadata_: dict[str, Any] = field(default_factory=dict)

    @property
    def color(self) -> str:
        c = self.group_color
        return c if c and _HEX.match(c) else DEFAULT_COLOR

    @property
    def is_annotation(self) -> bool:
        return self.type in ANNOTATION_TYPES

    @property
    def measured_outside(self) -> bool:
        return bool(self.metadata_.get("measured_outside"))

    @property
    def floor(self) -> str:
        for key in ("floor", "level", "storey"):
            v = self.metadata_.get(key)
            if v:
                return str(v)
        return ""

    @property
    def room(self) -> str:
        for key in ("room", "room_name"):
            v = self.metadata_.get(key)
            if v:
                return str(v)
        if self.type == "area" and self.annotation and not self.measured_outside:
            return self.annotation
        return ""


@dataclass
class ExportDocument:
    id: str
    name: str
    path: str | None = None  # source PDF on disk; None when the file is gone
    pages: int = 0


@dataclass
class Agg:
    rows: int = 0
    gross: Decimal = Decimal(0)
    deductions: Decimal = Decimal(0)

    @property
    def net(self) -> Decimal:
        return self.gross - self.deductions


def _dec(v: float | Decimal | None) -> Decimal:
    return Decimal(repr(v)) if isinstance(v, float) else Decimal(v or 0)


def quantity(m: ExportMeasurement) -> tuple[Decimal, str] | None:
    """The quantity a row reports and its unit, ``None`` when it has none.

    A deduction returns its raw positive area with the stored unit; callers
    subtract it. Everything else is the row's *effective* quantity, so this
    workbook and the on-screen ledger always agree.
    """
    if m.is_deduction:
        if m.measurement_value is None:
            return None
        return _dec(m.measurement_value), (m.measurement_unit or "m2")
    value, unit = effective_takeoff_quantity(m)
    if value is None:
        return None
    return _dec(value), (unit or m.measurement_unit or "")


def aggregate(measurements: list[ExportMeasurement], key: Any) -> dict[Any, Agg]:
    """Sum quantities by ``key(m, unit)``; only measurements, never annotations."""
    out: dict[Any, Agg] = defaultdict(Agg)
    for m in measurements:
        if m.is_annotation:
            continue
        q = quantity(m)
        if q is None:
            continue
        value, unit = q
        agg = out[key(m, unit)]
        agg.rows += 1
        if m.is_deduction:
            agg.deductions += value
        else:
            agg.gross += value
    return dict(out)


def pretty_unit(unit: str) -> str:
    return {"m2": "m²", "m3": "m³", "ft2": "ft²", "ft3": "ft³", "sft": "ft²", "cft": "ft³"}.get(unit, unit)


def polygon_area(points: list[tuple[float, float]]) -> float:
    n = len(points)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def centroid(points: list[tuple[float, float]]) -> tuple[float, float]:
    """Area centroid of a polygon, falling back to the vertex mean for degenerate shapes."""
    n = len(points)
    if n == 0:
        return 0.0, 0.0
    a = 0.0
    cx = cy = 0.0
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        cross = x1 * y2 - x2 * y1
        a += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    if abs(a) < 1e-12:
        return sum(p[0] for p in points) / n, sum(p[1] for p in points) / n
    a *= 0.5
    return cx / (6 * a), cy / (6 * a)


def path_midpoint(points: list[tuple[float, float]]) -> tuple[float, float]:
    """Point halfway along an open path."""
    if len(points) == 1:
        return points[0]
    seg = [math.dist(points[i], points[i + 1]) for i in range(len(points) - 1)]
    total = sum(seg)
    if total == 0:
        return points[0]
    half = total / 2
    run = 0.0
    for i, s in enumerate(seg):
        if run + s >= half:
            t = (half - run) / s if s else 0
            return (
                points[i][0] + (points[i + 1][0] - points[i][0]) * t,
                points[i][1] + (points[i + 1][1] - points[i][1]) * t,
            )
        run += s
    return points[-1]


def fmt_qty(value: Decimal | float, unit: str) -> str:
    v = float(value)
    text = f"{v:,.2f}" if abs(v) < 1000 or unit in ("m", "m2", "m3") else f"{v:,.0f}"
    if unit == "pcs":
        text = f"{v:,.0f}"
    return f"{text} {pretty_unit(unit)}".strip()
