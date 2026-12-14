# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""Actual hours of a resource assignment: approved Field Time, or a manual override."""

from __future__ import annotations

from decimal import Decimal

SOURCE_MANUAL = "manual"
SOURCE_FIELD_TIME = "field_time"
SOURCE_NONE = "none"


def resolve_actual_hours(
    field_time_h: Decimal | None,
    override_h: Decimal | None,
    *,
    has_field_time: bool,
) -> tuple[Decimal, str]:
    """Return (actual hours, source). A set override always wins, even when 0."""
    if override_h is not None:
        return override_h, SOURCE_MANUAL
    if has_field_time:
        return field_time_h or Decimal("0"), SOURCE_FIELD_TIME
    return Decimal("0"), SOURCE_NONE
