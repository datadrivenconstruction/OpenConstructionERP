# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure scale and area maths for takeoff measurements (no I/O).

Stored points are in PDF user units (1 pt = 1/72 inch). A page scale is stored
as ``pixelsPerUnit`` where the unit is the metre, so every quantity is derived
as ``points / ppu`` (length) or ``points^2 / ppu^2`` (area). This module owns:

* the paper-scale presets (architectural, engineering, metric) and their
  pixels-per-metre values, with exact inch/foot conversion;
* the area of a polygon with holes subtracted;
* a stable scale id so a measurement records which calibration produced it;
* the comparison of a measured quantity with the figure printed on the drawing;
* the validation rules for a document's scales.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Any

PDF_POINTS_PER_INCH = 72.0
METERS_PER_INCH = 0.0254
METERS_PER_FOOT = 0.3048
SQ_METERS_PER_SQ_FOOT = METERS_PER_FOOT**2
CU_METERS_PER_CU_YARD = (METERS_PER_FOOT * 3) ** 3

#: Annotation mismatch tolerance (RFC 38 R9): flag differences above 2 %.
ANNOTATION_TOLERANCE_PCT = 2.0
#: Calibration check tolerance (RFC 38 R3): warn when two dimensions disagree by more than 1 %.
CHECK_TOLERANCE_PCT = 1.0

# Architectural: paper inches that stand for one real foot -> ratio = 12 / paper_inches.
_ARCH_PAPER_INCHES: dict[str, float] = {
    '1/16" = 1\'-0"': 1 / 16,
    '3/32" = 1\'-0"': 3 / 32,
    '1/8" = 1\'-0"': 1 / 8,
    '3/16" = 1\'-0"': 3 / 16,
    '1/4" = 1\'-0"': 1 / 4,
    '3/8" = 1\'-0"': 3 / 8,
    '1/2" = 1\'-0"': 1 / 2,
    '3/4" = 1\'-0"': 3 / 4,
    '1" = 1\'-0"': 1.0,
    '1 1/2" = 1\'-0"': 1.5,
    '3" = 1\'-0"': 3.0,
}
# Engineering: one paper inch stands for N real feet -> ratio = 12 * N.
_ENG_FEET_PER_INCH: dict[str, int] = {f"1\" = {n}'": n for n in (10, 20, 30, 40, 50, 60, 100)}
_METRIC_RATIOS: tuple[int, ...] = (1, 2, 5, 10, 20, 25, 50, 75, 100, 125, 150, 200, 250, 500, 1000, 2000, 5000)


def _build_presets() -> dict[str, float]:
    out: dict[str, float] = {}
    for label, inches in _ARCH_PAPER_INCHES.items():
        out[label] = 12.0 / inches
    for label, feet in _ENG_FEET_PER_INCH.items():
        out[label] = 12.0 * feet
    for n in _METRIC_RATIOS:
        out[f"1:{n}"] = float(n)
    return out


#: Preset label -> paper-to-real ratio (dimensionless).
PRESET_RATIOS: dict[str, float] = _build_presets()


def ppu_from_ratio(ratio: float) -> float:
    """Pixels (PDF points) per real metre for a paper ratio of ``1:ratio``."""
    if not math.isfinite(ratio) or ratio <= 0:
        raise ValueError("ratio must be a positive finite number")
    return PDF_POINTS_PER_INCH / (METERS_PER_INCH * ratio)


def scale_id(ppu: float | None) -> str | None:
    """Stable short id of a calibration ratio, so a row records which scale produced it."""
    if ppu is None or not math.isfinite(ppu) or ppu <= 0:
        return None
    return "sc_" + hashlib.sha1(f"{ppu:.9g}".encode()).hexdigest()[:10]  # noqa: S324 - id, not security


Point = tuple[float, float]


