# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Levelling preview, saved scenarios, apply and undo on top of the pure engine.

Nothing moves on preview. A preview is computed from the live plan and carries
``base_hash``, a fingerprint of everything the engine read (bookings, activity
dates, links, capacities, windows, leave, parameters). Saving a preview stores
it as a named scenario. Applying recomputes the fingerprint; when the plan has
changed since the preview the apply is refused, so a planner never writes dates
worked out for a plan that no longer exists. Apply writes every moved activity
and booking in the request's transaction, records who applied and when, and
keeps the old and new values so undo can restore them, again only when nobody
has touched those rows since.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.core.validation.engine import ValidationContext
from app.modules.resources.capacity_core import ResourceCalendar, booking_days
from app.modules.resources.levelling import LevelBooking, LevelLink, LevelResult, LevelTask, level
from app.modules.resources.models import Assignment, LevellingScenario, Resource
from app.modules.resources.validators import (
    LevellingBookingExceedsCapacity,
    LevellingDependencyCycle,
    LevellingNegativeCapacity,
    _as_date,
)

ACTIVE_STATES = ("proposed", "confirmed", "in_progress")
_STARTED_ACTIVITY = frozenset({"in_progress", "completed"})
_BUCKET_LIMIT = 53


class LevellingError(Exception):
    """A refused operation; ``status`` is the HTTP status, ``code`` a stable machine reason."""

    def __init__(self, message: str, *, status: int = 409, code: str = "conflict") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


@dataclass(frozen=True)
class LevellingParams:
    start: date
    end: date
    project_id: uuid.UUID | None = None
    max_delay_days: int = 90
    # Projects in the order they get scarce resources; unlisted projects come after.
    project_priority: tuple[uuid.UUID, ...] = ()

    def as_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "project_id": str(self.project_id) if self.project_id else None,
            "max_delay_days": self.max_delay_days,
        }
        # Omitted when empty so scenarios saved before ranking keep their fingerprint.
        if self.project_priority:
            out["project_priority"] = [str(p) for p in self.project_priority]
        return out

    def project_rank(self) -> dict[str, int] | None:
        return {str(p): i for i, p in enumerate(self.project_priority)} or None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> LevellingParams:
        pid = data.get("project_id")
        return cls(
            date.fromisoformat(data["start"]),
            date.fromisoformat(data["end"]),
            uuid.UUID(pid) if pid else None,
            int(data.get("max_delay_days", 90)),
            tuple(uuid.UUID(str(p)) for p in data.get("project_priority") or ()),
        )


@dataclass
class _TaskInfo:
    kind: str  # activity | assignment
    label: str
    project_id: uuid.UUID | None
    activity: Any = None
    assignments: list[Assignment] = field(default_factory=list)


@dataclass
class LevellingInput:
    params: LevellingParams
    tasks: list[LevelTask]
    links: list[LevelLink]
    calendars: dict[str, ResourceCalendar]
    info: dict[str, _TaskInfo]
    resources: dict[uuid.UUID, Resource]
    project_names: dict[uuid.UUID, str]
    base_hash: str = ""
    active_projects: set[uuid.UUID] = field(default_factory=set)


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _shift_date_text(text: str, new_day: date) -> str:
    """Replace the date part of an ISO date or datetime string, keeping any time part."""
    return new_day.isoformat() + text[10:] if len(text) >= 10 else new_day.isoformat()


def _as_aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def fingerprint(inp: LevellingInput) -> str:
    """Stable hash of everything the engine reads."""
    doc = {
        "params": inp.params.as_json(),
        "tasks": [
            [
                t.id,
                t.start.isoformat(),
                t.end.isoformat(),
                t.priority,
                t.total_float,
                t.movable,
                [
                    [b.assignment_id, b.resource_id, b.start.isoformat(), b.end.isoformat(), b.percent]
                    for b in t.bookings
                ],
            ]
            for t in sorted(inp.tasks, key=lambda t: t.id)
        ],
        "links": sorted([ln.predecessor, ln.successor, ln.kind, ln.lag] for ln in inp.links),
        "calendars": {
            rid: [
                cal.capacity_percent,
                cal.country_code,
                sorted([s.start.isoformat(), s.end.isoformat(), s.kind] for s in cal.absences),
                sorted([s.start.isoformat(), s.end.isoformat()] for s in cal.available_envelope),
            ]
            for rid, cal in sorted(inp.calendars.items())
        },
    }
    return hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode()).hexdigest()


