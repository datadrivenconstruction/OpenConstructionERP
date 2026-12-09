"""Delta ledger between two takeoff revisions: quantities per condition and money per BOQ position (pure).

Input is the compare rows the takeoff service already builds (one per matched
measurement: old/new value, unit, group, linked position, deduction flag) plus
each position's unit rate. Rules that keep the numbers honest:

* Quantities are never summed across units: a condition is ``(group, unit)``.
* A deduction subtracts. Its change is priced with the opposite sign.
* Money is ``delta quantity x unit rate`` per position, so added and removed
  measurements are priced too (the per-row compare only prices modified rows).
* A position whose measurements are in more than one unit gets no money figure
  (``mixed_units``): one rate cannot price two units.
* Money is never added across currencies; totals are keyed by currency.
* An AI proposal nobody accepted is not a quantity of either revision.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

CENT = Decimal("0.01")


def _dec(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        d = Decimal(repr(value) if isinstance(value, float) else str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _q(d: Decimal, places: str = "0.0001") -> str:
    return str(d.quantize(Decimal(places), rounding=ROUND_HALF_UP))


def _money(d: Decimal) -> str:
    return str(d.quantize(CENT, rounding=ROUND_HALF_UP))


def build_ledger(
    rows: list[dict[str, Any]],
    positions: dict[str, dict[str, Any]] | None = None,
    rates: dict[str, tuple[Any, str | None]] | None = None,
) -> dict[str, Any]:
    """Conditions, positions and totals for a list of compare rows.

    ``positions``: id -> ``{ordinal, description, unit, quantity}``.
    ``rates``: id -> ``(unit_rate, currency)``; a missing or zero rate leaves the position unpriced.
    """
    positions = positions or {}
    rates = rates or {}
    conds: dict[tuple[str, str], dict[str, Any]] = {}
    pos: dict[str, dict[str, Any]] = {}

    for row in rows:
        if (row.get("review_status") or "confirmed") != "confirmed":
            continue
        change = row.get("change_type")
        sign = Decimal(-1) if row.get("is_deduction") else Decimal(1)
        old = (_dec(row.get("old_value")) or Decimal(0)) * sign
        new = (_dec(row.get("new_value")) or Decimal(0)) * sign
        unit = str(row.get("measurement_unit") or "")
        group = str(row.get("group_name") or "General")
        pid = row.get("linked_boq_position_id")

        c = conds.setdefault(
            (group, unit),
            {
                "group_name": group,
                "unit": unit,
                "old": Decimal(0),
                "new": Decimal(0),
                "added": 0,
                "removed": 0,
                "modified": 0,
                "unchanged": 0,
                "cost": Decimal(0),
                "priced_rows": 0,
                "unpriced_rows": 0,
                "currencies": set(),
            },
        )
        c["old"] += old
        c["new"] += new
        if change in ("added", "removed", "modified", "unchanged"):
            c[change] += 1
        if change != "unchanged":
            rate, cur = rates.get(pid, (None, None)) if pid else (None, None)
            r = _dec(rate)
            if r is not None and r != 0 and pid:
                c["cost"] += (new - old) * r
                c["priced_rows"] += 1
                if cur:
                    c["currencies"].add(cur)
            else:
                c["unpriced_rows"] += 1

        if pid:
            p = pos.setdefault(
                pid, {"old": Decimal(0), "new": Decimal(0), "units": set(), "rows": 0, "changed": 0, "pending": 0}
            )
            p["old"] += old
            p["new"] += new
            p["units"].add(unit)
            p["rows"] += 1
            p["changed"] += 1 if change != "unchanged" else 0
            p["pending"] += 1 if row.get("carry_status") == "needs_review" else 0

    condition_out = []
    for (group, unit), c in sorted(conds.items()):
        cur = sorted(c["currencies"])
        condition_out.append(
            {
                "group_name": group,
                "unit": unit,
                "old_quantity": _q(c["old"]),
                "new_quantity": _q(c["new"]),
                "delta_quantity": _q(c["new"] - c["old"]),
                "added": c["added"],
                "removed": c["removed"],
                "modified": c["modified"],
                "unchanged": c["unchanged"],
                "cost_impact": _money(c["cost"]) if c["priced_rows"] and len(cur) <= 1 else None,
                "cost_currency": cur[0] if len(cur) == 1 else None,
                "unpriced_rows": c["unpriced_rows"],
            }
        )

    position_out = []
    totals: dict[str, Decimal] = {}
    unpriced_positions = 0
    for pid, p in pos.items():
        info = positions.get(pid) or {}
        rate, cur = rates.get(pid, (None, None))
        r = _dec(rate)
        mixed = len(p["units"]) > 1
        delta = p["new"] - p["old"]
        cost: Decimal | None = None
        if r is not None and r != 0 and not mixed:
            cost = delta * r
            if p["changed"]:
                totals[cur or ""] = totals.get(cur or "", Decimal(0)) + cost
        elif p["changed"]:
            unpriced_positions += 1
        position_out.append(
            {
                "position_id": pid,
                "ordinal": info.get("ordinal"),
                "description": info.get("description"),
                "unit": info.get("unit") or (next(iter(p["units"])) if len(p["units"]) == 1 else None),
                "boq_quantity": info.get("quantity"),
                "old_quantity": _q(p["old"]),
                "new_quantity": _q(p["new"]),
                "delta_quantity": _q(delta),
                "unit_rate": str(r) if r is not None else None,
                "cost_impact": _money(cost) if cost is not None else None,
                "cost_currency": cur if cost is not None else None,
                "mixed_units": mixed,
                "measurements": p["rows"],
                "changed_measurements": p["changed"],
                "carried_pending": p["pending"],
            }
        )
    position_out.sort(key=lambda d: (str(d.get("ordinal") or ""), d["position_id"]))

    return {
        "conditions": condition_out,
        "positions": position_out,
        "totals": [{"currency": k or None, "cost_impact": _money(v)} for k, v in sorted(totals.items())],
        "unpriced_positions": unpriced_positions,
        "changed_rows": sum(1 for r in rows if r.get("change_type") not in (None, "unchanged")),
    }