def ring_area(pts: list[Point]) -> float:
    """Unsigned shoelace area of one ring, in squared input units."""
    n = len(pts)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def net_area(outer: list[Point], holes: list[list[Point]] | None = None) -> float:
    """Area of ``outer`` minus every hole ring, never below zero."""
    gross = ring_area(outer)
    cut = sum(ring_area(h) for h in (holes or []))
    return max(gross - cut, 0.0)


def holes_from_metadata(meta: Any) -> list[list[Point]]:
    """Read ``metadata.holes`` (list of point lists) into rings, dropping anything malformed."""
    raw = meta.get("holes") if isinstance(meta, dict) else None
    if not isinstance(raw, list):
        return []
    rings: list[list[Point]] = []
    for ring in raw:
        if not isinstance(ring, list):
            continue
        pts: list[Point] = []
        for p in ring:
            try:
                pts.append((float(p["x"]), float(p["y"])))
            except (KeyError, TypeError, ValueError):
                continue
        if len(pts) >= 3:
            rings.append(pts)
    return rings


# ── Annotation comparison (R9) ──────────────────────────────────────────────

# unit token -> (kind, factor to the SI unit of that kind: m for length, m2 for area)
_ANNOTATION_UNITS: dict[str, tuple[str, float]] = {
    "sf": ("area", SQ_METERS_PER_SQ_FOOT),
    "s.f.": ("area", SQ_METERS_PER_SQ_FOOT),
    "sqft": ("area", SQ_METERS_PER_SQ_FOOT),
    "sq ft": ("area", SQ_METERS_PER_SQ_FOOT),
    "sq. ft.": ("area", SQ_METERS_PER_SQ_FOOT),
    "ft2": ("area", SQ_METERS_PER_SQ_FOOT),
    "ft²": ("area", SQ_METERS_PER_SQ_FOOT),
    "sy": ("area", 0.83612736),
    "sq yd": ("area", 0.83612736),
    "m2": ("area", 1.0),
    "m²": ("area", 1.0),
    "sqm": ("area", 1.0),
    "sq m": ("area", 1.0),
    "lf": ("length", METERS_PER_FOOT),
    "l.f.": ("length", METERS_PER_FOOT),
    "lin ft": ("length", METERS_PER_FOOT),
    "ft": ("length", METERS_PER_FOOT),
    "m": ("length", 1.0),
    "lm": ("length", 1.0),
    "cy": ("volume", CU_METERS_PER_CU_YARD),
    "cu yd": ("volume", CU_METERS_PER_CU_YARD),
    "m3": ("volume", 1.0),
    "m³": ("volume", 1.0),
}
_UNIT_ALT = "|".join(sorted((re.escape(u) for u in _ANNOTATION_UNITS), key=len, reverse=True))
_ANNOTATION_RE = re.compile(rf"(?<![\w.])(\d[\d,]*(?:\.\d+)?)\s*({_UNIT_ALT})(?![\w])", re.IGNORECASE)


@dataclass(frozen=True)
class AnnotationQuantity:
    """A quantity read from drawing text, normalised to SI."""

    text: str
    kind: str
    si_value: float


def _annotation_number(raw: str) -> float:
    """``1,250`` and ``12,500.5`` carry thousands groups; ``1,5`` and ``0,75`` are decimal commas."""
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", raw):
        return float(raw.replace(",", ""))
    if raw.count(",") == 1 and "." not in raw:
        return float(raw.replace(",", "."))
    return float(raw.replace(",", ""))


def parse_annotation_quantity(text: str) -> AnnotationQuantity | None:
    """Read the first ``<number> <unit>`` quantity from drawing text such as ``375 SF``."""
    m = _ANNOTATION_RE.search(text or "")
    if not m:
        return None
    try:
        value = _annotation_number(m.group(1))
    except ValueError:
        return None
    unit = m.group(2).lower()
    kind, factor = _ANNOTATION_UNITS[unit]
    return AnnotationQuantity(text=m.group(0), kind=kind, si_value=value * factor)


