# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project units for everything the chat says or proposes about a drawing.

Takeoff values are stored metric (metres, square metres). The chat answers and its
proposal cards speak the project's measurement system, so this module is the one
place that turns a stored metric value into ``(value, unit)`` for a project, and a
page scale (``{pixelsPerUnit, unitLabel}``) into pixels per metre and a readable ratio.
"""

from __future__ import annotations

import math
from typing import Any

METRES_PER_UNIT: dict[str, float] = {
    "m": 1.0,
    "mm": 0.001,
    "cm": 0.01,
    "km": 1000.0,
    "in": 0.0254,
    "inches": 0.0254,
    "ft": 0.3048,
    "feet": 0.3048,
    "yd": 0.9144,
}
SQ_M_PER_SQ_FT = 0.09290304
M_PER_FT = 0.3048
CU_M_PER_CU_YD = 0.764554857984
PDF_POINTS_PER_INCH = 72.0

#: Display unit per quantity kind and measurement system.
UNIT_LABELS: dict[str, dict[str, str]] = {
    "imperial": {"area": "sq ft", "distance": "ft", "volume": "cu yd", "count": "ea"},
    "metric": {"area": "m2", "distance": "m", "volume": "m3", "count": "pcs"},
}

# Architectural scales: paper inches per real foot, as printed on US sheets.
_ARCH = {
    1 / 16: '1/16" = 1\'-0"',
    3 / 32: '3/32" = 1\'-0"',
    1 / 8: '1/8" = 1\'-0"',
    3 / 16: '3/16" = 1\'-0"',
    1 / 4: '1/4" = 1\'-0"',
    3 / 8: '3/8" = 1\'-0"',
    1 / 2: '1/2" = 1\'-0"',
    3 / 4: '3/4" = 1\'-0"',
    1.0: '1" = 1\'-0"',
    1.5: '1 1/2" = 1\'-0"',
    3.0: '3" = 1\'-0"',
}


def system_of(value: str | None) -> str:
    """``imperial`` or ``metric``; anything unknown reads as metric, the storage system."""
    return "imperial" if value == "imperial" else "metric"


def metres_per_unit(label: Any) -> float | None:
    """Metres in one unit of a calibration or drawing unit label; ``None`` when unknown."""
    return METRES_PER_UNIT.get(str(label or "").strip().lower())


def px_per_metre(scale: dict[str, Any] | None) -> float | None:
    """Pixels (PDF points) per real metre of a page scale, honouring its unit label.

    A scale stored in feet (``{pixelsPerUnit: 9.0, unitLabel: 'ft'}``) is 9 points per foot,
    which is 29.53 points per metre. Without this the feet value was taken as metres.
    """
    if not isinstance(scale, dict):
        return None
    try:
        ppu = float(scale.get("pixelsPerUnit") or 0)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(ppu) or ppu <= 0:
        return None
    factor = metres_per_unit(scale.get("unitLabel") or "m") or 1.0
    return ppu / factor


def ratio_of(ppm: float | None) -> float | None:
    """The paper ratio ``1:N`` of a scale in points per metre."""
    if not ppm or ppm <= 0:
        return None
    return PDF_POINTS_PER_INCH / (0.0254 * ppm)


def scale_label(ppm: float | None, system: str | None) -> str | None:
    """A scale as a person reads it: ``1/8" = 1'-0"`` or ``1" = 20'`` in imperial, ``1:100`` in metric."""
    ratio = ratio_of(ppm)
    if ratio is None:
        return None
    if system_of(system) == "imperial":
        paper_inches_per_foot = 12.0 / ratio
        for inches, label in _ARCH.items():
            if abs(paper_inches_per_foot / inches - 1) <= 0.01:
                return label
        feet_per_inch = ratio / 12.0
        if abs(feet_per_inch - round(feet_per_inch)) <= 0.01 * feet_per_inch and round(feet_per_inch) >= 2:
            return f"1\" = {round(feet_per_inch)}'"
    return f"1:{round(ratio):,}" if abs(ratio - round(ratio)) < 0.01 * ratio else f"1:{ratio:.1f}"


def to_project_units(value: float | None, kind: str, system: str | None) -> tuple[float | None, str]:
    """A stored metric value (m, m2, m3, pieces) in the project's system, with its unit label."""
    sys = system_of(system)
    unit = UNIT_LABELS[sys].get(kind, UNIT_LABELS[sys]["count"])
    if value is None:
        return None, unit
    v = float(value)
    if sys == "imperial":
        if kind == "area":
            v = v / SQ_M_PER_SQ_FT
        elif kind == "distance":
            v = v / M_PER_FT
        elif kind == "volume":
            v = v / CU_M_PER_CU_YD
    return v, unit


def fmt_quantity(value: float | None, kind: str, system: str | None) -> str:
    """``577 sq ft``, ``53.6 m2``; ``-`` when there is no value."""
    v, unit = to_project_units(value, kind, system)
    if v is None:
        return "-"
    digits = 0 if kind == "count" or abs(v) >= 100 else 1 if abs(v) >= 10 else 2
    return f"{v:,.{digits}f} {unit}"


def units_prompt_line(system: str | None) -> str:
    """The standing rule for numbers in answers, in the project's system."""
    if system_of(system) == "imperial":
        return (
            "- Units: this project is imperial. Give areas in sq ft (SF), lengths in ft (LF), volumes in cu yd "
            "and counts in ea, never in m2 or m unless the person asks. Stored takeoff values are metric: "
            "1 m2 = 10.7639 sq ft, 1 m = 3.28084 ft. Quantities on a page are only real once the page is "
            "calibrated; take them from the measurements and the page scale, never from pixel sizes."
        )
    return (
        "- Units: this project is metric. Give areas in m2, lengths in m, volumes in m3 and counts in pcs. "
        "Quantities on a page are only real once the page is calibrated; take them from the measurements and "
        "the page scale, never from pixel sizes."
    )
