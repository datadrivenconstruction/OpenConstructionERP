# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Write a schedule as a XER schedule exchange file.

Pure: activities, relationships and calendars in (ORM rows or anything with
the same attributes), XER text out. The inverse of the XER import: summary
activities become PROJWBS nodes, the rest TASK rows, links TASKPRED with the
lag in hours of the calendar the PROJECT row names, calendars CALENDAR rows with
``clndr_data``, resources RSRC and TASKRSRC, descriptions TASKMEMO. IDs a
previous XER import stored are reused, so a re-export matches the source.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.modules.schedule.xer_plan import (
    LAG_24_HOUR,
    LAG_CALENDAR_FIELD,
    LAG_PREDECESSOR,
    build_clndr_data,
    is_elapsed_lag,
    lag_hours_per_day,
    lag_rule,
)

_RES_TO_P6 = {"labor": "RT_Labor", "equipment": "RT_Equip", "material": "RT_Mat"}
_REL_TO_P6 = {"FS": "PR_FS", "FF": "PR_FF", "SS": "PR_SS", "SF": "PR_SF"}

FIELDS: dict[str, list[str]] = {
    "PROJECT": ["proj_id", "proj_short_name", "export_flag", "plan_start_date", "clndr_id", LAG_CALENDAR_FIELD],
    "CALENDAR": ["clndr_id", "default_flag", "clndr_name", "proj_id", "clndr_type", "day_hr_cnt", "clndr_data"],
    "PROJWBS": ["wbs_id", "proj_id", "seq_num", "proj_node_flag", "parent_wbs_id", "wbs_short_name", "wbs_name"],
    "RSRC": ["rsrc_id", "rsrc_name", "rsrc_short_name", "rsrc_type"],
    "TASK": [
        "task_id",
        "proj_id",
        "wbs_id",
        "clndr_id",
        "task_code",
        "task_name",
        "task_type",
        "phys_complete_pct",
        "target_drtn_hr_cnt",
        "target_start_date",
        "target_end_date",
        "act_start_date",
        "act_end_date",
        "cstr_type",
        "cstr_date",
    ],  # fmt: skip
    "TASKPRED": ["task_pred_id", "task_id", "pred_task_id", "proj_id", "pred_proj_id", "pred_type", "lag_hr_cnt"],
    "TASKRSRC": [
        "taskrsrc_id",
        "task_id",
        "proj_id",
        "rsrc_id",
        "target_qty_per_hr",
        "target_qty",
        "target_cost",
    ],  # fmt: skip
    "TASKMEMO": ["memo_id", "task_id", "proj_id", "task_memo"],
}
_CSTR_TO_P6 = {
    "must_start_on": "CS_MSO",
    "must_finish_on": "CS_MEO",
    "start_no_earlier": "CS_MSOA",
    "start_no_later": "CS_MSOB",
    "finish_no_earlier": "CS_MEOA",
    "finish_no_later": "CS_MEOB",
    "as_late_as_possible": "CS_ALAP",
}


def _num(value: float | None) -> str:
    if value is None:
        return ""
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _ids(rows: Sequence[Any], key: str) -> tuple[dict[str, str], int]:
    """Stored source ids by activity id, and the first free numeric id after them."""
    out: dict[str, str] = {}
    for act in rows:
        value = str((act.metadata_ or {}).get(key) or "")
        if value and value not in out.values():
            out[str(act.id)] = value
    numeric = [int(v) for v in out.values() if v.isdigit()]
    return out, max(numeric, default=0) + 1


