"""Quantity factor on BOQ positions: net quantity x factor = priced quantity.

Waste, bulking or swell, laps and overbreak are all a multiplier on a measured
net quantity. The measured value stays on the line as ``net_quantity`` and the
priced value stays in ``quantity``, so every total, export and report that
reads ``quantity`` keeps pricing exactly what it priced before.

A line is in factor mode when ``net_quantity`` is not NULL. Its factor comes
from the first of: the line's own ``quantity_factor``, the nearest enclosing
section's ``quantity_factor``, the bill's default in ``metadata.quantity_factor``,
and finally 1. A line with ``net_quantity`` NULL had its quantity entered
directly and no factor touches it.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

FACTOR_MIN_EXCLUSIVE = Decimal("0")
FACTOR_MAX = Decimal("10")
ONE = Decimal("1")

FactorSource = Literal["position", "section", "boq", "default"]

#: Metadata key on the bill that holds its default factor.
BOQ_FACTOR_KEY = "quantity_factor"


def parse_factor(value: Any) -> Decimal | None:
    """Return ``value`` as a Decimal factor, or None when empty or not a number.

    Range is not checked here: storage refuses out-of-range values through the
    schema, and the validation rule reports any that arrive another way.
    """
    if value is None:
        return None
    if isinstance(value, float):
        value = repr(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        factor = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return factor if factor.is_finite() else None


def factor_in_range(factor: Decimal) -> bool:
    """True when ``0 < factor <= 10``."""
    return FACTOR_MIN_EXCLUSIVE < factor <= FACTOR_MAX


def resolve_factor(
    position_factor: Any,
    section_factors: Iterable[Any] = (),
    boq_factor: Any = None,
) -> tuple[Decimal, FactorSource]:
    """Resolve the effective factor of one line and where it came from.

    Args:
        position_factor: The line's own ``quantity_factor`` (None = inherit).
        section_factors: Factors of the enclosing sections, nearest first.
        boq_factor: The bill's default (``metadata.quantity_factor``).

    Returns:
        ``(factor, source)`` with source one of position, section, boq, default.
    """
    own = parse_factor(position_factor)
    if own is not None:
        return own, "position"
    for value in section_factors:
        parsed = parse_factor(value)
        if parsed is not None:
            return parsed, "section"
    bill = parse_factor(boq_factor)
    if bill is not None:
        return bill, "boq"
    return ONE, "default"


def priced_quantity(net_quantity: Any, factor: Decimal) -> str:
    """``net x factor`` quantised to 4 dp, the storage precision of ``quantity``."""
    net = parse_factor(net_quantity) or Decimal("0")
    return str((net * factor).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def section_chain(position: Any, by_id: dict[Any, Any]) -> list[Any]:
    """``quantity_factor`` of the enclosing sections of ``position``, nearest first."""
    chain: list[Any] = []
    seen: set[Any] = set()
    parent_id = getattr(position, "parent_id", None)
    while parent_id is not None and parent_id not in seen:
        seen.add(parent_id)
        parent = by_id.get(parent_id)
        if parent is None:
            break
        chain.append(getattr(parent, "quantity_factor", None))
        parent_id = getattr(parent, "parent_id", None)
    return chain
