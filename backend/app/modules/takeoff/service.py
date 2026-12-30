# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Takeoff business logic."""

import asyncio
import contextlib
import dataclasses
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.core.heavy_work import heavy_slot
from app.core.i18n import get_locale, t
from app.core.unit_conversion import unit_dimension
from app.core.validation.messages import translate
from app.modules.boq.link_quantity import LinkedQuantity, plan_linked_quantity, write_linked_quantity
from app.modules.takeoff import scale_math
from app.modules.takeoff.models import AiTakeoffRun, TakeoffDocument, TakeoffMeasurement
from app.modules.takeoff.repository import (
    AiTakeoffRunRepository,
    MeasurementRepository,
    TakeoffRepository,
)
from app.modules.takeoff.schemas import (
    CreateBoqPositionFromMeasurementRequest,
    PointSchema,
    TakeoffMeasurementCreate,
    TakeoffMeasurementUpdate,
)

logger = logging.getLogger(__name__)


# ── Vision-LLM plan-read cost cap (issue #194) ──────────────────────────────


def _takeoff_ai_max_cost_usd() -> float:
    """Read the per-user rolling plan-read cost cap from env (default 2.00 USD).

    Mirrors the proven ``EVAL_AI_MAX_COST_USD`` cap reader: an invalid value
    logs a warning and falls back to the default rather than crashing the run.
    """
    raw = os.environ.get("TAKEOFF_AI_MAX_COST_USD", "2.00")
    try:
        return float(raw)
    except ValueError:
        logger.warning("Invalid TAKEOFF_AI_MAX_COST_USD=%r - defaulting to 2.00", raw)
        return 2.00


# ── PDF stability gates (Indian-user ticket, v3.0.x) ────────────────────────


def _points_for_export(points: Any, fmt: str) -> Any:
    """A measurement's polygon: the list itself for JSON, JSON text for a CSV cell."""
    value = points if isinstance(points, list) else []
    return value if fmt == "json" else json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _is_encrypted_pdf(content: bytes) -> bool:
    """Detect password-protected PDFs by sniffing the trailer block.

    PDF encryption flags live in the trailer dictionary as:
    * ``/Encrypt N N R``  - indirect reference form (most generators)
    * ``/Encrypt <<``     - inline dict form (rare but valid)

    We scan only the LAST 8 KB of the file (where trailers live) to
    avoid false positives from "/Encrypt" appearing inside content
    streams earlier in the file.  Empty or sub-8KB files are treated
    as not encrypted (the upstream gate already rejects zero-byte
    uploads).

    Improved (D-TKC-ENC01): the previous pattern only matched the
    indirect-reference form ``/Encrypt <digit>``.  Some generators emit
    an inline encryption dictionary ``/Encrypt <<`` instead. We now
    match both forms so password-protected PDFs from Acrobat/LibreOffice
    using either syntax are correctly rejected before the expensive
    pdfplumber parse attempt.
    """
    if not content:
        return False
    tail = content[-8192:] if len(content) > 8192 else content
    # Match both: /Encrypt N N R  AND  /Encrypt <<
    return bool(re.search(rb"/Encrypt\s+(?:\d|<<)", tail))


def clear_stale_scale_source(fields: dict[str, Any]) -> dict[str, Any]:
    """Drop a provenance label that a scale change has just invalidated.

    A patch that moves ``scale_pixels_per_unit`` without saying where the new
    ratio came from leaves the row with a new number and the old story about
    it. Recording "not stated" is true; keeping the previous label is a claim
    that has quietly become false, and a wrong provenance is worse than a
    missing one because it is the one a later recompute would trust when
    deciding which rows a bad calibration touched.

    The check is on presence, not truthiness: clearing the ratio outright is
    still a change of scale, and a falsy ``None`` must not slip past.

    Args:
        fields: The patch payload, dumped with ``exclude_unset`` so that a key
            being absent really does mean the client said nothing about it.

    Returns:
        The same dict, mutated in place for the caller's convenience.
    """
    if "scale_pixels_per_unit" in fields and "scale_source" not in fields:
        fields["scale_source"] = None
    return fields


_DEFAULT_MAX_UPLOAD_MB = 200


def _max_upload_bytes() -> int:
    """Effective per-upload byte cap in bytes.

    Defaults to 200 MB. ``OE_TAKEOFF_MAX_UPLOAD_MB`` overrides it with a
    positive integer number of megabytes; an unset, empty, zero, negative or
    unparseable value means "use the 200 MB default" (it does NOT mean
    unlimited).

    There is deliberately no "unlimited" setting anymore. The takeoff upload
    parses arbitrary user PDFs, and an unbounded upload can drive the parser
    past host RAM and OOM-kill the container (the incident this cap closes).
    Operators who genuinely need larger uploads raise the number explicitly.
    """
    raw = os.environ.get("OE_TAKEOFF_MAX_UPLOAD_MB", "").strip()
    if not raw:
        return _DEFAULT_MAX_UPLOAD_MB * 1024 * 1024
    try:
        mb = int(raw)
    except (ValueError, TypeError):
        return _DEFAULT_MAX_UPLOAD_MB * 1024 * 1024
    if mb <= 0:
        return _DEFAULT_MAX_UPLOAD_MB * 1024 * 1024
    return mb * 1024 * 1024


def _ocr_dpi() -> int:
    """OCR rendering DPI for scanned PDFs. Defaults 200, clamped 72-600."""
    raw = os.environ.get("OE_TAKEOFF_OCR_DPI", "").strip()
    if not raw:
        return 200
    try:
        dpi = int(raw)
    except (ValueError, TypeError):
        return 200
    return max(72, min(600, dpi))


def _ocr_langs() -> list[str]:
    """Languages fed to PaddleOCR - defaults cover Indian + Arabic scripts.

    English, Hindi (Devanagari), Tamil, Telugu, Arabic by default.
    Operators on locale-specific deployments can override via
    ``OE_TAKEOFF_OCR_LANGS=en,hi,zh``.
    """
    raw = os.environ.get("OE_TAKEOFF_OCR_LANGS", "").strip()
    if not raw:
        return ["en", "hi", "ta", "te", "ar"]
    return [tok.strip() for tok in raw.split(",") if tok.strip()]


def _parse_indian_number(value: Any) -> float:
    """Parse Indian / US / EU / imperial number strings, never raises.

    Handles:

    * Indian lakh/crore grouping: ``1,00,000`` -> 100000
    * US/UK thousand-grouping: ``1,500.50`` -> 1500.5
    * German/EU thousands-dot + decimal-comma: ``1.500,50`` -> 1500.5
    * Decimal-comma alone: ``12,5`` -> 12.5
    * Trailing unit suffixes: ``1500mm`` -> 1500
    * Imperial feet-inches: ``5'-6"`` -> 5.5
    * Empty / None / pure-text -> 0.0

    Returns 0.0 (never raises) so one bad cell does not kill the
    whole row in ``extract_tables``.
    """
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip()
    if not text:
        return 0.0

    # Imperial feet-inches: 5'-6" -> 5.5
    fi = re.match(r"^([\-+]?\d+)\s*'\s*-?\s*(\d+)\s*\"?$", text)
    if fi:
        feet = int(fi.group(1))
        inches = int(fi.group(2))
        sign = -1 if feet < 0 else 1
        return sign * (abs(feet) + inches / 12.0)

    # Strip trailing unit suffix to expose the numeric core. Units may
    # carry digits themselves (m2, m3, ft2) so we allow that in the
    # match group. The regex is intentionally permissive - anything
    # after the first run of digits/separators is treated as a unit
    # suffix and discarded for the purpose of *number* parsing.
    m = re.match(r"^([\-+]?[\d.,]+)\s*([a-zA-Z²³.\d\s]*)$", text)
    numeric_part = m.group(1).strip() if m else text

    # EU style: thousands-dot + decimal-comma (1.500,50)
    if re.fullmatch(r"[\-+]?\d{1,3}(\.\d{3})+,\d+", numeric_part):
        return float(numeric_part.replace(".", "").replace(",", "."))

    # Indian style: 1,23,45,678 - 2-digit groups give it away.
    if re.fullmatch(r"[\-+]?\d{1,3}(,\d{2})+,\d{3}", numeric_part):
        return float(numeric_part.replace(",", ""))

    # US/UK style: thousands-comma + decimal-dot
    if re.fullmatch(r"[\-+]?\d{1,3}(,\d{3})+(\.\d+)?", numeric_part):
        return float(numeric_part.replace(",", ""))

    # Decimal-comma alone (12,5)
    if re.fullmatch(r"[\-+]?\d+,\d+", numeric_part):
        return float(numeric_part.replace(",", "."))

    # Plain int / float
    try:
        return float(numeric_part)
    except ValueError:
        pass

    # Last-resort: pull the first digit run from the raw string.
    fallback = re.search(r"[\-+]?\d+(\.\d+)?", text)
    if fallback:
        try:
            return float(fallback.group(0))
        except ValueError:
            return 0.0
    return 0.0


# Unit alias map. Keys are case-folded, dot-stripped, whitespace-collapsed.
_UNIT_ALIASES: dict[str, str] = {
    # Length
    "m": "m",
    "rmt": "m",
    "rm": "m",
    "runningmetre": "m",
    "runningmeter": "m",
    "lm": "m",
    "ml": "m",
    "mm": "mm",
    "cm": "cm",
    # Area
    "m2": "m2",
    "sqm": "m2",
    "sq m": "m2",
    "squaremetre": "m2",
    "squaremeter": "m2",
    "sft": "sft",
    "sqft": "sft",
    "sq ft": "sft",
    "squarefeet": "sft",
    "squarefoot": "sft",
    # Volume
    "m3": "m3",
    "cum": "m3",
    "cu m": "m3",
    "cubicmetre": "m3",
    "cubicmeter": "m3",
    "cft": "cft",
    "cuft": "cft",
    "cu ft": "cft",
    "cubicfeet": "cft",
    # Weight
    "kg": "kg",
    "g": "g",
    "t": "t",
    "mt": "t",
    "tonne": "t",
    "ton": "t",
    # Count
    "pcs": "pcs",
    "pc": "pcs",
    "nos": "pcs",
    "no": "pcs",
    "number": "pcs",
    "qty": "pcs",
    "ea": "pcs",
    # Lump sum
    "lsum": "lsum",
    "ls": "lsum",
    "lumpsum": "lsum",
}


# Header keyword → semantic role. Used by ``_map_table_columns`` to
# locate the description / quantity / unit columns by their header text
# instead of fixed positions (D-TKC-014). Covers EN / DE / FR / ES so a
# GAEB/DIN, NRM or MasterFormat table is read correctly regardless of
# column order.
_HEADER_QTY_KEYWORDS = (
    "quantity",
    "qty",
    "menge",
    "anzahl",
    "quantite",
    "quantité",
    "cantidad",
    "amount",
    "mass",
    "masse",
)
_HEADER_UNIT_KEYWORDS = (
    "unit",
    "uom",
    "einheit",
    "einh",
    "me",  # GAEB "Mengeneinheit"
    "unite",
    "unité",
    "unidad",
)
_HEADER_DESC_KEYWORDS = (
    "description",
    "desc",
    "bezeichnung",
    "beschreibung",
    "text",
    "leistung",
    "designation",
    "désignation",
    "descripcion",
    "descripción",
    "item",
    "position",
)


def _map_table_columns(headers: list[str]) -> dict[str, int | None]:
    """Resolve which column index holds description / quantity / unit.

    Matches the header row by keyword (D-TKC-014). Falls back to the
    historical positional assumption (col0=desc, col1=qty, col2=unit)
    ONLY for roles a header keyword could not locate, so a table whose
    columns are ordered ``[Pos | Unit | Qty | Description]`` is read
    correctly instead of mis-reading qty/unit.
    """

    def _find(keywords: tuple[str, ...]) -> int | None:
        for i, h in enumerate(headers):
            hl = h.lower().strip()
            if any(kw == hl for kw in keywords):
                return i
        # Substring pass (e.g. "total quantity", "unit of measure").
        for i, h in enumerate(headers):
            hl = h.lower().strip()
            if any(kw in hl for kw in keywords):
                return i
        return None

    desc_i = _find(_HEADER_DESC_KEYWORDS)
    qty_i = _find(_HEADER_QTY_KEYWORDS)
    unit_i = _find(_HEADER_UNIT_KEYWORDS)

    n = len(headers)
    if desc_i is None:
        desc_i = 0 if n > 0 else None
    if qty_i is None:
        qty_i = 1 if n > 1 else None
    if unit_i is None:
        unit_i = 2 if n > 2 else None
    return {"description": desc_i, "quantity": qty_i, "unit": unit_i}


def _normalize_unit(raw: Any) -> str:
    """Map an arbitrary unit string to the canonical BOQ form.

    Returns ``"pcs"`` for empty / ``None`` input. Unknown units pass
    through lowercased - rejecting a real-world unit would be worse
    UX than letting the user edit post-import.
    """
    if raw is None:
        return "pcs"
    text = str(raw).strip()
    if not text:
        return "pcs"
    key = re.sub(r"\s+", " ", text.lower().replace(".", "")).strip()
    if key in _UNIT_ALIASES:
        return _UNIT_ALIASES[key]
    nospace = key.replace(" ", "")
    if nospace in _UNIT_ALIASES:
        return _UNIT_ALIASES[nospace]
    return key


# ── Audit B8: server-side measurement recompute ─────────────────────────────


