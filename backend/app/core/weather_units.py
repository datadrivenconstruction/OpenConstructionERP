# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Weather readings in the project's unit system, for printed documents.

Weather is stored metric (degrees C, km/h, mm, km). A document converts at the
last step and labels the figure; nothing here is ever written back. Twin of
``frontend/src/shared/lib/weatherUnits.ts``; the linear factors come from
:mod:`app.core.unit_conversion` so both sides agree.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Literal

from app.core.unit_conversion import convert

UnitSystem = Literal["metric", "imperial"]
Measure = Literal["temperature", "wind", "precipitation", "visibility"]

_KMH_PER_MPH = Decimal("1.609344")
_LABELS: dict[str, tuple[str, str]] = {
    "temperature": ("°C", "°F"),
    "wind": ("km/h", "mph"),
    "precipitation": ("mm", "in"),
    "visibility": ("km", "mi"),
}
_LINEAR = {"precipitation": "mm", "visibility": "km"}
_TRAILING_UNIT = re.compile(r"\s*[(（][^()（）]*[)）]\s*$")


def unit_system_of(metadata: Any) -> UnitSystem:
    """The unit system a project's metadata names; metric when unset or unknown."""
    value = metadata.get("unit_system") if isinstance(metadata, dict) else None
    return "imperial" if value == "imperial" else "metric"


def weather_system_of(metadata: Any) -> UnitSystem:
    """The system a project reads weather in: its own ``weather_units``, else its unit system."""
    value = metadata.get("weather_units") if isinstance(metadata, dict) else None
    return value if value in ("metric", "imperial") else unit_system_of(metadata)


def unit_label(measure: Measure, system: str) -> str:
    """The unit symbol of ``measure`` in ``system``."""
    metric, imperial = _LABELS[measure]
    return imperial if system == "imperial" else metric


def to_display(measure: Measure, metric_value: Any, system: str) -> Decimal | None:
    """A metric-stored reading in ``system``; ``None`` for a missing or non-numeric value."""
    try:
        value = Decimal(str(metric_value))
    except (ArithmeticError, ValueError):
        return None
    if not value.is_finite():
        return None
    if system != "imperial":
        return value
    if measure == "temperature":
        return value * Decimal(9) / Decimal(5) + Decimal(32)
    if measure == "wind":
        return value / _KMH_PER_MPH
    return convert(value, _LINEAR[measure], "imperial").value


_IMPERIAL_PLACES = {"temperature": 0, "wind": 0, "precipitation": 2, "visibility": 1}


def to_display_rounded(measure: Measure, metric_value: Any, system: str) -> Decimal | Any:
    """:func:`to_display` rounded for print; a metric reading and a non-number pass through as given."""
    if system != "imperial":
        return metric_value
    value = to_display(measure, metric_value, system)
    if value is None:
        return metric_value
    return value.quantize(Decimal(1).scaleb(-_IMPERIAL_PLACES[measure]))


def relabel(label: str, measure: Measure, system: str) -> str:
    """Swap the trailing ``(unit)`` of a translated column header for ``system``'s unit."""
    if system != "imperial":
        return label
    return f"{_TRAILING_UNIT.sub('', label)} ({unit_label(measure, system)})"


def with_unit_template(template: str, measure: Measure, system: str) -> str:
    """Swap the unit that follows ``{value}`` in a translated ``"wind {value} km/h"`` template."""
    if system != "imperial":
        return template
    head, sep, _ = template.partition("{value}")
    return f"{head}{sep} {unit_label(measure, system)}" if sep else template
