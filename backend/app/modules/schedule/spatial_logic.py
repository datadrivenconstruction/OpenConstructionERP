# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Model-derived schedule logic check.

Derives physical dependencies between model elements from their category and
geometry (axis-aligned boxes, metres, Z up), maps them onto the activities the
elements are linked to, and reports two kinds of finding per activity pair and
room:

* ``sequence_conflict`` - the dependent element's activity starts before the
  activity of the element it depends on has finished;
* ``missing_logic`` - the dates happen to be in order, but no chain of
  relationships (direct or transitive) guarantees it, so the next update can
  silently break it;
* ``inverted_logic`` - the schedule already orders the two activities the
  opposite way round (directly or transitively).

Only finish-to-start links with a non-negative lag guarantee that one activity
finishes before another starts; SS, FF, SF and negative lags do not count.

Relations (predecessor -> dependent):

* ``supports``  - a slab, beam or foundation carries what stands on it, and a
  wall or column carries the slab or beam resting on its top;
* ``penetrates`` - a pipe, duct or cable tray passes through a wall or slab;
* ``hosts``     - a door, window, fixture or piece of equipment sits in or on
  a wall or slab;
* ``substrate`` - a finish or covering is applied onto a wall, slab or ceiling.

Pure Python, no I/O. Candidate pairs come from a uniform XY grid over the host
elements, so the cost is linear in elements for realistic models.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date

TOUCH_TOL = 0.05  # metres: faces closer than this count as touching
CELL = 4.0  # metres: grid cell for candidate search
MAX_EXAMPLES = 3
# A box spanning more grid cells than this (a malformed box, or a model in
# millimetres) is skipped and counted instead of being materialised.
MAX_CELLS_PER_BOX = 4096

# Role of an element, from its type/category text (IFC class names and
# authoring-tool category names both occur in element_type).
_ROLE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("space", re.compile(r"space|room|zone", re.I)),
    ("opening", re.compile(r"opening", re.I)),
    ("finish", re.compile(r"covering|finish|plaster|paint|tile|flooring|cladding|screed", re.I)),
    ("ceiling", re.compile(r"ceiling", re.I)),
    ("mep", re.compile(r"pipe|duct|cable|conduit|tray|flowsegment|sprinkler", re.I)),
    ("insert", re.compile(r"door|window|fixture|terminal|furnish|equipment|plumbing|lighting|sanitary", re.I)),
    ("foundation", re.compile(r"footing|foundation|pile", re.I)),
    ("slab", re.compile(r"slab|floor|roof|deck", re.I)),
    ("column", re.compile(r"column", re.I)),
    ("beam", re.compile(r"beam|girder|joist|framing", re.I)),
    ("wall", re.compile(r"wall|curtain", re.I)),
]

HOST_ROLES = frozenset({"wall", "slab", "beam", "foundation", "column", "ceiling"})

RULE_CONFIDENCE = {"supports": 0.8, "penetrates": 0.7, "hosts": 0.75, "substrate": 0.6}


def element_role(element_type: str | None) -> str | None:
    """Coarse construction role of an element, or ``None`` when unknown."""
    if not element_type:
        return None
    for role, pattern in _ROLE_PATTERNS:
        if pattern.search(element_type):
            return role
    return None