def _points_to_xy(points: list[Any]) -> list[tuple[float, float]]:
    """Normalise a points list into ``[(x, y), ...]`` floats.

    Accepts both Pydantic ``PointSchema`` and raw dicts (the bulk-create
    path passes the former, restored DB rows pass the latter). Bad
    entries are dropped silently - geometry just falls back to whatever
    is salvageable rather than rejecting the whole measurement.
    """
    out: list[tuple[float, float]] = []
    for p in points or []:
        try:
            if isinstance(p, PointSchema):
                out.append((float(p.x), float(p.y)))
            elif isinstance(p, dict):
                out.append((float(p["x"]), float(p["y"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _shoelace_area(pts: list[tuple[float, float]]) -> float:
    """Polygon area via the shoelace formula, in **pixel-squared** units.

    The first point is treated as the polygon's start and the boundary
    is closed back to it automatically (so the caller can pass either
    open or closed vertex lists).
    """
    n = len(pts)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def _net_area(pts: list[tuple[float, float]], holes: list[list[tuple[float, float]]] | None) -> float:
    """Polygon area in pixel-squared units with every hole ring subtracted."""
    if not holes:
        return _shoelace_area(pts)
    return scale_math.net_area(pts, holes)


def _polyline_length(pts: list[tuple[float, float]]) -> float:
    """Sum of euclidean distances between consecutive points, in pixels."""
    n = len(pts)
    if n < 2:
        return 0.0
    total = 0.0
    for i in range(1, n):
        dx = pts[i][0] - pts[i - 1][0]
        dy = pts[i][1] - pts[i - 1][1]
        total += math.hypot(dx, dy)
    return total


def recompute_measurement_value(
    *,
    measurement_type: str | None,
    points: list[Any] | None,
    scale_pixels_per_unit: float | None,
    count_value: int | None,
    client_value: float | None,
    holes: list[list[tuple[float, float]]] | None = None,
) -> float | None:
    """Recompute ``measurement_value`` server-side from raw geometry.

    Audit B8 - was a cost-integrity hole. The client used to send both
    the raw ``points`` array AND the derived ``measurement_value``, so
    a malicious or buggy client could draw a tiny rectangle and claim
    9999 m² (which then flowed straight into BOQ totals via link-to-BOQ).
    We now derive ``measurement_value`` from (points × scale) on the
    server. The client's ``client_value`` is only used as a fallback
    for measurement types where we can't reconstruct geometry
    (``count``, ``text``, ``arrow``, ``highlight``, ``cloud``,
    ``rectangle``) or when ``scale_pixels_per_unit`` is missing.

    Returns:
        Server-derived value when computable, otherwise the
        ``client_value`` echo so external annotation flows aren't
        broken. ``None`` if nothing is recoverable.
    """
    mtype = (measurement_type or "").strip().lower()
    xy = _points_to_xy(points or [])
    scale = scale_pixels_per_unit or 0.0

    # Count types ignore points; trust the explicit count_value field.
    if mtype == "count":
        if count_value is not None and count_value >= 0:
            return float(count_value)
        return client_value

    # Annotation types don't carry a measurement value at all - but if
    # the client sent one we preserve it (e.g. for "text" labels that
    # carry a numeric tag for downstream reporting).
    if mtype in {"cloud", "arrow", "text", "rectangle", "highlight"}:
        return client_value

    # Geometry-driven types require a scale and at least 2 points to be
    # meaningfully recomputable.
    if scale <= 0 or len(xy) < 2:
        return client_value

    if mtype == "distance":
        # Linear measure: total polyline length. For two-point
        # distance this collapses to a straight-line euclidean.
        return _polyline_length(xy) / scale

    if mtype == "polyline":
        # Same math as distance - explicit alias so the client can
        # signal intent ("walking path" vs "wall length").
        return _polyline_length(xy) / scale

    if mtype == "area":
        # 2D polygon area. Scale is pixels per linear unit, so divide
        # by scale² to convert pixel² to unit².
        return _net_area(xy, holes) / (scale * scale)

    if mtype == "volume":
        # Volume on a takeoff page is always area × depth. We
        # recompute the base area here and leave depth multiplication
        # to the caller (it lives in a separate field).
        return _net_area(xy, holes) / (scale * scale)

    # Unknown type - preserve client value rather than nulling it out.
    return client_value


# Metres per linear unit, for depths typed in a unit other than the area's own.
_LENGTH_TO_M: dict[str, float] = {
    "mm": 0.001,
    "cm": 0.01,
    "m": 1.0,
    "in": 0.0254,
    "inch": 0.0254,
    "ft": 0.3048,
    "yd": 0.9144,
}

# Area unit spelling -> its linear unit (the unit a matching depth is stated in).
_AREA_LINEAR_UNIT: dict[str, str] = {
    "m2": "m",
    "sqm": "m",
    "ft2": "ft",
    "sf": "ft",
    "sqft": "ft",
    "sq ft": "ft",
    "yd2": "yd",
    "sy": "yd",
    "cm2": "cm",
    "mm2": "mm",
}

_LINEAR_TO_VOLUME_UNIT: dict[str, str] = {"m": "m3", "ft": "ft3", "yd": "yd3", "cm": "cm3", "mm": "mm3"}


def _fold_unit(unit: str | None) -> str:
    return (unit or "").strip().lower().replace("²", "2").replace("³", "3")


def area_linear_unit(area_unit: str | None) -> str:
    """Linear unit behind an area unit (``ft2`` -> ``ft``); metric ``m`` when unknown."""
    return _AREA_LINEAR_UNIT.get(_fold_unit(area_unit), "m")


def volume_unit_for_area(area_unit: str | None) -> str:
    """Cubic unit an area x depth volume is stated in (``ft2`` -> ``ft3``, ``m2`` -> ``m3``)."""
    return _LINEAR_TO_VOLUME_UNIT.get(area_linear_unit(area_unit), "m3")


def depth_in_area_units(depth: float, depth_unit: str | None, area_unit: str | None) -> float:
    """Restate a depth in the linear unit of the area it extrudes.

    ``depth_unit`` None means the depth is already in the area's linear unit,
    which keeps every existing row (metric-canonical m2 x m) unchanged.
    """
    src = _LENGTH_TO_M.get(_fold_unit(depth_unit))
    if src is None:
        return depth
    dst = _LENGTH_TO_M[area_linear_unit(area_unit)]
    return depth * src / dst


def _depth_unit(meta: Any) -> str | None:
    """The ``depth_unit`` a client recorded in the metadata blob, if any."""
    if not isinstance(meta, dict):
        return None
    raw = meta.get("depth_unit")
    return raw if isinstance(raw, str) and raw.strip() else None


def recompute_volume_value(
    *,
    measurement_type: str | None,
    points: list[Any] | None,
    scale_pixels_per_unit: float | None,
    depth: float | None,
    client_volume: float | None,
    holes: list[list[tuple[float, float]]] | None = None,
    area_unit: str | None = None,
    depth_unit: str | None = None,
    base_area: float | None = None,
) -> float | None:
    """Recompute a ``volume`` measurement's ``volume`` column server-side.

    Audit B8 closed the client-trust hole for ``measurement_value`` but
    left it open for ``volume``: ``recompute_measurement_value`` only
    returns the *base area* for the ``volume`` type (depth multiplication
    is intentionally deferred to here), while ``_pick_takeoff_value`` reads
    the dedicated ``volume`` column when pushing a quantity into a BOQ
    position. Persisting the raw client ``volume`` therefore let a client
    draw a tiny shape yet claim an arbitrary volume that flowed straight
    into BOQ money math - the exact integrity gap B8 was meant to close.

    We derive ``volume = base_area * depth`` from the same (points × scale)
    geometry the area recompute uses, with a non-negative ``depth``. The
    client value is only trusted as a fallback when the volume cannot be
    reconstructed (non-volume type, missing/invalid scale, fewer than three
    points, or a missing/invalid depth) so external annotation flows and
    legacy rows are not broken. A negative client volume is clamped to
    ``None`` rather than poisoning a BOQ total.

    Args:
        measurement_type: The measurement ``type`` (only ``volume`` is
            recomputed; any other type echoes ``client_volume``).
        points: Raw polygon vertices (``PointSchema`` or dicts).
        scale_pixels_per_unit: Pixels per linear unit for this page.
        depth: Extrusion depth, in ``depth_unit`` or else the area's linear unit.
        client_volume: The volume the client sent (fallback only).
        holes: Cut-outs subtracted from the polygon.
        area_unit: Unit of the base area (``m2``, ``ft2``, ``sf``); the volume
            comes out in its cubic unit.
        depth_unit: Unit the depth was typed in (``in``, ``ft``, ``cm``, ``m``).
        base_area: Stored area of an ``area`` row, used when the geometry
            cannot be recomputed (no scale on an API-created row).

    An ``area`` measurement that carries a positive depth (base course, slab,
    mulch, topsoil) gets a volume too; without a depth it has none.

    Returns:
        Server-derived ``base_area * depth`` when computable, otherwise the
        sanitised ``client_volume`` echo, or ``None`` when nothing usable.
    """
    mtype = (measurement_type or "").strip().lower()
    if mtype == "area":
        if depth is None or float(depth) <= 0:
            return None
    elif mtype != "volume":
        return client_volume

    xy = _points_to_xy(points or [])
    scale = scale_pixels_per_unit or 0.0

    # Need a valid scale, a closed polygon (>= 3 points), and a sane depth
    # to reconstruct the volume; otherwise fall back to the client echo.
    if scale > 0 and len(xy) >= 3 and depth is not None and depth >= 0:
        base_area = _net_area(xy, holes) / (scale * scale)
        return base_area * depth_in_area_units(float(depth), depth_unit, area_unit)

    if mtype == "area" and depth is not None:
        if base_area is None or float(base_area) < 0:
            return None
        return float(base_area) * depth_in_area_units(float(depth), depth_unit, area_unit)

    # Not recomputable - trust the client value but never let a negative
    # volume through into a BOQ quantity.
    if client_volume is not None and client_volume < 0:
        return None
    return client_volume


def _pick_takeoff_value(measurement: Any) -> float | None:
    """Pick the scalar value to push into a BOQ position's ``quantity``.

    Dispatches on the measurement ``type`` to read the right column:

    * ``volume`` - prefer the dedicated ``volume`` column (area × depth);
      fall back to ``measurement_value`` for legacy rows that predate the
      volume column.
    * ``count`` - read ``count_value``. ``0`` is a valid count (e.g. "no
      doors on this sheet") and round-trips as ``0.0`` rather than the
      ``None`` no-op.
    * everything else (``distance`` / ``area`` / ``polyline`` / default) -
      read the canonical ``measurement_value`` scalar.

    Every read is coerced through :func:`float` inside a try/except so a
    string-typed column (``Numeric`` round-trips as ``Decimal`` but a
    sloppy fixture or a garbage value should not crash the link flow).
    Returns ``None`` when the relevant column is empty or unparseable so
    the caller treats the push as a no-op and never zeroes the existing
    BOQ quantity.

    A deduction (opening / void) carries a positive gross area but only
    has meaning as a subtraction inside its group's net-area rollup. It is
    never a standalone BOQ quantity, so we refuse to push it - otherwise a
    void could silently overwrite a position with the area of the hole.
    """
    if bool(getattr(measurement, "is_deduction", False)):
        return None

    mtype = (getattr(measurement, "type", None) or "").strip().lower()

    if mtype == "volume":
        volume = getattr(measurement, "volume", None)
        if volume is not None:
            try:
                return float(volume)
            except (ValueError, TypeError):
                return None
        # Legacy volume rows without a ``volume`` column fall through to
        # the measurement_value scalar below.
    elif mtype == "count":
        count = getattr(measurement, "count_value", None)
        if count is None:
            return None
        try:
            return float(count)
        except (ValueError, TypeError):
            return None

    value = getattr(measurement, "measurement_value", None)
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _meta_number(meta: dict[str, Any], key: str) -> float | None:
    """Read a finite number from the metadata blob, or ``None``.

    Booleans are refused even though Python treats them as ints: a stray
    ``true`` must not read as a factor of 1.
    """
    raw = meta.get(key)
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return None
    value = float(raw)
    return value if math.isfinite(value) else None


def _opening_area(opening: Any) -> float:
    """Area of one wall opening entry, ``width x height x count`` (m2).

    Mirrors ``normalizeOpening`` in the frontend ``takeoff-quantity.ts``:
    width and height below or at zero count as 0, a missing count means one
    opening, and a count is a whole number never below 0.
    """
    if not isinstance(opening, dict):
        return 0.0
    width = _meta_number(opening, "width") or 0.0
    height = _meta_number(opening, "height") or 0.0
    raw_count = _meta_number(opening, "count")
    count = 1 if raw_count is None else max(0, math.floor(raw_count))
    return max(width, 0.0) * max(height, 0.0) * count


# A wall's length unit and the area unit its reported quantity is stated in.
_WALL_AREA_UNIT: dict[str, str] = {"m": "m2", "lm": "m2", "ml": "m2", "ft": "ft2", "lf": "ft2"}


QUANTITY_BASES = ("area", "volume", "perimeter")


def quantity_basis(measurement: Any, requested: str | None = None) -> str | None:
    """Which stored quantity a measurement reports: ``area``, ``volume`` or ``perimeter``.

    ``requested`` (the caller's choice) wins, then ``metadata.quantity_basis``.
    ``None`` means the type's own value (the historic behaviour).
    """
    meta = getattr(measurement, "metadata_", None)
    stored = meta.get("quantity_basis") if isinstance(meta, dict) else None
    for candidate in (requested, stored):
        if isinstance(candidate, str) and candidate.strip().lower() in QUANTITY_BASES:
            return candidate.strip().lower()
    return None


def _basis_value(measurement: Any, basis: str | None) -> tuple[float | None, str | None, str | None]:
    """``(raw value, unit, dimension)`` for a quantity basis, or ``None`` value when absent."""
    mtype = (getattr(measurement, "type", None) or "").strip().lower()
    unit = getattr(measurement, "measurement_unit", None)
    if basis == "volume" and mtype in {"area", "volume"}:
        raw = getattr(measurement, "volume", None)
        vol_unit = unit if mtype == "volume" else volume_unit_for_area(unit)
        return (_measure_to_float(raw) if raw is not None else None), vol_unit, "volume"
    if basis == "perimeter" and mtype in {"area", "volume"}:
        raw = getattr(measurement, "perimeter", None)
        lin_unit = area_linear_unit(unit) if mtype == "area" else "m"
        return (_measure_to_float(raw) if raw is not None else None), lin_unit, "length"
    if basis == "area" and mtype == "volume":
        area_unit = (unit or "m3").replace("3", "2").replace("³", "²")
        return _measure_to_float(getattr(measurement, "measurement_value", None)), area_unit, "area"
    return None, None, None


def effective_takeoff_quantity(measurement: Any, basis: str | None = None) -> tuple[float | None, str | None]:
    """The quantity a measurement REPORTS, with the unit it is stated in.

    The server-side mirror of ``effectiveQuantity`` / ``effectiveUnit`` in
    ``frontend/src/features/takeoff/lib/takeoff-quantity.ts``; both sides run
    the same case table in their tests so the two cannot drift. Starting from
    the raw stored value (:func:`_pick_takeoff_value`), it folds the opt-in
    adjustments the client keeps in the metadata blob:

    * ``wall_height`` on a linear row (distance / polyline): the row reports
      wall area, ``length x height`` minus every ``openings`` entry
      (``width x height x count``), clamped at 0, in the matching area unit.
    * ``slope_factor`` (area only, >= 1), ``wastage_pct`` (>= 0) and the
      whole-number ``multiplier`` (>= 1), applied after the openings.

    Every key is optional and defaults to its identity value, so a row with
    none of them reports exactly its raw value. :func:`_pick_takeoff_value`
    stays the raw geometry on purpose: DWG takeoff and the revision compare
    read it. A deduction returns ``(None, None)`` for the same reason that
    function refuses it: a hole is never a bill quantity on its own.

    Returns:
        ``(value, unit)``, or ``(None, None)`` when there is no usable value.
        The value is rounded half-up to 4 decimals like the BOQ quantity.
    """
    chosen = quantity_basis(measurement, basis)
    basis_raw, basis_unit, _dim = _basis_value(measurement, chosen)
    if basis_unit is not None:
        if basis_raw is None or bool(getattr(measurement, "is_deduction", False)):
            return None, None
        raw: float | None = basis_raw
    else:
        raw = _pick_takeoff_value(measurement)
    if raw is None:
        return None, None
    mtype = (getattr(measurement, "type", None) or "").strip().lower()
    unit = basis_unit or getattr(measurement, "measurement_unit", None) or ""
    if basis_unit is not None:
        # Wall height and slope belong to the type's own value; a chosen basis only
        # takes wastage and the multiplier.
        mtype = "basis"
    meta_raw = getattr(measurement, "metadata_", None)
    meta: dict[str, Any] = meta_raw if isinstance(meta_raw, dict) else {}

    base = raw
    wall_height = _meta_number(meta, "wall_height")
    if mtype in {"distance", "polyline"} and wall_height is not None and wall_height > 0:
        openings = meta.get("openings")
        opening_area = sum(_opening_area(o) for o in openings) if isinstance(openings, list) else 0.0
        base = max(0.0, raw * wall_height - opening_area)
        length_unit = unit.strip().lower() or "m"
        unit = _WALL_AREA_UNIT.get(length_unit, f"{length_unit}2")

    slope = _meta_number(meta, "slope_factor") if mtype == "area" else None
    slope_factor = slope if slope is not None and slope >= 1 else 1.0
    wastage = _meta_number(meta, "wastage_pct")
    wastage_factor = 1 + (wastage / 100 if wastage is not None and wastage >= 0 else 0.0)
    raw_mult = _meta_number(meta, "multiplier")
    mult = math.floor(raw_mult) if raw_mult is not None and math.floor(raw_mult) >= 1 else 1

    value = base * slope_factor * wastage_factor * mult
    rounded = Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return float(rounded), unit or None


# Sub-directory (under the unified data root) where uploaded PDF files live.
_TAKEOFF_DOCUMENTS_SUBDIR = "takeoff_documents"


def _takeoff_documents_dir() -> Path:
    """Return the active directory where takeoff PDFs are WRITTEN.

    Anchored under :func:`app.core.storage.resolve_data_dir` so it honours
    ``OE_DATA_DIR`` / ``DATA_DIR`` / ``OE_CLI_DATA_DIR`` (and the persistent
    per-user home for wheel installs) exactly like the storage backend and the
    BIM hub. The old code hard-coded ``~/.openestimator/takeoff_documents`` -
    the WRONG brand namespace, ignoring every env override - so on a container
    or external-Postgres redeploy the PDF bytes were lost while the document
    row stayed present (download 404 "PDF file not found on disk").

    Resolved lazily, PER CALL (not at import time), so a test monkeypatch or an
    operator setting ``OE_DATA_DIR`` after import takes effect, and so this
    module is not import-coupled to ``app.config``/Postgres.
    """
    from app.core.storage import resolve_data_dir

    return resolve_data_dir() / _TAKEOFF_DOCUMENTS_SUBDIR


def _find_existing_takeoff_pdf(doc_id: str) -> Path | None:
    """Resolve ``{doc_id}.pdf`` to an existing file, READ-ONLY back-compat.

    The active data root is tried first; if the PDF is not there we probe every
    other platform-owned data root (:func:`app.core.storage.safe_data_roots`)
    AND the legacy ``~/.openestimator`` brand-namespace path that pre-8.6.1
    builds physically wrote to. This is what lets a PDF written under a DIFFERENT
    data-dir resolution still be served instead of 404'ing.

    Reads fall back; WRITES never do (uploads always go to
    :func:`_takeoff_documents_dir`). The filename is a server-generated UUID, so
    there is no path-traversal surface here, but containment against the
    platform-owned roots is still verified by the router via
    :func:`app.core.storage.is_within_safe_root`. Returns ``None`` when the PDF
    exists nowhere.
    """
    from app.core.storage import safe_data_roots

    name = f"{doc_id}.pdf"
    candidates: list[Path] = [_takeoff_documents_dir() / name]
    for root in safe_data_roots():
        candidates.append(root / _TAKEOFF_DOCUMENTS_SUBDIR / name)
    # Legacy brand-namespace path some pre-8.6.1 installs wrote to directly.
    candidates.append(Path.home() / ".openestimator" / _TAKEOFF_DOCUMENTS_SUBDIR / name)
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_file():
            return resolved
    return None


async def preserve_blobs_for_deleted_source(
    session: AsyncSession,
    *,
    source_document_id: str,
    source_file_path: str,
) -> bool:
    """Give takeoff its own copy of a blob whose Project-Files owner is going away.

    From-source opens reference the stored Project-Files blob instead of copying
    it, so one PDF is on disk once no matter how often it is opened in takeoff.
    That makes the documents-module delete the moment where the takeoff document
    would otherwise be left pointing at a file that is about to be unlinked, and
    every measurement built on it unreadable.

    So: before the source blob is removed, copy it into the takeoff documents
    directory and repoint every takeoff document that referenced it. The copy is
    written to a temporary name in the destination directory and moved into place
    with :func:`os.replace`, so a partially written file is never visible under
    the final path.

    Unlike :meth:`TakeoffRepository.get_by_source_document_id`, the lookup here is
    deliberately not scoped to a project, and the asymmetry is worth a sentence so
    nobody "fixes" it. Today the only caller derives ``source_project_id`` from
    the stored source row, so one source resolves to exactly one project and a
    project filter would make no difference. But the service contract allows any
    project (idempotency is per project - see
    ``test_same_source_in_two_projects_is_two_rows``), so a filter added for
    symmetry would be a trap that costs nothing until the day a second caller
    passes something else, and then silently strands those rows on a deleted blob.
    Matching on the blob alone is what the correctness argument actually needs.

    Args:
        session: The caller's session. The repoint is flushed into the caller's
            transaction so it commits (or rolls back) atomically with the delete.
        source_document_id: The documents-module id being deleted.
        source_file_path: The blob the caller is about to unlink.

    Returns:
        ``True`` when the caller may go ahead and unlink the original: either
        nothing referenced it, or every referencing takeoff document now owns a
        copy. ``False`` when a copy failed, meaning the original must be left on
        disk - an orphaned file is recoverable, a takeoff document pointing at a
        deleted blob is not.
    """
    from sqlalchemy import select

    rows = (
        (await session.execute(select(TakeoffDocument).where(TakeoffDocument.source_document_id == source_document_id)))
        .scalars()
        .all()
    )
    if not rows:
        return True

    # Only documents actually sharing the blob need a copy, and the path
    # comparison is what decides that - not source_document_id, which every row
    # here already matches. A takeoff document whose file_path differs owns its
    # bytes outright: it either predates zero-copy (uploaded before this change,
    # so it was handed a copy at upload time) or was already preserved by an
    # earlier run of this hook. Repointing those would move a row off a file it
    # rightfully owns, so do not widen this filter.
    origin = Path(source_file_path)
    sharing = [doc for doc in rows if doc.file_path and Path(doc.file_path) == origin]
    if not sharing:
        return True

    if not origin.is_file():
        # Nothing to preserve. The rows keep their now-dangling path, which the
        # download route already reports as a clean 404 rather than a 500.
        logger.warning(
            "takeoff.preserve_blobs_for_deleted_source: source blob %s is already "
            "missing; %d takeoff document(s) keep a dangling path",
            source_file_path,
            len(sharing),
        )
        return True

    documents_dir = _takeoff_documents_dir()
    try:
        documents_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.exception(
            "takeoff.preserve_blobs_for_deleted_source: cannot create %s; "
            "keeping the source blob so takeoff stays readable",
            documents_dir,
        )
        return False

    for doc in sharing:
        # Copy unconditionally, even if the destination already exists. A file
        # sitting at this name is not proof it holds the right bytes, and
        # serving the wrong PDF is worse than one redundant copy; os.replace
        # makes overwriting atomic, so a reader never sees a partial file.
        destination = documents_dir / f"{doc.id}.pdf"
        tmp_fd, tmp_name = tempfile.mkstemp(dir=str(documents_dir), suffix=".pdf.part")
        os.close(tmp_fd)
        tmp_path = Path(tmp_name)
        try:
            shutil.copyfile(origin, tmp_path)
            os.replace(tmp_path, destination)
        except OSError:
            with contextlib.suppress(OSError):
                tmp_path.unlink()
            logger.exception(
                "takeoff.preserve_blobs_for_deleted_source: failed to copy %s for "
                "takeoff document %s; keeping the source blob on disk",
                source_file_path,
                doc.id,
            )
            return False
        doc.file_path = str(destination)

    await session.flush()
    logger.info(
        "takeoff.preserve_blobs_for_deleted_source: preserved %s for %d takeoff document(s)",
        source_file_path,
        len(sharing),
    )
    return True


def _describe_pdf_input(content: bytes, *, filename: str | None = None) -> str:
    """Build a short server-side diagnostic string for a PDF blob.

    Includes size, the ``%PDF-`` magic header presence, and a filename
    extension guess.  Kept free of any filesystem paths so the return
    value is safe to log (but we never surface it to API callers).
    """
    size = len(content) if content is not None else 0
    has_magic = bool(content and content[:5] == b"%PDF-")
    ext = Path(filename).suffix.lower() if filename else ""
    name_hint = filename or "<anonymous>"
    return f"filename={name_hint!r} size={size}B ext={ext!r} has_pdf_magic={has_magic}"


@contextlib.contextmanager
def _spool_bytes_to_temp(content: bytes, *, suffix: str = ".pdf") -> Iterator[Path]:
    """Write ``content`` to a temporary file and yield its path.

    The shared PDF parser (:mod:`app.modules.takeoff.pdf_extract_worker`)
    operates on a filesystem path so the exact same code runs both in-process
    (the delegators below) and out-of-process (the isolated upload path).
    This helper bridges the byte-oriented in-process callers to that
    path-oriented parser. The temp file is always removed on exit.
    """
    fd, name = tempfile.mkstemp(prefix="oce-pdfparse-", suffix=suffix)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content or b"")
        yield tmp
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def _extract_pdf_pages(content: bytes, *, filename: str | None = None) -> list[dict]:
    """Extract text and tables from each page of a PDF (in-process).

    Thin delegator to
    :func:`app.modules.takeoff.pdf_extract_worker.extract_pdf_data` so there
    is a single parser implementation shared with the isolated upload path
    (the worker carries the vector-density guard that stops a dense CAD sheet
    from OOM-ing during ``extract_tables``). Kept for direct callers and
    tests; returns an empty list on total failure, matching the historical
    failure-safe contract.

    Returns a list of dicts: ``[{page, text, tables, has_text}, ...]``.
    """
    from app.modules.takeoff import pdf_extract_worker

    try:
        with _spool_bytes_to_temp(content) as tmp:
            result = pdf_extract_worker.extract_pdf_data(str(tmp), None, filename=filename)
    except Exception:
        logger.exception(
            "takeoff.pdf_extract delegation failed (%s) - returning no pages",
            _describe_pdf_input(content, filename=filename),
        )
        return []
    pages = result.get("pages")
    return pages if isinstance(pages, list) else []


def no_text_layer_info(doc: Any) -> tuple[int, list[int]]:
    """Read the per-page text-layer audit for a takeoff document.

    Returns ``(count, page_numbers)`` where ``page_numbers`` is the list of
    1-based pages that came back with no text layer (likely scanned drawings
    that need OCR). Both default to ``0`` / ``[]`` so a document uploaded
    before this audit existed - or one stored without the metadata - reads as
    "no missing text layer" instead of erroring. The count is recomputed from
    ``page_data`` (the source of truth) when present so a re-extracted document
    stays accurate even if the stored count drifts.
    """
    page_data = getattr(doc, "page_data", None) or []
    if page_data:
        missing = [
            int(p.get("page", idx + 1))
            for idx, p in enumerate(page_data)
            if isinstance(p, dict)
            and not (p.get("has_text") if "has_text" in p else bool(str(p.get("text", "")).strip()))
        ]
        if missing:
            return len(missing), missing
    # Fall back to the stored metadata snapshot (e.g. page_data trimmed off a
    # list response, or all pages had text so the loop above found nothing).
    meta = getattr(doc, "metadata_", None) or {}
    if isinstance(meta, dict):
        stored_list = meta.get("pages_without_text_list")
        if isinstance(stored_list, list) and stored_list:
            nums = [int(n) for n in stored_list if isinstance(n, int | float)]
            return len(nums), nums
        stored_count = meta.get("pages_without_text")
        if isinstance(stored_count, int | float) and stored_count > 0:
            return int(stored_count), []
    return 0, []


def validate_page_for_document(doc: Any, page: int) -> None:
    """Reject ``page`` if it is outside the 1-indexed range for ``doc``.

    Pages are 1-indexed; ``doc.pages`` is the total page count. Valid
    range is therefore ``[1, doc.pages]``. Raises :class:`HTTPException`
    (422) when ``page < 1`` or ``page > doc.pages``. A document with
    ``pages == 0`` (parse failure) rejects any page request.

    This is the service-level guard for direct callers; Pydantic schema
    validation (``ge=1``) catches the negative-page case earlier on the
    request edge.
    """
    from fastapi import HTTPException  # local import - avoid cycle

    pages = int(getattr(doc, "pages", 0) or 0)
    if page < 1:
        raise HTTPException(
            status_code=422,
            detail=f"page must be >= 1 (got {page})",
        )
    if pages < 1:
        raise HTTPException(
            status_code=422,
            detail="page out of range - document has 0 pages",
        )
    if page > pages:
        raise HTTPException(
            status_code=422,
            detail=f"page {page} is out of range (document has {pages} pages)",
        )


def _count_pdf_pages(content: bytes, *, filename: str | None = None) -> int:
    """Count the number of pages in a PDF (in-process).

    Thin delegator to
    :func:`app.modules.takeoff.pdf_extract_worker.count_pdf_pages`, sharing the
    single parser implementation. Returns 0 on double-failure, matching the
    historical failure-safe contract.
    """
    from app.modules.takeoff import pdf_extract_worker

    try:
        with _spool_bytes_to_temp(content) as tmp:
            return pdf_extract_worker.count_pdf_pages(str(tmp), filename=filename)
    except Exception:
        logger.exception(
            "takeoff.pdf_count delegation failed (%s) - reporting zero pages",
            _describe_pdf_input(content, filename=filename),
        )
        return 0


# ── Isolated PDF parsing (P0: never OOM-kill the API process) ────────────────

_PARSE_MAX_PAGES = 300
_PARSE_TIMEOUT_S = 120


def _parse_max_pages() -> int:
    """Max pages the isolated parser extracts. Env ``OE_TAKEOFF_MAX_PAGES``.

    Defaults to 300, clamped to ``[1, 5000]``. The cap bounds the work (and
    the JSON payload) for a pathological 10k-page upload; the true page count
    is still reported so the UI shows the real total.
    """
    raw = os.environ.get("OE_TAKEOFF_MAX_PAGES", "").strip()
    if not raw:
        return _PARSE_MAX_PAGES
    try:
        n = int(raw)
    except (ValueError, TypeError):
        return _PARSE_MAX_PAGES
    return max(1, min(5000, n))


def _parse_timeout_s() -> float:
    """Wall-clock timeout for the isolated parser. Env ``OE_TAKEOFF_PARSE_TIMEOUT_S``.

    Defaults to 120 s, clamped to ``[10, 1800]``. A parse that blows past this
    (a hostile PDF built to spin) is killed and the upload degrades gracefully
    instead of tying up a worker forever.
    """
    raw = os.environ.get("OE_TAKEOFF_PARSE_TIMEOUT_S", "").strip()
    if not raw:
        return float(_PARSE_TIMEOUT_S)
    try:
        secs = float(raw)
    except (ValueError, TypeError):
        return float(_PARSE_TIMEOUT_S)
    return max(10.0, min(1800.0, secs))


def _backend_root() -> Path:
    """Absolute path to the ``backend`` root (the directory that holds ``app``).

    ``service.py`` lives at ``backend/app/modules/takeoff/service.py`` so the
    backend root is four parents up. Used to launch the worker with ``-m`` in
    both the source tree and a wheel install.
    """
    return Path(__file__).resolve().parents[3]


def _pdf_worker_command(pdf_path: Path, max_pages: int) -> list[str]:
    """Build the ``python -m ...`` argv for the isolated parser."""
    return [
        sys.executable,
        "-m",
        "app.modules.takeoff.pdf_extract_worker",
        str(pdf_path),
        str(max_pages),
    ]


def _pdf_worker_env() -> dict[str, str]:
    """Environment for the worker subprocess with the backend root on PYTHONPATH."""
    env = dict(os.environ)
    root = str(_backend_root())
    prev = env.get("PYTHONPATH", "")
    if prev:
        env["PYTHONPATH"] = root + os.pathsep + prev
    else:
        env["PYTHONPATH"] = root
    return env


def _run_pdf_worker(
    pdf_path: Path,
    *,
    max_pages: int,
    timeout_s: float,
) -> subprocess.CompletedProcess:
    """Run the isolated parser synchronously (call off the event loop)."""
    return subprocess.run(
        _pdf_worker_command(pdf_path, max_pages),
        capture_output=True,
        timeout=timeout_s,
        cwd=str(_backend_root()),
        env=_pdf_worker_env(),
        check=False,
    )


def _parse_drawing_records(stdout: bytes) -> tuple[dict[int, list], list[int]] | None:
    """Turn the worker's lines into ``(tables by page, pages not read)``; ``None`` if it said nothing."""
    drawing_pages: list[int] | None = None
    tables: dict[int, list] = {}
    for line in stdout.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue  # the line being written when the process was stopped
        if "drawing_pages" in record:
            drawing_pages = record["drawing_pages"]
        elif "page" in record:
            tables[record["page"]] = record["tables"]
    if drawing_pages is None:
        return None
    return tables, [n for n in drawing_pages if n not in tables]


def _run_drawing_tables(pdf_path: Path, max_pages: int, timeout_s: float) -> bytes:
    """Run the on-demand table reader and return whatever it managed to print."""
    if _use_in_process_pdf_parser():
        from app.modules.takeoff import pdf_extract_worker

        records = pdf_extract_worker.iter_drawing_tables(str(pdf_path), max_pages)
        return "\n".join(json.dumps(r) for r in records).encode()
    try:
        proc = subprocess.run(
            [*_pdf_worker_command(pdf_path, max_pages), "drawing-tables"],
            capture_output=True,
            timeout=timeout_s,
            cwd=str(_backend_root()),
            env=_pdf_worker_env(),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return exc.stdout or b""
    return proc.stdout or b""


#: One on-demand drawing read at a time: each child may use up to the parser's memory cap.
_DRAWING_TABLES_LOCK = asyncio.Semaphore(1)


async def _read_drawing_tables(doc: Any) -> tuple[dict[int, list], list[int]]:
    """Tables of the sheets the upload skipped, and the sheets that still could not be read."""
    from app.core.storage import is_within_safe_root

    doc_id, stored = getattr(doc, "id", None), getattr(doc, "file_path", None)
    path = _find_existing_takeoff_pdf(str(doc_id)) if doc_id else None
    if path is None and stored and Path(stored).is_file():
        path = Path(stored).resolve()
    result = None
    if path is not None and is_within_safe_root(path) and not path.is_symlink():
        from app.modules.takeoff import pdf_extract_worker

        try:
            async with _DRAWING_TABLES_LOCK:
                stdout = await asyncio.to_thread(
                    _run_drawing_tables, path, _parse_max_pages(), pdf_extract_worker.ON_DEMAND_BUDGET_S + 30
                )
            result = _parse_drawing_records(stdout)
        except Exception:
            logger.warning("takeoff.extract_tables could not read the drawing sheets", exc_info=True)
    if result is None:
        # Nothing is known about the file, so no sheet without a stored table counts as checked.
        return {}, [p["page"] for p in doc.page_data or [] if not p.get("tables")]
    return result


def _use_in_process_pdf_parser() -> bool:
    """Whether to parse PDFs in-process instead of via a child interpreter.

    The isolated parser is launched with ``sys.executable -m
    app.modules.takeoff.pdf_extract_worker``. That only works when
    ``sys.executable`` is a real Python interpreter that honours ``-m``. In the
    PyInstaller one-file desktop build the backend runs as a frozen binary
    sidecar, so ``sys.executable`` is that binary (``sys.frozen`` is set) and
    ``-m`` is not honoured - the tokens reach the app's own CLI, it exits
    non-zero, and every upload would degrade to zero pages. There we parse
    in-process, exactly as the pre-subprocess desktop build did. The memory
    isolation this trades away only ever protected the single-PID server
    container, not a single-user desktop machine.
    """
    if getattr(sys, "frozen", False):
        return True
    return os.environ.get("OE_DESKTOP", "").strip().lower() in {"1", "true", "yes", "on"}


#: Substrings that identify a reader that never loaded, as opposed to a
#: document the reader loaded and could not read. Both native-extension
#: failures and plain missing modules land here, because from the operator's
#: side they are the same job: fix the install, do not re-export the drawing.
_READER_IMPORT_MARKERS = (
    "importerror",
    "modulenotfounderror",
    "no module named",
    "undefined symbol",
    "cannot open shared object file",
    "dll load failed",
    "symbol not found",
    "incompatible architecture",
)


def _is_reader_import_failure(reader_error: str | None) -> bool:
    """True when the parse died because the PDF reader itself would not load."""
    if not reader_error:
        return False
    lowered = reader_error.lower()
    return any(marker in lowered for marker in _READER_IMPORT_MARKERS)


def _parse_pdf_in_process(
    pdf_path: Path,
    *,
    filename: str | None,
    max_pages: int,
) -> tuple[int, list[dict], bool, str | None] | None:
    """Parse a PDF in the current process (frozen / desktop fallback).

    Mirrors the result contract of :func:`_parse_pdf_isolated`: returns
    ``(page_count, page_data, truncated, reader_error)`` for any completed
    parse - including the unreadable-document ``(0, [], False, reason)`` case -
    and ``None`` only when the parser raised outright. Runs the same
    :func:`app.modules.takeoff.pdf_extract_worker.extract_pdf_data` path, and
    therefore the same vector-density guard, as the child process, without the
    POSIX address-space cap that is meaningless on a single-user desktop.
    """
    from app.modules.takeoff import pdf_extract_worker

    try:
        result = pdf_extract_worker.extract_pdf_data(str(pdf_path), max_pages, filename=filename)
    except Exception:
        logger.warning(
            "takeoff.pdf in-process parse failed (filename=%r) - degrading upload",
            filename,
            exc_info=True,
        )
        return None
    page_count = int(result.get("page_count", 0) or 0)
    pages = result.get("pages") or []
    if not isinstance(pages, list):
        pages = []
    truncated = bool(result.get("truncated", False))
    reader_error = result.get("reader_error") or None
    return page_count, pages, truncated, reader_error


async def stage_upload_stream(file: Any, directory: Path, cap: int, chunk_size: int = 1024 * 1024) -> Path:
    """Stream an uploaded file to a temp file in ``directory`` in bounded chunks.

    Memory use is one chunk, whatever the file size. Raises 413 once more than
    ``cap`` bytes arrive (and removes the partial file), so an oversized upload
    is cut off instead of being read to the end.

    Args:
        file: Anything with an async ``read(size)`` (a FastAPI ``UploadFile``).
        directory: Where the temp file goes; the same volume as the final home,
            so the later move is a rename.
        cap: Maximum accepted size in bytes.
        chunk_size: Bytes read per step.

    Returns:
        The path of the staged file.
    """
    directory.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="upload_", suffix=".part", dir=directory)
    path = Path(name)
    written = 0
    try:
        with os.fdopen(fd, "wb") as out:
            while True:
                piece = await file.read(chunk_size)
                if not piece:
                    break
                written += len(piece)
                if cap > 0 and written > cap:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=(
                            f"PDF file is too large (over {cap // 1024 // 1024} MB). This "
                            "deployment caps takeoff uploads; raise the limit by setting "
                            "OE_TAKEOFF_MAX_UPLOAD_MB on the server."
                        ),
                    )
                out.write(piece)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


# Uploads of this process that are waiting for or running a parse, in arrival order.
_LIVE_PARSES: list[str] = []


def parse_queue_ahead(doc_id: object) -> int | None:
    """How many parses run or wait before ``doc_id`` here; None when this process does not own it."""
    key = str(doc_id)
    return _LIVE_PARSES.index(key) if key in _LIVE_PARSES else None


def processing_is_stale(doc: TakeoffDocument) -> bool:
    """True when a ``processing`` row outlived the parser's wall-clock bound.

    The request that owned it died (restart, killed worker); the row must read
    as failed instead of spinning forever. A parse this process still owns is
    never stale, and the bound counts from the parse start, not from the time
    the upload joined the queue. The margin covers DB and disk time.
    """
    if doc.status != "processing":
        return False
    if parse_queue_ahead(getattr(doc, "id", None)) is not None:
        return False
    meta = doc.metadata_ or {}
    started = meta.get("parse_started_at") or meta.get("processing_started_at")
    try:
        began = datetime.fromisoformat(str(started))
    except (TypeError, ValueError):
        return True
    if began.tzinfo is None:
        began = began.replace(tzinfo=UTC)
    return (datetime.now(UTC) - began).total_seconds() > _parse_timeout_s() + 180


async def _parse_pdf_isolated(
    pdf_path: Path,
    *,
    filename: str | None = None,
    max_pages: int | None = None,
    timeout_s: float | None = None,
) -> tuple[int, list[dict], bool, str | None] | None:
    """Parse a PDF in a memory-capped child process, off the event loop.

    Returns ``(page_count, page_data, truncated, reader_error)`` on a clean run
    - including the "unreadable document" case, which comes back as
    ``(0, [], False, reason)`` so the caller can say why. Returns
    ``None`` when the parse could not complete at all: a timeout, a crash /
    OOM (non-zero exit), unreadable worker output, or a launch failure. The
    caller treats ``None`` as "degrade and still persist the upload" rather
    than a hard error.

    This never raises for a parse problem and never runs a PDF parser in the
    API process, so no PDF - however large, dense or malformed - can take the
    server down.
    """
    max_pages = max_pages if max_pages is not None else _parse_max_pages()
    timeout_s = timeout_s if timeout_s is not None else _parse_timeout_s()

    # The frozen desktop build cannot spawn ``sys.executable -m ...``; parse in
    # the current process there (same parser, same density guard) so takeoff
    # uploads keep working instead of degrading to zero pages.
    if _use_in_process_pdf_parser():
        return await asyncio.to_thread(
            _parse_pdf_in_process,
            pdf_path,
            filename=filename,
            max_pages=max_pages,
        )

    try:
        proc = await asyncio.to_thread(
            _run_pdf_worker,
            pdf_path,
            max_pages=max_pages,
            timeout_s=timeout_s,
        )
    except subprocess.TimeoutExpired:
        logger.warning(
            "takeoff.pdf_worker timed out after %ss (filename=%r) - degrading upload",
            timeout_s,
            filename,
        )
        return None
    except Exception:
        # Launch failure (interpreter / module missing, OS refusal, ...).
        logger.warning(
            "takeoff.pdf_worker could not run (filename=%r) - degrading upload",
            filename,
            exc_info=True,
        )
        return None

    if proc.returncode != 0:
        stderr = (proc.stderr or b"").decode("utf-8", "replace")[:500]
        logger.warning(
            "takeoff.pdf_worker exited %s (filename=%r) - degrading upload. stderr=%s",
            proc.returncode,
            filename,
            stderr,
        )
        return None

    try:
        data = json.loads(proc.stdout or b"")
    except (ValueError, TypeError):
        logger.warning(
            "takeoff.pdf_worker returned unparseable output (filename=%r) - degrading upload",
            filename,
            exc_info=True,
        )
        return None

    page_count = int(data.get("page_count", 0) or 0)
    pages = data.get("pages") or []
    if not isinstance(pages, list):
        pages = []
    truncated = bool(data.get("truncated", False))
    reader_error = data.get("reader_error") or None
    if page_count == 0 and not pages:
        # The child exited 0 and still read nothing, so the branch above that
        # logs stderr on a bad exit code never fired and the traceback the
        # worker wrote there was about to be thrown away. This is the one case
        # where it is the only record of what actually went wrong - a reader
        # that fails to import looks exactly like a corrupt file from here.
        stderr = (proc.stderr or b"").decode("utf-8", "replace").strip()[-1200:]
        logger.warning(
            "takeoff.pdf_worker read no pages from a clean run (filename=%r) reader_error=%s worker stderr=%s",
            filename,
            reader_error or "<none reported>",
            stderr or "<empty>",
        )
    return page_count, pages, truncated, reader_error


# ── Revision compare (Item 17) ──────────────────────────────────────────────


def _measurement_compare_key(m: Any) -> str:
    """Stable match key for a measurement across two takeoff documents.

    Prefers ``metadata.compare_key`` (a key an importer can stamp so the
    same logical measurement matches across re-uploads), otherwise falls
    back to the natural tuple ``(page, type, group_name, annotation)``.
    Two distinct measurements that happen to share that tuple still match
    - which is the correct behaviour for a single logical takeoff item
    that was re-measured on the new revision.
    """
    meta = getattr(m, "metadata_", None) or {}
    if isinstance(meta, dict):
        ck = meta.get("compare_key")
        if ck:
            return f"ck:{str(ck).strip()}"
    page = getattr(m, "page", None)
    mtype = (getattr(m, "type", None) or "").strip().lower()
    group = (getattr(m, "group_name", None) or "").strip().lower()
    annotation = (getattr(m, "annotation", None) or "").strip().lower()
    return f"nat:{page}|{mtype}|{group}|{annotation}"


# Safety ceiling for a single side of a revision compare. This is a memory
# guard, not a page size: a compare is only meaningful over the COMPLETE
# measurement set of both documents, so the normal path reads everything.
# When a document is somehow larger than this, the compare says so through
# ``summary.truncated`` rather than presenting a partial diff as a full one.
MAX_COMPARE_MEASUREMENTS = 20000

# Presentation of an offline-detector proposal. The group keeps proposals
# visually separate from hand-drawn work on the canvas, and separate again
# from the vision path's own purple group, so a reviewer can tell at a glance
# which number came from where.
_PROPOSAL_GROUP_NAME = "AI takeoff"
_PROPOSAL_GROUP_COLOR = "#0EA5E9"
_PROPOSAL_UNIT_BY_TYPE = {"area": "m2", "distance": "m", "polyline": "m", "count": "pcs"}

# Wall-clock budgets for whole-document scans; dense sets stop early and say so.
_SYMBOL_SEARCH_BUDGET_S = 20.0
_TAG_SEARCH_BUDGET_S = 20.0


def _read_page_words(
    file_path: Path, pages: list[int] | None, budget_s: float | None
) -> tuple[list[tuple[int, list[tuple[float, float, float, float, str]]]], bool]:
    """Words per 1-based page, stopping when the budget runs out (blocking)."""
    import time  # noqa: PLC0415

    from app.core import pdf_reader  # noqa: PLC0415

    started = time.monotonic()
    out: list[tuple[int, list[tuple[float, float, float, float, str]]]] = []
    pdf = pdf_reader.open_pdf(file_path.read_bytes())
    try:
        wanted = pages or list(range(1, pdf.page_count + 1))
        for i, page_no in enumerate(wanted):
            if budget_s is not None and i and time.monotonic() - started > budget_s:
                return out, True
            out.append((page_no, pdf[page_no - 1].words()))
    finally:
        pdf.close()
    return out, False


def _match_seed_on_other_pages(
    file_path: Path, seed_page: int, seed: dict[str, Any], budget_s: float
) -> tuple[list[tuple[int, list[dict[str, Any]]]], bool]:
    """Match a symbol signature on every page but the seed page (blocking)."""
    import time  # noqa: PLC0415

    from app.core import pdf_reader  # noqa: PLC0415
    from app.modules.takeoff import recognize as _recognize  # noqa: PLC0415

    started = time.monotonic()
    out: list[tuple[int, list[dict[str, Any]]]] = []
    pdf = pdf_reader.open_pdf(file_path.read_bytes())
    try:
        for idx in range(pdf.page_count):
            page_no = idx + 1
            if page_no == seed_page:
                continue
            if time.monotonic() - started > budget_s:
                return out, True
            hits = _recognize.find_symbols_like(pdf[idx].drawings(), seed)
            if hits:
                out.append((page_no, hits))
    finally:
        pdf.close()
    return out, False


def _measure_to_float(value: Any) -> float | None:
    """Coerce a ``Decimal``/number measurement to ``float`` or ``None``."""
    if value is None:
        return None
    try:
        return float(value)
    except (ValueError, TypeError, InvalidOperation):
        return None


def _compute_cost_impact(
    *,
    old_value: float | None,
    new_value: float | None,
    unit_rate: str | int | float | Decimal | None,
) -> str | None:
    """Signed money delta ``(new - old) * unit_rate`` as a Decimal string.

    Returns ``None`` when the impact cannot be computed (either value
    missing, or the rate is unparseable / zero). Quantised to 2dp with
    commercial rounding (ROUND_HALF_UP), expressed in the project base
    currency - a BOQ position's ``unit_rate`` is already stored in base,
    so no currency blending occurs.
    """
    if old_value is None or new_value is None:
        return None
    try:
        rate = Decimal(str(unit_rate).strip()) if unit_rate not in (None, "") else Decimal("0")
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not rate.is_finite() or rate == 0:
        return None
    try:
        delta = Decimal(repr(float(new_value))) - Decimal(repr(float(old_value)))
    except (InvalidOperation, ValueError, TypeError):
        return None
    impact = (delta * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return str(impact)


def _build_pdf_revision_narrative(
    *,
    measurement_tally: dict[str, Any],
    changed_linked_count: int,
    truncation_note: str = "",
) -> str:
    """Plain-text description of a PDF revision delta for a draft variation.

    Built only from the deterministic summary tally (no AI), so the
    estimator sees what moved before confirming the variation.

    Args:
        measurement_tally: The compare summary's added/removed/modified counts.
        changed_linked_count: How many changed measurements are priced.
        truncation_note: Warning sentence appended when the underlying
            compare was capped, so the draft variation states on its face
            that its cost impact was computed from a partial compare.

    Returns:
        The description text for the draft variation request.
    """

    def _n(key: str) -> int:
        try:
            return int(measurement_tally.get(key, 0) or 0)
        except (ValueError, TypeError):
            return 0

    return (
        "Auto-generated from a PDF takeoff revision compare. "
        f"{_n('added')} measurements added, {_n('removed')} removed, "
        f"{_n('modified')} changed; "
        f"{changed_linked_count} priced (linked-to-BOQ) measurement values changed. "
        f"{truncation_note}"
        "Review and confirm before submitting this variation."
    )


def _file_sha256(path: Path, content: bytes | None) -> str:
    """Digest of the PDF: from memory when the bytes are there, else read from disk in chunks (streamed upload)."""
    digest = hashlib.sha256()
    if content is not None:
        digest.update(content)
        return digest.hexdigest()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class TakeoffService:
    """Business logic for takeoff operations."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = TakeoffRepository(session)
        self.measurement_repo = MeasurementRepository(session)
        self.plan_read_repo = AiTakeoffRunRepository(session)

    def _publish_live(self, name: str, **data: Any) -> None:
        """Tell the live-sync bridge a measurement changed, once the commit lands.

        Never raises: a missing bus or an uninspectable session must not fail
        the write that already succeeded.
        """
        try:
            publish_after_commit(self.session, name, data, source_module="oe_takeoff")
        except Exception:  # noqa: BLE001
            logger.debug("live-sync publish skipped: %s", name)

    async def _release_connection(self) -> None:
        """Commit the open transaction so no DB connection is held while a slow parse runs.

        A parse can take minutes; a connection checked out for that long gets
        closed by the server or pool, and the INSERT afterwards fails.
        """
        if self.session.in_transaction():
            await self.session.commit()

    async def upload_document(
        self,
        *,
        filename: str,
        content: bytes | None = None,
        size_bytes: int,
        owner_id: str,
        project_id: str | None = None,
        source_document_id: str | None = None,
        source_file_path: str | None = None,
        staged_path: Path | None = None,
    ) -> TakeoffDocument:
        """Upload and process a PDF document for takeoff.

        ``staged_path`` is an upload already streamed to disk (see
        :func:`stage_upload_stream`); it is moved into place instead of writing
        ``content``, so the PDF is never held in memory as one bytes object.

        ``source_file_path`` switches this from owning the bytes to borrowing
        them. A direct upload leaves it ``None`` and the content is written to
        the takeoff documents directory as usual. A from-source open passes the
        already-stored Project-Files blob, which is then referenced rather than
        copied - the document exists on disk once, however many times it is
        opened in takeoff. ``content`` is still required either way, because the
        pre-parser gates below inspect it.

        Pre-parser gates:

        1. 0-byte uploads → 400 (don't hand garbage to the parser).
        2. Size cap (``_max_upload_bytes``, 200 MB default, overridable via
           ``OE_TAKEOFF_MAX_UPLOAD_MB``) → 413 with the env-var name in the
           message so the user/operator can act.
        3. Password-protected PDFs → 400 with a hint about Acrobat/qpdf.

        The bytes are written to disk BEFORE parsing, then parsing runs in an
        isolated, wall-clock-bounded, memory-capped child process
        (:func:`_parse_pdf_isolated`). A huge, vector-dense or malformed PDF
        can crash or OOM that child, but it can never OOM-kill the API worker
        (the container-down P0 this closes).

        Outcomes:

        * Clean parse → document persisted with the extracted pages.
        * Scanned PDF (no text layer) → persisted with ``status="needs_ocr"``
          plus a one-line log hint about the ``[cv]`` extra for OCR.
        * Degraded parse (child timed out / crashed / OOM / worker missing) →
          document still persisted, with 0 pages, empty text and a
          ``parse_degraded`` metadata flag, so the user keeps their upload.
        * Definitive parse failure (child ran fine but neither parser could
          read a single page) → the written bytes are removed and a generic
          400 is returned; the diagnostic stays server-side.
        """
        if staged_path is not None:
            size_bytes = staged_path.stat().st_size
            with staged_path.open("rb") as fh:
                fh.seek(max(0, size_bytes - 8192))
                tail = fh.read()
            content_len = size_bytes
        else:
            content = content or b""
            tail = content
            content_len = len(content)

        # Gate 1: zero-byte upload.
        if content_len == 0 or size_bytes == 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=("Uploaded file is empty. Please re-export the PDF and try again."),
            )

        # Gate 2: optional operator-configured size cap.
        cap = _max_upload_bytes()
        if cap > 0 and content_len > cap:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=(
                    f"PDF file is too large ({content_len / 1024 / 1024:.1f} MB). "
                    f"This deployment caps takeoff uploads at "
                    f"{cap // 1024 // 1024} MB; raise the limit by setting "
                    f"OE_TAKEOFF_MAX_UPLOAD_MB on the server."
                ),
            )

        # Gate 3: password-protected PDFs. Catch BEFORE the parser
        # because pdfplumber will spin for a long time on these and
        # then return an opaque error.
        if _is_encrypted_pdf(tail):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "This PDF is password-protected. Remove the password "
                    "first (Acrobat > File > Properties > Security > "
                    "No Security, or `qpdf --decrypt input.pdf output.pdf`) "
                    "and upload the unprotected file."
                ),
            )

        # Persist the uploaded bytes to disk FIRST, before any parsing, so the
        # document is never lost to a parser problem. The parse then runs in an
        # isolated, memory-capped child process (``_parse_pdf_isolated``): a
        # huge, vector-dense or malformed PDF can crash or OOM that child, but
        # it can never take down the API worker (the P0 this fix closes).
        # A second upload of the same file while the first is still parsing is
        # the user not seeing progress; refuse it instead of parsing twice.
        for pending in await self.repo.list_processing(
            uuid.UUID(owner_id),
            project_id=uuid.UUID(project_id) if project_id else None,
            filename=filename,
            size_bytes=size_bytes,
        ):
            if not processing_is_stale(pending):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"{filename} is already being processed. Wait for it to finish, "
                        "it will appear in the document list."
                    ),
                )

        doc_id = uuid.uuid4()
        # A from-source open REFERENCES the Project-Files blob instead of
        # copying it, so a PDF opened in takeoff exists on disk exactly once no
        # matter how many times it is opened. ``wrote_own_file`` records the
        # provenance of what ``file_path`` points at, because the cleanup paths
        # below unlink it: doing that to a borrowed path would destroy the
        # user's project document. The blob is kept alive across a delete of
        # that document by :func:`preserve_blobs_for_deleted_source`.
        wrote_own_file = source_file_path is None
        if wrote_own_file:
            documents_dir = _takeoff_documents_dir()
            documents_dir.mkdir(parents=True, exist_ok=True)
            file_path = documents_dir / f"{doc_id}.pdf"
            if staged_path is not None:
                shutil.move(str(staged_path), str(file_path))
            else:
                file_path.write_bytes(content or b"")
        else:
            file_path = Path(str(source_file_path))

        parse_degraded = False
        parse_truncated = False
        parse_reader_error: str | None = None
        # Commit a visible "processing" row before the slow parse, so the
        # document is listed (and survives a page refresh) while it works.
        placeholder = TakeoffDocument(
            id=doc_id,
            filename=filename,
            pages=0,
            size_bytes=size_bytes,
            content_type="application/pdf",
            status="processing",
            owner_id=uuid.UUID(owner_id),
            project_id=uuid.UUID(project_id) if project_id else None,
            extracted_text="",
            page_data=[],
            file_path=str(file_path),
            metadata_={"stage": "queued", "processing_started_at": datetime.now(UTC).isoformat()},
            source_document_id=source_document_id,
        )
        try:
            await self.repo.create(placeholder)
        except IntegrityError:
            # A concurrent from-source open won the (project_id,
            # source_document_id) unique index (issue #369). Only a file this
            # call wrote itself may be removed; a borrowed project blob is
            # shared with the winning row.
            if wrote_own_file:
                with contextlib.suppress(OSError):
                    file_path.unlink()
            raise
        await self._release_connection()
        _LIVE_PARSES.append(str(doc_id))
        try:
            # One heavy parse at a time on a small server; a second upload
            # waits here and its row reads "queued" until its turn.
            async with heavy_slot(f"pdf parse {filename}"):
                await self.repo.update_fields(
                    doc_id,
                    metadata_={
                        **placeholder.metadata_,
                        "stage": "parsing",
                        "parse_started_at": datetime.now(UTC).isoformat(),
                    },
                )
                await self._release_connection()
                parsed = await _parse_pdf_isolated(file_path, filename=filename)
        except BaseException:
            await self._mark_processing_failed(doc_id, "interrupted", own_file=file_path if wrote_own_file else None)
            raise
        finally:
            with contextlib.suppress(ValueError):
                _LIVE_PARSES.remove(str(doc_id))
        if parsed is None:
            # The isolated parser could not complete (timeout / crash / OOM /
            # missing worker). Keep the upload so the user does not lose their
            # file, just with no extracted pages until it is re-processed.
            parse_degraded = True
            page_count = 0
            page_data: list[dict] = []
            logger.warning(
                "takeoff.upload_document: isolated PDF parse degraded for "
                "filename=%r size=%dB - persisting document with no extracted pages",
                filename,
                size_bytes,
            )
        else:
            page_count, page_data, parse_truncated, parse_reader_error = parsed

        full_text = "\n\n".join(p["text"] for p in page_data if p.get("text"))

        # Per-page text-layer audit. A page is an OCR candidate when it has no
        # text layer (scanned/raster drawing). We read the per-page ``has_text``
        # flag set by ``_extract_pdf_pages`` and fall back to the page text when
        # the flag is absent (older rows / a stubbed extractor), so a mixed PDF
        # (some text pages, some scanned) keeps the page-level signal instead of
        # being collapsed to a single all-or-nothing verdict.
        pages_without_text: list[int] = [
            int(p.get("page", idx + 1))
            for idx, p in enumerate(page_data)
            if not (p.get("has_text") if "has_text" in p else bool(str(p.get("text", "")).strip()))
        ]
        no_text_count = len(pages_without_text)

        # Fully-scanned path: EVERY page returns empty text. We persist the doc
        # with ``needs_ocr`` so the user still sees it in the list and can either
        # install [cv] (PaddleOCR) or share the source CAD with us.
        is_scanned = bool(page_data) and not full_text.strip()
        # Mixed path: at least one (but not every) content page lacks a text
        # layer. The document still parses, but those pages would otherwise be
        # silently treated as empty - so we surface the count to the user.
        is_partial_no_text = no_text_count > 0 and not is_scanned
        if is_scanned or is_partial_no_text:
            try:
                import paddleocr  # noqa: F401

                paddle_available = True
            except Exception:
                paddle_available = False
            if not paddle_available:
                # paddleocr is not in requirements-desktop.lock and the [cv]
                # extra deliberately does not pick a paddlepaddle build, so a
                # bundle really cannot switch this on: DESKTOP_NO_EXTRA, not the
                # repair wording, which would send the reader round a loop.
                from app.core.self_upgrade import DESKTOP_NO_EXTRA, repair_hint  # noqa: PLC0415

                logger.info(
                    "takeoff.upload_document: %d of %d page(s) have no text layer; %s (filename=%r, scanned=%s)",
                    no_text_count,
                    page_count,
                    repair_hint("install [cv] extra (paddleocr) to enable OCR fallback", DESKTOP_NO_EXTRA),
                    filename,
                    is_scanned,
                )

        if not parse_degraded and page_count == 0 and not page_data:
            # The isolated parser ran cleanly but neither pdfplumber nor pypdfium2
            # could read a single page - the file is genuinely unreadable. This
            # is the ONLY definitive parse-failure case and it keeps the
            # historical 400. A DEGRADED parse (worker timeout / crash / OOM) is
            # NOT this case: it was persisted above so the user keeps the upload.
            # Remove the bytes we wrote before rejecting so nothing is orphaned.
            # Only ever our own file: on the from-source path this points at the
            # user's stored project document, which must survive a parse failure.
            await self._mark_processing_failed(
                doc_id,
                "unreadable",
                own_file=file_path if wrote_own_file else None,
            )
            logger.warning(
                "takeoff.upload_document produced zero pages and empty text for "
                "filename=%r size=%dB reader_error=%s - rejecting upload",
                filename,
                size_bytes,
                parse_reader_error or "<none reported>",
            )
            # A reader that cannot load reads exactly like a corrupt file from
            # here, and telling an operator to check a file that is fine sends
            # them looking in the wrong place. The install check is not enough
            # to catch this: it resolves the module without importing it, so a
            # broken native wheel passes the check and fails the upload.
            if _is_reader_import_failure(parse_reader_error):
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=(
                        "The PDF reader could not be loaded on the server, so the file was "
                        "never read. This is an installation problem, not a problem with the "
                        f"document. Underlying error: {parse_reader_error}"
                    ),
                )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to parse PDF document. Please check the file and try again.",
            )

        # Scanned PDFs without OCR get a distinct status so the UI
        # can surface a "needs OCR" affordance instead of silently
        # presenting an empty extracted-text panel.
        doc_status = "needs_ocr" if is_scanned else "uploaded"

        # Persist the per-page text-layer audit so the count survives the
        # round-trip and a mixed (partly-scanned) document is not silently
        # treated as empty. ``status`` stays ``needs_ocr`` only for the
        # fully-scanned case, but the count + page list is stored either way
        # so the API and UI can flag the OCR-candidate pages.
        doc_metadata: dict[str, Any] = {
            "pages_without_text": no_text_count,
            "pages_without_text_list": pages_without_text,
            # Identity of the file bytes: lets a re-upload of the same issue be recognised as a duplicate.
            "content_sha256": _file_sha256(file_path, content),
        }
        if parse_degraded:
            # Surfaced so the UI / an operator can offer a re-process action and
            # so support can tell "empty because degraded" from "empty because
            # scanned". The bytes are on disk; only the extraction is missing.
            doc_metadata["parse_degraded"] = True
        if parse_truncated:
            doc_metadata["parse_truncated"] = True
            doc_metadata["parse_page_limit"] = _parse_max_pages()

        await self.repo.update_fields(
            doc_id,
            pages=page_count,
            status=doc_status,
            extracted_text=full_text,
            page_data=page_data,
            metadata_=doc_metadata,
        )
        doc = await self.repo.get_by_id(doc_id)
        if doc is None:  # pragma: no cover - the placeholder was committed above
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=t("api_errors.upload_lost"))
        return doc

    async def _mark_processing_failed(self, doc_id: uuid.UUID, code: str, *, own_file: Path | None) -> None:
        """Turn the committed placeholder into a visible error row and drop its bytes.

        ``code`` is a stable reason the UI translates (``interrupted``, ``unreadable``).
        """
        if own_file is not None:
            with contextlib.suppress(OSError):
                own_file.unlink()
        fields: dict[str, Any] = {
            "status": "error",
            "metadata_": {"error_code": code, "stage": "failed", "failed_at": datetime.now(UTC).isoformat()},
        }
        if own_file is not None:
            fields["file_path"] = None
        await self.repo.update_fields(doc_id, **fields)
        await self.session.commit()

    async def get_or_create_takeoff_from_source(
        self,
        *,
        source_document_id: str,
        source_project_id: str,
        source_file_path: str,
        filename: str,
        content: bytes,
        size_bytes: int,
        owner_id: str,
    ) -> TakeoffDocument:
        """Find-or-create a takeoff document for a Project-Files document.

        Opening a Project-Files PDF in takeoff needs a real ``TakeoffDocument``
        row: takeoff persists page_scales, extracted_text, analysis and every
        measurement FKs to it, none of which a documents-module row can hold.

        Idempotent: if a takeoff document already exists for this source id in
        the project it is returned unchanged (no duplicate, no re-parse).
        Otherwise the source PDF bytes run through the hardened, isolated upload
        path (the same size/page-capped, memory-isolated parse and graceful
        degradation as a normal upload) and the new row is stamped with
        ``source_document_id`` so the next open reuses it.

        ``source_file_path`` is required, not optional-with-a-default: the
        caller has always resolved the blob already, and a default would let a
        missed wiring silently fall back to duplicating the bytes with nothing
        failing anywhere to reveal it.
        """
        project_uuid = uuid.UUID(source_project_id)
        existing = await self.repo.get_by_source_document_id(source_document_id, project_id=project_uuid)
        if existing is not None:
            if (existing.metadata_ or {}).get("parse_degraded"):
                return await self._reparse_degraded(existing)
            return existing
        try:
            return await self.upload_document(
                filename=filename,
                content=content,
                size_bytes=size_bytes,
                owner_id=owner_id,
                project_id=source_project_id,
                source_document_id=source_document_id,
                source_file_path=source_file_path,
            )
        except IntegrityError:
            # Lost the find-or-create race: a concurrent request created the
            # takeoff document for this source first and the unique index
            # rejected our insert (issue #369). Roll our failed transaction back
            # and return the winner, so both callers converge on one row and no
            # measurement is ever stranded on a duplicate. If the re-lookup
            # still finds nothing the violation was something else, so re-raise
            # it untouched.
            await self.session.rollback()
            existing = await self.repo.get_by_source_document_id(source_document_id, project_id=project_uuid)
            if existing is not None:
                return existing
            raise

    async def _reparse_degraded(self, doc: TakeoffDocument) -> TakeoffDocument:
        """Parse a document again whose first parse timed out or crashed.

        Without this a from-source open reused the empty row forever: zero pages,
        every page request refused, and no way for the user to retry. The row is
        updated in place so measurements already filed against it stay attached.
        A second failure leaves the row as it was.
        """
        doc_id, file_path, filename = doc.id, Path(str(doc.file_path)), doc.filename
        await self._release_connection()
        parsed = await _parse_pdf_isolated(file_path, filename=filename)
        if parsed is None or not parsed[0]:
            return doc
        page_count, page_data, parse_truncated, _reader_error = parsed
        full_text = "\n\n".join(p["text"] for p in page_data if p.get("text"))
        pages_without_text = [
            int(p.get("page", idx + 1))
            for idx, p in enumerate(page_data)
            if not (p.get("has_text") if "has_text" in p else bool(str(p.get("text", "")).strip()))
        ]
        metadata = {k: v for k, v in (doc.metadata_ or {}).items() if k != "parse_degraded"}
        metadata["pages_without_text"] = len(pages_without_text)
        metadata["pages_without_text_list"] = pages_without_text
        if parse_truncated:
            metadata["parse_truncated"] = True
            metadata["parse_page_limit"] = _parse_max_pages()
        await self.repo.update_fields(
            doc_id,
            pages=page_count,
            page_data=page_data,
            extracted_text=full_text,
            status="needs_ocr" if page_data and not full_text.strip() else "uploaded",
            metadata_=metadata,
        )
        logger.info("takeoff: re-parsed degraded document %s (%d pages)", doc_id, page_count)
        return await self.repo.get_by_id(doc_id) or doc

    async def get_document(self, doc_id: str) -> TakeoffDocument | None:
        return await self.repo.get_by_id(uuid.UUID(doc_id))

    async def validate_scales(self, doc_id: str) -> list[dict[str, Any]]:
        """Run the scale validation rules over a document and its measurements."""
        doc = await self.repo.get_by_id(uuid.UUID(doc_id))
        if doc is None:
            return []
        stmt = select(TakeoffMeasurement).where(
            TakeoffMeasurement.document_id == doc_id,
            TakeoffMeasurement.review_status != "rejected",
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return scale_math.validate_document_scales(doc.page_scales, rows)

    async def _document_page_ppu(self, document_id: str | None, page: int) -> float | None:
        """The calibrated px-per-metre stored on the document for ``page``, or ``None``."""
        if not document_id:
            return None
        try:
            did = uuid.UUID(str(document_id))
        except ValueError:
            return None
        doc = await self.repo.get_by_id(did)
        if doc is None:
            return None
        return scale_math.page_ppu(doc.page_scales, page)

    async def rescale_page_measurements(self, doc_id: str, page: int, ppu: float) -> list[TakeoffMeasurement]:
        """Re-derive every scaled measurement of one page from its stored points at ``ppu``.

        Rows already stamped with this calibration are left alone, so calling it twice,
        or after a reload, changes nothing.
        """
        sid = scale_math.scale_id(ppu)
        stmt = select(TakeoffMeasurement).where(
            TakeoffMeasurement.document_id == doc_id,
            TakeoffMeasurement.page == page,
            TakeoffMeasurement.type.in_(("distance", "polyline", "area", "volume")),
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        changed: list[TakeoffMeasurement] = []
        for row in rows:
            if row.scale_id == sid and row.scale_pixels_per_unit == ppu:
                continue
            holes = scale_math.holes_from_metadata(row.metadata_)
            row.measurement_value = recompute_measurement_value(  # type: ignore[assignment]
                measurement_type=row.type,
                points=row.points or [],
                scale_pixels_per_unit=ppu,
                count_value=row.count_value,
                client_value=row.measurement_value,
                holes=holes,
            )
            if row.type in {"volume", "area"}:
                row.volume = recompute_volume_value(  # type: ignore[assignment]
                    measurement_type=row.type,
                    points=row.points or [],
                    scale_pixels_per_unit=ppu,
                    depth=row.depth,
                    client_volume=row.volume,
                    holes=holes,
                    area_unit=row.measurement_unit,
                    depth_unit=_depth_unit(row.metadata_),
                    base_area=row.measurement_value,
                )
            xy = _points_to_xy(row.points or [])
            if row.type in {"area", "volume"} and len(xy) >= 2:
                row.perimeter = _polyline_length([*xy, xy[0]]) / ppu  # type: ignore[assignment]
            elif row.type in {"distance", "polyline"} and len(xy) >= 2:
                row.perimeter = _polyline_length(xy) / ppu  # type: ignore[assignment]
            row.scale_pixels_per_unit = ppu
            row.scale_id = sid
            row.scale_source = "manual_calibration"
            row.version = int(row.version or 1) + 1
            changed.append(row)
        if changed:
            await self.session.flush()
            # Same event as a single edit, so a linked bill position follows the new scale.
            for row in changed:
                self._publish_live(
                    "takeoff.measurement.updated",
                    measurement_id=str(row.id),
                    project_id=str(row.project_id),
                    document_id=row.document_id,
                    version=int(row.version or 1),
                )
        return changed

    async def set_document_page_scales(self, doc_id: str, page_scales: dict) -> TakeoffDocument | None:
        """Persist the document-level per-page scale calibration (issue #334).

        The document ``page_scales`` column is the authoritative, durable source
        of truth for each sheet's drawing scale (the browser localStorage copy
        is only an offline cache and the per-measurement ``scale_pixels_per_unit``
        is capture provenance). Stored verbatim in the frontend ``PageScales``
        shape so a reload / a second device restores the exact calibration.

        Returns the refreshed row, or ``None`` when the document does not exist.
        """
        did = uuid.UUID(doc_id)
        doc = await self.repo.get_by_id(did)
        if doc is None:
            return None
        previous = doc.page_scales
        await self.repo.update_fields(did, page_scales=page_scales)
        self.last_rescaled: list[TakeoffMeasurement] = []
        by_page = page_scales.get("byPage") if isinstance(page_scales, dict) else None
        for key in by_page if isinstance(by_page, dict) else {}:
            try:
                page = int(key)
            except (TypeError, ValueError):
                continue
            ppu = scale_math.page_ppu(page_scales, page)
            if ppu is None or scale_math.page_ppu(previous, page) == ppu:
                continue
            self.last_rescaled.extend(await self.rescale_page_measurements(doc_id, page, ppu))
        if page_scales != previous:
            self._publish_live(
                "takeoff.document.page_scales_updated",
                document_id=doc_id,
                project_id=str(doc.project_id) if getattr(doc, "project_id", None) else None,
            )
        return await self.repo.get_by_id(did)

    async def list_documents(
        self,
        owner_id: str,
        project_id: str | None = None,
        visible_project_ids: set[uuid.UUID] | None = None,
    ) -> list[TakeoffDocument]:
        return await self.repo.list_for_user(
            uuid.UUID(owner_id),
            project_id=uuid.UUID(project_id) if project_id else None,
            visible_project_ids=visible_project_ids,
        )

    async def extract_tables(self, doc_id: str) -> dict:
        """Extract table data from an already-uploaded document."""
        doc = await self.repo.get_by_id(uuid.UUID(doc_id))
        if doc is None:
            return {"elements": [], "summary": {"total_elements": 0, "categories": {}}}

        elements = []
        idx = 0
        drawing_tables, unread_pages = await _read_drawing_tables(doc) if doc.page_data else ({}, [])
        for page in doc.page_data or []:
            for table in page.get("tables") or drawing_tables.get(page.get("page"), []):
                if len(table) < 2:
                    continue
                # D-TKC-014 - map columns by their header semantics
                # instead of fixed indices, so a table ordered
                # ``[Pos | Unit | Qty | Description]`` is read
                # correctly (the v1.9.0 code computed ``headers`` then
                # ignored it and always used col0/col1/col2).
                headers = [str(h).lower().strip() for h in table[0]]
                col_map = _map_table_columns(headers)
                desc_i = col_map["description"]
                qty_i = col_map["quantity"]
                unit_i = col_map["unit"]

                def _cell(row: list, i: int | None) -> str:
                    if i is None or i >= len(row):
                        return ""
                    return str(row[i])

                for row in table[1:]:
                    if not any(str(cell).strip() for cell in row):
                        continue
                    desc = _cell(row, desc_i)
                    qty_str = _cell(row, qty_i)
                    unit = _cell(row, unit_i) or "pcs"

                    # D-TKC-032 - a blank / unparseable quantity must
                    # NOT silently become 1.0 (the v1.9.0 behaviour
                    # fabricated a quantity of 1 that flowed straight
                    # into the BOQ on "select-all → add"). An empty or
                    # non-numeric cell now yields 0.0 and a low
                    # confidence so the estimator must confirm it.
                    qty = _parse_indian_number(qty_str)

                    idx += 1
                    clean_desc = desc.strip()
                    # Canonicalise the unit alias (Nos → pcs, RMt → m,
                    # SqM → m2, MT → t, …) so downstream BOQ logic
                    # sees one unit per concept regardless of how the
                    # source PDF spelled it.
                    clean_unit = _normalize_unit(unit) if unit else "pcs"

                    # Compute confidence based on data quality
                    has_real_qty = qty_str.strip() != "" and qty > 0
                    has_description = bool(clean_desc) and clean_desc.lower() not in (
                        "item",
                        "position",
                        "pos",
                        "n/a",
                        "-",
                        "",
                    )

                    if not has_description:
                        confidence = 0.4
                    elif not has_real_qty:
                        confidence = 0.5
                    elif has_description and has_real_qty and clean_unit:
                        confidence = 0.85
                    else:
                        confidence = 0.6

                    # Audit D4 - formula-injection defence.
                    #
                    # ``clean_desc`` and ``clean_unit`` come from PDF
                    # table extraction (pdfplumber / pypdfium2), which
                    # faithfully preserves whatever the source document
                    # contained. An attacker who supplied the PDF can
                    # plant ``=cmd|'/c calc'!A1`` or HYPERLINK-style
                    # payloads in those cells. Without this guard those
                    # strings later flow into BOQ exports (Excel / CSV)
                    # and execute when a downstream user opens the file.
                    #
                    # We neutralise at the extraction boundary - the
                    # earliest point the data enters our system - so
                    # every downstream consumer (BOQ, takeoff, AI
                    # enrichment, AG-Grid editing) sees a safe string.
                    # The leading apostrophe is rendered invisibly by
                    # spreadsheet apps but blocks formula evaluation.
                    from app.core.csv_safety import neutralise_formula  # noqa: PLC0415

                    elements.append(
                        {
                            "id": f"ext_{idx}",
                            "category": "general",
                            "description": neutralise_formula(clean_desc or f"Item {idx}"),
                            "quantity": qty,
                            "unit": neutralise_formula(clean_unit),
                            "confidence": confidence,
                        }
                    )

        # D-TKC-019 - aggregate PER (category, unit). The v1.9.0 code
        # lumped every row into one "general" bucket, took the unit
        # from only the FIRST element, and summed quantities across
        # heterogeneous units (m + m² + pcs) under that single arbitrary
        # unit - a dimensionally meaningless total. We now key the
        # bucket on (category, unit) so each unit is totalled
        # separately and never cross-summed.
        categories: dict = {}
        for el in elements:
            cat = el["category"]
            unit = el["unit"]
            bucket_key = f"{cat}|{unit}"
            if bucket_key not in categories:
                categories[bucket_key] = {
                    "category": cat,
                    "count": 0,
                    "total_quantity": 0,
                    "unit": unit,
                }
            categories[bucket_key]["count"] += 1
            categories[bucket_key]["total_quantity"] += el["quantity"]

        return {
            "elements": elements,
            "summary": {"total_elements": len(elements), "categories": categories},
            "unread_pages": unread_pages,
        }

    async def delete_document(self, doc_id: str) -> None:
        """Delete a takeoff document and the PDF file it owns.

        A document opened from Project Files borrows that document's file, so
        only the takeoff row goes; unlinking the file deleted the user's drawing.
        """
        doc = await self.repo.get_by_id(uuid.UUID(doc_id))
        if doc is not None and doc.file_path and not doc.source_document_id:
            try:
                file_path = Path(doc.file_path)
                if file_path.exists():
                    file_path.unlink()
                    logger.info("Removed takeoff PDF file: %s", file_path)
            except Exception:
                logger.warning("Failed to remove takeoff PDF file: %s", doc.file_path)
        await self.repo.delete(uuid.UUID(doc_id))

    # ── Measurement CRUD ─────────────────────────────────────────────────

    async def _validate_document_id(
        self,
        document_id: str | None,
        project_id: uuid.UUID,
    ) -> None:
        """Validate a measurement's ``document_id`` (issue #238).

        Measurement identity must be ``project_id`` + a stable document
        UUID, never the PDF filename. Two same-named PDFs would otherwise
        share a measurement namespace. This is the server-side half of the
        fix (defence-in-depth); the frontend already sends the document UUID.

        ``document_id`` is a *polymorphic* reference - it can point at a
        takeoff-uploaded PDF (``oe_takeoff_document``) or a Project Files
        document opened for measuring (``oe_documents_document``) - so we
        keep the column as a plain ``String`` and validate here instead of
        adding a single hard FK that would reject half the valid ids.

        Rules:
        * ``None`` / empty -> allowed (legacy rows carry filenames, and a
          freshly dropped local file has no server UUID yet).
        * non-empty but not a UUID -> 422 (a filename slipped through).
        * a UUID that matches no document *in this project* (either table)
          -> 404, indistinguishable from "project not found" so a foreign
          document id can't be used as an existence oracle.
        """
        if not document_id:
            return

        try:
            doc_uuid = uuid.UUID(str(document_id))
        except (ValueError, AttributeError, TypeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "document_id must be a document UUID, not a filename. "
                    "Re-open the drawing from Project Files or the takeoff "
                    "filmstrip so the stable id is sent."
                ),
            ) from exc

        # First table: takeoff-uploaded PDFs. Reuse the existing repo.
        takeoff_doc = await self.repo.get_by_id(doc_uuid)
        if takeoff_doc is not None and takeoff_doc.project_id == project_id:
            return

        # Second table: a Project Files document opened for measuring. Query
        # the model directly via the session so the takeoff module doesn't
        # take a hard dependency on the documents service/repository.
        from app.modules.documents.models import Document  # noqa: PLC0415

        project_doc = await self.session.get(Document, doc_uuid)
        if project_doc is not None and project_doc.project_id == project_id:
            return

        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found in this project",
        )

    async def _stamp_drawing(self, measurement: TakeoffMeasurement) -> None:
        """Record the drawing number, title and revision the quantity is taken from."""
        from app.modules.boq.drawing_refs import resolve_provenance  # noqa: PLC0415

        cache: dict[tuple, Any] = self.__dict__.setdefault("_drawing_cache", {})
        key = (measurement.project_id, measurement.document_id, measurement.page)
        if key not in cache:
            cache[key] = await resolve_provenance(self.session, *key)
        prov = cache[key]
        for key, value in prov.as_columns().items():
            setattr(measurement, key, value)

    async def create_measurement(
        self,
        data: TakeoffMeasurementCreate,
        *,
        created_by: str = "",
    ) -> TakeoffMeasurement:
        """Create a single takeoff measurement.

        Audit B8 - server-side recompute of ``measurement_value`` from
        the raw geometry. See ``recompute_measurement_value`` for the
        threat model: prevents client-supplied measurement_value from
        diverging from the actual drawn shape.

        Issue #238 - ``document_id`` is validated as a stable document UUID
        belonging to this project (or left null) so measurement identity is
        never keyed on a PDF filename.
        """
        await self._validate_document_id(data.document_id, data.project_id)
        holes = scale_math.holes_from_metadata(data.metadata)
        # The document's calibration is authoritative: a client that sends no
        # ratio inherits the page's stored one, never a viewer default.
        ppu = data.scale_pixels_per_unit
        scale_source = data.scale_source
        if ppu is None:
            doc_ppu = await self._document_page_ppu(data.document_id, data.page)
            if doc_ppu is not None:
                ppu = doc_ppu
                scale_source = scale_source or "inherited"
        recomputed = recompute_measurement_value(
            measurement_type=data.type,
            points=data.points,
            scale_pixels_per_unit=ppu,
            count_value=data.count_value,
            client_value=data.measurement_value,
            holes=holes,
        )
        # B8 - derive the volume column server-side (area × depth) so the
        # client-sent value can't bypass the geometry recompute when it is
        # pushed into a BOQ quantity via ``_pick_takeoff_value``.
        recomputed_volume = recompute_volume_value(
            measurement_type=data.type,
            points=data.points,
            scale_pixels_per_unit=ppu,
            depth=data.depth,
            client_volume=data.volume,
            holes=holes,
            area_unit=data.measurement_unit,
            depth_unit=_depth_unit(data.metadata),
            base_area=recomputed,
        )
        measurement = TakeoffMeasurement(
            project_id=data.project_id,
            document_id=data.document_id,
            page=data.page,
            type=data.type,
            group_name=data.group_name,
            group_color=data.group_color,
            annotation=data.annotation,
            points=[p.model_dump() for p in data.points],
            measurement_value=recomputed,
            measurement_unit=data.measurement_unit,
            depth=data.depth,
            volume=recomputed_volume,
            perimeter=data.perimeter,
            count_value=data.count_value,
            scale_pixels_per_unit=ppu,
            scale_id=scale_math.scale_id(ppu),
            version=1,
            # Only the drawing surface knows whether the user calibrated this
            # page, picked a preset, or drew on a scale that was already set,
            # so the source is taken from the request rather than guessed. An
            # older client sends nothing and the row honestly reads NULL.
            scale_source=scale_source,
            linked_boq_position_id=data.linked_boq_position_id,
            # A deduction only makes sense for an area; never tag a distance /
            # count / annotation as a void so the rollup can't subtract a
            # length from an area.
            is_deduction=bool(data.is_deduction) and data.type == "area",
            metadata_=data.metadata,
            created_by=created_by,
        )
        if data.linked_boq_position_id:
            await self._check_new_link(data.linked_boq_position_id, measurement)
        await self._stamp_drawing(measurement)
        measurement = await self.measurement_repo.create(measurement)
        await self._resync_positions([data.linked_boq_position_id], only_followed=True)
        logger.info(
            "Measurement created: %s type=%s project=%s value=%s (client=%s)",
            measurement.id,
            data.type,
            data.project_id,
            recomputed,
            data.measurement_value,
        )
        self._publish_live(
            "takeoff.measurement.created",
            measurement_id=str(measurement.id),
            project_id=str(measurement.project_id),
            document_id=measurement.document_id,
        )
        return measurement

    async def get_measurement(self, measurement_id: uuid.UUID) -> TakeoffMeasurement:
        """Get a measurement by ID. Raises 404 if not found."""
        item = await self.measurement_repo.get_by_id(measurement_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Measurement not found",
            )
        return item

    async def list_measurements(
        self,
        project_id: uuid.UUID,
        *,
        document_id: str | None = None,
        page: int | None = None,
        group_name: str | None = None,
        measurement_type: str | None = None,
        offset: int = 0,
        limit: int = 200,
    ) -> list[TakeoffMeasurement]:
        """List measurements for a project with filters."""
        return await self.measurement_repo.list_for_project(
            project_id,
            document_id=document_id,
            page=page,
            group_name=group_name,
            measurement_type=measurement_type,
            offset=offset,
            limit=limit,
        )

    async def detect_scale_from_text(
        self,
        doc_id: str,
        *,
        page: int | None = None,
        human_ratio: float | None = None,
        vision_call: Any | None = None,
        vision_requested: bool = False,
        vision_skip_note: str | None = None,
    ) -> dict[str, Any]:
        """Detect an explicit drawing scale from a document's text layer.

        Tier-1, AI-free: scans the per-page ``text`` already extracted into
        ``TakeoffDocument.page_data`` for the explicit scale note the architect
        typed in the title block ("SCALE 1:100", '1/4" = 1\'-0"') via the pure
        :mod:`app.modules.takeoff.scale_detect` parser, and returns the best
        candidate plus the full ranked list. Nothing is persisted or applied -
        the user confirms the offered scale in the calibration dialog (CLAUDE.md
        rule 7).

        Returns ``{best, candidates, source}`` where ``best`` is ``None`` when
        the drawing carries no explicit scale note (an honest empty result, not
        a fabricated guess). A 404 is raised when the document does not exist;
        the caller has already gated tenant access (Audit B5).
        """
        from app.modules.takeoff import scale_detect as _scale_detect

        doc = await self.repo.get_by_id(uuid.UUID(doc_id))
        if doc is None:
            raise HTTPException(
                status_code=404, detail=translate("errors.takeoff_document_not_found", locale=get_locale())
            )

        best, ranked = _scale_detect.detect_best_scale(doc.page_data or [])
        decision, _page_ranked, _signals = _scale_detect.analyze_document(
            doc.page_data or [], page=page, human_ratio=human_ratio
        )
        vision: dict[str, Any] | None = None
        notes: list[str] = []
        # The vision model is the last, paid layer: an explicit user request for
        # one page, only when the cheaper signals did not settle it. A reading
        # is cached per page and file hash in ``doc.analysis`` so it is paid once.
        if vision_requested and page is not None and decision.decision != "apply":
            reading, extra, cached = await self._vision_scale(doc, doc_id, page, vision_call)
            if reading is not None:
                vision = dict(reading, cached=cached)
                decision, _page_ranked, _signals = _scale_detect.analyze_document(
                    doc.page_data or [], page=page, human_ratio=human_ratio, extra_signals=extra
                )
            elif vision_call is None:
                notes.append(vision_skip_note or "no_ai_provider")
            else:
                notes.append("ai_vision_unavailable")

        def _as_dict(c: _scale_detect.ScaleCandidate) -> dict[str, Any]:
            return {
                "ratio": c.ratio,
                "label": c.label,
                "confidence": c.confidence,
                "page": c.page,
                "evidence": c.evidence,
                "source": c.source,
                "detail": c.detail,
            }

        return {
            "best": _as_dict(best) if best is not None else None,
            "candidates": [_as_dict(c) for c in ranked],
            "source": "text_layer",
            "decision": dataclasses.asdict(decision),
            "vision": vision,
            "notes": notes,
        }

    async def _vision_scale(
        self, doc: Any, doc_id: str, page: int, call: Any | None
    ) -> tuple[dict[str, Any] | None, list[Any], bool]:
        """Cached or fresh vision reading of ``page`` as ``(reading, signals, cached)``."""
        import hashlib

        from app.core import pdf_reader
        from app.modules.takeoff import scale_vision

        path = _find_existing_takeoff_pdf(doc_id)
        if path is None:
            return None, [], False
        data = path.read_bytes()
        key = f"{page}:{hashlib.sha256(data).hexdigest()[:16]}"
        store = dict((doc.analysis or {}).get("scale_vision") or {})
        if key in store:
            reading = scale_vision.reading_from_dict(store[key])
            return store[key], scale_vision.signals_from_reading(reading, page), True
        if call is None:
            return None, [], False
        try:
            pdf = pdf_reader.open_pdf(data)
        except Exception:  # noqa: BLE001 - an unreadable file leaves the text decision as is
            return None, [], False
        try:
            if page > len(pdf):
                return None, [], False
            image = scale_vision.page_image_b64(pdf[page - 1])
        finally:
            pdf.close()
        reading, signals = await scale_vision.read_page_scale(image, call, page)
        if reading is None:
            return None, [], False
        as_dict = dataclasses.asdict(reading)
        store[key] = as_dict
        analysis = dict(doc.analysis or {})
        analysis["scale_vision"] = store
        await self.repo.update_fields(doc.id, analysis=analysis)
        doc.analysis = analysis
        return as_dict, signals, False

    async def _persist_proposals(
        self,
        doc: TakeoffDocument,
        page: int,
        candidates: list[dict[str, Any]],
        *,
        detector: str,
        scale_pixels_per_unit: float | None,
        user_id: str,
    ) -> list[dict[str, Any]]:
        """Store detector candidates as ``proposed`` rows and stamp their ids.

        The offline detectors used to hand candidates straight to the canvas
        and keep nothing, so a rejection was a local drop the server never
        learned about and a reload resurrected everything the estimator had
        already dismissed. Persisting them as ordinary measurement rows with
        ``review_status='proposed'`` turns CLAUDE.md rule 7 from a rendering
        behaviour into an auditable record, and it is what lets a colleague
        open the same sheet and see the same queue.

        The stored value is always re-derived here from geometry and scale.
        The detectors already compute it in-process, so this is not a trust
        boundary, but it keeps one function owning every billed number
        (Audit B8) instead of two that can drift apart.

        Returns the candidates with ``measurement_id`` added, so the caller's
        existing response shape keeps working and the canvas can address a
        proposal it wants to review.
        """
        if not candidates:
            return candidates

        rows: list[TakeoffMeasurement] = []
        for cand in candidates:
            m_type = str(cand.get("type") or "area")
            count_value = cand.get("count")
            points = cand.get("points") or []
            value = recompute_measurement_value(
                measurement_type=m_type,
                points=points,
                scale_pixels_per_unit=scale_pixels_per_unit,
                count_value=count_value,
                client_value=cand.get("value"),
            )
            rows.append(
                TakeoffMeasurement(
                    project_id=doc.project_id,
                    document_id=str(doc.id),
                    page=page,
                    type=m_type,
                    group_name=_PROPOSAL_GROUP_NAME,
                    group_color=_PROPOSAL_GROUP_COLOR,
                    points=points,
                    measurement_value=value,
                    count_value=count_value,
                    measurement_unit=_PROPOSAL_UNIT_BY_TYPE.get(m_type),
                    scale_pixels_per_unit=scale_pixels_per_unit,
                    # A detector measures at whatever scale the page already
                    # carries; it reads no scale of its own. NULL when the page
                    # had none, because then nothing was inherited either.
                    scale_source="inherited" if scale_pixels_per_unit else None,
                    source="ai_takeoff",
                    confidence=cand.get("confidence"),
                    review_status="proposed",
                    annotation=cand.get("annotation"),
                    metadata_={"detector": detector, "reason": cand.get("reason"), **(cand.get("metadata") or {})},
                    created_by=user_id,
                )
            )

        for row in rows:
            await self._stamp_drawing(row)
        stored = await self.measurement_repo.create_bulk(rows)
        return [{**cand, "measurement_id": str(row.id)} for cand, row in zip(candidates, stored, strict=True)]

    async def recognize_candidates(
        self,
        doc_id: str,
        page: int,
        scale_pixels_per_unit: float | None,
        *,
        user_id: str = "",
        persist: bool = True,
    ) -> dict[str, Any]:
        """Detect candidate measurements from a PDF page's vector layer.

        ``persist=False`` returns the candidates without storing proposal rows, for a caller
        that shows them as a preview and stores only what the person accepts.

        Offline, deterministic complement to ``analyze_document`` (which
        sends text to an LLM): reads the stored PDF off disk, harvests the
        page's vector drawings with :meth:`app.core.pdf_reader.PdfPage.drawings` and runs
        the pure :mod:`app.modules.takeoff.recognize` detectors.

        Candidates are persisted as ``review_status='proposed'`` rows before
        they are returned, so a rejection outlives the browser tab and a
        colleague opening the same sheet sees the same queue. They are
        proposals, never billed work: confirming one is a separate, explicit
        act by a human (CLAUDE.md rule 7), and the unreviewed-proposals
        validation rule blocks a bill push while any are still pending.

        Returns ``{candidates, page, source, notes}``. Honest failure modes:
        The PDF reader unimportable -> a 400 naming a broken install, since it
        is a base dependency and not an optional extra; no vector layer and no
        raster fallback (a scanned/raster PDF) -> an empty candidate set with
        ``notes='no_vector_layer'`` rather than fabricated geometry, with a
        pointer to the online ``analyze`` path.
        """
        from app.modules.takeoff import recognize as _recognize

        doc = await self.repo.get_by_id(uuid.UUID(doc_id))
        if doc is None:
            raise HTTPException(
                status_code=404, detail=translate("errors.takeoff_document_not_found", locale=get_locale())
            )
        validate_page_for_document(doc, page)

        # Read-only back-compat resolution: probe the active root and every
        # platform-owned data root (and the legacy ~/.openestimator path) so a
        # PDF written under a different data-dir resolution is still found,
        # before falling back to the persisted path.
        file_path = _find_existing_takeoff_pdf(doc_id)
        if file_path is None and doc.file_path:
            candidate = Path(doc.file_path)
            if candidate.exists():
                file_path = candidate
        if file_path is None:
            raise HTTPException(
                status_code=404,
                detail="The stored PDF for this document is no longer on disk. Re-upload it to recognize.",
            )

        try:
            from app.core import pdf_reader  # noqa: PLC0415 - lazy so a broken wheel degrades to a clear 400
        except ImportError as exc:
            # The bundle ships the PDF reader, and "reinstall openconstructionerp"
            # is a pip command a frozen reader cannot run. Same reading, routed.
            #
            # Only the reinstall goes inside the call. ``repair_hint`` replaces
            # the whole of its argument on a frozen build, so the fallback would
            # have been swallowed there - and the desktop reader, the one who
            # cannot run pip, is precisely the one for whom online analysis is
            # the remedy that still works. It is offered to both.
            from app.core.self_upgrade import repair_hint  # noqa: PLC0415

            raise HTTPException(
                status_code=400,
                detail=(
                    "Vector recognition could not load its PDF reader (pypdfium2). It ships with "
                    "the platform, so this usually means a broken install. "
                    + repair_hint("Reinstall openconstructionerp.")
                    + " Or use the online AI analysis instead."
                ),
            ) from exc

        # Render DPI for the raster fallback. The raster detector's morphology
        # kernel is tuned in absolute pixels for ~150 DPI, so keep this in sync
        # with app.modules.takeoff.raster_recognize.
        raster_dpi = 150
        raster_payload: tuple[bytes, int, int, int] | None = None
        page_w_pt = page_h_pt = 0.0
        try:
            content = file_path.read_bytes()
            pdf = pdf_reader.open_pdf(content)
            try:
                pg = pdf[page - 1]
                drawings = pg.drawings(displayed=True)
                words = pg.words(displayed=True) if drawings else []
                page_w_pt = float(pg.rect.width)
                page_h_pt = float(pg.rect.height)
                # No vector layer => scanned/raster page. Rasterise it so the
                # OpenCV-based detector can still find rooms and walls.
                if not drawings:
                    try:
                        pix = pg.render(dpi=raster_dpi)
                        raster_payload = (pix.samples, pix.height, pix.width, pix.n)
                    except Exception:
                        logger.exception("takeoff.recognize raster render failed for doc %s page %s", doc_id, page)
                        raster_payload = None
            finally:
                pdf.close()
        except HTTPException:
            raise
        except Exception:
            logger.exception("takeoff.recognize failed to read page for doc %s page %s", doc_id, page)
            raise HTTPException(
                status_code=422,
                detail="Could not read this page. The PDF may be corrupt or password-protected.",
            ) from None

        # Vector layer present -> deterministic vector detector.
        if drawings:
            candidates = _recognize.recognize_candidates(drawings, scale_pixels_per_unit, words=words)
            if persist:
                candidates = await self._persist_proposals(
                    doc,
                    page,
                    candidates,
                    detector="vector_recognize",
                    scale_pixels_per_unit=scale_pixels_per_unit,
                    user_id=user_id,
                )
            return {
                "candidates": candidates,
                "page": page,
                "source": "vector_recognize",
                "notes": None if candidates else "no_features",
            }

        # Scanned / raster page -> OpenCV room + wall detection. OpenCV and
        # numpy are base dependencies, so this runs in every default install;
        # only the OCR engine sits behind the optional 'cv' extra.
        if raster_payload is not None:
            try:
                import numpy as np  # noqa: PLC0415 - base dep; lazy so a broken wheel degrades instead of failing at import

                from app.modules.takeoff import raster_recognize as _raster  # noqa: PLC0415

                samples, height, width, channels = raster_payload
                arr = np.frombuffer(samples, dtype=np.uint8).reshape(height, width, channels)
                # The render is RGB; OpenCV wants contiguous BGR.
                if channels >= 3:
                    image_bgr = np.ascontiguousarray(arr[:, :, 2::-1])
                else:
                    image_bgr = arr.reshape(height, width)
                candidates = _raster.recognize_raster(image_bgr, page_w_pt, page_h_pt, scale_pixels_per_unit)
                if persist:
                    candidates = await self._persist_proposals(
                        doc,
                        page,
                        candidates,
                        detector="raster_recognize",
                        scale_pixels_per_unit=scale_pixels_per_unit,
                        user_id=user_id,
                    )
                return {
                    "candidates": candidates,
                    "page": page,
                    "source": "raster_recognize",
                    "notes": None if candidates else "raster_no_features",
                }
            except ImportError:
                # OpenCV / numpy ship with the platform, so an ImportError here
                # means a broken install rather than a missing extra. Degrade
                # honestly instead of pretending nothing was found.
                return {
                    "candidates": [],
                    "page": page,
                    "source": "raster_recognize",
                    "notes": "raster_cv_unavailable",
                }
            except Exception:
                logger.exception("takeoff.recognize raster detection failed for doc %s page %s", doc_id, page)

        return {
            "candidates": [],
            "page": page,
            "source": "vector_recognize",
            "notes": "no_vector_layer",
        }

    async def find_similar_symbols(
        self,
        doc_id: str,
        page: int,
        seed_x: float,
        seed_y: float,
        *,
        user_id: str = "",
        all_pages: bool = False,
    ) -> dict[str, Any]:
        """Find every symbol on a page matching the one under ``(seed_x, seed_y)``.

        With ``all_pages`` the clicked symbol's signature is matched on every
        other page too, inside a time budget; each page with hits gets its own
        proposal and ``truncated`` says when the budget ran out.

        Seeded "count by example": the user clicks one symbol on the vector PDF
        page and this returns the centroids of all near-identical symbols so
        they can confirm them as a single count measurement. Vector-only. A
        scanned/raster page (no vector layer) returns an empty hit set with
        ``note='no_vector_layer'`` rather than fabricated geometry.

        The hits land as one ``proposed`` count row carrying every centroid,
        which mirrors how the vision path stores a symbol class and keeps the
        seeded search in the same review queue as every other proposal. The
        row is a proposal, not billed work (CLAUDE.md rule 7).
        """
        from app.modules.takeoff import recognize as _recognize

        doc = await self.repo.get_by_id(uuid.UUID(doc_id))
        if doc is None:
            raise HTTPException(
                status_code=404, detail=translate("errors.takeoff_document_not_found", locale=get_locale())
            )
        validate_page_for_document(doc, page)

        # Same read-only back-compat resolution as recognize_candidates.
        file_path = _find_existing_takeoff_pdf(doc_id)
        if file_path is None and doc.file_path:
            candidate = Path(doc.file_path)
            if candidate.exists():
                file_path = candidate
        if file_path is None:
            raise HTTPException(
                status_code=404,
                detail=translate("errors.takeoff_pdf_missing_reupload", locale=get_locale()),
            )

        try:
            from app.core import pdf_reader  # noqa: PLC0415 - lazy so a broken wheel degrades to a clear 400
        except ImportError as exc:
            from app.core.self_upgrade import repair_hint  # noqa: PLC0415

            raise HTTPException(
                status_code=400,
                detail=(
                    "Symbol search could not load its PDF reader (pypdfium2). It ships with "
                    "the platform, so this usually means a broken install. "
                    + repair_hint("Reinstall openconstructionerp.")
                ),
            ) from exc

        try:
            content = file_path.read_bytes()
            pdf = pdf_reader.open_pdf(content)
            try:
                pg = pdf[page - 1]
                drawings = pg.drawings(displayed=True)
            finally:
                pdf.close()
        except HTTPException:
            raise
        except Exception:
            logger.exception("takeoff.similar_symbols failed to read page for doc %s page %s", doc_id, page)
            raise HTTPException(
                status_code=422,
                detail="Could not read this page. The PDF may be corrupt or password-protected.",
            ) from None

        result = _recognize.find_similar_symbols(drawings, seed_x, seed_y)
        result["page"] = page
        seed = result.pop("seed", None)
        result["other_pages"] = []
        result["truncated"] = False

        hits = result.get("hits") or []
        if hits:
            # One row for the whole set, not one per hit: the estimator is
            # counting a symbol type, and the confidence that matters is the
            # weakest match in the group rather than the average, which would
            # hide a doubtful hit behind a pile of certain ones.
            stored = await self._persist_proposals(
                doc,
                page,
                [
                    {
                        "type": "count",
                        "points": [{"x": h["x"], "y": h["y"]} for h in hits],
                        "value": float(len(hits)),
                        "count": len(hits),
                        "confidence": round(min(float(h["confidence"]) for h in hits), 2),
                        "reason": f"{len(hits)} symbols matching the one clicked",
                    }
                ],
                detector="similar_symbols",
                scale_pixels_per_unit=None,
                user_id=user_id,
            )
            result["measurement_id"] = stored[0]["measurement_id"]

        if all_pages and seed:
            others, truncated = await asyncio.to_thread(
                _match_seed_on_other_pages, file_path, page, seed, _SYMBOL_SEARCH_BUDGET_S
            )
            result["truncated"] = truncated
            for other_page, other_hits in others:
                stored = await self._persist_proposals(
                    doc,
                    other_page,
                    [
                        {
                            "type": "count",
                            "points": [{"x": h["x"], "y": h["y"]} for h in other_hits],
                            "value": float(len(other_hits)),
                            "count": len(other_hits),
                            "confidence": round(min(float(h["confidence"]) for h in other_hits), 2),
                            "reason": f"{len(other_hits)} symbols matching the one clicked on page {page}",
                        }
                    ],
                    detector="similar_symbols",
                    scale_pixels_per_unit=None,
                    user_id=user_id,
                )
                result["other_pages"].append(
                    {"page": other_page, "count": len(other_hits), "measurement_id": stored[0]["measurement_id"]}
                )
        return result

    async def count_text_tags(
        self,
        doc_id: str,
        *,
        pattern: str | None,
        regex: bool,
        pages: list[int] | None,
        schedule_page: int | None,
        schedule_rows: list[list[Any]] | None,
        persist: bool,
        user_id: str = "",
    ) -> dict[str, Any]:
        """Count text tags on the drawing, read a schedule and reconcile them.

        With no pattern and a schedule, the schedule's own codes are counted,
        which is what an estimator checking a planting or fixture schedule
        wants. The schedule table's words are never counted as drawing tags.
        With ``persist`` each tag lands as one ``proposed`` count row per page
        annotated with the tag, so confirming it and sending it to a bill use
        the ordinary review and create-BOQ-position paths (CLAUDE.md rule 7).
        """
        from app.modules.takeoff import tag_counts as _tags  # noqa: PLC0415

        doc = await self.repo.get_by_id(uuid.UUID(doc_id))
        if doc is None:
            raise HTTPException(
                status_code=404, detail=translate("errors.takeoff_document_not_found", locale=get_locale())
            )
        if schedule_page is not None:
            validate_page_for_document(doc, schedule_page)
        for p in pages or []:
            validate_page_for_document(doc, p)
        file_path = self._stored_pdf_path(doc_id, doc)

        try:
            page_words, truncated = await asyncio.to_thread(_read_page_words, file_path, pages, _TAG_SEARCH_BUDGET_S)
        except Exception:
            logger.exception("takeoff.tag_counts failed to read doc %s", doc_id)
            raise HTTPException(
                status_code=422,
                detail=translate("errors.takeoff_pdf_unreadable", locale=get_locale()),
            ) from None

        schedule = _tags.Schedule(rows=[])
        exclude: dict[int, tuple[float, float, float, float]] = {}
        if schedule_rows:
            schedule = _tags.parse_schedule_rows(schedule_rows)
        elif schedule_page is not None:
            words = dict(page_words).get(schedule_page)
            if words is None:
                words_list, _ = await asyncio.to_thread(_read_page_words, file_path, [schedule_page], None)
                words = words_list[0][1] if words_list else []
            schedule = _tags.parse_schedule_words(words)
            if schedule.bbox:
                exclude[schedule_page] = schedule.bbox

        query = pattern
        use_regex = regex
        if not (pattern or "").strip() and schedule.rows:
            codes = sorted({r.code for r in schedule.rows}, key=len, reverse=True)
            query = r"(?<![\w-])(?:" + "|".join(re.escape(c) for c in codes) + r")(?![\w-])"
            use_regex = True
        try:
            compiled = _tags.compile_tag_pattern(query, regex=use_regex)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid tag pattern ({exc})") from None
        counts = _tags.count_text_tags(page_words, compiled, exclude_boxes=exclude)

        result: dict[str, Any] = {
            "tags": [{"tag": c.tag, "count": c.count, "positions": c.positions, "measurement_ids": []} for c in counts],
            "total": sum(c.count for c in counts),
            "pages_searched": [p for p, _ in page_words],
            "truncated": truncated,
            "schedule": [
                {
                    "code": r.code,
                    "quantity": None if r.quantity is None else str(r.quantity),
                    "description": r.description,
                }
                for r in schedule.rows
            ],
            "reconciliation": _tags.reconcile(counts, schedule) if schedule.rows else [],
        }

        if persist and counts:
            descriptions = {r.code: r.description for r in schedule.rows}
            for entry, c in zip(result["tags"], counts, strict=True):
                by_page: dict[int, list[dict[str, float | int]]] = {}
                for pos in c.positions:
                    by_page.setdefault(int(pos["page"]), []).append(pos)
                for pg_no, positions in sorted(by_page.items()):
                    label = f"{c.tag} {descriptions.get(c.tag, '')}".strip()
                    stored = await self._persist_proposals(
                        doc,
                        pg_no,
                        [
                            {
                                "type": "count",
                                "points": [{"x": p["x"], "y": p["y"]} for p in positions],
                                "value": float(len(positions)),
                                "count": len(positions),
                                "confidence": 0.9,
                                "reason": f"{len(positions)} text tags {c.tag}",
                                "annotation": label[:500],
                                "metadata": {"tag": c.tag},
                            }
                        ],
                        detector="text_tags",
                        scale_pixels_per_unit=None,
                        user_id=user_id,
                    )
                    entry["measurement_ids"].append(stored[0]["measurement_id"])
        return result

    def _stored_pdf_path(self, doc_id: str, doc: TakeoffDocument) -> Path:
        file_path = _find_existing_takeoff_pdf(doc_id)
        if file_path is None and doc.file_path:
            candidate = Path(doc.file_path)
            if candidate.exists():
                file_path = candidate
        if file_path is None:
            raise HTTPException(
                status_code=404,
                detail=translate("errors.takeoff_pdf_missing_reupload", locale=get_locale()),
            )
        return file_path

    async def list_document_proposals(
        self,
        doc_id: str,
        *,
        page: int | None = None,
        review_status: str = "proposed",
    ) -> dict[str, Any]:
        """Return the review queue for one document, with its progress counts.

        One queue for every proposal path. The counts come from a grouped
        query rather than from the returned rows, so "12 of 34 reviewed" stays
        correct when the caller scopes the list to a single page.
        """
        doc = await self.repo.get_by_id(uuid.UUID(doc_id))
        if doc is None:
            raise HTTPException(
                status_code=404, detail=translate("errors.takeoff_document_not_found", locale=get_locale())
            )

        proposals = await self.measurement_repo.list_proposals_for_document(
            str(doc.id), page=page, review_status=review_status
        )
        counts = await self.measurement_repo.count_by_review_status(str(doc.id))
        proposed = counts.get("proposed", 0)
        confirmed = counts.get("confirmed", 0)
        rejected = counts.get("rejected", 0)
        return {
            "proposals": proposals,
            "page": page,
            "proposed_count": proposed,
            "confirmed_count": confirmed,
            "rejected_count": rejected,
            "reviewed_count": confirmed + rejected,
            "total_count": proposed + confirmed + rejected,
        }

    async def review_measurement(
        self,
        measurement_id: uuid.UUID,
        *,
        action: str,
        points: list[Any] | None = None,
        note: str | None = None,
        user_id: str = "",
    ) -> TakeoffMeasurement:
        """Accept or reject one proposal, keeping the row either way.

        A rejection is kept rather than deleted. That is the whole point of
        the queue: the record of what a human turned down is what makes the
        detector auditable, and it is what a later suppression pass needs in
        order to stop offering the same wrong thing twice.

        Corrected geometry may ride along with an accept. The value is always
        re-derived from those points server side (Audit B8), so an edit cannot
        be used to talk the server into a number the geometry does not support.
        """
        if action not in {"accept", "reject"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="action must be 'accept' or 'reject'",
            )

        item = await self.measurement_repo.get_by_id(measurement_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Measurement not found")
        if item.review_status != "proposed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"This measurement was already reviewed ({item.review_status}). "
                    "Reload the queue to see the current state."
                ),
            )

        meta = dict(item.metadata_ or {})
        meta["reviewed_by"] = user_id
        meta["reviewed_at"] = datetime.now(UTC).isoformat()
        if note:
            meta["review_note"] = note

        fields: dict[str, Any] = {
            "review_status": "confirmed" if action == "accept" else "rejected",
        }
        if action == "accept" and points:
            meta["geometry_edited"] = True
            fields["points"] = points
            fields["measurement_value"] = recompute_measurement_value(
                measurement_type=item.type,
                points=points,
                scale_pixels_per_unit=item.scale_pixels_per_unit,
                count_value=item.count_value,
                client_value=item.measurement_value,
            )
        # The mapped attribute name, not the DB column name: bare ``metadata``
        # resolves to SQLAlchemy's own MetaData on the declarative class and
        # blows up inside the update compiler rather than writing the column.
        fields["metadata_"] = meta
        fields["version"] = int(item.version or 1) + 1

        await self.measurement_repo.update_fields(measurement_id, **fields)
        if action == "reject":
            await self._resync_positions([item.linked_boq_position_id])
        updated = await self.measurement_repo.get_by_id(measurement_id)
        if updated is None:  # pragma: no cover - the row was just written
            raise HTTPException(status_code=404, detail="Measurement not found")
        self._publish_live(
            "takeoff.measurement.updated",
            measurement_id=str(measurement_id),
            project_id=str(updated.project_id),
            document_id=updated.document_id,
            version=int(updated.version or 1),
        )
        return updated

    async def update_measurement(
        self,
        measurement_id: uuid.UUID,
        data: TakeoffMeasurementUpdate,
        *,
        existing: TakeoffMeasurement | None = None,
    ) -> TakeoffMeasurement:
        """Update measurement fields.

        Audit B8 - recompute ``measurement_value`` whenever any input
        that feeds into the calculation changes (points, scale, type,
        count_value). We merge "current row state" with "patch fields"
        before calling the recompute so partial updates work correctly
        (e.g. caller bumps just ``scale_pixels_per_unit`` without
        re-sending the whole points array).

        Round-6 audit (2026-05-22) - the router has already loaded the
        row for the IDOR check via ``verify_project_access``. Re-fetching
        here doubles the query count on every PATCH and shows up as a
        sustained 2× SELECT load when a user is bulk-editing measurements
        on a large takeoff. Accept the pre-fetched row via ``existing``
        and skip the redundant lookup. The legacy id-only path stays
        available for any caller (CLI scripts, tests) that doesn't have
        the row handy.
        """
        if existing is None:
            item = await self.get_measurement(measurement_id)
        else:
            item = existing

        fields = data.model_dump(exclude_unset=True)
        # Optimistic lock: a stale version means someone else changed the row
        # since the caller read it; the caller decides which value to keep.
        expected_version = fields.pop("version", None)
        if expected_version is not None and int(expected_version) != int(item.version or 1):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "takeoff.measurement_version_conflict",
                    "current_version": int(item.version or 1),
                    "current_value": float(item.measurement_value) if item.measurement_value is not None else None,
                },
            )
        # Issue #238 - if the patch reassigns document_id, validate the new id
        # is a stable document UUID in this measurement's project (or null).
        # The project is the row's own project_id, not a client-supplied one,
        # so a PATCH can't repoint a measurement at a foreign tenant's doc.
        if "document_id" in fields:
            await self._validate_document_id(fields["document_id"], item.project_id)
        if "metadata" in fields:
            # MERGE incoming metadata over the stored value rather than
            # replacing the whole JSON column. A blind overwrite drops
            # server-stamped keys (ai_takeoff_run_id, verdict, compare_key)
            # that the client never echoes back. Mirrors the metadata-merge
            # pattern used elsewhere (e.g. boq add_custom_column):
            # new = {**existing, **incoming}. ``update_fields`` persists this
            # fresh dict via an explicit UPDATE ... VALUES, so no in-place
            # ORM mutation / flag_modified is needed here.
            incoming_meta = fields.pop("metadata") or {}
            existing_meta = item.metadata_ if isinstance(item.metadata_, dict) else {}
            fields["metadata_"] = {**existing_meta, **incoming_meta}
        if "points" in fields and fields["points"] is not None:
            fields["points"] = [p.model_dump() for p in data.points]  # type: ignore[union-attr]

        # A deduction (opening / void) only makes sense for an area. If the
        # patch tries to flag a non-area measurement as a deduction, drop the
        # flag so the rollup can't subtract a length / count from an area.
        # The effective type is the patched type when present, else current.
        if "is_deduction" in fields and fields["is_deduction"]:
            effective_type_for_deduction = fields.get("type") if "type" in fields else item.type
            if effective_type_for_deduction != "area":
                fields["is_deduction"] = False

        clear_stale_scale_source(fields)

        # Recompute measurement_value if any geometry-relevant field
        # is touched. We need the *effective post-update* state, so
        # we merge patch over current.
        geometry_touched = bool({"points", "type", "depth", "page", "document_id"} & fields.keys()) or (
            "metadata_" in fields and "holes" in (data.metadata or {})
        )
        if geometry_touched and "scale_pixels_per_unit" not in fields:
            # Page calibration lives on the document; a stale row stamp must not outvote it.
            doc_ppu = await self._document_page_ppu(
                fields.get("document_id", item.document_id), fields.get("page", item.page)
            )
            if doc_ppu is not None and doc_ppu != item.scale_pixels_per_unit:
                fields["scale_pixels_per_unit"] = doc_ppu
                fields["scale_source"] = "inherited"
        effective_meta = fields.get("metadata_", item.metadata_)
        effective_holes = scale_math.holes_from_metadata(effective_meta)
        recompute_triggers = {
            "points",
            "scale_pixels_per_unit",
            "type",
            "count_value",
            "measurement_value",
            "metadata_",
        }
        if recompute_triggers & fields.keys():
            effective_type = fields.get("type") if "type" in fields else item.type
            effective_points = fields.get("points") if "points" in fields else (item.points or [])
            effective_scale = (
                fields.get("scale_pixels_per_unit") if "scale_pixels_per_unit" in fields else item.scale_pixels_per_unit
            )
            effective_count = fields.get("count_value") if "count_value" in fields else item.count_value
            client_value = fields.get("measurement_value", item.measurement_value)
            recomputed = recompute_measurement_value(
                measurement_type=effective_type,
                points=effective_points,
                scale_pixels_per_unit=effective_scale,
                count_value=effective_count,
                client_value=client_value,
                holes=effective_holes,
            )
            fields["measurement_value"] = recomputed

        # Recompute the ``perimeter`` column server-side on any geometry
        # change (issue #194 - in-canvas reshape). A reshape that changes
        # the vertices must not leave a stale perimeter on the row, and the
        # client perimeter cannot be trusted any more than the area can be.
        # Polyline length / closed-polygon perimeter are both reconstructed
        # from points x scale, mirroring the create-time derivation.
        perimeter_triggers = {"points", "scale_pixels_per_unit", "type"}
        if perimeter_triggers & fields.keys():
            effective_type = (fields.get("type") if "type" in fields else item.type) or ""
            effective_points = fields.get("points") if "points" in fields else (item.points or [])
            effective_scale = (
                fields.get("scale_pixels_per_unit") if "scale_pixels_per_unit" in fields else item.scale_pixels_per_unit
            )
            mtype = effective_type.strip().lower()
            xy = _points_to_xy(effective_points or [])
            scale_ppu = effective_scale or 0.0
            if scale_ppu > 0 and len(xy) >= 2:
                if mtype in {"area", "volume", "cloud"}:
                    # Closed boundary: include the wrap edge back to the start.
                    fields["perimeter"] = _polyline_length([*xy, xy[0]]) / scale_ppu
                elif mtype in {"distance", "polyline"}:
                    fields["perimeter"] = _polyline_length(xy) / scale_ppu

        # B8 - recompute the volume column (area × depth) server-side
        # whenever any input that feeds it is touched, so a PATCH cannot be
        # used to slip an arbitrary client volume into a BOQ quantity. This
        # runs independently of the measurement_value block above because a
        # ``depth``/``volume`` patch alone must still re-derive the volume.
        volume_triggers = {
            "points",
            "scale_pixels_per_unit",
            "type",
            "depth",
            "volume",
            "metadata_",
            "measurement_unit",
            "measurement_value",
        }
        if volume_triggers & fields.keys():
            effective_type = fields.get("type") if "type" in fields else item.type
            effective_points = fields.get("points") if "points" in fields else (item.points or [])
            effective_scale = (
                fields.get("scale_pixels_per_unit") if "scale_pixels_per_unit" in fields else item.scale_pixels_per_unit
            )
            # A client sending ``depth: null`` would otherwise null the
            # effective depth, force ``recompute_volume_value`` into its
            # client-trust fallback, and slip an arbitrary ``volume`` into a
            # BOQ quantity. Treat a ``None`` depth as "not provided" and fall
            # back to the stored value so server volume validation still runs.
            effective_depth = fields.get("depth") if fields.get("depth") is not None else item.depth
            if (effective_type or "").strip().lower() == "area" and "depth" in fields:
                # An area has no client volume to trust, so a cleared depth clears its volume.
                effective_depth = fields["depth"]
            client_volume = fields.get("volume", item.volume)
            effective_meta = fields.get("metadata_") if "metadata_" in fields else item.metadata_
            fields["volume"] = recompute_volume_value(
                measurement_type=effective_type,
                points=effective_points,
                scale_pixels_per_unit=effective_scale,
                depth=effective_depth,
                client_volume=client_volume,
                holes=effective_holes,
                area_unit=fields.get("measurement_unit", item.measurement_unit),
                depth_unit=_depth_unit(effective_meta),
                base_area=fields.get("measurement_value", item.measurement_value),
            )

        if "scale_pixels_per_unit" in fields:
            fields["scale_id"] = scale_math.scale_id(fields["scale_pixels_per_unit"])

        if "document_id" in fields or "page" in fields:
            # A measurement moved to another sheet takes that sheet's drawing with it.
            probe = TakeoffMeasurement(
                project_id=item.project_id,
                document_id=fields.get("document_id", item.document_id),
                page=fields.get("page", item.page),
            )
            await self._stamp_drawing(probe)
            fields.update(
                {
                    k: getattr(probe, k)
                    for k in (
                        "drawing_document_id",
                        "drawing_sheet_id",
                        "drawing_number",
                        "drawing_title",
                        "drawing_revision",
                    )
                }
            )

        if not fields:
            return item

        previous_link = item.linked_boq_position_id
        new_link = fields.get("linked_boq_position_id", previous_link) or None
        if new_link and new_link != previous_link:
            # Judged on the row as this patch leaves it. An unchanged link is echoed by every autosave.
            state = {c.key: getattr(item, c.key) for c in TakeoffMeasurement.__mapper__.column_attrs}
            await self._check_new_link(new_link, SimpleNamespace(**{**state, **fields}))

        fields["version"] = int(item.version or 1) + 1
        await self.measurement_repo.update_fields(measurement_id, **fields)
        if previous_link and new_link != previous_link:
            await self._resync_positions([previous_link])
        await self.session.refresh(item)

        logger.info("Measurement updated: %s (fields=%s)", measurement_id, list(fields.keys()))
        # One event feeds both the linked BOQ position (boq.measurement_events, a no-op for an
        # unlinked row) and the live-sync bridge; version is the R11 row version.
        self._publish_live(
            "takeoff.measurement.updated",
            measurement_id=str(measurement_id),
            project_id=str(item.project_id),
            document_id=item.document_id,
            version=int(item.version or 1),
        )
        return item

    async def delete_measurement(
        self,
        measurement_id: uuid.UUID,
        *,
        existing: TakeoffMeasurement | None = None,
    ) -> None:
        """Delete a measurement.

        Round-6 audit (2026-05-22) - accept a pre-fetched row from the
        router's IDOR check to avoid the duplicate ``get_by_id`` query.
        """
        row = existing if existing is not None else await self.get_measurement(measurement_id)  # 404 if missing
        project_id, document_id, linked = str(row.project_id), row.document_id, row.linked_boq_position_id
        await self.measurement_repo.delete(measurement_id)
        await self._resync_positions([linked])
        logger.info("Measurement deleted: %s", measurement_id)
        self._publish_live(
            "takeoff.measurement.deleted",
            measurement_id=str(measurement_id),
            project_id=project_id,
            document_id=document_id,
        )

    async def bulk_create_measurements(
        self,
        items: list[TakeoffMeasurementCreate],
        *,
        created_by: str = "",
    ) -> list[TakeoffMeasurement]:
        """Bulk create measurements (e.g. importing from localStorage).

        Audit B8 - recompute ``measurement_value`` for every row so
        the localStorage→server import path can't be used to bypass
        the per-row create guard.

        Issue #238 - validate each distinct ``(project_id, document_id)``
        pair once (a bulk import is usually one document, so this is a single
        check) so the localStorage import can't smuggle in a filename-keyed
        or foreign-project document id.
        """
        seen_pairs: set[tuple[uuid.UUID, str | None]] = set()
        for data in items:
            pair = (data.project_id, data.document_id)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            await self._validate_document_id(data.document_id, data.project_id)

        measurements: list[TakeoffMeasurement] = []
        for data in items:
            # Same rule as the single create: the page calibration stored on the
            # document is used when the client states no ratio of its own.
            ppu = data.scale_pixels_per_unit
            scale_source = data.scale_source
            if ppu is None:
                doc_ppu = await self._document_page_ppu(data.document_id, data.page)
                if doc_ppu is not None:
                    ppu = doc_ppu
                    scale_source = scale_source or "inherited"
            holes = scale_math.holes_from_metadata(data.metadata)
            measurements.append(
                TakeoffMeasurement(
                    project_id=data.project_id,
                    document_id=data.document_id,
                    page=data.page,
                    type=data.type,
                    group_name=data.group_name,
                    group_color=data.group_color,
                    annotation=data.annotation,
                    points=[p.model_dump() for p in data.points],
                    measurement_value=recompute_measurement_value(
                        measurement_type=data.type,
                        points=data.points,
                        scale_pixels_per_unit=ppu,
                        count_value=data.count_value,
                        client_value=data.measurement_value,
                        holes=holes,
                    ),
                    measurement_unit=data.measurement_unit,
                    depth=data.depth,
                    # B8 - recompute the volume column server-side so the
                    # localStorage→server import can't bypass the geometry check.
                    volume=recompute_volume_value(
                        measurement_type=data.type,
                        points=data.points,
                        scale_pixels_per_unit=ppu,
                        depth=data.depth,
                        client_volume=data.volume,
                        holes=holes,
                        area_unit=data.measurement_unit,
                        depth_unit=_depth_unit(data.metadata),
                        base_area=data.measurement_value,
                    ),
                    perimeter=data.perimeter,
                    count_value=data.count_value,
                    scale_pixels_per_unit=ppu,
                    scale_id=scale_math.scale_id(ppu),
                    version=1,
                    # Same rule as the single create: the source travels with the
                    # ratio from the surface that knows it.
                    scale_source=scale_source,
                    linked_boq_position_id=data.linked_boq_position_id,
                    is_deduction=bool(data.is_deduction) and data.type == "area",
                    metadata_=data.metadata,
                    created_by=created_by,
                )
            )
        for measurement in measurements:
            if measurement.linked_boq_position_id:
                await self._check_new_link(measurement.linked_boq_position_id, measurement)
        for measurement in measurements:
            await self._stamp_drawing(measurement)
        result = await self.measurement_repo.create_bulk(measurements)
        await self._resync_positions([data.linked_boq_position_id for data in items], only_followed=True)
        logger.info("Bulk created %d measurements (server-side recomputed)", len(result))
        for doc_id in {m.document_id for m in result if m.document_id}:
            self._publish_live(
                "takeoff.measurement.bulk_created",
                measurement_ids=[str(m.id) for m in result if m.document_id == doc_id],
                project_id=str(result[0].project_id),
                document_id=doc_id,
            )
        return result

    async def get_measurement_summary(self, project_id: uuid.UUID) -> dict[str, Any]:
        """Get aggregated stats for a project's measurements."""
        items = await self.measurement_repo.all_for_project(project_id)

        by_type: dict[str, int] = {}
        by_group: dict[str, int] = {}
        by_page: dict[int, int] = {}

        for item in items:
            by_type[item.type] = by_type.get(item.type, 0) + 1
            by_group[item.group_name] = by_group.get(item.group_name, 0) + 1
            by_page[item.page] = by_page.get(item.page, 0) + 1

        return {
            "total_measurements": len(items),
            "by_type": by_type,
            "by_group": by_group,
            "by_page": by_page,
        }

    async def export_measurements(
        self,
        project_id: uuid.UUID,
        *,
        fmt: str = "csv",
    ) -> list[dict[str, Any]]:
        """Export measurements for a project as a list of dicts.

        The caller (router) is responsible for converting to the requested
        format (CSV, JSON, etc.).
        """
        items = await self.measurement_repo.all_for_project(project_id)
        rows: list[dict[str, Any]] = []
        for m in items:
            rows.append(
                {
                    "id": str(m.id),
                    "project_id": str(m.project_id),
                    "document_id": m.document_id or "",
                    "page": m.page,
                    "type": m.type,
                    "group_name": m.group_name,
                    # group_color is NULL for an uncoloured measurement (#378);
                    # export a blank cell rather than a bare "None" string.
                    "group_color": m.group_color or "",
                    "annotation": m.annotation or "",
                    "measurement_value": m.measurement_value,
                    "measurement_unit": m.measurement_unit,
                    "depth": m.depth,
                    "volume": m.volume,
                    "perimeter": m.perimeter,
                    "count_value": m.count_value,
                    "scale_pixels_per_unit": m.scale_pixels_per_unit,
                    "linked_boq_position_id": m.linked_boq_position_id or "",
                    "is_deduction": bool(m.is_deduction),
                    # The drawn geometry and where the number came from: without them
                    # a spreadsheet cannot be traced back to the sheet it was measured on.
                    "points": _points_for_export(m.points, fmt),
                    "scale_source": m.scale_source or "",
                    "drawing_number": m.drawing_number or "",
                    "drawing_title": m.drawing_title or "",
                    "drawing_revision": m.drawing_revision or "",
                    "source": m.source or "",
                    "confidence": m.confidence if m.confidence is not None else "",
                    "review_status": m.review_status or "",
                    "created_by": m.created_by,
                    "created_at": m.created_at.isoformat() if m.created_at else "",
                }
            )
        return rows

    async def link_measurement_to_boq(
        self,
        measurement_id: uuid.UUID,
        boq_position_id: str,
        *,
        existing: TakeoffMeasurement | None = None,
        push_quantity: bool = False,
    ) -> TakeoffMeasurement:
        """Link a measurement to a BOQ position.

        Round-6 audit (2026-05-22) - accept a pre-fetched row from the
        router's IDOR check to avoid the duplicate ``get_by_id`` query.

        Estimation-cluster wave (2026-05-28) - opt-in ``push_quantity``.
        When true, the measurement's reported quantity is restated in the
        target BOQ position's unit, written to its ``quantity`` and the
        position total is recomputed; units that measure different things
        raise 422 and nothing is linked, with or without ``push_quantity``. A
        measurement with no usable value leaves the quantity untouched.
        """
        item = existing if existing is not None else await self.get_measurement(measurement_id)
        # IDOR guard: the target BOQ position must live in the SAME project as
        # the measurement. The router only verified access to the measurement's
        # project, so without this a caller could link to - and, with
        # push_quantity, overwrite the quantity of - a position in a project
        # they cannot access.
        boq = await self._assert_position_in_project(boq_position_id, item.project_id)
        self._assert_confirmed_for_link(item)
        if push_quantity:
            # A locked bill refuses every position write (BOQService._ensure_not_locked),
            # and the push rewrites the quantity and total. Refuse before the link is
            # written so a refused push leaves nothing half-done; a plain link is
            # bookkeeping and stays allowed on a locked bill.
            from app.modules.boq.service import BOQService  # noqa: PLC0415 - avoid import cycle

            await BOQService(self.session)._ensure_boq_writable(boq.id)  # noqa: SLF001 - the BOQ lock guard
        # A quantity the position cannot hold is refused before the link exists, pushed or
        # not: a plain link feeds the position as soon as the measurement changes.
        await self._plan_push(boq_position_id, item, total=push_quantity)
        previous_link = item.linked_boq_position_id
        await self.measurement_repo.update_fields(measurement_id, linked_boq_position_id=boq_position_id)
        if previous_link and str(previous_link) != str(boq_position_id):
            await self._resync_positions([previous_link])
        await self.session.refresh(item)
        logger.info(
            "Measurement %s linked to BOQ position %s",
            measurement_id,
            boq_position_id,
        )
        self._publish_live(
            "takeoff.measurement.linked",
            measurement_id=str(measurement_id),
            project_id=str(item.project_id),
            document_id=item.document_id,
            boq_id=str(boq.id),
            boq_position_id=str(boq_position_id),
        )
        position_before = await self._position_quantity(boq_position_id)
        if push_quantity:
            await self._push_quantity_to_position(boq_position_id, item)
        await self._record_link_baseline(boq_position_id, item, position_before)
        if push_quantity:
            # The BOQ update path commits, which expires ``item``; the
            # router then serializes it synchronously (Pydantic), where a
            # lazy attribute refresh raises MissingGreenlet. Reload the
            # row inside the async context before handing it back.
            await self.session.refresh(item)
        return item

    async def _check_new_link(self, boq_position_id: str, measurement: Any) -> None:
        """What the link route checks, for a link that arrives with a create, a patch or an import.

        404 for a position outside the measurement's project, 422 for a quantity the
        position cannot hold. Like a plain link it writes no quantity, so it stays
        allowed on a locked bill.
        """
        await self._assert_position_in_project(boq_position_id, measurement.project_id)
        self._assert_confirmed_for_link(measurement)
        await self._plan_push(boq_position_id, measurement)

    @staticmethod
    def _assert_confirmed_for_link(measurement: Any) -> None:
        """Raise 422 for an AI proposal nobody has accepted: it is not a bill quantity (same rule as create)."""
        if (getattr(measurement, "review_status", None) or "confirmed") != "confirmed":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=t("takeoff.proposal_not_accepted"),
            )

    async def _resync_positions(self, position_ids: Iterable[str | None], *, only_followed: bool = False) -> None:
        """Bring positions back to the sum of the measurements still linked to them."""
        from app.modules.boq.measurement_link import MeasurementLinkService  # noqa: PLC0415 - avoid import cycle

        await MeasurementLinkService(self.session).resync(position_ids, only_followed=only_followed)

    async def _position_quantity(self, boq_position_id: str) -> str | None:
        from app.modules.boq.models import Position  # noqa: PLC0415 - avoid import cycle

        with contextlib.suppress(ValueError, AttributeError, TypeError):
            position = await self.session.get(Position, uuid.UUID(str(boq_position_id)))
            return None if position is None else str(position.quantity)
        return None

    async def _record_link_baseline(self, boq_position_id: str, measurement: Any, old_quantity: object) -> None:
        """Note the quantity the link left on the position, so later syncs can tell a hand edit apart."""
        from app.modules.boq.measurement_link import MeasurementLinkService  # noqa: PLC0415 - avoid import cycle

        with contextlib.suppress(ValueError, AttributeError, TypeError):
            await MeasurementLinkService(self.session).record_link(
                uuid.UUID(str(boq_position_id)), measurement, old_quantity=old_quantity
            )

    async def _assert_position_in_project(self, boq_position_id: str, project_id: Any) -> Any:
        """Raise 404 unless the BOQ position belongs to ``project_id``.

        IDOR defence for the takeoff→BOQ link: prevents linking/pushing a
        measurement onto a BOQ position in a project the caller cannot access.

        Returns:
            The position's BOQ, so the caller can check the bill's lock.
        """
        from app.modules.boq.service import BOQService  # noqa: PLC0415 - avoid import cycle

        try:
            position_uuid = uuid.UUID(str(boq_position_id))
        except (ValueError, AttributeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="boq_position_id is not a valid UUID",
            ) from exc
        boq_service = BOQService(self.session)
        position = await boq_service.position_repo.get_by_id(position_uuid)
        if position is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BOQ position not found")
        boq = await boq_service.get_boq(position.boq_id)
        if str(boq.project_id) != str(project_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BOQ position not found",
            )
        return boq

    async def _push_quantity_to_position(self, boq_position_id: str, measurement: Any) -> None:
        """Write the sum of a position's measurements, this one included, into the position.

        A measurement with no usable number is a no-op: an existing quantity is
        never zeroed. A quantity the position cannot hold raises 422.
        """
        plan = await self._plan_push(boq_position_id, measurement, total=True)
        if plan is None:
            return
        position, linked = plan
        await write_linked_quantity(self.session, position, linked)
        logger.info("push_quantity: BOQ position %s quantity set to %s", boq_position_id, linked.quantity)

    async def _plan_push(
        self, boq_position_id: str, measurement: Any, *, total: bool = False
    ) -> tuple[Any, LinkedQuantity] | None:
        """The position and the measurement's quantity in its unit, or ``None`` when there is nothing to push.

        With ``total`` the quantity is the sum of every measurement linked to the position.

        Raises:
            HTTPException: 422 when the quantity cannot be stated in the position's unit, or
                when another linked measurement keeps the sum from being complete.
        """
        from app.modules.boq.measurement_link import (  # noqa: PLC0415 - avoid import cycle
            MeasurementLinkService,
            reported_quantity,
        )
        from app.modules.boq.service import BOQService  # noqa: PLC0415 - avoid import cycle

        value, unit = reported_quantity(measurement)
        if value is None:
            logger.info(
                "push_quantity: measurement %s has no usable value - leaving BOQ position %s untouched",
                getattr(measurement, "id", "?"),
                boq_position_id,
            )
            return None
        try:
            position_uuid = uuid.UUID(str(boq_position_id))
        except (ValueError, AttributeError):
            logger.warning("push_quantity: BOQ position id %r is not a UUID - skipping", boq_position_id)
            return None
        position = await BOQService(self.session).position_repo.get_by_id(position_uuid)
        if position is None:
            logger.warning("push_quantity: BOQ position %s not found - skipping", boq_position_id)
            return None
        own = await plan_linked_quantity(self.session, position, value, unit)
        if not total:
            return position, own
        return position, await MeasurementLinkService(self.session).plan_total(position, measurement, own)

    async def create_boq_position_from_measurement(
        self,
        measurement: TakeoffMeasurement,
        data: CreateBoqPositionFromMeasurementRequest,
    ) -> tuple[Any, float, str]:
        """Create a BOQ position carrying a measurement's quantity, then link it.

        Goes through ``BOQService.add_position`` so the new line gets the
        bill's own lock check, parent / nesting validation, cost-item
        validation, event and audit row, exactly like a line typed in the BOQ
        editor. Both writes share the request's transaction, so a refused
        link cannot leave an orphan position behind (the client-side path
        this replaces created the position first and swallowed a failed
        link).

        The quantity is the measurement's REPORTED quantity
        (:func:`effective_takeoff_quantity`), restated in ``data.unit`` when
        the caller asks for one (an imperial bill in ft2).

        Returns:
            ``(position, quantity, unit)`` as written to the position.
        """
        from app.modules.boq.schemas import PositionCreate  # noqa: PLC0415 - avoid import cycle
        from app.modules.boq.service import BOQService  # noqa: PLC0415 - avoid import cycle

        boq_service = BOQService(self.session)
        boq = await boq_service.get_boq(data.boq_id)
        # IDOR: the router checked access to the measurement's project only.
        if str(boq.project_id) != str(measurement.project_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BOQ not found in this project")

        # An AI proposal nobody has accepted yet (or one somebody rejected) is
        # not a quantity: every other quantity path keeps it out, and a priced
        # bill line is the last place it may slip in.
        if (getattr(measurement, "review_status", None) or "confirmed") != "confirmed":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Accept this suggested measurement before putting it into a bill",
            )
        if bool(getattr(measurement, "is_deduction", False)):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="An opening deduction subtracts from its group and cannot become a bill position on its own",
            )
        basis = data.quantity_basis
        if basis is None and quantity_basis(measurement) is None:
            # No explicit choice: the bill unit decides (an area priced per m3 / cy
            # sends its volume, one priced per m / lf its perimeter).
            basis = {"volume": "volume", "length": "perimeter"}.get(unit_dimension(data.unit) or "")
        value, unit = effective_takeoff_quantity(measurement, basis)
        if value is None or not unit:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="This measurement has no quantity to put into a bill position",
            )

        target_unit = (data.unit or "").strip() or unit
        if target_unit != unit:
            from app.core.unit_conversion import convert_between  # noqa: PLC0415

            converted = convert_between(value, unit, target_unit)
            if converted is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"A quantity in {unit} cannot be stated in {target_unit}",
                )
            value = float(converted.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))

        if data.parent_id is not None:
            parent = await boq_service.position_repo.get_by_id(data.parent_id)
            if parent is None or parent.boq_id != boq.id:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Section not found in this BOQ")
        ordinal = await boq_service.next_child_ordinal(boq.id, data.parent_id)

        description = (data.description or "").strip() or (measurement.annotation or "").strip()
        if not description:
            description = f"Takeoff {measurement.type}, page {measurement.page}"
        position_meta: dict[str, Any] = {
            "pdf_measurement_source": f"Takeoff: {measurement.annotation or measurement.type} (page {measurement.page})",
            "pdf_measurement_id": str(measurement.id),
            "pdf_page": measurement.page,
        }
        # The bill grid's "open in takeoff" badge links by FILE NAME
        # (``/takeoff?name=...``, like the client-side link path writes), so
        # resolve the takeoff document's name; the stable id rides alongside.
        if measurement.document_id:
            doc = None
            with contextlib.suppress(ValueError, TypeError):
                doc = await self.repo.get_by_id(uuid.UUID(str(measurement.document_id)))
            if doc is not None and str(doc.project_id) == str(measurement.project_id):
                position_meta["pdf_document_id"] = doc.filename
                position_meta["pdf_takeoff_document_id"] = str(doc.id)

        position = await boq_service.add_position(
            PositionCreate(
                boq_id=boq.id,
                parent_id=data.parent_id,
                ordinal=ordinal,
                description=description[:5000],
                unit=target_unit,
                quantity=value,
                unit_rate=data.unit_rate if data.unit_rate is not None else Decimal("0"),
                source="takeoff",
                cost_item_id=data.cost_item_id,
                metadata=position_meta,
            )
        )

        # Link like a normal link, plus the label keys the viewer reads back on
        # reload, so the badge survives a refresh without a second PATCH.
        previous_link = measurement.linked_boq_position_id
        existing_meta = measurement.metadata_ if isinstance(measurement.metadata_, dict) else {}
        await self.measurement_repo.update_fields(
            measurement.id,
            linked_boq_position_id=str(position.id),
            metadata_={
                **existing_meta,
                "linked_boq_id": str(boq.id),
                "linked_position_ordinal": position.ordinal,
                "linked_position_label": position.description,
            },
        )
        await self._resync_positions([previous_link])
        await self.session.refresh(measurement)
        await self._record_link_baseline(str(position.id), measurement, "0")
        logger.info(
            "Measurement %s created BOQ position %s (%s %s) and linked to it",
            measurement.id,
            position.id,
            value,
            target_unit,
        )
        return position, value, target_unit

    # ── Revision compare (Item 17) ───────────────────────────────────────

    async def compare_documents(
        self,
        project_id: uuid.UUID,
        from_document_id: str,
        to_document_id: str,
    ) -> dict[str, Any]:
        """Compare the measurements of two takeoff documents in one project.

        PDF takeoffs have no version table, so a revision compare is run
        between two uploaded documents (the user uploads revision A and
        revision B as separate PDFs). Measurements are matched by
        :func:`_measurement_compare_key` and classified
        added / removed / modified / unchanged. A linked-to-BOQ
        measurement whose value changed carries a money cost impact in
        the project's base currency.

        Both document ids must reference documents the project owns; an
        empty result set is returned rather than an error when a document
        has no measurements (a freshly uploaded, not-yet-measured PDF).

        Both sides are read in FULL, up to the
        :data:`MAX_COMPARE_MEASUREMENTS` memory ceiling. A compare over two
        differently sliced windows does not merely under-report, it invents
        rows: a key that falls inside one document's window but outside the
        other's is emitted as added or removed, and its money delta lands in
        ``net_cost_impact``. When a document is bigger than the ceiling the
        result carries ``summary.truncated = True`` plus the real row totals,
        so no caller can mistake a partial compare for a complete one.
        """
        from_total = await self.measurement_repo.count_for_document(project_id, from_document_id)
        to_total = await self.measurement_repo.count_for_document(project_id, to_document_id)
        from_measurements = await self.measurement_repo.list_all_for_document(
            project_id,
            from_document_id,
            max_rows=MAX_COMPARE_MEASUREMENTS,
        )
        to_measurements = await self.measurement_repo.list_all_for_document(
            project_id,
            to_document_id,
            max_rows=MAX_COMPARE_MEASUREMENTS,
        )
        truncated = len(from_measurements) < from_total or len(to_measurements) < to_total
        if truncated:
            logger.warning(
                "compare_documents: measurement set exceeds the %s row ceiling "
                "(project=%s from=%s %s/%s rows to=%s %s/%s rows) - the compare is partial "
                "and is reported as truncated",
                MAX_COMPARE_MEASUREMENTS,
                project_id,
                from_document_id,
                len(from_measurements),
                from_total,
                to_document_id,
                len(to_measurements),
                to_total,
            )

        # Measurements sharing a compare key collapse onto one entry by
        # design (see _measurement_compare_key): a re-measured takeoff item
        # keeps matching across revisions. Count the collapses anyway so the
        # summary explains why the row tally is smaller than the row counts.
        collapsed = 0

        def _index(measurements: list[TakeoffMeasurement]) -> dict[str, TakeoffMeasurement]:
            nonlocal collapsed
            index: dict[str, TakeoffMeasurement] = {}
            for m in measurements:
                key = _measurement_compare_key(m)
                if key in index:
                    collapsed += 1
                index[key] = m
            return index

        from_by_key = _index(from_measurements)
        to_by_key = _index(to_measurements)

        rate_cache: dict[str, tuple[str | None, str | None]] = {}

        async def _rate_and_currency(position_id: str | None) -> tuple[str | None, str | None]:
            if not position_id:
                return None, None
            if position_id in rate_cache:
                return rate_cache[position_id]
            result = await self._resolve_position_rate(position_id, project_id)
            rate_cache[position_id] = result
            return result

        rows: list[dict[str, Any]] = []
        for key in sorted(set(from_by_key) | set(to_by_key)):
            old_m = from_by_key.get(key)
            new_m = to_by_key.get(key)

            if old_m is not None and new_m is None:
                rows.append(
                    {
                        "change_type": "removed",
                        "measurement_id": str(old_m.id),
                        "type": old_m.type,
                        "group_name": old_m.group_name,
                        "page": old_m.page,
                        "label": old_m.annotation,
                        "old_value": _measure_to_float(_pick_takeoff_value(old_m)),
                        "new_value": None,
                        "measurement_unit": old_m.measurement_unit,
                        "linked_boq_position_id": old_m.linked_boq_position_id,
                        "cost_impact": None,
                        "cost_currency": None,
                    }
                )
                continue

            if old_m is None and new_m is not None:
                rows.append(
                    {
                        "change_type": "added",
                        "measurement_id": str(new_m.id),
                        "type": new_m.type,
                        "group_name": new_m.group_name,
                        "page": new_m.page,
                        "label": new_m.annotation,
                        "old_value": None,
                        "new_value": _measure_to_float(_pick_takeoff_value(new_m)),
                        "measurement_unit": new_m.measurement_unit,
                        "linked_boq_position_id": new_m.linked_boq_position_id,
                        "cost_impact": None,
                        "cost_currency": None,
                    }
                )
                continue

            assert old_m is not None and new_m is not None  # noqa: S101
            old_val = _measure_to_float(_pick_takeoff_value(old_m))
            new_val = _measure_to_float(_pick_takeoff_value(new_m))
            changed = old_val != new_val
            position_id = new_m.linked_boq_position_id or old_m.linked_boq_position_id
            cost_impact: str | None = None
            cost_currency: str | None = None
            if changed and position_id:
                rate, cost_currency = await _rate_and_currency(position_id)
                cost_impact = _compute_cost_impact(
                    old_value=old_val,
                    new_value=new_val,
                    unit_rate=rate,
                )
            rows.append(
                {
                    "change_type": "modified" if changed else "unchanged",
                    "measurement_id": str(new_m.id),
                    "type": new_m.type,
                    "group_name": new_m.group_name,
                    "page": new_m.page,
                    "label": new_m.annotation,
                    "old_value": old_val,
                    "new_value": new_val,
                    "measurement_unit": new_m.measurement_unit or old_m.measurement_unit,
                    "linked_boq_position_id": position_id,
                    "cost_impact": cost_impact,
                    "cost_currency": cost_currency if cost_impact is not None else None,
                }
            )

        # Carry-over state per row, and the per-position quantity delta an estimator reads first.
        from app.modules.takeoff.carry_over import NEEDS_REVIEW, carry_status, position_deltas  # noqa: PLC0415

        by_id = {str(m.id): m for m in (*from_measurements, *to_measurements)}
        for row in rows:
            m = by_id.get(row["measurement_id"])
            row["carry_status"], row["scale_check"] = carry_status(m) if m is not None else (None, None)
            row["is_deduction"] = bool(getattr(m, "is_deduction", False))
            row["review_status"] = getattr(m, "review_status", None) or "confirmed"
        position_ids = {row["linked_boq_position_id"] for row in rows if row.get("linked_boq_position_id")}
        position_info = await self._positions_for_compare(position_ids)

        def _tally(diff_rows: list[dict[str, Any]]) -> dict[str, int]:
            tally = {"added": 0, "removed": 0, "modified": 0, "unchanged": 0}
            for row in diff_rows:
                tally[row["change_type"]] = tally.get(row["change_type"], 0) + 1
            return tally

        net_impact = Decimal("0")
        cost_currency_out: str | None = None
        has_cost = False
        for row in rows:
            if row.get("cost_impact") is not None:
                has_cost = True
                cost_currency_out = row.get("cost_currency") or cost_currency_out
                try:
                    net_impact += Decimal(str(row["cost_impact"]))
                except (InvalidOperation, ValueError, TypeError):
                    continue

        summary = {
            "measurements": _tally(rows),
            "net_cost_impact": str(net_impact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) if has_cost else None,
            "cost_currency": cost_currency_out,
            # *_measurement_count is what was actually compared,
            # *_measurement_total is what the document really holds. They
            # differ only when the compare hit the row ceiling.
            "from_measurement_count": len(from_measurements),
            "to_measurement_count": len(to_measurements),
            "from_measurement_total": from_total,
            "to_measurement_total": to_total,
            "truncated": truncated,
            "truncation_limit": MAX_COMPARE_MEASUREMENTS if truncated else None,
            "collapsed_duplicate_keys": collapsed,
            "carried_needs_review": sum(1 for row in rows if row.get("carry_status") == NEEDS_REVIEW),
            "position_deltas": position_deltas(rows, position_info),
        }

        return {
            "project_id": project_id,
            "from_document_id": from_document_id,
            "to_document_id": to_document_id,
            "measurement_rows": rows,
            "summary": summary,
        }

    async def _positions_for_compare(self, position_ids: set[str]) -> dict[str, dict[str, Any]]:
        """Ordinal, description, unit and current quantity of the BOQ positions a compare touches."""
        from sqlalchemy import select  # noqa: PLC0415

        from app.modules.boq.models import Position  # noqa: PLC0415 - avoid import cycle

        ids: list[uuid.UUID] = []
        for raw in position_ids:
            try:
                ids.append(uuid.UUID(str(raw)))
            except ValueError:
                continue
        if not ids:
            return {}
        rows = await self.session.execute(
            select(Position.id, Position.ordinal, Position.description, Position.unit, Position.quantity).where(
                Position.id.in_(ids)
            )
        )
        return {
            str(pid): {"ordinal": ordinal, "description": description, "unit": unit, "quantity": str(quantity)}
            for pid, ordinal, description, unit, quantity in rows.all()
        }

    async def _resolve_position_rate(
        self,
        position_id: str,
        project_id: uuid.UUID,
    ) -> tuple[str | None, str | None]:
        """Resolve ``(unit_rate, base_currency)`` for a BOQ position.

        The position must belong to ``project_id`` (a foreign-project
        position is treated as "no rate" so a compare never prices a
        measurement against another tenant's estimate). Best-effort: any
        lookup failure returns ``(None, None)`` so the compare degrades to
        "no cost shown" rather than a 500.
        """
        try:
            position_uuid = uuid.UUID(str(position_id))
        except (ValueError, TypeError, AttributeError):
            return None, None

        try:
            from app.modules.boq.service import BOQService  # noqa: PLC0415 - avoid import cycle

            boq_service = BOQService(self.session)
            position = await boq_service.position_repo.get_by_id(position_uuid)
            if position is None:
                return None, None
            boq = await boq_service.get_boq(position.boq_id)
            if str(boq.project_id) != str(project_id):
                return None, None
            base_currency = await boq_service._resolve_project_currency(position.boq_id)  # noqa: SLF001
            return str(position.unit_rate), (base_currency or None)
        except HTTPException:
            return None, None
        except Exception:  # noqa: BLE001 - pricing is advisory, never break the compare
            logger.debug("Cost-impact rate lookup failed for position %s", position_id, exc_info=True)
            return None, None

    async def create_variation_from_documents(
        self,
        project_id: uuid.UUID,
        from_document_id: str,
        to_document_id: str,
        *,
        title: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Turn a PDF revision delta into a draft VariationRequest.

        Mirrors the DWG handoff: the deterministic
        :meth:`compare_documents` is the single source of truth (no
        recompute of the diff math), and the result is shaped into a
        *draft* VariationRequest (never submitted/approved - a human
        confirms it in the variations module). Provenance is stamped into
        ``metadata.source = "pdf_revision_compare"``.

        When the underlying compare was capped, the draft carries
        ``metadata.compare_truncated`` plus the real row totals and says so
        in its description: the estimator must never confirm a money figure
        derived from a partial compare without knowing it was partial.

        Returns ``{variation_request_id, code, estimated_cost_impact,
        currency}``.
        """
        diff = await self.compare_documents(project_id, from_document_id, to_document_id)
        summary = diff.get("summary") or {}
        measurement_tally = summary.get("measurements") or {}
        net_impact_raw = summary.get("net_cost_impact")
        currency = summary.get("cost_currency") or ""

        rows = diff.get("measurement_rows", [])
        changed_measurement_ids = [row["measurement_id"] for row in rows if row.get("change_type") == "modified"]
        changed_linked_count = len(
            [row for row in rows if row.get("change_type") == "modified" and row.get("linked_boq_position_id")]
        )

        try:
            estimated_cost_impact = Decimal(str(net_impact_raw)) if net_impact_raw not in (None, "") else Decimal("0")
        except (InvalidOperation, ValueError, TypeError):
            estimated_cost_impact = Decimal("0")

        truncated = bool(summary.get("truncated"))
        truncation_note = ""
        if truncated:
            truncation_note = (
                "WARNING: the source compare was truncated at "
                f"{summary.get('truncation_limit')} measurements per document "
                f"(baseline holds {summary.get('from_measurement_total')}, "
                f"revision holds {summary.get('to_measurement_total')}), so this cost "
                "impact covers only part of the drawing set. "
            )

        resolved_title = title or "Drawing revision (PDF takeoff)"
        description = _build_pdf_revision_narrative(
            measurement_tally=measurement_tally,
            changed_linked_count=changed_linked_count,
            truncation_note=truncation_note,
        )

        # Lazy import (mirrors the BOQService import) so the takeoff module
        # load never depends on the variations module at import time.
        from app.modules.variations.schemas import VariationRequestCreate
        from app.modules.variations.service import VariationsService

        vr_create = VariationRequestCreate(
            project_id=project_id,
            title=resolved_title[:500],
            description=description[:20000],
            classification="scope_change",
            estimated_cost_impact=estimated_cost_impact,
            estimated_schedule_days=0,
            currency=currency[:10],
            status="draft",
            metadata={
                "source": "pdf_revision_compare",
                "from_document_id": str(from_document_id),
                "to_document_id": str(to_document_id),
                "changed_measurement_ids": changed_measurement_ids,
                "net_cost_impact": str(estimated_cost_impact),
                "compare_truncated": truncated,
                "compare_from_measurement_total": summary.get("from_measurement_total"),
                "compare_to_measurement_total": summary.get("to_measurement_total"),
            },
        )
        variations_service = VariationsService(self.session)
        vr = await variations_service.create_request(vr_create, user_id=user_id)

        return {
            "variation_request_id": vr.id,
            "code": vr.code,
            "estimated_cost_impact": str(estimated_cost_impact),
            "currency": currency,
        }

    # ── Vision-LLM plan reading (issue #194) ───────────────────────────────
    #
    # An ADDITIONAL, higher-quality suggestion source alongside the offline
    # OpenCV "Recognize" tool, never a replacement. Bring-your-own-key, hard
    # cost-capped, and human-confirmed: every model output is a proposal with a
    # real confidence; only an explicit accept writes a billed measurement, and
    # the server recomputes the number from points x scale (B8).

    async def _resolve_plan_read_provider(
        self,
        user_id: str,
    ) -> tuple[str, str, str | None, str]:
        """Resolve the confirming user's vision provider / key / model.

        Returns ``(provider, api_key, model_override, effective_model)``. The
        BYO-key plumbing (``resolve_provider_key_model``) is reused unchanged.

        Raises:
            HTTPException(400): No AI key configured, or the resolved
                provider/model is not vision-capable. Never a silent fallback
                to a text-only call (that would fabricate geometry).
        """
        from app.modules.ai.ai_client import default_model_for
        from app.modules.ai.tenant_settings import resolve_for_user
        from app.modules.takeoff.plan_read import VISION_PROVIDERS, is_vision_capable

        try:
            resolved = await resolve_for_user(self.session, user_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No AI provider configured. Please add an API key in Settings > AI.",
            ) from exc
        provider, api_key, model_override = resolved.provider, resolved.api_key, resolved.model

        effective_model = model_override or default_model_for(provider)
        if not is_vision_capable(provider, effective_model):
            providers = ", ".join(sorted(VISION_PROVIDERS))
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Your AI provider/model does not support image analysis. Pick a "
                    f"vision-capable provider ({providers}) in Settings > AI - for "
                    "example Anthropic Claude, OpenAI GPT-4.1, or Gemini."
                ),
            )
        return provider, api_key, model_override, effective_model

    async def plan_read_meta(self, user_id: str) -> dict[str, Any]:
        """Thresholds, vision availability, caps, and rolling spend for the UI.

        Never raises on a missing key - it reports ``vision_available=False``
        with a reason so the takeoff viewer can degrade gracefully (hide /
        disable the "Read plan with AI" action) while the offline Recognize
        button keeps working.
        """
        from app.modules.takeoff.plan_read import VISION_PROVIDERS
        from app.modules.takeoff.schemas import (
            MAX_PLAN_POLYGON_VERTICES,
            TAKEOFF_CONFIDENCE_HIGH_THRESHOLD,
            TAKEOFF_CONFIDENCE_MEDIUM_THRESHOLD,
        )

        vision_available = False
        provider: str | None = None
        effective_model: str | None = None
        reason: str | None = None
        try:
            provider, _key, _override, effective_model = await self._resolve_plan_read_provider(user_id)
            vision_available = True
        except HTTPException as exc:
            reason = str(exc.detail)

        rolling = await self.plan_read_repo.rolling_spend_usd(uuid.UUID(user_id))
        return {
            "confidence_high_threshold": TAKEOFF_CONFIDENCE_HIGH_THRESHOLD,
            "confidence_medium_threshold": TAKEOFF_CONFIDENCE_MEDIUM_THRESHOLD,
            "vision_providers": sorted(VISION_PROVIDERS),
            "max_polygon_vertices": MAX_PLAN_POLYGON_VERTICES,
            "max_cost_usd": _takeoff_ai_max_cost_usd(),
            "rolling_spend_usd": round(rolling, 4),
            "modes": ["scale", "rooms", "symbols", "full"],
            "vision_available": vision_available,
            "provider": provider,
            "model_used": effective_model,
            "reason": reason,
        }

    async def plan_read_start(
        self,
        *,
        project_id: uuid.UUID,
        document_id: str,
        page: int,
        mode: str,
        scale_pixels_per_unit: float | None,
        do_cost_match: bool,
        user_id: str,
    ) -> AiTakeoffRun:
        """Validate, cost-gate, create, and schedule a plan-read run.

        Resolves the user's vision key (400 on no key / non-vision model),
        validates the page is in range, applies the pre-flight cost cap (refuse
        BEFORE calling the provider when the rolling spend plus this call's
        estimate would exceed ``TAKEOFF_AI_MAX_COST_USD``), creates the run row,
        and schedules the in-process reading coroutine. Returns the queued run.
        """
        from app.core.ai.pricing import estimate_cost_usd

        provider, _api_key, _override, effective_model = await self._resolve_plan_read_provider(user_id)

        doc = await self.repo.get_by_id(uuid.UUID(document_id))
        if doc is None:
            raise HTTPException(
                status_code=404, detail=translate("errors.takeoff_document_not_found", locale=get_locale())
            )
        validate_page_for_document(doc, page)

        # Pre-flight cost gate. A conservative token estimate (image tokens plus
        # the capped output) priced at the resolved model; refuse before any
        # spend when the rolling window plus this estimate would exceed the cap.
        cap = _takeoff_ai_max_cost_usd()
        rolling = await self.plan_read_repo.rolling_spend_usd(uuid.UUID(user_id))
        preflight_tokens = _PLAN_READ_PREFLIGHT_TOKENS
        this_call = float(estimate_cost_usd(effective_model, preflight_tokens))
        if rolling + this_call > cap:
            run = await self.plan_read_repo.create(
                AiTakeoffRun(
                    project_id=project_id,
                    document_id=document_id,
                    page=page,
                    mode=mode,
                    user_id=uuid.UUID(user_id),
                    created_by=user_id,
                    status="failed",
                    provider=provider,
                    model_used=effective_model,
                    scale_pixels_per_unit=scale_pixels_per_unit,
                    do_cost_match=do_cost_match,
                    failure_reason="cost_cap",
                    validation_report={
                        "cost_cap_usd": cap,
                        "rolling_spend_usd": round(rolling, 4),
                        "estimated_call_usd": round(this_call, 4),
                    },
                )
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"This run would exceed your AI spend cap of ${cap:.2f}. You have "
                    f"already spent ${rolling:.2f} on plan reading recently. Raise "
                    "TAKEOFF_AI_MAX_COST_USD or wait for the window to roll over. "
                    f"(run {run.id})"
                ),
            )

        run = await self.plan_read_repo.create(
            AiTakeoffRun(
                project_id=project_id,
                document_id=document_id,
                page=page,
                mode=mode,
                user_id=uuid.UUID(user_id),
                created_by=user_id,
                status="queued",
                provider=provider,
                model_used=effective_model,
                scale_pixels_per_unit=scale_pixels_per_unit,
                do_cost_match=do_cost_match,
            )
        )
        await self.session.commit()
        self._schedule_plan_read(run.id, user_id=user_id)
        return run

    def _schedule_plan_read(self, run_id: uuid.UUID, *, user_id: str) -> None:
        """Detach the reading coroutine on its own DB session.

        Mirrors the event-bus / job-runner pattern: the background task owns a
        fresh ``AsyncSession`` so it never touches the request session after the
        response is sent. Tests call ``_run_plan_read`` directly with a stub,
        so this thin scheduler is the only un-unit-tested seam.
        """
        import asyncio

        async def _runner() -> None:
            from app.database import async_session_factory

            async with async_session_factory() as bg_session:
                svc = TakeoffService(bg_session)
                try:
                    await svc._run_plan_read(run_id, user_id=user_id)
                    await bg_session.commit()
                except Exception:
                    logger.exception("plan_read background run %s failed", run_id)
                    await bg_session.rollback()

        try:
            asyncio.create_task(_runner())  # noqa: RUF006 - detached background job
        except RuntimeError:
            logger.warning("plan_read run %s: no running loop to schedule on", run_id)

    async def _run_plan_read(self, run_id: uuid.UUID, *, user_id: str) -> None:
        """Execute one plan-read run: rasterize, read, validate, persist.

        FSM: ``queued -> rasterizing -> reading -> validating -> review`` (or
        ``failed``). The vision call is the only network step; everything else
        is deterministic. Proposals are persisted as ``review_status='proposed'``
        rows so the viewer's existing list / render / accept paths handle them.
        Zero rooms reaches ``review`` with ``proposal_count=0`` (honest empty),
        never ``failed``.
        """
        import time as _time

        from app.core.ai.pricing import estimate_cost_usd
        from app.modules.ai.ai_client import call_ai, extract_json
        from app.modules.ai.prompts import (
            PLAN_READ_ROOMS_INSTRUCTION,
            PLAN_READ_SCALE_INSTRUCTION,
            PLAN_READ_SYMBOLS_INSTRUCTION,
            PLAN_READ_VISION_PROMPT,
            PLAN_READ_VISION_SYSTEM_PROMPT,
            fence_user_content,
        )
        from app.modules.takeoff import plan_read as _pr

        run = await self.plan_read_repo.get_by_id(run_id)
        if run is None:
            logger.warning("plan_read run %s vanished before execution", run_id)
            return

        provider, api_key, model_override, effective_model = await self._resolve_plan_read_provider(user_id)
        start = _time.monotonic()
        await self.plan_read_repo.update_fields(run_id, status="rasterizing")

        # ── rasterize ──────────────────────────────────────────────────────
        try:
            doc = await self.repo.get_by_id(uuid.UUID(run.document_id))
            if doc is None:
                await self._fail_plan_read(run_id, "document_missing", start)
                return
            # Read-only back-compat resolution (see recognize path): find the
            # PDF across every platform-owned data root before falling back to
            # the persisted path, so a redeployed volume still resolves.
            file_path = _find_existing_takeoff_pdf(run.document_id)
            if file_path is None and doc.file_path:
                candidate = Path(doc.file_path)
                if candidate.exists():
                    file_path = candidate
            if file_path is None:
                await self._fail_plan_read(run_id, "pdf_not_on_disk", start)
                return
            content = file_path.read_bytes()
            png, media_type, dpi, page_w_pt, page_h_pt = _pr.rasterize_page(content, run.page)
        except ImportError:
            await self._fail_plan_read(run_id, "pdf_reader_missing", start)
            return
        except Exception:
            logger.exception("plan_read run %s rasterize failed", run_id)
            await self._fail_plan_read(run_id, "rasterize_failed", start)
            return

        # ── read (the single network call) ─────────────────────────────────
        await self.plan_read_repo.update_fields(run_id, status="reading")
        # Scale is always read (every mode benefits from a scale handshake); the
        # heavier room / symbol blocks are added only when the mode asks for
        # them, so the cheapest mode is the cheapest call.
        instructions: list[str] = [PLAN_READ_SCALE_INSTRUCTION]
        if run.mode in ("rooms", "full"):
            instructions.append(PLAN_READ_ROOMS_INSTRUCTION)
        if run.mode in ("symbols", "full"):
            instructions.append(PLAN_READ_SYMBOLS_INSTRUCTION)
        # A free-form discipline hint would be fenced via fence_user_content
        # before reaching the model (the image itself cannot be fenced). v1
        # carries no hint, so the fenced block is empty.
        discipline_hint = fence_user_content("", max_len=500)
        prompt = PLAN_READ_VISION_PROMPT.format(
            mode_instructions="\n\n".join(instructions),
            discipline_hint=discipline_hint,
        )
        import base64

        try:
            raw_response, tokens = await call_ai(
                provider=provider,
                api_key=api_key,
                system=PLAN_READ_VISION_SYSTEM_PROMPT,
                prompt=prompt,
                image_base64=base64.b64encode(png).decode("utf-8"),
                image_media_type=media_type,
                max_tokens=_PLAN_READ_MAX_TOKENS,
                model=model_override,
            )
        except ValueError as exc:
            low = str(exc).lower()
            reason = "rate_limited" if "rate limit" in low else "provider_error"
            logger.warning("plan_read run %s provider error: %s", run_id, exc)
            await self._fail_plan_read(run_id, reason, start, provider=provider, model=effective_model)
            return
        except Exception:
            logger.exception("plan_read run %s unexpected provider failure", run_id)
            await self._fail_plan_read(run_id, "provider_unavailable", start, provider=provider, model=effective_model)
            return

        # ── validate ───────────────────────────────────────────────────────
        await self.plan_read_repo.update_fields(run_id, status="validating")
        parsed = extract_json(raw_response)
        result, dropped = _pr.parse_plan_read_response(
            parsed,
            page=run.page,
            page_width_pt=page_w_pt,
            page_height_pt=page_h_pt,
        )

        scale_ratio, scale_drop = _pr.resolve_scale_ratio(run.scale_pixels_per_unit, result.scale, page_w_pt, page_h_pt)
        if scale_drop:
            dropped.append(scale_drop)

        proposals = self._build_plan_read_proposals(
            run=run,
            result=result,
            page_w_pt=page_w_pt,
            page_h_pt=page_h_pt,
            scale_ratio=scale_ratio,
            user_id=user_id,
        )
        if proposals:
            for proposal in proposals:
                await self._stamp_drawing(proposal)
            await self.measurement_repo.create_bulk(proposals)

        duration_ms = int((_time.monotonic() - start) * 1000)
        cost = float(estimate_cost_usd(effective_model, int(tokens or 0)))
        validation_report = {
            "dropped_items": dropped,
            "rooms_proposed": len(result.rooms),
            "symbols_proposed": len(result.symbols),
            "scale_detected": result.scale is not None,
            "scale_ratio_px_per_unit": scale_ratio,
            "image_dpi": dpi,
        }
        await self.plan_read_repo.update_fields(
            run_id,
            status="review",
            provider=provider,
            model_used=effective_model,
            total_tokens=int(tokens or 0),
            cost_usd_estimate=cost,
            duration_ms=duration_ms,
            proposal_count=len(proposals),
            validation_report=validation_report,
        )

    def _build_plan_read_proposals(
        self,
        *,
        run: AiTakeoffRun,
        result: Any,
        page_w_pt: float,
        page_h_pt: float,
        scale_ratio: float | None,
        user_id: str,
    ) -> list[TakeoffMeasurement]:
        """Turn a validated ``PlanReadResult`` into ``proposed`` measurements.

        Rooms become ``area`` proposals whose value is the SERVER's shoelace
        recompute (never the model's claimed area). A self-intersecting room is
        flagged and capped to the low band. Symbol classes become ``count``
        proposals whose points are the centroids. Every proposal carries
        ``source='ai_plan_read'``, ``review_status='proposed'``, the model
        confidence, and the run id in ``metadata_`` so accept and the review
        list can find it. Nothing here is billed until a human accepts it.
        """
        from app.modules.takeoff import plan_read as _pr
        from app.modules.takeoff.schemas import (
            TAKEOFF_CONFIDENCE_MEDIUM_THRESHOLD,
        )

        # Which scale survived decides the provenance stamp.
        # ``resolve_scale_ratio`` hands back the user's calibration untouched
        # when it passes the plausibility belt, so an exact match identifies
        # that branch; anything else that survived was read off the sheet by
        # the model. NULL when no scale survived at all - then the areas are
        # empty too, and claiming a source for a number we do not have would
        # be the kind of confident fiction this column is meant to prevent.
        scale_source: str | None = None
        if scale_ratio is not None:
            scale_source = "inherited" if scale_ratio == run.scale_pixels_per_unit else "vision_read"

        out: list[TakeoffMeasurement] = []
        run_meta_base = {"ai_takeoff_run_id": str(run.id), "page_width_pt": page_w_pt, "page_height_pt": page_h_pt}

        for room in result.rooms:
            pdf_points = _pr.norm_polygon_to_pdf_points(room.polygon, page_w_pt, page_h_pt)
            self_intersects = _pr.polygon_self_intersects(pdf_points)
            confidence = (
                round(min(room.confidence, TAKEOFF_CONFIDENCE_MEDIUM_THRESHOLD - 0.01), 2)
                if self_intersects
                else round(room.confidence, 2)
            )
            area_pt2 = _pr.shoelace_area(pdf_points)
            value: float | None = None
            if scale_ratio and scale_ratio > 0:
                value = area_pt2 / (scale_ratio * scale_ratio)
            meta = {
                **run_meta_base,
                "room_name": room.name,
                "self_intersects": self_intersects,
                "verdict": "error" if self_intersects else "ok",
            }
            out.append(
                TakeoffMeasurement(
                    project_id=run.project_id,
                    document_id=run.document_id,
                    page=run.page,
                    type="area",
                    group_name="AI plan read",
                    group_color="#8B5CF6",
                    annotation=room.name or None,
                    points=[{"x": p[0], "y": p[1]} for p in pdf_points],
                    measurement_value=value,
                    measurement_unit="m2",
                    scale_pixels_per_unit=scale_ratio,
                    scale_source=scale_source,
                    source="ai_plan_read",
                    confidence=confidence,
                    review_status="proposed",
                    metadata_=meta,
                    created_by=user_id,
                )
            )

        for symbol in result.symbols:
            centers = _pr.norm_polygon_to_pdf_points(symbol.centers, page_w_pt, page_h_pt)
            out.append(
                TakeoffMeasurement(
                    project_id=run.project_id,
                    document_id=run.document_id,
                    page=run.page,
                    type="count",
                    group_name="AI plan read",
                    group_color="#8B5CF6",
                    annotation=symbol.element_class or None,
                    points=[{"x": p[0], "y": p[1]} for p in centers],
                    measurement_value=float(len(centers)),
                    count_value=len(centers),
                    measurement_unit="pcs",
                    source="ai_plan_read",
                    confidence=round(symbol.confidence, 2),
                    review_status="proposed",
                    metadata_={**run_meta_base, "element_class": symbol.element_class, "verdict": "ok"},
                    created_by=user_id,
                )
            )
        return out

    async def _fail_plan_read(
        self,
        run_id: uuid.UUID,
        reason: str,
        start: float,
        *,
        provider: str | None = None,
        model: str | None = None,
    ) -> None:
        """Mark a run ``failed`` with a reason and the elapsed duration."""
        import time as _time

        fields: dict[str, Any] = {
            "status": "failed",
            "failure_reason": reason,
            "duration_ms": int((_time.monotonic() - start) * 1000),
        }
        if provider is not None:
            fields["provider"] = provider
        if model is not None:
            fields["model_used"] = model
        await self.plan_read_repo.update_fields(run_id, **fields)

    async def get_plan_read_run(self, run_id: uuid.UUID) -> AiTakeoffRun | None:
        """Fetch a plan-read run by id (for polling)."""
        return await self.plan_read_repo.get_by_id(run_id)

    async def list_plan_read_proposals(self, run_id: uuid.UUID) -> list[TakeoffMeasurement]:
        """List the ``proposed`` measurements minted by a run."""
        return await self.measurement_repo.list_proposals_for_run(run_id)

    async def accept_plan_read(
        self,
        run_id: uuid.UUID,
        *,
        measurement_ids: list[str] | None,
        min_confidence: float | None,
    ) -> dict[str, Any]:
        """Confirm selected / above-threshold proposals into billed measurements.

        Selection is by explicit ``measurement_ids`` or a ``min_confidence``
        threshold (or all proposals when neither is given). A proposal carrying
        a self-intersection ERROR verdict is BLOCKED (the user must redraw it
        first), counted in ``blocked``. Low confidence is a warning, not a
        block - it is accepted when explicitly selected or above the threshold.
        On confirm the row flips to ``review_status='confirmed'``; the geometry
        and value are left intact (the server already owns the shoelace number).
        """
        proposals = await self.measurement_repo.list_proposals_for_run(run_id)
        wanted = {str(m) for m in measurement_ids} if measurement_ids else None

        confirmed_ids: list[str] = []
        confirmed_docs: set[str | None] = set()
        skipped = 0
        blocked = 0
        for prop in proposals:
            mid = str(prop.id)
            if wanted is not None and mid not in wanted:
                skipped += 1
                continue
            conf = prop.confidence if prop.confidence is not None else 0.0
            if min_confidence is not None and conf < min_confidence:
                skipped += 1
                continue
            verdict = (prop.metadata_ or {}).get("verdict") if isinstance(prop.metadata_, dict) else None
            if verdict == "error":
                blocked += 1
                continue
            # The DB write is identical for every confirmed row; flip the row to
            # confirmed via the repository, which keeps the ORM identity cache
            # coherent and matches the access pattern the unit tests mock.
            await self.measurement_repo.update_fields(
                prop.id, review_status="confirmed", version=int(getattr(prop, "version", None) or 1) + 1
            )
            confirmed_ids.append(mid)
            confirmed_docs.add(getattr(prop, "document_id", None))

        if confirmed_ids:
            run = await self.plan_read_repo.get_by_id(run_id)
            if run is not None:
                await self.plan_read_repo.update_fields(
                    run_id,
                    accepted_count=int(run.accepted_count or 0) + len(confirmed_ids),
                    status="applied",
                )
            project_id = next((str(getattr(p, "project_id", "")) for p in proposals), "")
            for doc_id in confirmed_docs:
                self._publish_live(
                    "takeoff.measurement.bulk_created",
                    measurement_ids=list(confirmed_ids),
                    project_id=project_id,
                    document_id=doc_id,
                )
        return {
            "confirmed": len(confirmed_ids),
            "skipped": skipped,
            "blocked": blocked,
            "measurement_ids": confirmed_ids,
        }


# Output is geometry and short labels, not prose - a small cap keeps cost down.
_PLAN_READ_MAX_TOKENS = 4096
# Conservative pre-flight token estimate for one 2000px page vision call: the
# image and prompt (about 2,800 tokens) plus the full output cap. Used only by
# the pre-flight cost gate; the provider's real count replaces it after the call.
_PLAN_READ_PREFLIGHT_TOKENS = 2800 + _PLAN_READ_MAX_TOKENS
