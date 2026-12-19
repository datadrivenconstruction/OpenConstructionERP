# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Finite-capacity resource levelling: a deterministic serial scheduler.

Input is a set of tasks (a schedule activity with its resource bookings, or a
booking that staffs no activity), links between them and the daily capacity of
every resource from :mod:`capacity_core`. Output is a levelled plan: per task
the old and new dates and the delay, per resource the daily load before and
after, and what could not be resolved with the reason for each.

Rules, in the order a planner would apply them by hand:

* A task only ever moves later, never earlier. It keeps its length in working
  days and every booking keeps its working-day offset, length and percentage,
  so the effort of every booking is unchanged. Working days come from the
  calendar of the task's first resource (weekends and public holidays of its
  country); a task without bookings uses Monday to Friday.
* A task never starts before its predecessors allow (FS, SS, FF, SF with lag
  in calendar days, on the new dates).
* Tasks are placed one at a time. Among the tasks whose predecessors are
  placed, the next one is chosen by project rank when the planner ranked the
  projects (0 = goes first, unranked projects after all ranked ones, equal ranks
  fall through), then by priority (1 = highest), then by total float
  (critical first, unknown float last), then by original start, then by id. The
  result is the same for the same input.
* A task is placed at the first working day on which every booking fits under
  the capacity left on every working day it covers. Weekends and holidays carry
  no demand (same rule as the capacity grid); leave and unavailable windows
  have zero capacity.
* Fixed tasks (started, out of scope, before the window, or in a cycle) stay
  where they are and take capacity first.
* A resource without a declared capacity is never overloaded: no ceiling is
  invented.

Pure standard library. A clash jumps the candidate start past the last blocking day,
and later starts that still cover that day are never tried.
"""

from __future__ import annotations

import heapq
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.modules.resources.capacity_core import ResourceCalendar, _absence_on, default_is_working

EPS = 1e-9
LINK_KINDS = frozenset({"FS", "SS", "FF", "SF"})
_MAX_GRID_DAYS = 366 * 20

# Reason codes the UI translates; never shown raw.
REASON_CAPACITY = "capacity"
REASON_PREDECESSOR = "predecessor"
UNRESOLVED_CYCLE = "cycle"
UNRESOLVED_EXCEEDS = "exceeds_capacity"
UNRESOLVED_NO_SLOT = "no_slot_in_horizon"
UNRESOLVED_FIXED = "fixed_task_overload"


@dataclass(frozen=True)
class LevelBooking:
    """One resource booking of a task. ``end`` is the last live day."""

    assignment_id: str
    resource_id: str
    start: date
    end: date
    percent: float


@dataclass(frozen=True)
class LevelTask:
    """A unit that moves as a whole. ``end`` is inclusive."""

    id: str
    start: date
    end: date
    bookings: tuple[LevelBooking, ...] = ()
    priority: int = 3
    total_float: int | None = None
    movable: bool = True
    fixed_reason: str | None = None
    project_id: str | None = None
    label: str = ""


@dataclass(frozen=True)
class LevelLink:
    predecessor: str
    successor: str
    kind: str = "FS"
    lag: int = 0


@dataclass
class TaskOutcome:
    task_id: str
    old_start: date
    old_end: date
    new_start: date
    new_end: date
    reason: str | None = None
    # assignment id -> (new first day, new last day), only when the task moved
    bookings: dict[str, tuple[date, date]] = field(default_factory=dict)

    @property
    def delay_days(self) -> int:
        return (self.new_start - self.old_start).days


@dataclass
class Unresolved:
    task_id: str
    reason: str
    resource_id: str | None = None
    day: date | None = None


@dataclass
class ResourceLoad:
    """Daily load of one resource; index 0 is the result's ``origin``."""

    resource_id: str
    capacity_known: bool
    capacity: list[float]
    working: list[bool]
    before: list[float]
    after: list[float]

    def over_days(self, which: str) -> list[int]:
        if not self.capacity_known:
            return []
        load = self.before if which == "before" else self.after
        return [i for i, v in enumerate(load) if self.working[i] and v > self.capacity[i] + EPS]


@dataclass
class LevelResult:
    origin: date
    outcomes: dict[str, TaskOutcome]
    unresolved: list[Unresolved]
    loads: dict[str, ResourceLoad]
    cycles: list[list[str]] = field(default_factory=list)

    @property
    def moved(self) -> list[TaskOutcome]:
        return [o for o in self.outcomes.values() if o.delay_days != 0 or o.new_end != o.old_end]