@dataclass(frozen=True)
class AnnotationComparison:
    """Measured vs printed quantity."""

    measured_si: float
    stated_si: float
    diff_pct: float
    flagged: bool


def compare_to_annotation(
    measured_si: float,
    stated_si: float,
    tolerance_pct: float = ANNOTATION_TOLERANCE_PCT,
) -> AnnotationComparison | None:
    """Compare a measured SI quantity with the figure printed on the drawing."""
    if not (math.isfinite(measured_si) and math.isfinite(stated_si)) or stated_si <= 0:
        return None
    diff = (measured_si - stated_si) / stated_si * 100.0
    return AnnotationComparison(measured_si, stated_si, diff, abs(diff) > tolerance_pct)


# ── Validation rules (document scales) ──────────────────────────────────────


def page_ppu(page_scales: Any, page: int) -> float | None:
    """The calibrated pixels-per-metre of a page, or ``None`` when the page was never calibrated."""
    by_page = page_scales.get("byPage") if isinstance(page_scales, dict) else None
    entry = by_page.get(str(page)) if isinstance(by_page, dict) else None
    ppu = entry.get("pixelsPerUnit") if isinstance(entry, dict) else None
    if isinstance(ppu, bool) or not isinstance(ppu, int | float) or not math.isfinite(ppu) or ppu <= 0:
        return None
    return float(ppu)


def validate_document_scales(page_scales: Any, measurements: list[Any]) -> list[dict[str, Any]]:
    """Rules ``takeoff.scale.uncalibrated_page`` and ``takeoff.scale.annotation_mismatch``.

    Args:
        page_scales: The document ``page_scales`` JSON.
        measurements: Measurement rows (any object exposing ``type``, ``page``,
            ``measurement_value``, ``volume``, ``scale_pixels_per_unit`` and ``metadata_``).

    Returns:
        A list of issue dicts ``{rule, severity, page, measurement_id, message_key, params}``.
    """
    issues: list[dict[str, Any]] = []
    scaled_types = {"distance", "polyline", "area", "volume"}
    seen_pages: set[int] = set()
    for m in measurements:
        mtype = (getattr(m, "type", "") or "").lower()
        if mtype not in scaled_types:
            continue
        page = int(getattr(m, "page", 1) or 1)
        if page_ppu(page_scales, page) is None and page not in seen_pages:
            seen_pages.add(page)
            issues.append(
                {
                    "rule": "takeoff.scale.uncalibrated_page",
                    "severity": "error",
                    "page": page,
                    "measurement_id": None,
                    "message_key": "takeoff.validation.uncalibrated_page",
                    "params": {"page": page},
                }
            )
        meta = getattr(m, "metadata_", None)
        note = meta.get("drawing_annotation") if isinstance(meta, dict) else None
        if not isinstance(note, dict):
            continue
        parsed = parse_annotation_quantity(str(note.get("text") or ""))
        if parsed is None:
            continue
        raw = getattr(m, "volume", None) if mtype == "volume" else getattr(m, "measurement_value", None)
        try:
            measured = float(raw) if raw is not None else None
        except (TypeError, ValueError):
            measured = None
        want = {"distance": "length", "polyline": "length", "area": "area", "volume": "volume"}[mtype]
        if measured is None or parsed.kind != want:
            continue
        # Stored values are in the measurement's own SI unit (m, m2, m3).
        cmp = compare_to_annotation(measured, parsed.si_value)
        if cmp is not None and cmp.flagged:
            issues.append(
                {
                    "rule": "takeoff.scale.annotation_mismatch",
                    "severity": "warning",
                    "page": page,
                    "measurement_id": str(getattr(m, "id", "")),
                    "message_key": "takeoff.validation.annotation_mismatch",
                    "params": {
                        "text": parsed.text,
                        "diff_pct": round(cmp.diff_pct, 1),
                        "page": page,
                    },
                }
            )
    return issues
