# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Linked occurrences of a recurring line (issue #593).

A bill often carries the same work several times: the same wall in every
storey, the same door in every flat. Each occurrence is its own line with its
own quantity, but the estimator prices the work once. Lines linked as peers
share one ``link_group_id`` and ``link_role='peer'``. Unlike a master and its
instances (#127) none of them owns the definition: an edit of any peer reaches
the others, and editing a peer never detaches it.

What travels is the definition of the work, never the occurrence:

* columns: description, unit, unit rate, classification;
* metadata: the keys in :data:`PEER_META_KEYS` (resources, cost item, assembly,
  price-list block, variant picks, long text), and only those the edit changed.

Quantity, model elements, measurement sources, comments, custom columns,
reference code and the resource quantity basis (#555) stay on each line. A
``per_position`` peer keeps its own whole-line resource quantities, rebuilt
from the shared norms and its own quantity.

Everything here is pure and database-free.
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from app.modules.boq.price_list_carry import PRICE_LIST_KEY
from app.modules.boq.resource_basis import ROW_POSITION_QUANTITY_KEY, apply_resource_basis
from app.modules.boq.resource_norms import UNIT_RATE_KEPT_KEY

#: ``link_role`` of a linked occurrence.
PEER = "peer"

#: Largest number of lines one link request may take.
MAX_PEER_LINK_IDS = 500

#: Position columns an edit of one peer sends to the others.
PEER_FIELDS: tuple[str, ...] = ("description", "unit", "unit_rate", "classification")

#: Metadata keys that describe the work rather than one occurrence of it.
PEER_META_KEYS: frozenset[str] = frozenset(
    {
        "resources",
        "resource_breakdown",
        UNIT_RATE_KEPT_KEY,
        "cost_item_id",
        "cost_item_unit",
        "cost_item_currency",
        PRICE_LIST_KEY,
        "assembly_id",
        "assembly_code",
        "applied_assembly",
        "parameters",
        "parameter_values",
        "norm_id",
        "work_key",
        "component_tax",
        "currency",
        "currency_converted",
        "currency_mismatch",
        "variant",
        "variant_default",
        "variant_snapshot",
        "gaeb_long_text",
    }
)


def shared_rows(rows: Any) -> list[Any] | None:
    """Resource rows as the group shares them: the norms, without whole-line quantities."""
    if not isinstance(rows, list):
        return None
    out: list[Any] = []
    for row in rows:
        if isinstance(row, dict):
            out.append({k: copy.deepcopy(v) for k, v in row.items() if k != ROW_POSITION_QUANTITY_KEY})
        else:
            out.append(row)
    return out


def _shared_value(key: str, value: Any) -> Any:
    return shared_rows(value) if key == "resources" else value


def changed_meta_keys(before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> set[str]:
    """The definition keys whose value differs between two metadata blobs.

    A key that appeared or disappeared counts as changed. Resource rows are
    compared as the group shares them, so a new whole-line quantity on a
    ``per_position`` line alone is not a change of the definition.
    """
    b = before if isinstance(before, Mapping) else {}
    a = after if isinstance(after, Mapping) else {}
    changed: set[str] = set()
    for key in PEER_META_KEYS:
        if (key in b) != (key in a) or key in a and _shared_value(key, a[key]) != _shared_value(key, b[key]):
            changed.add(key)
    return changed


def peer_metadata(
    target: Mapping[str, Any] | None,
    source: Mapping[str, Any] | None,
    keys: Iterable[str],
    target_quantity: Any,
) -> dict[str, Any]:
    """The metadata of one peer after it takes ``keys`` from the edited line.

    Every other key of the target stays as it was. When the resources travel,
    the target keeps its own basis: a ``per_position`` target rebuilds its
    whole-line quantities from the shared norms and its own quantity.
    """
    out = dict(target) if isinstance(target, Mapping) else {}
    src = source if isinstance(source, Mapping) else {}
    moved = [k for k in keys if k in PEER_META_KEYS]
    for key in moved:
        if key in src:
            out[key] = shared_rows(src[key]) if key == "resources" else copy.deepcopy(src[key])
        else:
            out.pop(key, None)
    if "resources" in moved:
        apply_resource_basis(out, target_quantity)
    return out


def same_rate(a: Any, b: Any) -> bool:
    """Whether two stored rates are the same amount (``"12.5000"`` equals ``12.5``)."""
    if a == b:
        return True
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except (InvalidOperation, ValueError, TypeError):
        return False


def same_unit(a: Any, b: Any) -> bool:
    """Units compare without case and surrounding blanks."""
    return str(a or "").strip().casefold() == str(b or "").strip().casefold()