def find_cycles(task_ids: Iterable[str], links: Sequence[LevelLink]) -> list[list[str]]:
    """Groups of tasks that depend on each other in a loop (iterative Tarjan), sorted."""
    ids = set(task_ids)
    succ: dict[str, list[str]] = {t: [] for t in ids}
    self_loops: set[str] = set()
    for ln in links:
        if ln.predecessor in ids and ln.successor in ids:
            if ln.predecessor == ln.successor:
                self_loops.add(ln.predecessor)
            else:
                succ[ln.predecessor].append(ln.successor)
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    out: list[list[str]] = []
    counter = 0
    for root in sorted(ids):
        if root in index:
            continue
        work: list[tuple[str, int]] = [(root, 0)]
        while work:
            node, i = work.pop()
            if i == 0:
                index[node] = low[node] = counter
                counter += 1
                stack.append(node)
                on_stack.add(node)
            children = succ[node]
            if i < len(children):
                work.append((node, i + 1))
                child = children[i]
                if child not in index:
                    work.append((child, 0))
                elif child in on_stack:
                    low[node] = min(low[node], index[child])
                continue
            if low[node] == index[node]:
                comp: list[str] = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                if len(comp) > 1 or node in self_loops:
                    out.append(sorted(comp))
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
    return sorted(out)


class _Days:
    """Working days of one calendar as a flag list, a prefix count and an index list."""

    def __init__(self, fn: Callable[[date], bool]) -> None:
        self.fn = fn
        self.flags: list[bool] = []
        self.cum: list[int] = [0]  # cum[i] = working days in [0, i)
        self.days: list[int] = []  # indices of working days

    def extend(self, origin: date, size: int) -> None:
        for i in range(len(self.flags), size):
            on = bool(self.fn(origin + timedelta(days=i)))
            self.flags.append(on)
            self.cum.append(self.cum[-1] + on)
            if on:
                self.days.append(i)


class _Grid:
    """Per-resource daily capacity and load arrays that grow on demand."""

    def __init__(
        self,
        origin: date,
        size: int,
        resource_ids: Sequence[str],
        calendars: Mapping[str, ResourceCalendar],
        working_fn: Callable[[str | None], Callable[[date], bool]],
    ) -> None:
        self.origin = origin
        self.size = 0
        self._working_fn = working_fn
        self.calendars: dict[str | None, _Days] = {}
        self.cals = {rid: calendars.get(rid) or ResourceCalendar(capacity_percent=None) for rid in resource_ids}
        self.loads: dict[str, ResourceLoad] = {}
        for rid, cal in self.cals.items():
            days = self.days_for(cal.country_code)
            self.loads[rid] = ResourceLoad(rid, cal.capacity_percent is not None, [], days.flags, [], [])
        self.ensure(size)

    def days_for(self, country: str | None) -> _Days:
        if country not in self.calendars:
            days = _Days(self._working_fn(country))
            days.extend(self.origin, self.size)
            self.calendars[country] = days
        return self.calendars[country]

    def ensure(self, size: int) -> None:
        if size <= self.size:
            return
        size = min(max(size, self.size * 2), max(size, _MAX_GRID_DAYS))
        for days in self.calendars.values():
            days.extend(self.origin, size)
        for rid, ld in self.loads.items():
            cal = self.cals[rid]
            full = max(0.0, float(cal.capacity_percent)) if cal.capacity_percent is not None else 0.0
            for i in range(self.size, size):
                on = ld.capacity_known and ld.working[i] and not _absence_on(cal, self.origin + timedelta(days=i))
                ld.capacity.append(full if on else 0.0)
            ld.before.extend([0.0] * (size - self.size))
            ld.after.extend([0.0] * (size - self.size))
        self.size = size

    def nth_working(self, days: _Days, n: int) -> int | None:
        """Index of the working day with ordinal ``n`` (0-based), growing the grid when needed."""
        while n >= len(days.days):
            if self.size >= _MAX_GRID_DAYS:
                return None
            self.ensure(self.size * 2)
        return days.days[n]

    def add(self, which: str, rid: str, a: int, b: int, pct: float) -> None:
        self.ensure(b + 1)
        ld = self.loads[rid]
        load = ld.before if which == "before" else ld.after
        w = ld.working
        for i in range(a, b + 1):
            if w[i]:
                load[i] += pct

    def last_clash(self, rid: str, a: int, b: int, pct: float) -> int | None:
        """Last day in ``[a, b]`` on which ``pct`` more would exceed the capacity left."""
        ld = self.loads[rid]
        if not ld.capacity_known:
            return None
        self.ensure(b + 1)
        after, cap, work = ld.after, ld.capacity, ld.working
        for i in range(b, a - 1, -1):
            if work[i] and after[i] + pct > cap[i] + EPS:
                return i
        return None


@dataclass
class _Shape:
    """A task measured in working days of its own calendar, so it can be laid at any start."""

    days: _Days
    start: int
    end: int
    length: int  # working days in [start, end]
    parts: list[tuple[LevelBooking, int, int, int, int]]  # booking, offset, length, orig a, orig b


