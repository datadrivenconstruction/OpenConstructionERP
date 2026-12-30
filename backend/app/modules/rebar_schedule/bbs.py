# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bar bending schedule arithmetic: shape-code cut lengths, unit weight, totals.

Shape codes and their cut-length formulas are data (``data/shape_codes.json``),
one block per standard, so another national table is a data file rather than
code. Formulas run through the measurement library's safe evaluator with the
dimensions A to E, the bar diameter ``dia`` and the minimum bend radius ``r``.
The data file names the document each formula was read in.
Pure and ORM-free, so it can be unit tested on any interpreter.
"""

from __future__ import annotations

import csv
import io
import json
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.csv_safety import neutralise_formula
from app.modules.measurement.formula import MeasurementError, safe_eval

DATA_FILE = Path(__file__).parent / "data" / "shape_codes.json"

#: IS 1786:2008, 7.2.1: steel weighs 0.007 85 kg per mm2 of cross-section and metre. Its table 1 gives the same
#: masses rounded to three figures: 0.617 at 10 mm, 0.888 at 12 mm, 2.47 at 20 mm.
STEEL_KG_PER_MM2_M = Decimal("0.00785")
PI = Decimal("3.14159265358979")

DIMENSIONS = ("A", "B", "C", "D", "E")


class BbsError(ValueError):
    """A shape code, a dimension or a formula cannot produce a cut length."""


@lru_cache(maxsize=1)
def load_standards() -> dict[str, Any]:
    """The shape-code standards from the data file."""
    return json.loads(DATA_FILE.read_text(encoding="utf-8"))["standards"]


def shape_codes() -> list[dict[str, Any]]:
    """Every shape code of every standard, flat, for a picker."""
    return [
        {"standard": std, "source": f"{block['source']}, {shape['ref']}", **shape}
        for std, block in load_standards().items()
        for shape in block["shapes"]
    ]


def find_shape(standard: str, code: str) -> dict[str, Any]:
    block = load_standards().get(standard)
    if block is None:
        raise BbsError(f"Unknown shape standard {standard!r}")
    for shape in block["shapes"]:
        if shape["code"] == code:
            return shape
    raise BbsError(f"Shape code {code!r} is not in {standard}")


def unit_weight(diameter_mm: Decimal) -> Decimal:
    """Nominal mass per metre in kg: the area of the round bar times the density of steel."""
    return (PI / 4 * Decimal(diameter_mm) ** 2 * STEEL_KG_PER_MM2_M).quantize(Decimal("0.0001"), ROUND_HALF_UP)


def bend_radius(standard: str, diameter_mm: Decimal) -> Decimal:
    """Minimum bend radius for the diameter, from the standard's table; 0 where the radius is entered instead."""
    dia = Decimal(diameter_mm)
    for band in load_standards()[standard].get("bend_radius", []):
        if dia <= Decimal(str(band["max_dia"])):
            return dia * Decimal(str(band["factor"]))
    return Decimal("0")


def cut_length(standard: str, code: str, diameter_mm: Decimal, dims: dict[str, Decimal | None]) -> Decimal:
    """Cut length of one bar in mm, rounded up as its standard asks; an entered length is kept as it is."""
    shape = find_shape(standard, code)
    missing = [d for d in shape["dimensions"] if dims.get(d) is None]
    if missing:
        raise BbsError(f"Shape {code} needs dimension(s) {', '.join(missing)}")
    limit = shape.get("max_b_of_a")
    if limit is not None and (dims["B"] or 0) > (dims["A"] or 0) * Decimal(str(limit)):
        raise BbsError(f"Shape {code} is only for a pitch B of at most {limit} x A; enter the cut length as OTHER")
    variables: dict[str, Any] = {d: dims.get(d) or Decimal("0") for d in DIMENSIONS}
    variables["dia"] = Decimal(diameter_mm)
    variables["r"] = bend_radius(standard, diameter_mm)
    try:
        value = safe_eval(shape["formula"], variables)
    except MeasurementError as exc:
        raise BbsError(f"Shape {code} formula cannot be evaluated: {exc}") from exc
    if value <= 0:
        raise BbsError(f"Shape {code} gives a cut length of {value} mm; check the dimensions")
    if shape.get("entered"):
        return value
    step = Decimal(load_standards()[standard]["round_up_mm"])
    # The formulas hold pi to a few digits, so a hair above a whole step is that step.
    return (value.quantize(Decimal("0.01")) / step).quantize(Decimal("1"), ROUND_CEILING) * step


def compute_row(
    *,
    standard: str,
    code: str,
    diameter_mm: Decimal,
    dims: dict[str, Decimal | None],
    members_count: int,
    bars_per_member: int,
    kept_length_mm: Decimal | None = None,
) -> dict[str, Decimal]:
    """Cut length, unit weight, total length and weight of one schedule row.

    ``kept_length_mm`` is the stored length of a bar whose shape is not being edited.
    """
    length = cut_length(standard, code, diameter_mm, dims) if kept_length_mm is None else kept_length_mm
    uw = unit_weight(diameter_mm)
    total_m = (length * members_count * bars_per_member / 1000).quantize(Decimal("0.001"))
    return {
        "cut_length_mm": length,
        "unit_weight_kg_m": uw,
        "total_length_m": total_m,
        "weight_kg": (total_m * uw).quantize(Decimal("0.001"), ROUND_HALF_UP),
    }


def totals_by_diameter(rows: list[Any]) -> list[dict[str, Any]]:
    """Bars, length and weight per diameter, smallest diameter first."""
    acc: dict[Decimal, dict[str, Any]] = {}
    for row in rows:
        key = Decimal(format(Decimal(row.diameter_mm).normalize(), "f"))
        t = acc.setdefault(
            key, {"diameter_mm": key, "bar_count": 0, "total_length_m": Decimal("0"), "weight_kg": Decimal("0")}
        )
        t["bar_count"] += row.members_count * row.bars_per_member
        t["total_length_m"] += Decimal(row.total_length_m)
        t["weight_kg"] += Decimal(row.weight_kg)
    return [acc[k] for k in sorted(acc)]


CSV_COLUMNS = (
    "member",
    "bar_mark",
    "shape_standard",
    "shape_code",
    "diameter_mm",
    "dim_a",
    "dim_b",
    "dim_c",
    "dim_d",
    "dim_e",
    "members_count",
    "bars_per_member",
    "cut_length_mm",
    "total_length_m",
    "unit_weight_kg_m",
    "weight_kg",
    "steel_grade",
    "lap_length_mm",
    "notes",
)


def render_csv(rows: list[Any]) -> str:
    """The schedule as CSV, one row per bar mark, totals per diameter below."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        writer.writerow(["" if getattr(row, c) is None else neutralise_formula(getattr(row, c)) for c in CSV_COLUMNS])
    writer.writerow([])
    writer.writerow(["diameter_mm", "bar_count", "total_length_m", "weight_kg"])
    for t in totals_by_diameter(rows):
        writer.writerow([t["diameter_mm"], t["bar_count"], t["total_length_m"], t["weight_kg"]])
    return buf.getvalue()
