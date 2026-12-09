# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Conditions and bill positions proposed from schedules.

Every proposal is a suggestion with a status of ``proposed``, a confidence, the
source of its quantity, and the cells it came from. Quantity comes from the plan
tags when those are confident, from the schedule quantity column otherwise; when
both exist and disagree the proposal says so and keeps both numbers. A surface
finish has no count: its quantity needs a measurement, or the room areas of a
room schedule when one is in the set.
"""

from __future__ import annotations

import hashlib
from typing import Any

from app.modules.takeoff.schedules.classify import Row, Schedule
from app.modules.takeoff.schedules.tags import MarkCount, mark_key

_SURFACES = {
    "floor_finish": "floor",
    "wall_finish": "wall",
    "ceiling_finish": "ceiling",
    "base_finish": "base",
}


def _pid(*parts: object) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:12]


def _size_text(row: Row) -> str:
    w, h = row.by_role("width"), row.by_role("height")
    if w and h:
        return f"{w.text} x {h.text}"
    s = row.by_role("size")
    return s.text if s else ""


def _row_cites(row: Row, roles: tuple[str, ...]) -> list[dict[str, Any]]:
    out = []
    for r in roles:
        v = row.by_role(r)
        if v:
            out.append({"role": r, **v.cite.to_dict()})
    return out


def _attrs(row: Row) -> dict[str, Any]:
    a: dict[str, Any] = {}
    for role in (
        "type",
        "name",
        "material",
        "finish",
        "frame",
        "leaf",
        "glazing",
        "swing",
        "hardware_set",
        "level",
        "manufacturer",
    ):
        t = row.text(role)
        if t:
            a[role] = t
    for role in ("width", "height", "thickness", "sill"):
        v = row.length_mm(role)
        if v is not None:
            a[f"{role}_mm"] = v
    sv = row.by_role("size")
    if sv and sv.parsed:
        for k in ("width_mm", "height_mm", "thickness_mm"):
            if k in sv.parsed and k not in a:
                a[k] = sv.parsed[k]
    fr = row.by_role("fire_rating")
    if fr:
        a["fire_rating"] = fr.text
        if fr.parsed:
            a["fire_minutes"] = fr.parsed["minutes"]
    if row.group:
        a["group"] = row.group
    return a


def _opening_proposals(s: Schedule, counts: dict[str, MarkCount], noun: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    by_mark: dict[str, MarkCount] = {mark_key(k): v for k, v in counts.items()}
    for row in s.rows:
        mark = row.text("mark")
        if not mark:
            continue
        qv = row.by_role("qty")
        sched_qty = (qv.parsed or {}).get("n") if qv else None
        tag = by_mark.get(mark_key(mark))
        tag_qty = tag.counted if tag and tag.counted else None
        warnings: list[str] = []
        if tag_qty is not None:
            qty, src = tag_qty, "plan_tags"
            if sched_qty is not None and sched_qty != tag_qty:
                warnings.append("qty_mismatch")
        elif sched_qty is not None:
            qty, src = sched_qty, "schedule"
        else:
            qty, src = None, "needs_count"
        if tag and tag.uncertain:
            warnings.append("uncertain_tags")
        a = _attrs(row)
        size = _size_text(row)
        label = " ".join(x for x in (mark, a.get("type") or a.get("name", ""), size) if x).strip()
        desc = f"{noun} {label}"
        extra = ", ".join(str(a[k]) for k in ("material", "frame", "glazing") if k in a)
        if extra:
            desc += f", {extra}"
        if "fire_rating" in a:
            desc += f", {a['fire_rating']}"
        conf = s.confidence * (0.9 if warnings else 1.0) * (1.0 if src != "needs_count" else 0.7)
        cites = _row_cites(
            row, ("mark", "type", "name", "width", "height", "size", "material", "fire_rating", "qty", "hardware_set")
        )
        out.append(
            {
                "id": _pid(s.id, row.index, "pos"),
                "type": "boq_position",
                "status": "proposed",
                "source_kind": s.kind,
                "schedule_id": s.id,
                "mark": mark,
                "description": desc,
                "unit": "pcs",
                "quantity": qty,
                "quantity_source": src,
                "schedule_quantity": sched_qty,
                "plan_quantity": tag_qty,
                "attributes": a,
                "confidence": round(min(1.0, conf), 3),
                "warnings": warnings,
                "citations": cites,
            }
        )
    return out


def _room_areas(schedules: list[Schedule]) -> dict[str, tuple[float, dict[str, Any]]]:
    areas: dict[str, tuple[float, dict[str, Any]]] = {}
    for s in schedules:
        for row in s.rows:
            no, av = row.by_role("room_no"), row.by_role("area")
            if no and av and av.parsed and "m2" in av.parsed:
                areas[mark_key(no.text)] = (float(av.parsed["m2"]), av.cite.to_dict())
    return areas


def _finish_proposals(s: Schedule, areas: dict[str, tuple[float, dict[str, Any]]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for row in s.rows:
        room = row.text("room_no") or row.text("room_name")
        for role, surface in _SURFACES.items():
            v = row.by_role(role)
            if not v or not v.text.strip():
                continue
            g = groups.setdefault(
                (surface, v.text.strip().lower()),
                {
                    "material": v.text.strip(),
                    "surface": surface,
                    "rooms": [],
                    "cites": [],
                    "area": 0.0,
                    "area_rooms": 0,
                },
            )
            g["rooms"].append(room)
            g["cites"].append({"role": role, **v.cite.to_dict()})
            a = areas.get(mark_key(row.text("room_no")))
            if a:
                g["area"] += a[0]
                g["area_rooms"] += 1
                g["cites"].append({"role": "area", **a[1]})
    out = []
    for (surface, _), g in sorted(groups.items()):
        known = g["area_rooms"] == len(g["rooms"]) and g["area_rooms"] > 0
        out.append(
            {
                "id": _pid(s.id, surface, g["material"]),
                "type": "condition",
                "status": "proposed",
                "source_kind": "finish",
                "schedule_id": s.id,
                "description": f"{surface.capitalize()} finish: {g['material']}",
                "unit": "m2" if surface != "base" else "m",
                "quantity": round(g["area"], 2) if known and surface != "base" else None,
                "quantity_source": "room_areas" if known and surface != "base" else "needs_measurement",
                "attributes": {"surface": surface, "material": g["material"], "rooms": g["rooms"]},
                "confidence": round(s.confidence * (1.0 if known else 0.85), 3),
                "warnings": [] if known or surface == "base" else ["needs_measurement"],
                "citations": g["cites"][:40],
            }
        )
    return out


def _room_proposals(s: Schedule) -> list[dict[str, Any]]:
    out = []
    for row in s.rows:
        av = row.by_role("area")
        if not av or not av.parsed or "m2" not in av.parsed:
            continue
        no, name = row.text("room_no"), row.text("room_name")
        out.append(
            {
                "id": _pid(s.id, row.index, "room"),
                "type": "boq_position",
                "status": "proposed",
                "source_kind": "room",
                "schedule_id": s.id,
                "mark": no,
                "description": f"Room {no} {name}".strip(),
                "unit": "m2",
                "quantity": av.parsed["m2"],
                "quantity_source": "schedule",
                "attributes": {"room_no": no, "room_name": name},
                "confidence": round(s.confidence, 3),
                "warnings": [],
                "citations": _row_cites(row, ("room_no", "room_name", "area")),
            }
        )
    return out


def build_proposals(
    schedules: list[Schedule], counts: dict[str, MarkCount], hardware_lines: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    areas = _room_areas([s for s in schedules if s.kind in ("room", "finish")])
    out: list[dict[str, Any]] = []
    for s in schedules:
        if s.kind == "door":
            out.extend(_opening_proposals(s, counts, "Door"))
        elif s.kind == "window":
            out.extend(_opening_proposals(s, counts, "Window"))
        elif s.kind == "finish":
            out.extend(_finish_proposals(s, areas))
        elif s.kind == "room":
            out.extend(_room_proposals(s))
    for ln in hardware_lines:
        if ln.get("missing"):
            out.append(
                {
                    "id": _pid("hw-missing", ln["set"]),
                    "type": "note",
                    "status": "proposed",
                    "source_kind": "hardware",
                    "description": f"Hardware set {ln['set']} is named by doors but not listed in a hardware schedule",
                    "quantity": None,
                    "confidence": 0.5,
                    "warnings": ["missing_hardware_set"],
                    "citations": [],
                }
            )
            continue
        out.append(
            {
                "id": _pid("hw", ln["set"], ln["item"], ln["finish"]),
                "type": "boq_position",
                "status": "proposed",
                "source_kind": "hardware",
                "description": f"{ln['item']} ({ln['set']}){', ' + ln['finish'] if ln['finish'] else ''}",
                "unit": "pcs",
                "quantity": ln["total"],
                "quantity_source": "hardware_set",
                "attributes": {
                    "set": ln["set"],
                    "per_door": ln["per_door"],
                    "doors": ln["doors"],
                    "marks": ln["marks"],
                },
                "confidence": 0.8,
                "warnings": [],
                "citations": ln["cites"],
            }
        )
    return out
