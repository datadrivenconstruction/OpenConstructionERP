# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Schedule marks found on plan sheets, with counts per type.

A door or window tag on a plan is a short text (``D01``, ``W-3``) usually inside
a bubble, hexagon or box, often beside the swing arc. A bare number is also a
room number, a grid label and a dimension, so the text alone is weak evidence:
a tag counts toward a quantity only when the text matches a mark and the
geometry agrees (it sits in an enclosing mark) or the mark itself is not a bare
number. Everything else is reported as uncertain and never added to a count.
The schedule's own cells, the title block and any area given in ``exclude`` are
never read as tags.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.modules.takeoff.schedules.geometry import Box, Page, Shape

COUNT_THRESHOLD = 0.6
_MARK = re.compile(r"^([A-Z]*)[-_. ]?0*(\d+)([A-Z]?)$")


def mark_key(text: str | None) -> str:
    """Comparison key for a mark: ``D-01``, ``d01`` and ``D1`` are one mark; ``101`` and ``1.01`` are not."""
    t = (text or "").strip().upper()
    m = _MARK.match(t.replace(" ", ""))
    if m:
        return f"{m.group(1)}{int(m.group(2))}{m.group(3)}"
    return re.sub(r"[\s_-]+", "", t)


@dataclass(slots=True)
class TagHit:
    mark: str
    page: int
    box: tuple[float, float, float, float]
    text: str
    confidence: float
    enclosure: str | None  # shape kind around the text, if any
    near_arc: bool

    @property
    def counted(self) -> bool:
        return self.confidence >= COUNT_THRESHOLD

    def to_dict(self) -> dict[str, Any]:
        return {
            "mark": self.mark,
            "page": self.page,
            "box": [round(v, 2) for v in self.box],
            "text": self.text,
            "confidence": round(self.confidence, 3),
            "enclosure": self.enclosure,
            "near_arc": self.near_arc,
            "counted": self.counted,
        }


@dataclass(slots=True)
class MarkCount:
    mark: str
    counted: int = 0
    uncertain: int = 0
    hits: list[TagHit] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mark": self.mark,
            "counted": self.counted,
            "uncertain": self.uncertain,
            "hits": [h.to_dict() for h in self.hits],
        }


def _enclosing(word_box: Box, shapes: list[Shape]) -> Shape | None:
    cx, cy = word_box.cx, word_box.cy
    best: Shape | None = None
    wa = max(word_box.w * word_box.h, 1.0)
    for s in shapes:
        if s.kind == "arc" or not s.box.contains_point(cx, cy):
            continue
        area = s.box.w * s.box.h
        # the mark hugs the text: not a room outline, not a pinhole
        if area < 0.8 * wa or area > 60 * wa or s.box.w < word_box.w * 0.9 or s.box.h < word_box.h * 0.9:
            continue
        if best is None or area < best.box.w * best.box.h:
            best = s
    return best


def find_tags(page: Page, marks: set[str], exclude: list[Box] | None = None) -> list[TagHit]:
    """Hits for the given marks (as written in the schedule) on one plan sheet."""
    ex = exclude or []
    keys = {mark_key(m): m for m in marks if m}
    if not keys:
        return []
    arcs = [s.box for s in page.shapes if s.kind == "arc"]
    hits: list[TagHit] = []
    seen: set[tuple[str, int, int]] = set()
    for w in page.words:
        k = mark_key(w.text)
        if k not in keys or any(b.contains_point(w.box.cx, w.box.cy) for b in ex):
            continue
        dedupe = (k, round(w.box.cx), round(w.box.cy))  # some exports print every text twice
        if dedupe in seen:
            continue
        seen.add(dedupe)
        letters = bool(re.match(r"^[A-Za-z]", w.text.strip()))
        enc = _enclosing(w.box, page.shapes)
        reach = 7 * max(w.box.h, 4)
        near_arc = any(abs(a.cx - w.box.cx) <= reach + a.w and abs(a.cy - w.box.cy) <= reach + a.h for a in arcs)
        conf = 0.55 if letters else 0.25
        if enc is not None:
            conf += 0.35 if enc.kind in ("circle", "polygon") else 0.25
        if near_arc:
            conf += 0.1
        if w.conf < 1.0:  # recognised, not read from a text layer
            conf *= max(0.5, w.conf)
        hits.append(
            TagHit(
                keys[k],
                page.number,
                (w.box.x0, w.box.y0, w.box.x1, w.box.y1),
                w.text,
                min(1.0, conf),
                enc.kind if enc else None,
                near_arc,
            )
        )
    return hits


def count_by_mark(hits: list[TagHit]) -> dict[str, MarkCount]:
    out: dict[str, MarkCount] = {}
    for h in hits:
        mc = out.setdefault(h.mark, MarkCount(h.mark))
        mc.hits.append(h)
        if h.counted:
            mc.counted += 1
        else:
            mc.uncertain += 1
    return out
