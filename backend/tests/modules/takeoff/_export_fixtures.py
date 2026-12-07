"""Builders for export tests: plain measurements with known geometry and answers."""

from __future__ import annotations

import itertools
from typing import Any

from app.modules.takeoff.export_model import ExportMeasurement

_ids = itertools.count(1)

# 72 points per inch, 1:100 sheet -> 72 / (0.0254 * 100) points per metre
PPM_1_100 = 72 / (0.0254 * 100)


def rect(x: float, y: float, w: float, h: float) -> list[tuple[float, float]]:
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def make(
    type_: str = "area",
    *,
    group: str = "Slab",
    points: list[tuple[float, float]] | None = None,
    value: float | None = None,
    unit: str | None = None,
    page: int = 1,
    doc: str | None = "doc-1",
    doc_name: str = "A-101.pdf",
    color: str | None = "#2563EB",
    ppm: float | None = PPM_1_100,
    deduction: bool = False,
    annotation: str = "",
    count: int | None = None,
    meta: dict[str, Any] | None = None,
    source: str = "manual",
    **kw: Any,
) -> ExportMeasurement:
    unit = unit or {"area": "m2", "volume": "m3", "count": "pcs"}.get(type_, "m")
    return ExportMeasurement(
        id=kw.pop("id", f"m-{next(_ids)}"),
        document_id=doc,
        document_name=doc_name,
        page=page,
        type=type_,
        group_name=group,
        group_color=color,
        annotation=annotation,
        points=points if points is not None else [],
        measurement_value=value,
        measurement_unit=unit,
        depth=kw.pop("depth", None),
        volume=kw.pop("volume", value if type_ == "volume" else None),
        perimeter=kw.pop("perimeter", None),
        count_value=count,
        is_deduction=deduction,
        scale_pixels_per_unit=ppm,
        scale_source=kw.pop("scale_source", "manual_calibration" if ppm else None),
        source=source,
        review_status="confirmed",
        confidence=None,
        created_by="u1",
        created_at="2026-12-07T10:00:00+00:00",
        drawing_number=kw.pop("drawing_number", "A-101"),
        drawing_title=kw.pop("drawing_title", "Ground floor"),
        drawing_revision=kw.pop("drawing_revision", "B"),
        linked_boq_position_id=kw.pop("linked", None),
        metadata_=meta or {},
    )


def area_m2(pts: list[tuple[float, float]], ppm: float = PPM_1_100) -> float:
    n = len(pts)
    s = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
    return abs(s) / 2 / ppm**2
