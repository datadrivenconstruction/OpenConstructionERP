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
  silently break it.

Relations (predecessor -> dependent):

* ``supports``  - a slab, beam or foundation carries what stands on it, and a
  wall or column carries the slab or beam resting on its top;
* ``penetrates`` - a pipe, duct or cable tray passes through a wall or slab;
* ``hosts``     - a door, window, fixture or piece of equipment sits in or on
  a wall or slab;
* ``substrate`` - a finish or covering is applied onto a wall, slab or ceiling.

No I/O. Candidate pairs come from a uniform 3D grid joined with sorted cell
keys in NumPy, and the relation tests run on whole arrays, so the cost is
linear in element pairs with a small constant.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

import numpy as np

TOUCH_TOL = 0.05  # metres: faces closer than this count as touching
CELL = 4.0  # metres: grid cell for candidate search
MAX_EXAMPLES = 3
# Memory guard: a box covering more grid cells than this (wrong units, a site-sized slab) is left out of the
# pairing and counted in ``ModelPairs.skipped``; MAX_TOTAL_CELLS bounds the whole model, largest boxes dropped first.
MAX_BOX_CELLS = 4096
MAX_TOTAL_CELLS = 8_000_000
# Candidate joins are streamed in chunks of at most this many rows (a single key with more matches than that is
# still one chunk), so peak memory is bounded by it and not by the model size.
JOIN_CHUNK_ROWS = 2_000_000
_COORD_LIMIT = float((1 << 20) - 2) * CELL  # cell keys pack 21 bits per axis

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


@lru_cache(maxsize=4096)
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


def relation(host: Element, host_role: str, other: Element, other_role: str) -> str | None:
    """The rule under which ``other`` depends on ``host``, or ``None``."""
    h, o = host.box, other.box
    if h is None or o is None:
        return None
    resting_on_top = abs(o.z0 - h.z1) <= TOUCH_TOL and h.xy_overlap(o)
    if host_role in {"slab", "beam", "foundation"} and other_role in {"wall", "column", "insert", "slab", "beam"}:
        if resting_on_top:
            return "supports"
    if host_role in {"wall", "column"} and other_role in {"slab", "beam", host_role} and resting_on_top:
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
    if other_role == "finish" and host_role in {"wall", "slab", "ceiling", "column"} and h.intersects(o, TOUCH_TOL):
        return "substrate"
    return None


@dataclass
class Finding:
    kind: str  # sequence_conflict | missing_logic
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


