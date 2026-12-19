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
from datetime import date, timedelta
from typing import Any

DEFAULT_HOURS_PER_DAY = 8.0

# PROJECT column that says which calendar TASKPRED.lag_hr_cnt is counted on.
LAG_CALENDAR_FIELD = "sched_calendar_on_relationship_lag"
LAG_PREDECESSOR, LAG_SUCCESSOR, LAG_24_HOUR, LAG_PROJECT = (
    "rcal_Predecessor",
    "rcal_Successor",
    "rcal_24Hour",
    "rcal_ProjDefault",
)
LAG_RULES = (LAG_PREDECESSOR, LAG_SUCCESSOR, LAG_24_HOUR, LAG_PROJECT)
# ScheduleRelationship.metadata key; "elapsed" marks a lag counted in calendar days.
LAG_FORMAT_KEY = "lag_format"
LAG_ELAPSED = "elapsed"


def lag_rule(project_row: dict[str, Any] | None) -> str:
    """The project's lag calendar rule; P6 defaults to the predecessor's calendar."""
    value = str((project_row or {}).get(LAG_CALENDAR_FIELD) or "")
    return value if value in LAG_RULES else LAG_PREDECESSOR


def lag_hours_per_day(rule: str, pred_hpd: float, succ_hpd: float, project_hpd: float) -> float:
    """Hours in one lag day under ``rule``: 24 for elapsed, else the chosen calendar's day."""
    if rule == LAG_24_HOUR:
        return 24.0
    if rule == LAG_SUCCESSOR:
        return succ_hpd
    if rule == LAG_PROJECT:
        return project_hpd
    return pred_hpd


def is_elapsed_lag(metadata: dict[str, Any] | None) -> bool:
    """True when a relationship's lag was recorded as calendar (elapsed) days."""
    return isinstance(metadata, dict) and metadata.get(LAG_FORMAT_KEY) == LAG_ELAPSED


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


_DAY_MARK = re.compile(r"\(0\|\|([1-7])\(\)")
_EXC_MARK = re.compile(r"\(0\|\|\d+\(d\|(\d+)\)")
_PERIOD = re.compile(r"s\|(\d{1,2}):(\d{2})\|f\|(\d{1,2}):(\d{2})")
#: P6 day number 1..7 is Sunday..Saturday; ours is Monday=0..Sunday=6.
_P6_DAY_TO_WEEKDAY = {"1": 6, "2": 0, "3": 1, "4": 2, "5": 3, "6": 4, "7": 5}
_P6_EPOCH = date(1899, 12, 30)


def parse_clndr_data(text: str | None) -> dict[str, Any] | None:
    """Working weekdays, non-working exception dates and day hours of a P6 ``clndr_data`` blob.

    Returns None when the blob states no weekdays, so the caller keeps its default.
    """
    if not text or "DaysOfWeek" not in text:
        return None
    week, _, exceptions = text.partition("Exceptions")
    week = week[week.index("DaysOfWeek") :]
    marks = list(_DAY_MARK.finditer(week))
    work_days: set[int] = set()
    hours: list[float] = []
    for i, m in enumerate(marks):
        segment = week[m.end() : marks[i + 1].start() if i + 1 < len(marks) else len(week)]
        spans = [(int(a) * 60 + int(b), int(c) * 60 + int(d)) for a, b, c, d in _PERIOD.findall(segment)]
        if spans:
            work_days.add(_P6_DAY_TO_WEEKDAY[m.group(1)])
            hours.append(sum((f if f > s else f + 1440) - s for s, f in spans) / 60)
    holidays: list[str] = []
    exc = list(_EXC_MARK.finditer(exceptions))
    for i, m in enumerate(exc):
        segment = exceptions[m.end() : exc[i + 1].start() if i + 1 < len(exc) else len(exceptions)]
        if not _PERIOD.search(segment):
            holidays.append((_P6_EPOCH + timedelta(days=int(m.group(1)))).isoformat())
    return {
        "work_days": sorted(work_days),
        "holidays": sorted(set(holidays)),
        "hours_per_day": max(hours) if hours else None,
    }


def build_clndr_data(work_days: list[int], holidays: list[str], hours_per_day: float) -> str:
    """The inverse of :func:`parse_clndr_data`: one shift from 08:00 per working day."""
    end = 8 * 60 + round(hours_per_day * 60)
    period = f"(0||0(s|08:00|f|{end // 60 % 24:02d}:{end % 60:02d})())"
    days = "".join(f"(0||{p6}()({period if wd in work_days else ''}))" for p6, wd in sorted(_P6_DAY_TO_WEEKDAY.items()))
    exc = "".join(f"(0||{i}(d|{(date.fromisoformat(h) - _P6_EPOCH).days})())" for i, h in enumerate(holidays))
    return f"(0||CalendarData()((0||DaysOfWeek()({days}))(0||VIEW(ShowTotal|Y)())(0||Exceptions()({exc}))))"
