# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Hardware sets and their expansion onto doors.

A hardware schedule lists sets (``HW-1``) and the items in each, either one row
per item with the set id repeated or merged down the rows, or one row per set
with the items written in a single cell ("3 hinges, 1 lockset"). A door row names
its set in a column; expanding means every door of that set brings the set's
items. Doors are counted from the plan tags when those are confident, otherwise
from the schedule quantity.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.modules.takeoff.schedules.classify import Cite, Schedule
from app.modules.takeoff.schedules.tags import mark_key

_ITEM = re.compile(
    r"^\s*(?:(?P<q1>\d{1,3})\s*(?:x|\u00d7|ea\.?|pcs?\.?|pr\.?)?\s+)?(?P<name>[^\d(].*?)(?:\s*[x\u00d7]\s*(?P<q2>\d{1,3}))?\s*$",
    re.I,
)


@dataclass(slots=True)
class HwItem:
    name: str
    qty: int
    finish: str
    cites: list[Cite] = field(default_factory=list)


@dataclass(slots=True)
class HwSet:
    id: str
    items: list[HwItem] = field(default_factory=list)


def split_items(text: str) -> list[tuple[int, str]]:
    """``3 hinges, 1 lockset; closer`` into ``[(3, 'hinges'), (1, 'lockset'), (1, 'closer')]``."""
    out: list[tuple[int, str]] = []
    for part in re.split(r"[,;\n]+", text):
        m = _ITEM.match(part)
        if not m or not m.group("name").strip():
            continue
        q = m.group("q1") or m.group("q2")
        out.append((int(q) if q else 1, m.group("name").strip()))
    return out


def parse_sets(schedules: list[Schedule]) -> dict[str, HwSet]:
    sets: dict[str, HwSet] = {}
    for s in schedules:
        if s.kind != "hardware":
            continue
        for row in s.rows:
            sv = row.by_role("hardware_set")
            if sv is None or not sv.text.strip():
                continue
            key = mark_key(sv.text)
            hs = sets.setdefault(key, HwSet(sv.text.strip()))
            iv = row.by_role("item") or row.by_role("name") or row.by_role("remarks")
            if iv is None:
                continue
            qv = row.by_role("qty")
            fin = row.text("finish")
            single = split_items(iv.text) if qv is None or "," in iv.text or ";" in iv.text else []
            if single and (qv is None or len(single) > 1):
                for q, name in single:
                    hs.items.append(HwItem(name, q, fin, [sv.cite, iv.cite]))
            else:
                q = (qv.parsed or {}).get("n") if qv else None
                hs.items.append(
                    HwItem(iv.text.strip(), int(q) if q else 1, fin, [sv.cite, iv.cite] + ([qv.cite] if qv else []))
                )
    return sets


def expand(door_counts: dict[str, int], door_sets: dict[str, str], sets: dict[str, HwSet]) -> list[dict[str, Any]]:
    """Totals per set and item. ``door_counts`` is doors per mark, ``door_sets`` the set id each mark names."""
    per_set: dict[str, int] = {}
    marks_of: dict[str, list[str]] = {}
    for mark, n in door_counts.items():
        sid = door_sets.get(mark)
        if not sid:
            continue
        k = mark_key(sid)
        per_set[k] = per_set.get(k, 0) + n
        marks_of.setdefault(k, []).append(mark)
    lines: list[dict[str, Any]] = []
    for k, doors in per_set.items():
        hs = sets.get(k)
        if hs is None:
            lines.append({"set": k, "missing": True, "doors": doors, "marks": marks_of[k]})
            continue
        for it in hs.items:
            lines.append(
                {
                    "set": hs.id,
                    "item": it.name,
                    "finish": it.finish,
                    "per_door": it.qty,
                    "doors": doors,
                    "total": it.qty * doors,
                    "marks": marks_of[k],
                    "cites": [c.to_dict() for c in it.cites],
                }
            )
    return lines