def _cells(b: Box) -> list[tuple[int, int, int]]:
    """3D grid cells a box (grown by the touch tolerance) overlaps."""
    t = TOUCH_TOL
    ix0, ix1 = int((b.x0 - t) // CELL), int((b.x1 + t) // CELL)
    iy0, iy1 = int((b.y0 - t) // CELL), int((b.y1 + t) // CELL)
    iz0, iz1 = int((b.z0 - t) // CELL), int((b.z1 + t) // CELL)
    return [(i, j, k) for i in range(ix0, ix1 + 1) for j in range(iy0, iy1 + 1) for k in range(iz0, iz1 + 1)]


def _room_resolver(elements: list[Element]):
    spaces = [e for e in elements if element_role(e.element_type) == "space" and e.box is not None]
    grid: dict[tuple[int, int, int], list[Element]] = defaultdict(list)
    for s in spaces:
        for c in _cells(s.box):  # type: ignore[arg-type]
            grid[c].append(s)

    def room_of(e: Element) -> str:
        if e.box is not None and spaces:
            x, y, z = e.box.centre
            for s in grid.get((int(x // CELL), int(y // CELL), int(z // CELL)), ()):
                if s.box.contains_point(x, y, z):  # type: ignore[union-attr]
                    return s.name or s.id
        return e.storey or ""

    return room_of


def _reach_bits(succs: dict[int, list[int]], src: int, n: int) -> bytes:
    """Activities reachable from ``src`` as a packed bitset (n/8 bytes, so memory stays O(T^2/8) in total)."""
    seen = bytearray(n)
    q = deque([src])
    while q:
        for m in succs.get(q.popleft(), ()):
            if not seen[m]:
                seen[m] = 1
                q.append(m)
    return np.packbits(np.frombuffer(seen, dtype=np.uint8)).tobytes()


_ROLE_CODE = {r: i + 1 for i, (r, _) in enumerate(_ROLE_PATTERNS)}  # 0 = unknown
_C = _ROLE_CODE


def _oversize(boxes: np.ndarray, active: np.ndarray) -> np.ndarray:
    """Mask of active boxes to leave out: out of range, over MAX_BOX_CELLS, or past the model-wide cell budget."""
    lo = np.floor((boxes[:, :3] - TOUCH_TOL) / CELL)
    hi = np.floor((boxes[:, 3:] + TOUCH_TOL) / CELL)
    counts = np.prod(hi - lo + 1.0, axis=1)  # float: cannot overflow
    bad = active & (
        (np.abs(boxes) > _COORD_LIMIT).any(axis=1) | ~np.isfinite(counts) | (counts > MAX_BOX_CELLS)
    )
    ok = np.flatnonzero(active & ~bad)
    by_size = ok[np.argsort(counts[ok], kind="stable")]
    over = np.cumsum(counts[by_size]) > MAX_TOTAL_CELLS
    bad[by_size[over]] = True
    return bad


def _explode_cells(boxes: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(row, cell key, first cell per box) for every grid cell each box overlaps."""
    lo = np.floor((boxes[:, :3] - TOUCH_TOL) / CELL).astype(np.int64)
    hi = np.floor((boxes[:, 3:] + TOUCH_TOL) / CELL).astype(np.int64)
    n = hi - lo + 1
    counts = n[:, 0] * n[:, 1] * n[:, 2]
    rows = np.repeat(np.arange(len(boxes)), counts)
    offs = np.arange(counts.sum()) - np.repeat(np.cumsum(counts) - counts, counts)
    nx, ny = n[rows, 0], n[rows, 1]
    i = lo[rows, 0] + offs % nx
    j = lo[rows, 1] + (offs // nx) % ny
    k = lo[rows, 2] + offs // (nx * ny)
    key = ((i + (1 << 20)) << 42) | ((j + (1 << 20)) << 21) | (k + (1 << 20))
    return rows, key, lo


def _join(left_key: np.ndarray, right_key: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Index pairs (l, r) with equal keys."""
    order = np.argsort(right_key, kind="stable")
    rk = right_key[order]
    a = np.searchsorted(rk, left_key, "left")
    b = np.searchsorted(rk, left_key, "right")
    cnt = b - a
    li = np.repeat(np.arange(len(left_key)), cnt)
    pos = np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt) + np.repeat(a, cnt)
    return li, order[pos]


def _join_iter(left_key: np.ndarray, right_key: np.ndarray, max_rows: int | None = None):
    """Like :func:`_join`, yielding index pairs in chunks of at most ``max_rows`` rows (default JOIN_CHUNK_ROWS)."""
    cap = max(1, max_rows or JOIN_CHUNK_ROWS)
    order = np.argsort(right_key, kind="stable")
    rk = right_key[order]
    a = np.searchsorted(rk, left_key, "left")
    cnt = np.searchsorted(rk, left_key, "right") - a
    csum = np.cumsum(cnt)
    n, start = len(left_key), 0
    while start < n:
        base = int(csum[start - 1]) if start else 0
        end = min(n, max(start + 1, int(np.searchsorted(csum, base + cap, "right"))))
        c = cnt[start:end]
        li = np.repeat(np.arange(start, end), c)
        pos = np.arange(len(li)) - np.repeat(np.cumsum(c) - c, c) + np.repeat(a[start:end], c)
        if len(li):
            yield li, order[pos]
        start = end


def _relations(hb: np.ndarray, hr: np.ndarray, ob: np.ndarray, orole: np.ndarray) -> np.ndarray:
    """Rule code per pair: 0 none, 1 supports, 2 penetrates, 3 hosts, 4 substrate (same order as ``relation``)."""
    t = TOUCH_TOL
    xy = (hb[:, 0] < ob[:, 3]) & (ob[:, 0] < hb[:, 3]) & (hb[:, 1] < ob[:, 4]) & (ob[:, 1] < hb[:, 4])
    xy_t = (hb[:, 0] < ob[:, 3] + t) & (ob[:, 0] < hb[:, 3] + t) & (hb[:, 1] < ob[:, 4] + t) & (ob[:, 1] < hb[:, 4] + t)
    inter = xy & (hb[:, 2] < ob[:, 5]) & (ob[:, 2] < hb[:, 5])
    inter_t = xy_t & (hb[:, 2] < ob[:, 5] + t) & (ob[:, 2] < hb[:, 5] + t)
    on_top = (np.abs(ob[:, 2] - hb[:, 5]) <= t) & xy
    isin = np.isin
    r1 = (
        isin(hr, [_C["slab"], _C["beam"], _C["foundation"]])
        & isin(orole, [_C["wall"], _C["column"], _C["insert"], _C["slab"], _C["beam"]])
        & on_top
    )
    r2 = isin(hr, [_C["wall"], _C["column"]]) & (isin(orole, [_C["slab"], _C["beam"]]) | (orole == hr)) & on_top
    mep = (orole == _C["mep"]) & isin(hr, [_C["wall"], _C["slab"]]) & inter
    ext = hb[:, 3:] - hb[:, :3]
    axis = np.argmin(ext, axis=1)
    rows = np.arange(len(hb))
    h0, h1 = hb[rows, axis], hb[rows, axis + 3]
    o0, o1 = ob[rows, axis], ob[rows, axis + 3]
    through = (o0 < h0 - t / 2) & (o1 > h1 + t / 2)
    r4 = (orole == _C["insert"]) & isin(hr, [_C["wall"], _C["slab"]]) & inter_t
    r5 = (orole == _C["finish"]) & isin(hr, [_C["wall"], _C["slab"], _C["ceiling"], _C["column"]]) & inter_t
    out = np.zeros(len(hb), dtype=np.int8)
    out = np.where(r5, 4, out)
    out = np.where(r4, 3, out)
    out = np.where(mep, np.where(through, 2, 0), out)
    out = np.where(r2 | r1, 1, out)
    return out


_RULE_NAMES = ("", "supports", "penetrates", "hosts", "substrate")


def _compat() -> np.ndarray:
    """[host role, dependent role] -> can any rule relate them (prunes candidates before geometry)."""
    m = np.zeros((len(_ROLE_CODE) + 1, len(_ROLE_CODE) + 1), dtype=bool)
    pairs = {
        ("slab", "wall"),
        ("slab", "column"),
        ("slab", "insert"),
        ("slab", "slab"),
        ("slab", "beam"),
        ("beam", "wall"),
        ("beam", "column"),
        ("beam", "insert"),
        ("beam", "slab"),
        ("beam", "beam"),
        ("foundation", "wall"),
        ("foundation", "column"),
        ("foundation", "insert"),
        ("foundation", "slab"),
        ("foundation", "beam"),
        ("wall", "wall"),
        ("column", "column"),
        ("wall", "slab"),
        ("wall", "beam"),
        ("column", "slab"),
        ("column", "beam"),
        ("wall", "mep"),
        ("slab", "mep"),
        ("wall", "insert"),
        ("wall", "finish"),
        ("slab", "finish"),
        ("ceiling", "finish"),
        ("column", "finish"),
    }
    for h, o in pairs:
        m[_ROLE_CODE[h], _ROLE_CODE[o]] = True
    return m


_COMPAT = _compat()


@dataclass(frozen=True)
class ModelPairs:
    """Physical dependencies of one model: depends only on geometry, so it is cached per model version."""

    ids: list[str]
    host: np.ndarray  # element row of the element that must come first
    other: np.ndarray  # element row of the dependent element
    rule: np.ndarray  # 1 supports, 2 penetrates, 3 hosts, 4 substrate
    room_code: np.ndarray  # room per element row (valid for dependent rows)
    room_names: list[str]
    skipped: int = 0  # elements left out because their box is too large or out of range (see MAX_BOX_CELLS)

    @property
    def size(self) -> int:
        return len(self.host)


_DECLARED_UNITS = {
    "m": 1.0,
    "metre": 1.0,
    "meter": 1.0,
    "mm": 0.001,
    "millimetre": 0.001,
    "millimeter": 0.001,
    "cm": 0.01,
    "centimetre": 0.01,
    "centimeter": 0.01,
    "ft": 0.3048,
    "foot": 0.3048,
    "feet": 0.3048,
    "in": 0.0254,
    "inch": 0.0254,
}


def metres_per_unit(elements: list[Element], declared: str | None = None) -> float:
    """Model length unit in metres: the declared unit, else mm/cm inferred from typical wall/column height.

    Feet are never inferred: a median height of 6.5-60 is as likely a tall metre model (halls) as a feet model,
    so an undeclared model is read as metres.
    """
    if declared and declared.strip().lower() in _DECLARED_UNITS:
        return _DECLARED_UNITS[declared.strip().lower()]
    heights = sorted(
        e.box.z1 - e.box.z0  # type: ignore[union-attr]
        for e in elements
        if e.box is not None and element_role(e.element_type) in {"wall", "column"} and e.box.z1 > e.box.z0
    )
    if not heights:
        return 1.0
    h = heights[len(heights) // 2]
    if h > 1000:
        return 0.001
    if h > 60:
        return 0.01
    return 1.0


def derive_pairs(elements: list[Element], scale: float = 1.0) -> ModelPairs:
    """Every (host, dependent) element pair and its rule, with the dependent element's room.

    ``scale`` converts model units to metres (see :func:`metres_per_unit`).
    """
    rows = [e for e in elements if e.box is not None]
    ids = [e.id for e in rows]
    empty = np.zeros(0, dtype=np.int64)
    if not rows:
        return ModelPairs(ids, empty, empty, np.zeros(0, dtype=np.int8), empty, [])
    roles = np.array([_ROLE_CODE.get(element_role(e.element_type) or "", 0) for e in rows], dtype=np.int16)
    boxes = np.array([(e.box.x0, e.box.y0, e.box.z0, e.box.x1, e.box.y1, e.box.z1) for e in rows], dtype=np.float64)  # type: ignore[union-attr]
    boxes *= scale
    skip = _oversize(boxes, roles != 0)
    roles[skip] = 0
    skipped = int(skip.sum())
    host_idx = np.flatnonzero(np.isin(roles, [_ROLE_CODE[r] for r in HOST_ROLES]))
    other_idx = np.flatnonzero((roles != 0) & (roles != _ROLE_CODE["space"]))
    room_code = np.zeros(len(rows), dtype=np.int64)
    if len(host_idx) == 0 or len(other_idx) == 0:
        return ModelPairs(ids, empty, empty, np.zeros(0, dtype=np.int8), room_code, [], skipped)
    h_rows, h_key, h_lo = _explode_cells(boxes[host_idx])
    o_rows, o_key, o_lo = _explode_cells(boxes[other_idx])
    mask21 = (1 << 21) - 1
    others: list[np.ndarray] = []
    hosts: list[np.ndarray] = []
    for li, ri in _join_iter(o_key, h_key):
        other = other_idx[o_rows[li]]
        host = host_idx[h_rows[ri]]
        ok = _COMPAT[roles[host], roles[other]]
        li, ri, other, host = li[ok], ri[ok], other[ok], host[ok]
        # A pair shares several cells; keep it only in the first shared one (no global dedupe sort).
        key = o_key[li]
        cell = np.stack(((key >> 42) - (1 << 20), ((key >> 21) & mask21) - (1 << 20), (key & mask21) - (1 << 20)), 1)
        first = np.maximum(o_lo[o_rows[li]], h_lo[h_rows[ri]])
        keep = (other != host) & (cell == first).all(axis=1)
        others.append(other[keep])
        hosts.append(host[keep])
    other = np.concatenate(others) if others else empty
    host = np.concatenate(hosts) if hosts else empty
    rule = _relations(boxes[host], roles[host], boxes[other], roles[other])
    hit = rule > 0
    other, host, rule = other[hit], host[hit], rule[hit]

    # Room of each dependent element: the space containing its centre, else its level.
    deps = np.unique(other)
    room_label = [rows[o].storey or "" for o in deps.tolist()]
    space_idx = np.flatnonzero(roles == _ROLE_CODE["space"])
    if len(space_idx):
        s_rows, s_key, _ = _explode_cells(boxes[space_idx])
        centre = (boxes[deps, :3] + boxes[deps, 3:]) / 2
        c = np.floor(centre / CELL).astype(np.int64)
        c_key = ((c[:, 0] + (1 << 20)) << 42) | ((c[:, 1] + (1 << 20)) << 21) | (c[:, 2] + (1 << 20))
        di, si = _join(c_key, s_key)
        sb = boxes[space_idx[s_rows[si]]]
        cc = centre[di]
        inside = np.all((sb[:, :3] <= cc) & (cc <= sb[:, 3:]), axis=1)
        di, si = di[inside], si[inside]
        # first containing space in input order, like the scalar resolver
        order = np.lexsort((space_idx[s_rows[si]], di))
        di, si = di[order], si[order]
        firsts = np.flatnonzero(np.r_[True, di[1:] != di[:-1]]) if len(di) else np.zeros(0, dtype=np.int64)
        for d, sp in zip(di[firsts].tolist(), space_idx[s_rows[si[firsts]]].tolist(), strict=True):
            room_label[d] = rows[sp].name or rows[sp].id
    room_names: list[str] = []
    room_id: dict[str, int] = {}
    for d, name in zip(deps.tolist(), room_label, strict=True):
        code = room_id.get(name)
        if code is None:
            code = room_id[name] = len(room_names)
            room_names.append(name)
        room_code[d] = code
    return ModelPairs(ids, host.astype(np.int64), other.astype(np.int64), rule, room_code, room_names, skipped)


def check_logic(
    elements: list[Element],
    element_activities: dict[str, list[str]],
    activities: dict[str, ActivityWindow],
    relationships: list[Edge],
) -> list[Finding]:
    """All findings, most severe first (conflicts by days early, then missing logic)."""
    return check_pairs(derive_pairs(elements, metres_per_unit(elements)), element_activities, activities, relationships)


Edge = tuple[str, str] | tuple[str, str, str, int]  # (pred, succ[, type, lag_days]); two-tuples mean FS+0


def schedule_edges(
    canonical: list[tuple[str, str, str | None, int | None]],
    activities: list[tuple[str, str | None, object]],
) -> list[Edge]:
    """Edges the CPM engine would use: table rows, else the activity-embedded JSON; summary activities dropped."""
    summary = {a for a, kind, _ in activities if (kind or "task") == "summary"}
    raw: list[tuple[str, str, str, int]] = [(p, s, (t or "FS").upper(), lag or 0) for p, s, t, lag in canonical]
    if not canonical:
        for aid, _kind, deps in activities:
            for dep in deps if isinstance(deps, list) else []:
                d = dep if isinstance(dep, dict) else {"activity_id": dep}
                try:
                    lag = int(d.get("lag_days") or 0)
                except (TypeError, ValueError):
                    lag = 0
                raw.append((str(d.get("activity_id", "")), aid, str(d.get("type") or "FS").upper(), lag))
    return [e for e in raw if e[0] not in summary and e[1] not in summary]


@dataclass
class LogicResult:
    """Findings capped for transport, with totals over the full set."""

    findings: list[Finding]
    total: int
    room_counts: dict[str, tuple[int, int]]  # room -> (conflicts, missing) over all findings


def check_pairs(
    pairs: ModelPairs,
    element_activities: dict[str, list[str]],
    activities: dict[str, ActivityWindow],
    relationships: list[Edge],
) -> list[Finding]:
    """Findings for one schedule over a model's cached pairs; cost is linear in pairs, no geometry."""
    return check_pairs_capped(pairs, element_activities, activities, relationships).findings


def check_pairs_capped(
    pairs: ModelPairs,
    element_activities: dict[str, list[str]],
    activities: dict[str, ActivityWindow],
    relationships: list[Edge],
    limit: int | None = None,
) -> LogicResult:
    """Like :func:`check_pairs`; with ``limit`` only that many Finding objects are built.

    The kept findings are the top-ranked ones, except that every room first gets its best finding, so no room that
    is counted in ``room_counts`` is empty in the payload (when there are more rooms than ``limit``, rooms rank by
    their best finding).
    """
    empty = LogicResult([], 0, {})
    if pairs.size == 0:
        return empty
    act_ids = list(activities)
    act_index = {a: i for i, a in enumerate(act_ids)}
    ea_elem: list[int] = []
    ea_act: list[int] = []
    for i, eid in enumerate(pairs.ids):
        acts = element_activities.get(eid)
        if acts:
            for a in acts:
                j = act_index.get(a)
                if j is not None:
                    ea_elem.append(i)
                    ea_act.append(j)
    if not ea_elem:
        return empty
    ea_elem_arr = np.array(ea_elem, dtype=np.int64)
    ea_act_arr = np.array(ea_act, dtype=np.int64)
    host, other, rule = pairs.host, pairs.other, pairs.rule
    n_act, n_room = len(act_ids), max(1, len(pairs.room_names))
    # Streamed: pairs x host-activities x dependent-activities never exists as one array. Chunks arrive in
    # ascending pair order, so the first MAX_EXAMPLES pairs seen per group are its smallest.
    groups: dict[int, list] = {}  # group -> [count, first pair indices]
    for p, he in _join_iter(host, ea_elem_arr):
        host_act = ea_act_arr[he]
        for q, oe in _join_iter(other[p], ea_elem_arr):
            pa, sa, pair3 = host_act[q], ea_act_arr[oe], p[q]
            same = pa != sa
            pa, sa, pair3 = pa[same], sa[same], pair3[same]
            if len(pa) == 0:
                continue
            group = (pa * n_act + sa) * n_room + pairs.room_code[other[pair3]]
            order = np.lexsort((pair3, group))
            gs = group[order]
            starts = np.flatnonzero(np.r_[True, gs[1:] != gs[:-1]])
            counts = np.diff(np.r_[starts, len(gs)])
            for g, st, cnt in zip(gs[starts].tolist(), starts.tolist(), counts.tolist(), strict=True):
                entry = groups.get(g)
                if entry is None:
                    entry = groups[g] = [0, []]
                entry[0] += cnt
                if len(entry[1]) < MAX_EXAMPLES:
                    entry[1].extend(pair3[order[st : st + min(cnt, MAX_EXAMPLES - len(entry[1]))]].tolist())
    if not groups:
        return empty

    succs: dict[int, list[int]] = defaultdict(list)
    for rel in relationships:
        # Only finish-to-start with a non-negative lag guarantees the predecessor finishes before the successor starts.
        if len(rel) > 2 and (str(rel[2]).upper() != "FS" or int(rel[3]) < 0):  # type: ignore[misc]
            continue
        u, v = act_index.get(rel[0]), act_index.get(rel[1])
        if u is not None and v is not None:
            succs[u].append(v)
    reach: dict[int, bytes] = {}
    ids = pairs.ids
    cands: list[tuple] = []  # (rank key, group data) - Finding objects are built only for the kept ones
    room_counts: dict[str, list[int]] = {}
    for g, (cnt, exs) in groups.items():
        rest, room_c = divmod(g, n_room)
        pi, si = divmod(rest, n_act)
        pw, sw = activities[act_ids[pi]], activities[act_ids[si]]
        if pw.end is None or sw.start is None:
            continue  # an undated activity has no date order to protect
        days = (pw.end - sw.start).days + 1 if sw.start <= pw.end else 0
        if days > 0:
            kind = "sequence_conflict"
        else:
            bits = reach.get(pi)
            if bits is None:
                bits = reach[pi] = _reach_bits(succs, pi, n_act)
            if (bits[si >> 3] >> (7 - (si & 7))) & 1:
                continue
            kind = "missing_logic"
        room = pairs.room_names[room_c] if pairs.room_names else ""
        rc = room_counts.setdefault(room, [0, 0])
        rc[0 if kind == "sequence_conflict" else 1] += 1
        key = f"{act_ids[pi]}>{act_ids[si]}@{room}"
        cands.append(((kind != "sequence_conflict", -days, -cnt, key), kind, pi, si, room, days, cnt, exs))
    cands.sort(key=lambda c: c[0])
    chosen = cands
    if limit is not None and len(cands) > limit:
        best: dict[str, int] = {}
        for i, c in enumerate(cands):
            best.setdefault(c[4], i)
        picked = set(sorted(best.values())[:limit])
        for i in range(len(cands)):
            if len(picked) >= limit:
                break
            picked.add(i)
        chosen = [cands[i] for i in sorted(picked)]

    out: list[Finding] = []
    for _rank, kind, pi, si, room, days, cnt, exs in chosen:
        pw, sw = activities[act_ids[pi]], activities[act_ids[si]]
        rule_name = _RULE_NAMES[int(rule[exs[0]])]
        out.append(
            Finding(
                kind=kind,
                rule=rule_name,
                room=room,
                predecessor_activity_id=act_ids[pi],
                successor_activity_id=act_ids[si],
                predecessor_activity_name=pw.name,
                successor_activity_name=sw.name,
                predecessor_finish=pw.end.isoformat() if pw.end else None,
                successor_start=sw.start.isoformat() if sw.start else None,
                days_early=days,
                confidence=RULE_CONFIDENCE[rule_name],
                element_pairs=cnt,
                examples=[(ids[int(host[k])], ids[int(other[k])]) for k in exs],
            )
        )
    return LogicResult(out, len(cands), {r: (c[0], c[1]) for r, c in room_counts.items()})
