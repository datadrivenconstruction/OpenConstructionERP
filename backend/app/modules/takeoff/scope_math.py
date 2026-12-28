# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""What a scope list says about a takeoff: state, quantity and progress. Pure, no database.

Every item of the list is something the estimate must account for. Its state is read from the measurements of
its group and never typed: no measurement means pending, a measurement means measured, every measurement
confirmed means reviewed. Only "excluded" and "unresolved" are decisions of a person.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Any

from app.modules.boq.units import normalise_unit

OWN, SUBCONTRACT, OTHERS, EXCLUDED, UNRESOLVED = "own", "subcontract", "others", "excluded", "unresolved"
RESPONSIBILITIES = (OWN, SUBCONTRACT, OTHERS, EXCLUDED, UNRESOLVED)

PENDING, MEASURED, REVIEWED = "pending", "measured", "reviewed"
STATUSES = (PENDING, MEASURED, REVIEWED, UNRESOLVED, EXCLUDED)

# Marks on a sheet (cloud, arrow, text, highlight) share the table but carry no quantity.
_QUANTITY_TYPES = frozenset({"distance", "polyline", "area", "rectangle", "volume", "count"})
# One unit under several names: a counted piece, and a metre run.
_SAME_UNIT = {"ea": "pcs", "lm": "m"}


def group_key(name: str | None) -> str:
    """The name a group is matched by: blanks and case do not separate two groups."""
    return " ".join((name or "").split()).casefold()


def fold_unit(unit: str | None) -> str:
    """A unit in the form two units are compared in ("m²" and "sqm" are both "m2")."""
    text = (unit or "").strip().replace("²", "2").replace("³", "3")
    folded = normalise_unit(text) or text.casefold()
    return _SAME_UNIT.get(folded, folded)


def quantity_of(measurement: Any) -> Decimal | None:
    """The exact quantity of one measurement, always positive for a deduction too; None when it has none."""
    kind = (measurement.type or "").strip().lower()
    if kind == "count":
        value = measurement.count_value
    elif kind == "volume":
        value = measurement.volume if measurement.volume is not None else measurement.measurement_value
    else:
        value = measurement.measurement_value
    return None if value is None else Decimal(str(value))


def counts(measurement: Any) -> bool:
    """Whether a measurement belongs to the takeoff at all: rejected proposals and drawing marks do not."""
    return measurement.review_status != "rejected" and (measurement.type or "").strip().lower() in _QUANTITY_TYPES


def derive(responsibility: str, unit: str, measurements: Iterable[Any]) -> dict[str, Any]:
    """State and net quantity of one scope item from the measurements of its group.

    The quantity is the sum less the openings. It is None while the units disagree: adding metres to square
    metres would print a number that means nothing.
    """
    rows = [m for m in measurements if counts(m)]
    gross = [m for m in rows if not m.is_deduction and quantity_of(m) is not None]
    foreign = sorted(
        {(m.measurement_unit or "").strip() for m in rows if fold_unit(m.measurement_unit) != fold_unit(unit)}
    )
    if responsibility in (EXCLUDED, UNRESOLVED):
        status = responsibility
    elif not gross:
        status = PENDING
    elif all(m.review_status == "confirmed" and quantity_of(m) is not None for m in rows):
        status = REVIEWED
    else:
        status = MEASURED
    quantity = None
    if gross and not foreign:
        quantity = sum(
            (-(quantity_of(m) or Decimal(0)) if m.is_deduction else (quantity_of(m) or Decimal(0)) for m in rows),
            Decimal(0),
        )
    return {"status": status, "quantity": quantity, "measurement_count": len(rows), "foreign_units": foreign}


def progress(statuses: Sequence[str]) -> dict[str, int]:
    """How far the takeoff is: measured items of those in scope, excluded ones left out.

    The percentage is rounded down, so 100 means that nothing is open.
    """
    out = {s: statuses.count(s) for s in STATUSES}
    in_scope = len(statuses) - out[EXCLUDED]
    done = out[MEASURED] + out[REVIEWED]
    return {
        **out,
        "total": len(statuses),
        "in_scope": in_scope,
        "done": done,
        "percent": done * 100 // in_scope if in_scope else 0,
    }


def findings(items: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What is wrong with a derived list; ``rule`` is the validation rule, ``code`` the sentence to show."""
    out: list[dict[str, Any]] = []

    def add(item: Mapping[str, Any], rule: str, severity: str, code: str, **params: str) -> None:
        out.append(
            {
                "rule": rule,
                "severity": severity,
                "code": code,
                "item_id": str(item["id"]),
                "params": {"title": item["title"], **params},
            }
        )

    for item in items:
        if item["status"] in (PENDING, UNRESOLVED):
            add(item, "takeoff.scope.pending", "warning", item["status"])
        if item["foreign_units"] and item["status"] != EXCLUDED:
            units = ", ".join(item["foreign_units"])
            add(item, "takeoff.scope.unit_mismatch", "error", "unit_mismatch", unit=item["unit"], measured=units)
        if item["responsibility"] in (OTHERS, EXCLUDED):
            for line in item["boq_lines"]:
                if line["priced"]:
                    add(
                        item,
                        "takeoff.scope.priced_but_by_others",
                        "warning",
                        "priced_but_excluded" if item["responsibility"] == EXCLUDED else "priced_but_by_others",
                        line=line["ordinal"],
                    )
    return out
