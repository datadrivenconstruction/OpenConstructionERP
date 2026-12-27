# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Arithmetic of one reinforced member: tie zones, tie counts, cutting list.

Worked example, a column 3,000 mm high: zones of 600 mm at 100, 1,800 mm at 200
and 600 mm at 100 have 6 + 9 + 6 spaces, so 21 spaces and 22 ties.

Sources: cut lengths come from ``bbs`` (BS 8666:2020, table 5 for the shape formula
and table 2 for the bend radius). The tie count is plain division, spaces + 1 with a
tie at both ends of the zones, and belongs to no standard.

No code limit for spacing, laps or seismic zones is applied here; those values
are national and belong to packs. Pure and ORM-free.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from typing import Any

ZERO = Decimal("0")


def zone_layout(length_mm: Decimal, spacing_mm: Decimal) -> dict[str, Any]:
    """Spaces in one zone.

    A length that is not a multiple of the spacing gets one more space, so the
    ties never end up further apart than drawn, and ``even`` is False with the
    spacing that results.
    """
    exact = length_mm / spacing_mm
    spaces = int(exact.to_integral_value(ROUND_CEILING))
    return {
        "length_mm": length_mm,
        "spacing_mm": spacing_mm,
        "spaces": spaces,
        "even": length_mm % spacing_mm == 0,
        "actual_spacing_mm": (length_mm / spaces).quantize(Decimal("0.1"), ROUND_HALF_UP),
    }


def tie_layout(zones: Sequence[tuple[Decimal, Decimal]]) -> dict[str, Any] | None:
    """Every zone with the ties per set over the whole member; None without zones.

    Neighbouring zones share the tie between them, hence one tie more than spaces.
    """
    if not zones:
        return None
    rows = [zone_layout(length, spacing) for length, spacing in zones]
    return {
        "zones": rows,
        "tie_count": sum(z["spaces"] for z in rows) + 1,
        "total_length_mm": sum((z["length_mm"] for z in rows), ZERO),
    }


def tie_checks(tie_count: int, ties: Sequence[tuple[str, int]], bars: Sequence[Any]) -> list[dict[str, Any]]:
    """Ties the zones need against the ties scheduled per member, for each tie bar mark.

    ``ties`` holds the bar mark and how many of it are placed at each tie position,
    so an inner tie used twice per position needs twice the count.
    """
    scheduled = {b.bar_mark: b.bars_per_member for b in bars}
    return [
        {
            "bar_mark": mark,
            "per_set": per_set,
            "expected": tie_count * per_set,
            "scheduled": scheduled.get(mark, 0),
            "difference": scheduled.get(mark, 0) - tie_count * per_set,
        }
        for mark, per_set in ties
    ]


def cutting_list(bars: Sequence[Any]) -> list[dict[str, Any]]:
    """Pieces to cut, grouped by diameter, steel grade and cut length, longest first within a diameter."""
    acc: dict[tuple[Decimal, str, Decimal], dict[str, Any]] = {}
    for bar in bars:
        dia, length = Decimal(f"{Decimal(bar.diameter_mm).normalize():f}"), Decimal(bar.cut_length_mm)
        grade = bar.steel_grade or ""
        row = acc.setdefault(
            (dia, grade, -length),
            {
                "diameter_mm": dia,
                "steel_grade": grade or None,
                "cut_length_mm": length,
                "bar_marks": [],
                "pieces": 0,
                "total_length_m": ZERO,
                "weight_kg": ZERO,
            },
        )
        row["bar_marks"].append(bar.bar_mark)
        row["pieces"] += bar.members_count * bar.bars_per_member
        row["total_length_m"] += Decimal(bar.total_length_m)
        row["weight_kg"] += Decimal(bar.weight_kg)
    return [acc[key] for key in sorted(acc)]
