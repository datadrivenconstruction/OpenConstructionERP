# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Which line of a formal revision is which line of the bill it was raised from.

A revision is a deep copy, so its positions have new ids. Every copy made by
``BOQService.duplicate_boq`` carries the id of the line it descends from in
``metadata[LINEAGE_KEY]``; this module turns those links into one key per
scope item over a whole R0 to Rn lineage, so a reader that must not count the
same work twice can tell a carried-over line from a new one.

A revision raised before copies were stamped has no line links. Its lines are
paired with the bill it was raised from by reference code, by number and text,
or by text and unit, and only where the match is unique on both sides. When
lines are left over on both sides, a leftover may be a renumbered copy or new
work; those keys are reported as doubtful and the caller decides, usually by
refusing. Pure: plain rows in, keys out.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class RevisionLine:
    """One leaf position as the matching sees it."""

    id: uuid.UUID
    ordinal: str
    description: str
    unit: str
    total: object
    #: Stored lineage key; empty when the line was never linked to a source.
    origin: str = ""
    reference_code: str = ""
    from_change_order: bool = False


@dataclass(frozen=True, slots=True)
class RevisionBill:
    """One bill of a lineage with its leaf positions in bill order."""

    id: uuid.UUID
    name: str
    parent_id: uuid.UUID | None
    lines: tuple[RevisionLine, ...]
    #: True when every copied line was linked as the revision was raised, so an unlinked line is new.
    lines_linked: bool = False


@dataclass(slots=True)
class LineageLines:
    """Scope keys of every leaf position of a lineage."""

    bills: list[RevisionBill]
    keys: dict[uuid.UUID, str] = field(default_factory=dict)
    doubtful: set[str] = field(default_factory=set)


def _norm(text: str) -> str:
    return " ".join((text or "").split()).casefold()


#: Match keys for unlinked lines, strongest first; an empty key never matches.
_PAIRING: tuple[Callable[[RevisionLine], tuple[str, ...]], ...] = (
    lambda ln: (ln.reference_code,) if ln.reference_code else (),
    lambda ln: (_norm(ln.ordinal), _norm(ln.description)) if _norm(ln.description) else (),
    lambda ln: (_norm(ln.description), _norm(ln.unit)) if _norm(ln.description) else (),
)


def _unique(lines: Iterable[RevisionLine], key_of: Callable[[RevisionLine], tuple[str, ...]]) -> dict:
    out: dict[tuple[str, ...], RevisionLine | None] = {}
    for line in lines:
        key = key_of(line)
        if key:
            out[key] = None if key in out else line
    return {key: line for key, line in out.items() if line is not None}


def _pair(copies: list[RevisionLine], originals: list[RevisionLine]) -> dict[uuid.UUID, RevisionLine]:
    """``{copy id: original}`` for every match that is unique on both sides."""
    pairs: dict[uuid.UUID, RevisionLine] = {}
    for key_of in _PAIRING:
        taken = {o.id for o in pairs.values()}
        left = _unique((c for c in copies if c.id not in pairs), key_of)
        right = _unique((o for o in originals if o.id not in taken), key_of)
        pairs.update({line.id: right[key] for key, line in left.items() if key in right})
    return pairs


def _parents_first(bills: Sequence[RevisionBill]) -> list[RevisionBill]:
    known = {b.id for b in bills}
    placed: set[uuid.UUID] = set()
    out: list[RevisionBill] = []
    rest = list(bills)
    while rest:
        ready = [b for b in rest if b.parent_id not in known or b.parent_id in placed] or rest[:1]
        out.extend(ready)
        placed.update(b.id for b in ready)
        rest = [b for b in rest if b.id not in placed]
    return out


def resolve_lineage(bills: Sequence[RevisionBill]) -> LineageLines:
    """One key per scope item: copies of a line share the key of the line they descend from."""
    result = LineageLines(bills=_parents_first(bills))
    keys, doubtful = result.keys, result.doubtful
    by_text: dict[str, str] = {}
    lines_of: dict[uuid.UUID, tuple[RevisionLine, ...]] = {}

    def _set(line: RevisionLine, key: str) -> None:
        keys[line.id] = key
        by_text[str(line.id)] = key

    for bill in result.bills:
        used: set[str] = set()
        loose: list[RevisionLine] = []
        for line in bill.lines:
            own = str(line.id)
            key = by_text.get(line.origin, line.origin)
            # A second line with the same origin was copied inside the bill: new work.
            if not key or key == own or key in used:
                _set(line, own)
                loose.append(line)
            else:
                used.add(key)
                _set(line, key)
        lines_of[bill.id] = bill.lines
        source = lines_of.get(bill.parent_id) if bill.parent_id is not None else None
        if source is None or bill.lines_linked or not loose:
            continue
        candidates = [o for o in source if keys[o.id] not in used]
        pairs = _pair(loose, candidates)
        for line in loose:
            if line.id in pairs:
                _set(line, keys[pairs[line.id].id])
        taken = {o.id for o in pairs.values()}
        unmatched = [ln for ln in loose if ln.id not in pairs and not ln.from_change_order]
        missing = [o for o in candidates if o.id not in taken]
        if unmatched and missing:
            doubtful.update(keys[ln.id] for ln in (*unmatched, *missing))
    return result
