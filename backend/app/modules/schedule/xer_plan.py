# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure reading helpers for a P6 XER file: WBS tree order and hour-to-day counts.

No database and no FastAPI types. The import route walks :func:`plan_rows`
so that the PROJWBS tree becomes parent/child activities instead of a flat
task list, and converts P6 hours with the task's own calendar.
"""

from __future__ import annotations

import html
import re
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


#: P6 ``rsrc_type`` -> our resource type (the one ``boq_followup`` counts).
RESOURCE_TYPES: dict[str, str] = {"RT_Labor": "labor", "RT_Equip": "equipment", "RT_Mat": "material"}
_PER_PROJECT = ("TASK", "PROJWBS", "TASKRSRC", "TASKMEMO")
_TAG = re.compile(r"<[^>]+>")


def select_project(tables: dict[str, list[dict[str, str]]]) -> dict[str, Any]:
    """Keep one project of a multi-project XER; say which were left out.

    The first project flagged for export (``export_flag`` = Y) wins, else the
    first PROJECT row. Returns ``tables`` filtered to it, its ``project`` row,
    the ``skipped`` project names and the count of ``cross_links`` (TASKPRED
    rows reaching into another project), which are dropped with the rest.
    """
    projects = tables.get("PROJECT", [])
    if len(projects) <= 1:
        return {"tables": tables, "project": projects[0] if projects else {}, "skipped": [], "cross_links": 0}
    flagged = [p for p in projects if (p.get("export_flag") or "").upper() == "Y"]
    keep = (flagged or projects)[0]
    pid = keep.get("proj_id", "")
    out = dict(tables)
    for name in _PER_PROJECT:
        if name in tables:
            out[name] = [r for r in tables[name] if r.get("proj_id", pid) == pid]
    task_ids = {t.get("task_id") for t in out.get("TASK", [])}
    preds = tables.get("TASKPRED", [])
    out["TASKPRED"] = [p for p in preds if p.get("task_id") in task_ids and p.get("pred_task_id") in task_ids]
    cross = sum(1 for p in preds if (p.get("task_id") in task_ids) != (p.get("pred_task_id") in task_ids))
    skipped = [p.get("proj_short_name") or p.get("proj_id", "") for p in projects if p is not keep]
    return {"tables": out, "project": keep, "skipped": skipped, "cross_links": cross}


def task_notes(tables: dict[str, list[dict[str, str]]]) -> dict[str, str]:
    """Plain text of each task's notebook entries (TASKMEMO, HTML stripped), by task id."""
    notes: dict[str, list[str]] = {}
    for row in tables.get("TASKMEMO", []):
        text = html.unescape(_TAG.sub(" ", (row.get("task_memo") or "").replace("<br>", "\n")))
        text = "\n".join(" ".join(line.split()) for line in text.splitlines()).strip()
        if text:
            notes.setdefault(row.get("task_id", ""), []).append(text)
    return {k: "\n\n".join(v) for k, v in notes.items()}


def task_assignments(tables: dict[str, list[dict[str, str]]]) -> dict[str, list[dict[str, Any]]]:
    """TASKRSRC rows by task id, each with the RSRC name and type, units, quantity and cost.

    ``units`` is P6's ``target_qty_per_hr`` (1.0 = one full resource); a row
    whose resource is not in RSRC keeps its id as the name, so nothing is dropped.
    """
    rsrc = {r.get("rsrc_id", ""): r for r in tables.get("RSRC", [])}
    out: dict[str, list[dict[str, Any]]] = {}
    for row in tables.get("TASKRSRC", []):
        rid = row.get("rsrc_id", "")
        res = rsrc.get(rid, {})
        out.setdefault(row.get("task_id", ""), []).append(
            {
                "rsrc_id": rid,
                "name": (res.get("rsrc_name") or res.get("rsrc_short_name") or f"Resource {rid}").strip(),
                "type": RESOURCE_TYPES.get(res.get("rsrc_type") or row.get("rsrc_type") or "", "labor"),
                "units": _num(row.get("target_qty_per_hr")),
                "qty": _num(row.get("target_qty")),
                "cost": _num(row.get("target_cost")),
                "known": bool(res),
            }
        )
    return out


def _num(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None