def xer_tables(
    schedule_name: str,
    schedule_meta: dict[str, Any] | None,
    activities: Sequence[Any],
    relationships: Sequence[Any],
    calendars: Sequence[Any],
) -> dict[str, list[dict[str, str]]]:
    """Table rows of the export, keyed by XER table name."""
    meta = schedule_meta or {}
    src_project = meta.get("xer_project") or {}
    proj_id = str(src_project.get("proj_id") or "1")
    tables: dict[str, list[dict[str, str]]] = {name: [] for name in FIELDS}

    cal_ids: dict[str, str] = {}
    hpd_of: dict[str, float] = {}
    default_clndr = ""
    for n, cal in enumerate(calendars, start=1):
        cid = str(n)
        cal_ids[str(cal.id)] = cid
        hpd = float(cal.work_hours_per_day or 8)
        hpd_of[cid] = hpd
        if cal.is_default and not default_clndr:
            default_clndr = cid
        tables["CALENDAR"].append(
            {
                "clndr_id": cid,
                "default_flag": "Y" if cal.is_default else "N",
                "clndr_name": cal.name,
                "proj_id": proj_id,
                "clndr_type": "CA_Project",
                "day_hr_cnt": _num(hpd),
                "clndr_data": build_clndr_data(list(cal.work_days or []), list(cal.holidays or []), hpd),
            }
        )
    default_clndr = default_clndr or (tables["CALENDAR"][0]["clndr_id"] if calendars else "")
    starts = sorted(a.start_date for a in activities if a.start_date)
    tables["PROJECT"].append(
        {
            "proj_id": proj_id,
            "proj_short_name": str(src_project.get("proj_short_name") or schedule_name)[:40],
            "export_flag": "Y",
            "plan_start_date": f"{starts[0][:10]} 00:00" if starts else "",
            "clndr_id": default_clndr,
        }
    )

    by_id = {str(a.id): a for a in activities}
    summaries = [a for a in activities if a.activity_type == "summary"]
    wbs_ids, next_wbs = _ids(summaries, "xer_wbs_id")
    root_wbs = str(next_wbs)
    next_wbs += 1
    for act in summaries:
        if str(act.id) not in wbs_ids:
            wbs_ids[str(act.id)] = str(next_wbs)
            next_wbs += 1
    tables["PROJWBS"].append(
        {
            "wbs_id": root_wbs,
            "proj_id": proj_id,
            "seq_num": "0",
            "proj_node_flag": "Y",
            "parent_wbs_id": "",
            "wbs_short_name": tables["PROJECT"][0]["proj_short_name"],
            "wbs_name": schedule_name,
        }
    )

    def _wbs_of(act: Any) -> str:
        parent = by_id.get(str(act.parent_id)) if act.parent_id else None
        seen: set[str] = set()
        while parent is not None and str(parent.id) not in seen:
            seen.add(str(parent.id))
            if str(parent.id) in wbs_ids:
                return wbs_ids[str(parent.id)]
            parent = by_id.get(str(parent.parent_id)) if parent.parent_id else None
        return root_wbs

    for seq, act in enumerate(summaries, start=1):
        code = act.wbs_code or ""
        tables["PROJWBS"].append(
            {
                "wbs_id": wbs_ids[str(act.id)],
                "proj_id": proj_id,
                "seq_num": str(seq),
                "proj_node_flag": "N",
                "parent_wbs_id": _wbs_of(act),
                "wbs_short_name": code.rsplit(".", 1)[-1] or act.name[:20],
                "wbs_name": act.name,
            }
        )

    tasks = [a for a in activities if a.activity_type != "summary"]
    task_ids, next_task = _ids(tasks, "xer_task_id")
    for act in tasks:
        if str(act.id) not in task_ids:
            task_ids[str(act.id)] = str(next_task)
            next_task += 1

    rsrc_by_name: dict[str, dict[str, str]] = {}
    for row in meta.get("xer_resources") or []:
        if isinstance(row, dict) and row.get("rsrc_name"):
            rsrc_by_name.setdefault(row["rsrc_name"], {k: str(row.get(k) or "") for k in FIELDS["RSRC"]})
    next_rsrc = max((int(r["rsrc_id"]) for r in rsrc_by_name.values() if r["rsrc_id"].isdigit()), default=0) + 1
    task_hpd: dict[str, float] = {}
    for act in tasks:
        tid = task_ids[str(act.id)]
        clndr = cal_ids.get(str(act.calendar_id or ""), default_clndr)
        hpd = hpd_of.get(clndr, 8.0)
        task_hpd[str(act.id)] = hpd
        pct = float(act.progress_pct or 0)
        tables["TASK"].append(
            {
                "task_id": tid,
                "proj_id": proj_id,
                "wbs_id": _wbs_of(act),
                "clndr_id": clndr,
                "task_code": act.activity_code or "",
                "task_name": act.name,
                "task_type": "TT_Mile" if act.activity_type == "milestone" else "TT_Task",
                "phys_complete_pct": _num(pct),
                "target_drtn_hr_cnt": _num((act.duration_days or 0) * hpd),
                "target_start_date": f"{act.start_date[:10]} 08:00" if act.start_date else "",
                "target_end_date": f"{act.end_date[:10]} {8 + int(hpd) % 16:02d}:00" if act.end_date else "",
                "act_start_date": f"{act.actual_start[:10]} 08:00" if act.actual_start else "",
                "act_end_date": f"{act.actual_end[:10]} 17:00" if act.actual_end else "",
                "cstr_type": _CSTR_TO_P6.get(act.constraint_type or "", ""),
                "cstr_date": f"{act.constraint_date[:10]} 00:00" if act.constraint_date else "",
            }
        )
        if (act.description or "").strip() and act.description.strip() != act.name:
            tables["TASKMEMO"].append(
                {
                    "memo_id": str(len(tables["TASKMEMO"]) + 1),
                    "task_id": tid,
                    "proj_id": proj_id,
                    "task_memo": "<br>".join(act.description.splitlines()),
                }
            )
        carried = {a.get("name"): a for a in (act.metadata_ or {}).get("xer_assignments") or [] if isinstance(a, dict)}
        for res in act.resources or []:
            name = (res.get("name") or "").strip() if isinstance(res, dict) else ""
            if not name:
                continue
            src = carried.get(name) or {}
            if name not in rsrc_by_name:
                rid = str(src.get("rsrc_id") or "")
                if not rid.isdigit() or any(r["rsrc_id"] == rid for r in rsrc_by_name.values()):
                    rid = str(next_rsrc)
                    next_rsrc += 1
                rsrc_by_name[name] = {
                    "rsrc_id": rid,
                    "rsrc_name": name,
                    "rsrc_short_name": name[:20],
                    "rsrc_type": _RES_TO_P6.get(res.get("type") or "", "RT_Labor"),
                }
            tables["TASKRSRC"].append(
                {
                    "taskrsrc_id": str(len(tables["TASKRSRC"]) + 1),
                    "task_id": tid,
                    "proj_id": proj_id,
                    "rsrc_id": rsrc_by_name[name]["rsrc_id"],
                    "target_qty_per_hr": _num(float(res.get("allocation_pct", 100)) / 100),
                    "target_qty": _num(src.get("qty")),
                    "target_cost": _num(src.get("cost")),
                }
            )
    tables["RSRC"] = list(rsrc_by_name.values())

    # P6 has one lag calendar per project: 24-hour only when every lag is elapsed.
    lagged = [rel for rel in relationships if rel.lag_days]
    if lagged and all(is_elapsed_lag(getattr(rel, "metadata_", None)) for rel in lagged):
        rule = LAG_24_HOUR
    else:
        rule = lag_rule(src_project)
        rule = LAG_PREDECESSOR if rule == LAG_24_HOUR else rule
    tables["PROJECT"][0][LAG_CALENDAR_FIELD] = rule
    project_hpd = hpd_of.get(default_clndr, 8.0)
    for n, rel in enumerate(relationships, start=1):
        pred, succ = task_ids.get(str(rel.predecessor_id)), task_ids.get(str(rel.successor_id))
        if pred is None or succ is None:
            continue
        tables["TASKPRED"].append(
            {
                "task_pred_id": str(n),
                "task_id": succ,
                "pred_task_id": pred,
                "proj_id": proj_id,
                "pred_proj_id": proj_id,
                "pred_type": _REL_TO_P6.get(rel.relationship_type or "FS", "PR_FS"),
                "lag_hr_cnt": _num(
                    (rel.lag_days or 0)
                    * lag_hours_per_day(
                        rule,
                        task_hpd.get(str(rel.predecessor_id), 8.0),
                        task_hpd.get(str(rel.successor_id), 8.0),
                        project_hpd,
                    )
                ),
            }
        )
    return tables


def build_xer(tables: dict[str, list[dict[str, str]]]) -> str:
    """Serialise table rows as XER text (tab separated, ``%T``/``%F``/``%R``, ``%E`` at the end)."""
    lines = ["ERMHDR\t19.12\t\tProject Management\t\t\t\tUSD"]
    for name, fields in FIELDS.items():
        rows = tables.get(name) or []
        if not rows:
            continue
        lines.append(f"%T\t{name}")
        lines.append("%F\t" + "\t".join(fields))
        for row in rows:
            cells = (str(row.get(f, "")).replace("\t", " ").replace("\r", "").replace("\n", " ") for f in fields)
            lines.append("%R\t" + "\t".join(cells))
    lines.append("%E")
    return "\r\n".join(lines) + "\r\n"
