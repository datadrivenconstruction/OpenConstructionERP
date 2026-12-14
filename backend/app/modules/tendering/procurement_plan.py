# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The procurement plan of a bill: which trades are out to tender, which are awarded, what is left.

A bill of quantities is bought in pieces. This module answers, per bill and
without a database, the question the buyer asks before and during the tender
phase: which top-level sections (trades) have no package yet, which lines sit in
more than one package, and how each package's award compares with the budget of
the lines it covers.

It reads only position ids, parent links and totals, so it behaves the same for
a bill built from the platform's own design tools as for one imported from IFC
or GAEB. Packages that split a line by cost component (labour only, material
only) may legitimately share a line and are not flagged as overlapping.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from app.modules.tendering.gaeb_package import package_line_ids
from app.modules.tendering.package_contents import read_scope

__all__ = ["CANCELLED", "build_plan", "unpackaged_section_ids"]

CANCELLED = "cancelled"
_AWARDED = frozenset({"awarded", "closed"})


def _dec(value: object) -> Decimal:
    try:
        d = Decimal(str(value)) if value not in (None, "") else Decimal("0")
    except (InvalidOperation, ValueError, TypeError):
        return Decimal("0")
    return d if d.is_finite() else Decimal("0")


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def _bill_line(position: Any) -> bool:
    from app.modules.tendering.service import _is_bill_line

    return _is_bill_line(position)


def _section_lines(positions: list[Any]) -> dict[str, tuple[Any, list[Any]]]:
    """Top-level rows of the bill, each with the priceable lines beneath it (or itself)."""
    by_id = {str(p.id): p for p in positions}
    parent = {pid: (str(p.parent_id) if getattr(p, "parent_id", None) else None) for pid, p in by_id.items()}

    def root(pid: str) -> str:
        seen: set[str] = set()
        while parent.get(pid) and pid not in seen:
            seen.add(pid)
            pid = parent[pid] or pid
        return pid

    out: dict[str, tuple[Any, list[Any]]] = {pid: (p, []) for pid, p in by_id.items() if parent.get(pid) is None}
    for pid, p in by_id.items():
        r = root(pid)
        if r in out and _bill_line(p):
            out[r][1].append(p)
    return out


def build_plan(positions: Iterable[Any], packages: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Compare a bill with the packages raised over it.

    Args:
        positions: Every position of the bill, headers included.
        packages: One mapping per package: ``id``, ``name``, ``status``,
            ``metadata`` and ``awarded_total`` (the accepted bid's total, or
            None before an award).

    Returns:
        ``sections`` (per top-level row: budget, packages, state), ``packages``
        (per live package: budget, awarded total, delta), ``overlaps`` (line ids
        in several whole-line packages) and ``totals``. Money is Decimal text.
    """
    pos = list(positions)
    sections = _section_lines(pos)
    line_total = {str(p.id): _dec(getattr(p, "total", 0)) for _, lines in sections.values() for p in lines}
    live = [p for p in packages if str(p.get("status") or "") != CANCELLED]

    scope: dict[str, set[str]] = {}
    split: dict[str, bool] = {}
    for pk in live:
        pid = str(pk["id"])
        scope[pid] = package_line_ids(pos, pk.get("metadata")) & set(line_total)
        split[pid] = read_scope(pk.get("metadata")) is not None

    owners: dict[str, list[str]] = {}
    for pid, ids in scope.items():
        for line_id in ids:
            owners.setdefault(line_id, []).append(pid)
    overlaps = sorted(lid for lid, who in owners.items() if len(who) > 1 and not any(split[w] for w in who))

    pk_by_id = {str(pk["id"]): pk for pk in live}
    rows: list[dict[str, Any]] = []
    for sid, (head, lines) in sections.items():
        if not lines:
            continue
        ids = {str(p.id) for p in lines}
        budget = sum((line_total[i] for i in ids), Decimal("0"))
        touching = [pid for pid, s in scope.items() if s & ids]
        covered = {i for i in ids if i in owners}
        statuses = {str(pk_by_id[pid].get("status") or "") for pid in touching}
        if not covered:
            state = "unpackaged"
        elif covered != ids:
            state = "partial"
        elif statuses and statuses <= _AWARDED:
            state = "awarded"
        else:
            state = "out_to_tender"
        rows.append(
            {
                "section_id": sid,
                "ordinal": str(getattr(head, "ordinal", "") or ""),
                "description": str(getattr(head, "description", "") or ""),
                "line_count": len(ids),
                "covered_line_count": len(covered),
                "budget": _money(budget),
                "state": state,
                "package_ids": touching,
            }
        )
    rows.sort(key=lambda r: (r["ordinal"], r["description"]))

    pk_rows: list[dict[str, Any]] = []
    awarded_sum = Decimal("0")
    awarded_budget = Decimal("0")
    for pk in live:
        pid = str(pk["id"])
        budget = sum((line_total[i] for i in scope[pid]), Decimal("0"))
        raw = pk.get("awarded_total")
        awarded = _dec(raw) if raw is not None and str(pk.get("status")) in _AWARDED else None
        delta = None if awarded is None else awarded - budget
        if awarded is not None:
            awarded_sum += awarded
            awarded_budget += budget
        pk_rows.append(
            {
                "package_id": pid,
                "name": str(pk.get("name") or ""),
                "status": str(pk.get("status") or ""),
                "line_count": len(scope[pid]),
                "budget": _money(budget),
                "awarded_total": None if awarded is None else _money(awarded),
                "delta": None if delta is None else _money(delta),
                "delta_pct": None
                if delta is None or budget == 0
                else str((delta / budget * 100).quantize(Decimal("0.1"))),
            }
        )

    bill_budget = sum(line_total.values(), Decimal("0"))
    uncovered = sum((Decimal(r["budget"]) for r in rows if r["state"] == "unpackaged"), Decimal("0"))
    return {
        "sections": rows,
        "packages": pk_rows,
        "overlaps": overlaps,
        "totals": {
            "budget": _money(bill_budget),
            "unpackaged_budget": _money(uncovered),
            "awarded_total": _money(awarded_sum),
            "awarded_budget": _money(awarded_budget),
            "awarded_delta": _money(awarded_sum - awarded_budget),
            "section_count": len(rows),
            "unpackaged_section_count": sum(1 for r in rows if r["state"] == "unpackaged"),
        },
    }


def unpackaged_section_ids(plan: Mapping[str, Any]) -> list[str]:
    """Top-level rows no live package touches, in bill order: the ones a split should cover."""
    return [r["section_id"] for r in plan["sections"] if r["state"] == "unpackaged"]
