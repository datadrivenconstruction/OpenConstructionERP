# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Drawing units to metres, the same rule the DWG viewer applies.

Mirrors ``unitFactorToMetres`` and the extents guess in
``frontend/src/features/dwg-takeoff`` (``lib/measurement.ts``, ``DwgTakeoffPage``):
a real value is ``raw * scale_denominator * unit_factor``. Annotations keep raw drawing
units; only what the chat reports or proposes is converted here, so the server and the
viewer cannot disagree about a quantity.
"""

from __future__ import annotations

from typing import Any

_FACTORS: dict[str, float] = {
    "mm": 0.001,
    "cm": 0.01,
    "m": 1.0,
    "km": 1000.0,
    "inches": 0.0254,
    "in": 0.0254,
    "feet": 0.3048,
    "ft": 0.3048,
    "miles": 1609.344,
}
#: A drawing with no declared unit spanning at least this many units is taken as millimetres.
MM_GUESS_SPAN = 1000.0


def unit_factor_to_metres(units: str | None) -> float:
    """Metres in one drawing unit; 1.0 for unitless or unknown, as in the viewer."""
    return _FACTORS.get((units or "").strip().lower(), 1.0)


def effective_unit_factor(units: str | None, max_span: float | None) -> float:
    """The viewer's ``unitFactor``: a declared unit wins, else a large drawing reads as millimetres."""
    norm = (units or "").strip().lower()
    if norm and norm != "unitless":
        return unit_factor_to_metres(norm)
    if max_span is not None and max_span >= MM_GUESS_SPAN:
        return 0.001
    return unit_factor_to_metres(norm)


def max_span_of(entities: list[dict[str, Any]]) -> float | None:
    """The larger side of the extents of every entity, in drawing units (the viewer's ``entitiesMaxDim``)."""
    xs: list[float] = []
    ys: list[float] = []
    for ent in entities:
        for key in ("start", "end"):
            pt = ent.get(key)
            if isinstance(pt, dict) and "x" in pt and "y" in pt:
                xs.append(float(pt["x"]))
                ys.append(float(pt["y"]))
        for pt in ent.get("vertices") or []:
            if isinstance(pt, dict) and "x" in pt and "y" in pt:
                xs.append(float(pt["x"]))
                ys.append(float(pt["y"]))
        radius = ent.get("radius")
        start = ent.get("start")
        if isinstance(radius, int | float) and isinstance(start, dict) and "x" in start:
            xs.extend((float(start["x"]) - radius, float(start["x"]) + radius))
            ys.extend((float(start["y"]) - radius, float(start["y"]) + radius))
    if not xs:
        return None
    return max(max(xs) - min(xs), max(ys) - min(ys))


def metres_per_raw(denominator: Any, units: str | None, max_span: float | None) -> float:
    """Real metres per raw drawing unit: scale denominator times unit factor."""
    try:
        denom = float(denominator) if denominator is not None else 1.0
    except (TypeError, ValueError):
        denom = 1.0
    if denom <= 0:
        denom = 1.0
    return denom * effective_unit_factor(units, max_span)