def _shape(t: LevelTask, grid: _Grid) -> _Shape:
    country = grid.cals[t.bookings[0].resource_id].country_code if t.bookings else None
    days = grid.days_for(country)
    o = grid.origin
    s, e = (t.start - o).days, (t.end - o).days
    hi = max([e] + [(bk.end - o).days for bk in t.bookings])
    grid.ensure(hi + 2)
    c = days.cum
    parts = []
    for bk in t.bookings:
        a, b = (bk.start - o).days, (bk.end - o).days
        parts.append((bk, c[a] - c[s], c[b + 1] - c[a], a, b))
    return _Shape(days, s, e, c[e + 1] - c[s], parts)


def _lay(shape: _Shape, grid: _Grid, start: int) -> tuple[int, list[tuple[LevelBooking, int, int]]] | None:
    """Task end and booking spans when the task starts on working day ``start``."""
    if start == shape.start:
        return shape.end, [(bk, a, b) for bk, _o, _n, a, b in shape.parts]
    days = shape.days
    base = days.cum[start]
    if shape.length > 0:
        end = grid.nth_working(days, base + shape.length - 1)
    else:
        end = start + (shape.end - shape.start)
    if end is None:
        return None
    spans = []
    for bk, off, n, a, b in shape.parts:
        if n <= 0:
            na = start + (a - shape.start)
            spans.append((bk, na, na + (b - a)))
            continue
        na = grid.nth_working(days, base + off)
        nb = grid.nth_working(days, base + off + n - 1)
        if na is None or nb is None:
            return None
        spans.append((bk, na, nb))
    return end, spans


def _earliest_by_links(task: LevelTask, preds: Sequence[LevelLink], placed: Mapping[str, TaskOutcome]) -> date | None:
    dur = (task.end - task.start).days
    best: date | None = None
    for ln in preds:
        p = placed.get(ln.predecessor)
        if p is None:
            continue
        lag = timedelta(days=ln.lag)
        if ln.kind == "SS":
            bound = p.new_start + lag
        elif ln.kind == "FF":
            bound = p.new_end + lag - timedelta(days=dur)
        elif ln.kind == "SF":
            bound = p.new_start + lag - timedelta(days=dur)
        else:
            bound = p.new_end + timedelta(days=1) + lag
        best = bound if best is None or bound > best else best
    return best


def level(
    tasks: Sequence[LevelTask],
    links: Sequence[LevelLink],
    calendars: Mapping[str, ResourceCalendar],
    *,
    max_delay_days: int = 90,
    is_working_for: Callable[[str | None], Callable[[date], bool]] | None = None,
    project_rank: Mapping[str, int] | None = None,
) -> LevelResult:
    """Level ``tasks`` against finite capacity. See the module docstring for the rules."""
    if not tasks:
        return LevelResult(date.min, {}, [], {})
    by_id = {t.id: t for t in tasks}
    links = [ln for ln in links if ln.predecessor in by_id and ln.successor in by_id]
    cycles = find_cycles(by_id, links)
    in_cycle = {t for comp in cycles for t in comp}
    links = [ln for ln in links if ln.predecessor not in in_cycle or ln.successor not in in_cycle]

    origin = min([t.start for t in tasks] + [bk.start for t in tasks for bk in t.bookings])
    last = max([t.end for t in tasks] + [bk.end for t in tasks for bk in t.bookings])
    resource_ids = sorted({bk.resource_id for t in tasks for bk in t.bookings})
    grid = _Grid(
        origin,
        (last - origin).days + max_delay_days + 16,
        resource_ids,
        calendars,
        is_working_for or default_is_working,
    )
    for t in tasks:
        for bk in t.bookings:
            grid.add("before", bk.resource_id, (bk.start - origin).days, (bk.end - origin).days, bk.percent)

    outcomes: dict[str, TaskOutcome] = {}
    unresolved: list[Unresolved] = []
    fixed = {t.id for t in tasks if not t.movable or t.id in in_cycle}
    for tid in sorted(fixed):
        t = by_id[tid]
        outcomes[tid] = TaskOutcome(tid, t.start, t.end, t.start, t.end)
        for bk in t.bookings:
            grid.add("after", bk.resource_id, (bk.start - origin).days, (bk.end - origin).days, bk.percent)
    for comp in cycles:
        unresolved.extend(Unresolved(tid, UNRESOLVED_CYCLE) for tid in comp)

    preds: dict[str, list[LevelLink]] = {}
    succs: dict[str, list[str]] = {}
    indeg: dict[str, int] = dict.fromkeys(by_id, 0)
    for ln in links:
        preds.setdefault(ln.successor, []).append(ln)
        succs.setdefault(ln.predecessor, []).append(ln.successor)
        indeg[ln.successor] += 1

    ranks = project_rank or {}
    unranked = max(ranks.values(), default=-1) + 1

    def _key(t: LevelTask) -> tuple[int, int, int, int, str]:
        flt = t.total_float if t.total_float is not None else 10**9
        rank = ranks.get(t.project_id, unranked) if t.project_id is not None else unranked
        return (rank, t.priority, flt, t.start.toordinal(), t.id)

    heap = [(_key(by_id[tid]), tid) for tid, d in indeg.items() if d == 0]
    heapq.heapify(heap)
    while heap:
        _k, tid = heapq.heappop(heap)
        if tid not in fixed:
            outcomes[tid] = _place(by_id[tid], preds.get(tid, ()), outcomes, grid, max_delay_days, unresolved)
        for s in succs.get(tid, ()):
            indeg[s] -= 1
            if indeg[s] == 0:
                heapq.heappush(heap, (_key(by_id[s]), s))

    flagged = {(u.task_id, u.resource_id) for u in unresolved}
    for tid in sorted(fixed - in_cycle):
        for bk in by_id[tid].bookings:
            ld = grid.loads[bk.resource_id]
            if not ld.capacity_known or (tid, bk.resource_id) in flagged:
                continue
            a = (bk.start - origin).days
            for i in range(a, a + (bk.end - bk.start).days + 1):
                if ld.working[i] and ld.after[i] > ld.capacity[i] + EPS:
                    unresolved.append(Unresolved(tid, UNRESOLVED_FIXED, bk.resource_id, origin + timedelta(days=i)))
                    flagged.add((tid, bk.resource_id))
                    break
    unresolved.sort(key=lambda u: (u.task_id, u.reason, u.resource_id or ""))
    return LevelResult(origin, outcomes, unresolved, grid.loads, cycles)


