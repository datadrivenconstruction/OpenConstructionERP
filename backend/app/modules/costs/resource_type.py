"""Resource type of a cost item: labour, material, equipment, subcontractor or other.

A catalogue item stores its type in ``classification["resource_type"]`` using the
shared cost-type vocabulary (``app.core.cost_types``), so no column or migration is
needed and the value travels with the item into the bill of quantities.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from app.core.cost_types import (
    COST_TYPES,
    EQUIPMENT,
    LABOR,
    MATERIAL,
    OTHER,
    SUBCONTRACTOR,
    normalize_cost_type,
)

CLASSIFICATION_KEY = "resource_type"

# Single-letter and abbreviated codes spreadsheets use in a "type" column.
_SHORT_CODES: dict[str, str] = {
    "l": LABOR,
    "lab": LABOR,
    "m": MATERIAL,
    "mat": MATERIAL,
    "e": EQUIPMENT,
    "eq": EQUIPMENT,
    "equip": EQUIPMENT,
    "p": EQUIPMENT,
    "s": SUBCONTRACTOR,
    "sub": SUBCONTRACTOR,
    "subcon": SUBCONTRACTOR,
    "o": OTHER,
    "oth": OTHER,
}

_TRAILING_COST = re.compile(r"[\s_-]+costs?$")


def parse_resource_type(raw: object) -> str | None:
    """The cost type a spelling names (``Labour``, ``L``, ``Plant``), or ``None`` when it names none."""
    text = str(raw or "").strip().lower()
    if not text:
        return None
    text = _TRAILING_COST.sub("", text)
    return normalize_cost_type(text) or _SHORT_CODES.get(text)


def resource_type_of(classification: Mapping[str, Any] | None) -> str | None:
    """The stored resource type of an item's classification, ``None`` when it has none."""
    if not classification:
        return None
    return parse_resource_type(classification.get(CLASSIFICATION_KEY))


def normalize_classification(classification: dict[str, str]) -> dict[str, str]:
    """Canonicalise ``classification["resource_type"]``; drop it when empty.

    Raises:
        ValueError: when the value names no known resource type.
    """
    if CLASSIFICATION_KEY not in classification:
        return classification
    raw = classification[CLASSIFICATION_KEY]
    out = {k: v for k, v in classification.items() if k != CLASSIFICATION_KEY}
    if not str(raw or "").strip():
        return out
    parsed = parse_resource_type(raw)
    if parsed is None:
        raise ValueError(f"resource_type must be one of {', '.join(COST_TYPES)}")
    out[CLASSIFICATION_KEY] = parsed
    return out