class LevellingService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ── input ────────────────────────────────────────────────────────────

    async def load_input(self, params: LevellingParams) -> LevellingInput:
        from app.modules.resources.service import ResourcesService

        rsvc = ResourcesService(self.session)
        lo = datetime.combine(params.start, datetime.min.time(), tzinfo=UTC)
        horizon = params.end + timedelta(days=params.max_delay_days + 31)
        hi = datetime.combine(horizon, datetime.min.time(), tzinfo=UTC)

        scoped = [
            a
            for a in await rsvc.assignment_repo.list_in_window(lo, hi, project_id=params.project_id)
            if a.status in ACTIVE_STATES
        ]
        activities, links = await self._activities_and_links({a.activity_id for a in scoped if a.activity_id})
        if activities:
            # Every booking of a loaded activity moves with it, wherever it sits in time.
            more = (
                (
                    await self.session.execute(
                        select(Assignment).where(
                            Assignment.activity_id.in_(list(activities)), Assignment.status.in_(ACTIVE_STATES)
                        )
                    )
                )
                .scalars()
                .all()
            )
            scoped = list({a.id: a for a in [*scoped, *more]}.values())
        resource_ids = {a.resource_id for a in scoped}
        others: list[Assignment] = []
        if params.project_id is not None and resource_ids:
            # Bookings of the same resources on other projects are load the plan must respect.
            others = [
                a
                for a in await rsvc.assignment_repo.list_in_window(lo, hi, resource_ids=list(resource_ids))
                if a.status in ACTIVE_STATES and a.project_id != params.project_id
            ]
        in_scope = {a.id for a in scoped}
        everything = list({a.id: a for a in [*scoped, *others]}.values())
        resources = await rsvc._load_resources({a.resource_id: None for a in everything}) if everything else {}
        everything = [a for a in everything if a.resource_id in resources]
        names, countries = await rsvc._project_names_and_countries(everything, resources.values())
        lo_day = min([params.start] + [booking_days(_as_aware(a.start_at), _as_aware(a.end_at))[0] for a in everything])
        calendars = (
            await rsvc.resource_calendars(
                resources, lo_day, horizon + timedelta(days=366), country_by_project=countries, default_capacity=None
            )
            if resources
            else {}
        )
        schedule_project = await self._schedule_projects({a.schedule_id for a in activities.values()})
        active_projects = await rsvc._active_project_ids(
            [a.project_id for a in everything] + list(schedule_project.values())
        )

        tasks: list[LevelTask] = []
        info: dict[str, _TaskInfo] = {}
        by_activity: dict[uuid.UUID, list[Assignment]] = {}
        for a in everything:
            if a.activity_id in activities and a.id in in_scope:
                by_activity.setdefault(a.activity_id, []).append(a)
                continue
            first, last = booking_days(_as_aware(a.start_at), _as_aware(a.end_at))
            tid = f"asg:{a.id}"
            movable = (
                a.id in in_scope
                and a.status != "in_progress"
                and first >= params.start
                and (a.project_id is None or a.project_id in active_projects)
            )
            bk = LevelBooking(str(a.id), str(a.resource_id), first, last, float(a.allocation_percent or 0))
            tasks.append(
                LevelTask(
                    tid,
                    first,
                    last,
                    (bk,),
                    priority=int(a.priority or 3),
                    movable=movable,
                    project_id=str(a.project_id) if a.project_id else None,
                    label=tid,
                )
            )
            res = resources[a.resource_id]
            pname = names.get(a.project_id, "") if a.project_id else ""
            info[tid] = _TaskInfo("assignment", " / ".join(x for x in (res.name, pname) if x), a.project_id, None, [a])

        for act_id, act in activities.items():
            start, end = _as_date(act.start_date), _as_date(act.end_date)
            if start is None or end is None:
                continue
            end = max(start, end)
            asgs = by_activity.get(act_id, [])
            bookings = []
            for a in asgs:
                first, last = booking_days(_as_aware(a.start_at), _as_aware(a.end_at))
                bookings.append(
                    LevelBooking(str(a.id), str(a.resource_id), first, last, float(a.allocation_percent or 0))
                )
            pid = schedule_project.get(act.schedule_id)
            started = (
                act.status in _STARTED_ACTIVITY
                or bool(act.actual_start)
                or any(a.status == "in_progress" for a in asgs)
                or _progress(act.progress_pct) > 0
            )
            out_of_scope = params.project_id is not None and pid != params.project_id
            tflt = act.total_float if act.total_float is not None else (0 if act.is_critical else None)
            tid = f"act:{act_id}"
            tasks.append(
                LevelTask(
                    tid,
                    start,
                    end,
                    tuple(sorted(bookings, key=lambda b: b.assignment_id)),
                    priority=min([int(a.priority or 3) for a in asgs] or [3]),
                    total_float=tflt,
                    movable=not started
                    and not out_of_scope
                    and start >= params.start
                    and (pid is None or pid in active_projects),
                    project_id=str(pid) if pid else None,
                    label=tid,
                )
            )
            label = " ".join(x for x in ((act.activity_code or act.wbs_code or "").strip(), act.name) if x)
            info[tid] = _TaskInfo("activity", label, pid, act, asgs)

        known = {t.id for t in tasks}
        level_links = [
            LevelLink(f"act:{p}", f"act:{s}", kind if kind in ("FS", "SS", "FF", "SF") else "FS", int(lag or 0))
            for p, s, kind, lag in links
            if f"act:{p}" in known and f"act:{s}" in known
        ]
        tasks = _freeze_beyond_window(tasks, level_links, params)
        inp = LevellingInput(
            params,
            tasks,
            level_links,
            {str(rid): cal for rid, cal in calendars.items()},
            info,
            resources,
            {pid: n for pid, n in names.items()},
            active_projects=active_projects,
        )
        inp.base_hash = fingerprint(inp)
        return inp

    async def _activities_and_links(
        self, activity_ids: set[uuid.UUID]
    ) -> tuple[dict[uuid.UUID, Any], list[tuple[uuid.UUID, uuid.UUID, str, int]]]:
        if not activity_ids:
            return {}, []
        try:
            from app.modules.schedule.models import Activity, ScheduleRelationship
        except ImportError:  # schedule module not installed
            return {}, []
        schedule_ids = set(
            (await self.session.execute(select(Activity.schedule_id).where(Activity.id.in_(list(activity_ids)))))
            .scalars()
            .all()
        )
        if not schedule_ids:
            return {}, []
        rows = (
            (await self.session.execute(select(Activity).where(Activity.schedule_id.in_(schedule_ids)))).scalars().all()
        )
        parents = {r.parent_id for r in rows if r.parent_id is not None}
        acts = {r.id: r for r in rows if r.id not in parents and r.activity_type != "summary"}
        rels = (
            await self.session.execute(
                select(
                    ScheduleRelationship.predecessor_id,
                    ScheduleRelationship.successor_id,
                    ScheduleRelationship.relationship_type,
                    ScheduleRelationship.lag_days,
                ).where(ScheduleRelationship.schedule_id.in_(schedule_ids))
            )
        ).all()
        return acts, [tuple(r) for r in rels]

    async def _schedule_projects(self, schedule_ids: set[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
        if not schedule_ids:
            return {}
        from app.modules.schedule.models import Schedule

        rows = (
            await self.session.execute(select(Schedule.id, Schedule.project_id).where(Schedule.id.in_(schedule_ids)))
        ).all()
        return {sid: pid for sid, pid in rows}

    # ── preview ──────────────────────────────────────────────────────────

    async def preview(self, params: LevellingParams) -> dict[str, Any]:
        inp = await self.load_input(params)
        result = level(
            inp.tasks,
            inp.links,
            inp.calendars,
            max_delay_days=params.max_delay_days,
            project_rank=params.project_rank(),
        )
        payload = _payload(inp, result)
        payload["findings"] = await _findings(inp)
        return payload

    # ── scenarios ────────────────────────────────────────────────────────

    async def create_scenario(self, params: LevellingParams, name: str, user_id: str | None) -> LevellingScenario:
        payload = await self.preview(params)
        row = LevellingScenario(
            name=name.strip()[:255] or "Levelling",
            status="preview",
            params=params.as_json(),
            base_hash=payload["base_hash"],
            result=json.loads(json.dumps(payload, default=str)),
            changes={},
            created_by=user_id,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_scenarios(
        self, offset: int = 0, limit: int = 100, project_ids: set[uuid.UUID] | None = None
    ) -> tuple[list[LevellingScenario], int]:
        """Saved scenarios; ``project_ids`` hides those pinned to a project outside the set."""
        # The list shows summaries only; each saved preview's result can be megabytes on a portfolio.
        stmt = (
            select(LevellingScenario)
            .options(
                defer(LevellingScenario.result, raiseload=True),
                defer(LevellingScenario.changes, raiseload=True),
            )
            .order_by(LevellingScenario.created_at.desc())
        )
        if project_ids is None:
            total = (await self.session.execute(select(func.count()).select_from(LevellingScenario))).scalar_one()
            rows = (await self.session.execute(stmt.offset(offset).limit(limit))).scalars().all()
            return list(rows), total
        keep = {str(p) for p in project_ids}
        # params is JSON; the pinned project is filtered here so the rule matches every dialect.
        rows = [
            r
            for r in (await self.session.execute(stmt)).scalars().all()
            if not (r.params or {}).get("project_id") or str(r.params["project_id"]) in keep
        ]
        return rows[offset : offset + limit], len(rows)

    async def get_scenario(self, scenario_id: uuid.UUID) -> LevellingScenario:
        row = await self.session.get(LevellingScenario, scenario_id)
        if row is None:
            raise LevellingError("Scenario not found", status=404, code="not_found")
        return row

    async def is_stale(self, row: LevellingScenario) -> bool:
        if row.status != "preview":
            return False
        inp = await self.load_input(LevellingParams.from_json(row.params))
        return inp.base_hash != row.base_hash

    async def delete_scenario(self, scenario_id: uuid.UUID) -> None:
        row = await self.get_scenario(scenario_id)
        if row.status == "applied":
            raise LevellingError("Undo the applied scenario before deleting it", code="applied")
        await self.session.delete(row)
        await self.session.flush()

    @staticmethod
    def affected_projects(row: LevellingScenario) -> set[uuid.UUID]:
        out: set[uuid.UUID] = set()
        for m in (row.result or {}).get("moves", []):
            if m.get("project_id"):
                out.add(uuid.UUID(str(m["project_id"])))
        for c in (row.changes or {}).get("activities", []) + (row.changes or {}).get("assignments", []):
            if c.get("project_id"):
                out.add(uuid.UUID(str(c["project_id"])))
        return out

    async def apply(self, scenario_id: uuid.UUID, user_id: str | None) -> LevellingScenario:
        row = await self.get_scenario(scenario_id)
        if row.status != "preview":
            raise LevellingError(f"Scenario is {row.status}, only a preview can be applied", code=row.status)
        params = LevellingParams.from_json(row.params)
        inp = await self.load_input(params)
        if inp.base_hash != row.base_hash:
            raise LevellingError("The plan changed after this preview was made. Run the preview again.", code="stale")
        result = level(
            inp.tasks,
            inp.links,
            inp.calendars,
            max_delay_days=params.max_delay_days,
            project_rank=params.project_rank(),
        )
        changes = _write(inp, result)
        row.changes = changes
        row.status = "applied"
        row.applied_by = user_id
        row.applied_at = datetime.now(UTC)
        await self.session.flush()
        return row

    async def undo(self, scenario_id: uuid.UUID, user_id: str | None) -> LevellingScenario:
        row = await self.get_scenario(scenario_id)
        if row.status != "applied":
            raise LevellingError("Only an applied scenario can be undone", code=row.status)
        changes = row.changes or {}
        acts = await self._rows("activity", [c["id"] for c in changes.get("activities", [])])
        asgs = await self._rows("assignment", [c["id"] for c in changes.get("assignments", [])])
        drift = 0
        for c in changes.get("activities", []):
            a = acts.get(c["id"])
            if a is None or (a.start_date, a.end_date) != (c["new_start"], c["new_end"]):
                drift += 1
        for c in changes.get("assignments", []):
            a = asgs.get(c["id"])
            if a is None or (_as_aware(a.start_at).isoformat(), _as_aware(a.end_at).isoformat()) != (
                c["new_start"],
                c["new_end"],
            ):
                drift += 1
        if drift:
            raise LevellingError(
                f"{drift} moved rows were changed after apply; undo would overwrite those edits.",
                code="changed_since_apply",
            )
        for c in changes.get("activities", []):
            acts[c["id"]].start_date, acts[c["id"]].end_date = c["old_start"], c["old_end"]
        for c in changes.get("assignments", []):
            a = asgs[c["id"]]
            a.start_at, a.end_at = datetime.fromisoformat(c["old_start"]), datetime.fromisoformat(c["old_end"])
        row.status = "undone"
        row.undone_by = user_id
        row.undone_at = datetime.now(UTC)
        await self.session.flush()
        return row

    async def _rows(self, kind: str, ids: Iterable[str]) -> dict[str, Any]:
        id_list = [uuid.UUID(i) for i in ids]
        if not id_list:
            return {}
        model: Any = Assignment
        if kind == "activity":
            from app.modules.schedule.models import Activity

            model = Activity
        rows = (await self.session.execute(select(model).where(model.id.in_(id_list)))).scalars().all()
        return {str(r.id): r for r in rows}


def _progress(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _freeze_beyond_window(tasks: list[LevelTask], links: list[LevelLink], params: LevellingParams) -> list[LevelTask]:
    """Tasks starting after the window stay put unless a link from a task inside it can push them."""
    inside = {t.id for t in tasks if t.movable and t.start < params.end}
    succ: dict[str, list[str]] = {}
    for ln in links:
        succ.setdefault(ln.predecessor, []).append(ln.successor)
    reach = set(inside)
    stack = list(inside)
    while stack:
        for s in succ.get(stack.pop(), ()):
            if s not in reach:
                reach.add(s)
                stack.append(s)
    out = []
    for t in tasks:
        if t.movable and t.id not in reach:
            t = LevelTask(
                t.id,
                t.start,
                t.end,
                t.bookings,
                t.priority,
                t.total_float,
                False,
                "after_window",
                t.project_id,
                t.label,
            )
        out.append(t)
    return out


def _write(inp: LevellingInput, result: LevelResult) -> dict[str, Any]:
    """Write the moved dates; return old and new values for undo."""
    acts: list[dict[str, Any]] = []
    asgs: list[dict[str, Any]] = []
    for o in result.moved:
        info = inp.info[o.task_id]
        pid = str(info.project_id) if info.project_id else None
        if info.kind == "activity":
            act = info.activity
            new_s, new_e = _shift_date_text(act.start_date, o.new_start), _shift_date_text(act.end_date, o.new_end)
            acts.append(
                {
                    "id": str(act.id),
                    "project_id": pid,
                    "old_start": act.start_date,
                    "old_end": act.end_date,
                    "new_start": new_s,
                    "new_end": new_e,
                }
            )
            act.start_date, act.end_date = new_s, new_e
        for a in info.assignments:
            span = o.bookings.get(str(a.id))
            if span is None:
                continue
            first, last = booking_days(_as_aware(a.start_at), _as_aware(a.end_at))
            old_s, old_e = _as_aware(a.start_at), _as_aware(a.end_at)
            new_s = old_s + timedelta(days=(span[0] - first).days)
            new_e = old_e + timedelta(days=(span[1] - last).days)
            asgs.append(
                {
                    "id": str(a.id),
                    "project_id": str(a.project_id) if a.project_id else pid,
                    "old_start": old_s.isoformat(),
                    "old_end": old_e.isoformat(),
                    "new_start": new_s.isoformat(),
                    "new_end": new_e.isoformat(),
                }
            )
            a.start_at, a.end_at = new_s, new_e
    return {"activities": acts, "assignments": asgs}


async def _findings(inp: LevellingInput) -> list[dict[str, Any]]:
    ctx = ValidationContext(data={"levelling": {"tasks": inp.tasks, "links": inp.links, "calendars": inp.calendars}})
    out: list[dict[str, Any]] = []
    for rule in (LevellingNegativeCapacity(), LevellingDependencyCycle(), LevellingBookingExceedsCapacity()):
        for r in await rule.validate(ctx):
            if not r.passed:
                out.append(
                    {
                        "rule_id": r.rule_id,
                        "severity": str(getattr(r.severity, "value", r.severity)),
                        "message": r.message,
                        "element_ref": r.element_ref,
                    }
                )
    return out


def _payload(inp: LevellingInput, result: LevelResult) -> dict[str, Any]:
    names = inp.project_names
    by_task = {t.id: t for t in inp.tasks}

    def _pname(pid: uuid.UUID | None) -> str | None:
        return names.get(pid) if pid else None

    moves = []
    for o in sorted(result.moved, key=lambda o: (-o.delay_days, o.task_id)):
        info = inp.info[o.task_id]
        moves.append(
            {
                "task_id": o.task_id,
                "kind": info.kind,
                "label": info.label,
                "project_id": str(info.project_id) if info.project_id else None,
                "project_name": _pname(info.project_id),
                "assignment_ids": sorted(str(a.id) for a in info.assignments),
                "old_start": o.old_start.isoformat(),
                "old_end": o.old_end.isoformat(),
                "new_start": o.new_start.isoformat(),
                "new_end": o.new_end.isoformat(),
                "delay_days": o.delay_days,
                "reason": o.reason,
            }
        )
    res_name = {str(r.id): r for r in inp.resources.values()}
    unresolved = [
        {
            "task_id": u.task_id,
            "label": inp.info[u.task_id].label,
            "project_id": str(inp.info[u.task_id].project_id) if inp.info[u.task_id].project_id else None,
            "project_name": _pname(inp.info[u.task_id].project_id),
            "reason": u.reason,
            "resource_id": u.resource_id,
            "resource_name": res_name[u.resource_id].name if u.resource_id in res_name else None,
            "day": _iso(u.day),
        }
        for u in result.unresolved
    ]

    resources = []
    origin = result.origin
    week0 = inp.params.start - timedelta(days=inp.params.start.weekday())
    for rid, ld in sorted(result.loads.items()):
        r = res_name.get(rid)
        last = max((i for i, v in enumerate(ld.before) if v > 0), default=-1)
        last = max(last, max((i for i, v in enumerate(ld.after) if v > 0), default=-1))
        if last < 0:
            continue
        buckets = []
        wk = week0
        end_day = origin + timedelta(days=last)
        while wk <= end_day and len(buckets) < _BUCKET_LIMIT:
            idx = [(wk - origin).days + k for k in range(7)]
            idx = [i for i in idx if 0 <= i < len(ld.before) and ld.working[i]]
            buckets.append(
                {
                    "start": wk.isoformat(),
                    "before": round(max((ld.before[i] for i in idx), default=0.0), 1),
                    "after": round(max((ld.after[i] for i in idx), default=0.0), 1),
                    "capacity": round(max((ld.capacity[i] for i in idx), default=0.0), 1)
                    if ld.capacity_known
                    else None,
                }
            )
            wk += timedelta(days=7)
        resources.append(
            {
                "resource_id": rid,
                "name": r.name if r else rid,
                "code": r.code if r else "",
                "capacity_known": ld.capacity_known,
                "overload_days_before": len(ld.over_days("before")),
                "overload_days_after": len(ld.over_days("after")),
                "peak_before": round(max(ld.before, default=0.0), 1),
                "peak_after": round(max(ld.after, default=0.0), 1),
                "buckets": buckets,
            }
        )
    resources.sort(key=lambda r: (-r["overload_days_before"], -r["overload_days_after"], r["name"]))
    affected = sorted({m["project_id"] for m in moves if m["project_id"]})
    rank = inp.params.project_rank() or {}
    competing = {i.project_id for i in inp.info.values() if i.project_id in inp.active_projects}
    projects = [
        {"id": str(pid), "name": names.get(pid, ""), "rank": rank.get(str(pid))}
        for pid in sorted(competing, key=lambda p: (rank.get(str(p), len(rank)), names.get(p, ""), str(p)))
    ]
    return {
        "base_hash": inp.base_hash,
        "params": inp.params.as_json(),
        "summary": {
            "tasks": len(inp.tasks),
            "movable_tasks": sum(1 for t in inp.tasks if t.movable),
            "moved_tasks": len(moves),
            "total_delay_days": sum(m["delay_days"] for m in moves),
            "max_delay_days": max((m["delay_days"] for m in moves), default=0),
            "unresolved": len(unresolved),
            "resources": len(resources),
            "overload_days_before": sum(r["overload_days_before"] for r in resources),
            "overload_days_after": sum(r["overload_days_after"] for r in resources),
            "cycles": len(result.cycles),
            "fixed_tasks": sum(1 for t in by_task.values() if not t.movable),
        },
        "moves": moves,
        "unresolved": unresolved,
        "resources": resources,
        "affected_project_ids": affected,
        "projects": projects,
    }