def _place(
    t: LevelTask,
    preds: Sequence[LevelLink],
    placed: Mapping[str, TaskOutcome],
    grid: _Grid,
    max_delay: int,
    unresolved: list[Unresolved],
) -> TaskOutcome:
    o = grid.origin
    shape = _shape(t, grid)
    bound = _earliest_by_links(t, preds, placed)
    first = shape.start
    if bound is not None and (bound - o).days > shape.start:
        grid.ensure((bound - o).days + 2)
        first = grid.nth_working(shape.days, shape.days.cum[(bound - o).days]) or (bound - o).days
    limit = first + max_delay
    failed: Unresolved | None = None
    for bk in t.bookings:
        cal = grid.cals[bk.resource_id]
        if cal.capacity_percent is not None and bk.percent > max(0.0, float(cal.capacity_percent)) + EPS:
            failed = Unresolved(t.id, UNRESOLVED_EXCEEDS, bk.resource_id)
            break
    start = first
    laid = None
    while failed is None:
        laid = _lay(shape, grid, start)
        if laid is None:
            failed = Unresolved(t.id, UNRESOLVED_NO_SLOT)
            break
        clash: tuple[int, int, str] | None = None
        for (bk, a, b), part in zip(laid[1], shape.parts, strict=True):
            i = grid.last_clash(bk.resource_id, a, b, bk.percent)
            if i is not None:
                clash = (i, part[1] if part[2] > 0 else 0, bk.resource_id)
                break
        if clash is None:
            break
        i, off, rid = clash
        # Any later start that still lays this booking over day i clashes again: jump past it.
        cum = shape.days.cum
        nxt = grid.nth_working(shape.days, max(0, cum[i + 1] - off))
        if nxt is not None and nxt <= start:
            nxt = grid.nth_working(shape.days, cum[start + 1])
        if nxt is None or nxt > limit:
            failed = Unresolved(t.id, UNRESOLVED_NO_SLOT, rid, o + timedelta(days=i))
            break
        start = nxt
    if failed is not None:
        unresolved.append(failed)
        start = first
        laid = _lay(shape, grid, start)
    if laid is None:  # the calendar has no working days at all: leave the task where it is
        start, laid = shape.start, _lay(shape, grid, shape.start)
    assert laid is not None
    end, spans = laid
    for bk, a, b in spans:
        grid.add("after", bk.resource_id, a, b, bk.percent)
    new_start, new_end = o + timedelta(days=start), o + timedelta(days=end)
    reason = None
    if start != shape.start:
        reason = REASON_CAPACITY if start > first else REASON_PREDECESSOR
    moved = {bk.assignment_id: (o + timedelta(days=a), o + timedelta(days=b)) for bk, a, b in spans}
    return TaskOutcome(
        t.id,
        t.start,
        t.end,
        new_start,
        new_end,
        reason,
        moved if start != shape.start else {},
    )