@dataclass(frozen=True)
class Box:
    x0: float
    y0: float
    z0: float
    x1: float
    y1: float
    z1: float

    @classmethod
    def parse(cls, raw: object) -> Box | None:
        if not isinstance(raw, dict):
            return None
        try:
            b = cls(*(float(raw[k]) for k in ("min_x", "min_y", "min_z", "max_x", "max_y", "max_z")))
        except (KeyError, TypeError, ValueError):
            return None
        if not all(math.isfinite(v) for v in (b.x0, b.y0, b.z0, b.x1, b.y1, b.z1)):
            return None
        if not (b.x0 <= b.x1 and b.y0 <= b.y1 and b.z0 <= b.z1):
            return None
        return b

    def xy_overlap(self, o: Box, tol: float = 0.0) -> bool:
        return self.x0 < o.x1 + tol and o.x0 < self.x1 + tol and self.y0 < o.y1 + tol and o.y0 < self.y1 + tol

    def intersects(self, o: Box, tol: float = 0.0) -> bool:
        return self.xy_overlap(o, tol) and self.z0 < o.z1 + tol and o.z0 < self.z1 + tol

    def contains_point(self, x: float, y: float, z: float) -> bool:
        return self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1 and self.z0 <= z <= self.z1

    @property
    def centre(self) -> tuple[float, float, float]:
        return ((self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2, (self.z0 + self.z1) / 2)


@dataclass(frozen=True)
class Element:
    id: str
    element_type: str | None
    box: Box | None
    storey: str | None = None
    name: str | None = None


@dataclass(frozen=True)
class ActivityWindow:
    id: str
    name: str
    start: date | None
    end: date | None


def _applied_to_face(host: Box, finish: Box) -> bool:
    """The finish lies on a face of the host: touching along its thin axis, overlapping across the other two.

    A wall standing next to a floor finish touches only its edge, so it is not a substrate.
    """
    pairs = [
        (finish.x0, finish.x1, host.x0, host.x1),
        (finish.y0, finish.y1, host.y0, host.y1),
        (finish.z0, finish.z1, host.z0, host.z1),
    ]
    thin = min(range(3), key=lambda i: pairs[i][1] - pairs[i][0])
    f0, f1, h0, h1 = pairs[thin]
    if not (abs(f0 - h1) <= TOUCH_TOL or abs(f1 - h0) <= TOUCH_TOL):
        return False
    return all(min(p[1], p[3]) - max(p[0], p[2]) > 0 for i, p in enumerate(pairs) if i != thin)


def relation(host: Element, host_role: str, other: Element, other_role: str) -> str | None:
    """The rule under which ``other`` depends on ``host``, or ``None``."""
    h, o = host.box, other.box
    if h is None or o is None:
        return None
    resting_on_top = abs(o.z0 - h.z1) <= TOUCH_TOL and h.xy_overlap(o)
    if host_role in {"slab", "beam", "foundation"} and other_role in {"wall", "column", "insert", "slab", "beam"}:
        if resting_on_top:
            return "supports"
    if host_role in {"wall", "column"} and other_role in {"slab", "beam"} and resting_on_top:
        return "supports"
    if other_role == "mep" and host_role in {"wall", "slab"} and h.intersects(o):
        # Passing through: the MEP box sticks out of the host on both sides of
        # the host's thinnest axis.
        spans = [(h.x0, h.x1, o.x0, o.x1), (h.y0, h.y1, o.y0, o.y1), (h.z0, h.z1, o.z0, o.z1)]
        thin = min(spans, key=lambda s: s[1] - s[0])
        if thin[2] < thin[0] - TOUCH_TOL / 2 and thin[3] > thin[1] + TOUCH_TOL / 2:
            return "penetrates"
        return None
    if other_role == "insert" and host_role in {"wall", "slab"} and h.intersects(o, TOUCH_TOL):
        return "hosts"
    if other_role == "finish" and host_role in {"wall", "slab", "ceiling", "column"} and _applied_to_face(h, o):
        return "substrate"
    return None


@dataclass
class Finding:
    kind: str  # sequence_conflict | missing_logic | inverted_logic
    rule: str
    room: str
    predecessor_activity_id: str
    successor_activity_id: str
    predecessor_activity_name: str
    successor_activity_name: str
    predecessor_finish: str | None
    successor_start: str | None
    days_early: int
    confidence: float
    element_pairs: int = 0
    examples: list[tuple[str, str]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.predecessor_activity_id}>{self.successor_activity_id}@{self.room}"


def _cell_ranges(b: Box) -> tuple[range, range, range]:
    t = TOUCH_TOL
    return (
        range(int((b.x0 - t) // CELL), int((b.x1 + t) // CELL) + 1),
        range(int((b.y0 - t) // CELL), int((b.y1 + t) // CELL) + 1),
        range(int((b.z0 - t) // CELL), int((b.z1 + t) // CELL) + 1),
    )


def _too_big(b: Box) -> bool:
    rx, ry, rz = _cell_ranges(b)
    return len(rx) * len(ry) * len(rz) > MAX_CELLS_PER_BOX


def _cells(b: Box) -> list[tuple[int, int, int]]:
    """3D grid cells a box (grown by the touch tolerance) overlaps; callers skip ``_too_big`` boxes."""
    rx, ry, rz = _cell_ranges(b)
    return [(i, j, k) for i in rx for j in ry for k in rz]


def _volume(b: Box) -> float:
    return (b.x1 - b.x0) * (b.y1 - b.y0) * (b.z1 - b.z0)


def _room_resolver(elements: list[Element]):
    spaces = [
        e for e in elements if element_role(e.element_type) == "space" and e.box is not None and not _too_big(e.box)
    ]
    # Overlapping space volumes: the tightest one wins, ties by id, so the room never depends on input order.
    spaces.sort(key=lambda s: (_volume(s.box), s.id))  # type: ignore[arg-type]
    seen_labels: dict[tuple[str, str], int] = defaultdict(int)
    for s in spaces:
        seen_labels[(s.storey or "", s.name or s.id)] += 1
    labels: dict[str, str] = {}
    for s in spaces:
        base = s.name or s.id
        if seen_labels[(s.storey or "", base)] > 1:
            base = f"{base} #{s.id}"
        # Names repeat across storeys; qualify so findings of different floors never merge.
        labels[s.id] = f"{base} ({s.storey})" if s.storey else base
    grid: dict[tuple[int, int, int], list[Element]] = defaultdict(list)
    for s in spaces:
        for c in _cells(s.box):  # type: ignore[arg-type]
            grid[c].append(s)

    def room_of(e: Element) -> str:
        if e.box is not None and spaces:
            x, y, z = e.box.centre
            for s in grid.get((int(x // CELL), int(y // CELL), int(z // CELL)), ()):
                if s.box.contains_point(x, y, z):  # type: ignore[union-attr]
                    return labels[s.id]
        return e.storey or ""

    return room_of


class _Order:
    """Which activity pairs the schedule's links order, and in which direction."""

    def __init__(self, relationships: list[tuple]) -> None:
        self.succs: dict[str, set[str]] = defaultdict(set)
        for rel in relationships:
            p, s = rel[0], rel[1]
            kind = str(rel[2]).upper() if len(rel) > 2 and rel[2] else "FS"
            lag = int(rel[3] or 0) if len(rel) > 3 else 0
            if kind == "FS" and lag >= 0:
                self.succs[p].add(s)
        self._cache: dict[tuple[str, str], bool] = {}

    def reaches(self, src: str, dst: str) -> bool:
        """Targeted search with early exit: memory is O(activities) per call, never per source."""
        key = (src, dst)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        seen = {src}
        q = deque([src])
        found = False
        while q and not found:
            for m in self.succs.get(q.popleft(), ()):
                if m == dst:
                    found = True
                    break
                if m not in seen:
                    seen.add(m)
                    q.append(m)
        self._cache[key] = found
        return found


def check_logic(
    elements: list[Element],
    element_activities: dict[str, list[str]],
    activities: dict[str, ActivityWindow],
    relationships: list[tuple],
    stats: dict[str, int] | None = None,
) -> list[Finding]:
    """All findings, most severe first (conflicts by overlap, then missing logic).

    ``relationships`` are ``(pred, succ)`` or ``(pred, succ, type, lag_days)``. When ``stats`` is given,
    ``skipped_elements`` is set to the number of linked elements whose box was too large to index.
    """
    candidates = [e for e in elements if element_activities.get(e.id) and e.box is not None]
    linked = [e for e in candidates if not _too_big(e.box)]  # type: ignore[arg-type]
    if stats is not None:
        stats["skipped_elements"] = len(candidates) - len(linked)
    roles = {e.id: element_role(e.element_type) for e in linked}
    grid: dict[tuple[int, int, int], list[Element]] = defaultdict(list)
    for e in linked:
        if roles[e.id] in HOST_ROLES:
            for c in _cells(e.box):  # type: ignore[arg-type]
                grid[c].append(e)

    room_of = _room_resolver(elements)
    order = _Order(relationships)
    found: dict[str, Finding] = {}

    for other in linked:
        o_role = roles[other.id]
        if o_role is None or o_role == "space":
            continue
        seen_hosts: set[str] = set()
        room: str | None = None
        for c in _cells(other.box):  # type: ignore[arg-type]
            for host in grid.get(c, ()):
                if host.id == other.id or host.id in seen_hosts:
                    continue
                seen_hosts.add(host.id)
                rule = relation(host, roles[host.id], other, o_role)  # type: ignore[arg-type]
                if rule is None:
                    continue
                if room is None:
                    room = room_of(other)
                for pa in element_activities[host.id]:
                    for sa in element_activities[other.id]:
                        if pa == sa:
                            continue
                        _record(found, rule, room, pa, sa, host.id, other.id, activities, order)

    out = list(found.values())
    out.sort(key=lambda f: (f.kind == "missing_logic", -f.days_early, -f.element_pairs, f.key))
    return out


def _record(
    found: dict[str, Finding],
    rule: str,
    room: str,
    pa: str,
    sa: str,
    host_id: str,
    other_id: str,
    activities: dict[str, ActivityWindow],
    order: _Order,
) -> None:
    key = f"{pa}>{sa}@{room}"
    f = found.get(key)
    if f is None:
        p, s = activities.get(pa), activities.get(sa)
        if p is None or s is None:
            return
        overlap = 0
        if p.end and s.start and s.start <= p.end:
            overlap = (p.end - s.start).days + 1
        elif p.end is None and p.start and s.start and s.start >= p.start:
            overlap = 1  # open-ended predecessor still running when the successor starts
        if order.reaches(sa, pa):
            kind = "inverted_logic"
        elif s.start is None or (p.end is None and p.start is None):
            return  # nothing to compare: dates are not evidence of missing logic
        elif overlap > 0:
            kind = "sequence_conflict"
        elif not order.reaches(pa, sa):
            kind = "missing_logic"
        else:
            return
        f = Finding(
            kind=kind,
            rule=rule,
            room=room,
            predecessor_activity_id=pa,
            successor_activity_id=sa,
            predecessor_activity_name=p.name,
            successor_activity_name=s.name,
            predecessor_finish=p.end.isoformat() if p.end else None,
            successor_start=s.start.isoformat() if s.start else None,
            days_early=overlap,
            confidence=RULE_CONFIDENCE[rule],
        )
        found[key] = f
    f.element_pairs += 1
    if len(f.examples) < MAX_EXAMPLES:
        f.examples.append((host_id, other_id))
