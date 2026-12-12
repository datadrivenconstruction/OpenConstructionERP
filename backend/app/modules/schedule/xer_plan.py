# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure reading helpers for a P6 XER file: WBS tree order and hour-to-day counts.

No database and no FastAPI types. The import route walks :func:`plan_rows`
so that the PROJWBS tree becomes parent/child activities instead of a flat
task list, and converts P6 hours with the task's own calendar.
"""

from __future__ import annotations

from typing import Any

DEFAULT_HOURS_PER_DAY = 8.0


def hours_per_day(tables: dict[str, list[dict[str, str]]], clndr_id: str | None) -> float:
    """Working hours in one day of calendar ``clndr_id`` (8 when unknown)."""
    if clndr_id:
        for row in tables.get("CALENDAR", []):
            if row.get("clndr_id") == clndr_id:
                try:
                    value = float(row.get("day_hr_cnt") or 0)
                except ValueError:
                    value = 0.0
                if value > 0:
                    return value
    return DEFAULT_HOURS_PER_DAY


def hours_to_days(hours: float, hpd: float, *, at_least_one: bool = False) -> int:
    """Half-away-from-zero day count; ``at_least_one`` keeps real work off zero."""
    value = hours / hpd if hpd > 0 else 0.0
    days = int(value + 0.5) if value >= 0 else -int(-value + 0.5)
    if at_least_one and hours > 0:
        return max(1, days)
    return days


def plan_rows(tables: dict[str, list[dict[str, str]]]) -> list[dict[str, Any]]:
    """Depth-first rows: each WBS node (``kind`` ``wbs``) followed by its tasks.

    A WBS row carries ``parent`` (parent WBS id or None), ``code`` (dotted
    short-name chain) and ``row``; a task row carries ``parent`` (its WBS id
    when that node is kept, else None) and ``row``. The project root node
    (``proj_node_flag`` = Y) is not an activity, its children become top level.
    Tasks that sit under no known WBS node are appended at the end in file order.
    """
    wbs_rows = tables.get("PROJWBS", [])
    tasks = tables.get("TASK", [])
    if not wbs_rows:
        return [{"kind": "task", "parent": None, "code": "", "row": t} for t in tasks]

    by_id = {w.get("wbs_id", ""): w for w in wbs_rows}
    roots = {i for i, w in by_id.items() if (w.get("proj_node_flag") or "").upper() == "Y"}
    children: dict[str | None, list[dict[str, str]]] = {}
    for w in wbs_rows:
        wid = w.get("wbs_id", "")
        if wid in roots:
            continue
        pid = w.get("parent_wbs_id", "")
        children.setdefault(None if (pid in roots or pid not in by_id) else pid, []).append(w)
    tasks_by_wbs: dict[str, list[dict[str, str]]] = {}
    orphans: list[dict[str, str]] = []
    for t in tasks:
        wid = t.get("wbs_id", "")
        if wid in by_id and wid not in roots:
            tasks_by_wbs.setdefault(wid, []).append(t)
        else:
            orphans.append(t)

    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _walk(parent: str | None, prefix: str) -> None:
        for w in sorted(children.get(parent, []), key=lambda r: _seq(r.get("seq_num"))):
            wid = w.get("wbs_id", "")
            if wid in seen:
                continue
            seen.add(wid)
            short = (w.get("wbs_short_name") or "").strip() or wid
            code = f"{prefix}.{short}" if prefix else short
            out.append({"kind": "wbs", "id": wid, "parent": parent, "code": code, "row": w})
            for t in tasks_by_wbs.get(wid, []):
                out.append({"kind": "task", "parent": wid, "code": code, "row": t})
            _walk(wid, code)

    _walk(None, "")
    out.extend({"kind": "task", "parent": None, "code": "", "row": t} for t in orphans)
    placed = {r["row"].get("task_id") for r in out if r["kind"] == "task"}
    out.extend({"kind": "task", "parent": None, "code": "", "row": t} for t in tasks if t.get("task_id") not in placed)
    return out


def _seq(value: str | None) -> float:
    try:
        return float(value or 0)
    except ValueError:
        return 0.0
