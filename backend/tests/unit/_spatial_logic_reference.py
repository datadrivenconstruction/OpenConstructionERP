"""Scalar reference of the logic check: one host/element pair at a time, kept to test the vectorised engine."""

from __future__ import annotations

from collections import defaultdict, deque

from app.modules.schedule.spatial_logic import (
    HOST_ROLES,
    MAX_EXAMPLES,
    RULE_CONFIDENCE,
    ActivityWindow,
    Element,
    Finding,
    _cells,
    _room_resolver,
    element_role,
    relation,
)


def _reachable(succs, src, dst, cache):
    seen = cache.get(src)
    if seen is None:
        seen = set()
        q = deque([src])
        while q:
            for m in succs.get(q.popleft(), ()):
                if m not in seen:
                    seen.add(m)
                    q.append(m)
        cache[src] = seen
    return dst in seen


def check_logic_reference(
    elements: list[Element],
    element_activities: dict[str, list[str]],
    activities: dict[str, ActivityWindow],
    relationships: list[tuple[str, str]],
) -> list[Finding]:
    """All findings, most severe first (conflicts by overlap, then missing logic)."""
    linked = [e for e in elements if element_activities.get(e.id) and e.box is not None]
    roles = {e.id: element_role(e.element_type) for e in linked}
    grid: dict[tuple[int, int, int], list[Element]] = defaultdict(list)
    for e in linked:
        if roles[e.id] in HOST_ROLES:
            for c in _cells(e.box):  # type: ignore[arg-type]
                grid[c].append(e)

    room_of = _room_resolver(elements)
    succs: dict[str, set[str]] = defaultdict(set)
    for p, s in relationships:
        succs[p].add(s)
    reach_cache: dict[str, set[str]] = {}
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
                        _record(found, rule, room, pa, sa, host.id, other.id, activities, succs, reach_cache)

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
    succs: dict[str, set[str]],
    reach_cache: dict[str, set[str]],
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
            overlap = 1
        if _reachable(succs, sa, pa, reach_cache):
            kind = "inverted_logic"
        elif s.start is None or (p.end is None and p.start is None):
            return
        elif overlap > 0:
            kind = "sequence_conflict"
        elif _reachable(succs, pa, sa, reach_cache):
            return
        else:
            kind = "missing_logic"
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
