# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Citation enforcement for the document agent: no locator and verified quote, no statement.

Every answer, clause and risk flag the document agent returns passes through :func:`enforce`.
A citation must name a unit that exists (page and paragraph, page and table cell, or record field
and paragraph) and carry a quote that is actually in that unit. Anything else is dropped and
reported, never shown uncited; when nothing survives, the caller refuses to answer.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from app.modules.doc_assistant.core import QUOTE_MIN_OVERLAP, tokenize
from app.modules.doc_assistant.units import Unit

_WS = re.compile(r"\s+")
_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").translate(_QUOTES)
    return _WS.sub(" ", text).strip().casefold()


@dataclass(slots=True)
class CitationCheck:
    ok: bool
    reason: str  # ok | no_locator | no_such_unit | no_quote | quote_not_in_unit
    unit: Unit | None = None


class UnitIndex:
    """Look units up by locator."""

    def __init__(self, units: list[Unit]) -> None:
        self.units = units
        self._by_key = {u.key(): u for u in units}

    def find(self, loc: dict[str, Any]) -> Unit | None:
        try:
            page = int(loc["page"]) if loc.get("page") is not None else None
            field_name = loc.get("field")
            if loc.get("row") is not None and loc.get("col") is not None:
                key = f"{field_name or ''}p{page}t{int(loc.get('table') or 1)}r{int(loc['row'])}c{int(loc['col'])}"
            elif loc.get("paragraph") is not None:
                key = f"{field_name or ''}p{page}¶{int(loc['paragraph'])}"
            else:
                return None
        except (TypeError, ValueError, KeyError):
            return None
        return self._by_key.get(key)


def check(citation: Any, index: UnitIndex) -> CitationCheck:
    """Validate one citation ``{page, paragraph | table,row,col, field?, quote}``."""
    if not isinstance(citation, dict):
        return CitationCheck(False, "no_locator")
    has_place = citation.get("page") is not None or citation.get("field")
    has_unit = citation.get("paragraph") is not None or (
        citation.get("row") is not None and citation.get("col") is not None
    )
    if not (has_place and has_unit):
        return CitationCheck(False, "no_locator")
    unit = index.find(citation)
    if unit is None:
        return CitationCheck(False, "no_such_unit")
    quote = str(citation.get("quote") or "").strip()
    if not quote:
        return CitationCheck(False, "no_quote", unit)
    haystack = unit.text if unit.kind == "paragraph" else f"{unit.text} {unit.meta.get('row_text', '')}"
    if _norm(quote) in _norm(haystack):
        return CitationCheck(True, "ok", unit)
    q = set(tokenize(quote))
    if q and len(q & set(tokenize(haystack))) / len(q) >= max(QUOTE_MIN_OVERLAP, 0.9):
        return CitationCheck(True, "ok", unit)
    return CitationCheck(False, "quote_not_in_unit", unit)


def cite(unit: Unit, quote: str, *, source: dict[str, Any]) -> dict[str, Any]:
    """The citation payload for a verified unit."""
    return {**source, **unit.locator, "label": unit.label, "quote": quote}


def enforce(
    items: list[dict[str, Any]], index: UnitIndex, *, source: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Keep items whose every citation verifies; return (kept, dropped-with-reasons).

    An item is ``{..., "citations": [{page, paragraph, quote}, ...]}``. An item with no citations,
    or with any citation that fails, is dropped: a half-supported statement is not shown.
    """
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for item in items:
        cites = item.get("citations") or []
        if not cites:
            dropped.append({**item, "reason": "no_citation"})
            continue
        resolved = []
        failure = None
        for c in cites:
            res = check(c, index)
            if not res.ok or res.unit is None:
                failure = res.reason
                break
            resolved.append(cite(res.unit, str(c.get("quote")).strip(), source=source))
        if failure:
            dropped.append({**item, "reason": failure})
            continue
        kept.append({**item, "citations": resolved})
    return kept, dropped
