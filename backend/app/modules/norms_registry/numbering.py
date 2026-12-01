# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Clause numbering: sort keys, parents and the heuristic splitter for uploaded text.

Pure functions, no database. The splitter is the "suggest" half of the
import: it proposes clauses with a confidence per clause, and a person
confirms or edits the split before anything is stored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# 5 / 5.2 / 5.2.3 / A.1 / A.1.2 / 12a
_NUMBER_RE = re.compile(r"^(?:\d{1,3}[a-z]?|[A-Z])(?:\.\d{1,3}[a-z]?)*$")

# A numbered heading line: optional "§", "п.", "Section", "Article" prefix, number, separator, text.
_HEADING_RE = re.compile(
    r"^\s*(?:§\s*|п\.\s*|Section\s+|Article\s+|Art\.\s*|Artikel\s+|Статья\s+)?"
    r"(?P<number>(?:\d{1,3}[a-z]?|[A-Z])(?:\.\d{1,3}[a-z]?){0,6})\.?"
    r"(?:\s+|\s*[-–—:]\s*)(?P<rest>\S.*)$"
)

_MAX_TITLE = 200


def normalize_number(raw: str) -> str:
    """Trim a clause number as typed: ``" 5.2.3. "`` -> ``"5.2.3"``, ``"п. 4.1"`` -> ``"4.1"``."""
    value = (raw or "").strip()
    value = re.sub(r"^(?:§|п\.|Section|Article|Art\.|Artikel|cl\.|clause)\s*", "", value, flags=re.IGNORECASE)
    return value.strip().rstrip(".").strip()


def is_clause_number(raw: str) -> bool:
    """True when ``raw`` looks like a clause number rather than words."""
    return bool(_NUMBER_RE.match(normalize_number(raw)))


def sort_key(number: str) -> str:
    """Order key: numeric segments zero-padded, letter segments (annexes) after numbers."""
    parts: list[str] = []
    for segment in normalize_number(number).split("."):
        match = re.match(r"^(\d+)([a-z]*)$", segment)
        if match:
            parts.append("0" + match.group(1).zfill(5) + match.group(2).ljust(2, " "))
        else:
            parts.append("1" + segment.upper().ljust(7, " "))
    return ".".join(parts)


def depth_of(number: str) -> int:
    """Number of dotted segments: ``5`` is 1, ``5.2.3`` is 3."""
    return len(normalize_number(number).split(".")) if number else 1


def parent_number(number: str) -> str | None:
    """``5.2.3`` -> ``5.2``; a top-level number has no parent."""
    value = normalize_number(number)
    return value.rsplit(".", 1)[0] if "." in value else None


@dataclass
class SplitClause:
    """One proposed clause of an uploaded document."""

    number: str
    title: str
    body: str = ""
    confidence: float = 0.5
    page: int | None = None
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        """JSON form stored in the import draft."""
        return {
            "number": self.number,
            "title": self.title,
            "text": self.body.strip(),
            "confidence": round(self.confidence, 2),
            "page": self.page,
            "parent_number": parent_number(self.number),
            "reasons": self.reasons,
        }


def _follows(previous: str | None, current: str) -> bool:
    """True when ``current`` is a plausible next number after ``previous``."""
    if previous is None:
        return depth_of(current) == 1 or current in ("1.1", "0.1")
    prev = normalize_number(previous).split(".")
    cur = normalize_number(current).split(".")
    if len(cur) == len(prev) + 1 and cur[:-1] == prev:
        return cur[-1] in ("1", "a", "A")  # first child
    for cut in range(len(prev), 0, -1):
        if len(cur) == cut and cur[: cut - 1] == prev[: cut - 1]:
            a, b = prev[cut - 1], cur[cut - 1]
            if a.isdigit() and b.isdigit():
                return int(b) == int(a) + 1
            return len(a) == 1 and len(b) == 1 and ord(b) == ord(a) + 1
    return False


_UNIT_RE = re.compile(r"^(?:mm|cm|m|m2|m3|km|kN|N|MPa|kPa|kg|t|%|°C|K|W|dB)(?![A-Za-z])", re.IGNORECASE)


def _not_heading(number: str, match: re.Match[str]) -> bool:
    """A quantity (``3.5 kN/m2 ...``) or a sentence opening with ``A`` is body text, not a heading."""
    rest = match.group("rest").strip()
    if _UNIT_RE.match(rest):
        return True
    return number.isalpha() and not rest[:1].isupper()


def split_text(pages: list[str]) -> list[SplitClause]:
    """Split document text into clauses by heading numbering, with a confidence per clause.

    Confidence rises when the number continues the sequence, when the heading
    is short and title-like, and when the clause has body text; it falls for
    long "headings" (likely a numbered list item or a table row).
    """
    clauses: list[SplitClause] = []
    current: SplitClause | None = None
    previous_number: str | None = None
    seen: set[str] = set()
    for page_index, page in enumerate(pages, start=1):
        for raw_line in page.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            match = _HEADING_RE.match(line)
            candidate = normalize_number(match.group("number")) if match else ""
            if match and candidate in seen:
                # A table of contents lists the headings first; the real heading wins.
                earlier = next(c for c in clauses if c.number == candidate)
                if not earlier.body.strip():
                    clauses.remove(earlier)
                    seen.discard(candidate)
            if match and candidate not in seen and is_clause_number(candidate) and not _not_heading(candidate, match):
                rest = match.group("rest").strip()
                score, reasons = 0.4, []
                if _follows(previous_number, candidate):
                    score += 0.35
                    reasons.append("sequence")
                if len(rest) <= 120 and rest[:1].isupper():
                    score += 0.15
                    reasons.append("title_like")
                if rest.endswith((".", ";", ",")) and len(rest) > 60:
                    score -= 0.2
                    reasons.append("sentence_like")
                if re.match(r"^\d+([.,]\d+)?\s*(mm|cm|m|kN|MPa|%)", rest):
                    score -= 0.3
                    reasons.append("value_like")
                title, body = (rest, "") if len(rest) <= _MAX_TITLE else (rest[:_MAX_TITLE], rest)
                current = SplitClause(
                    number=candidate,
                    title=title,
                    body=body,
                    confidence=max(0.05, min(score, 0.98)),
                    page=page_index,
                    reasons=reasons,
                )
                clauses.append(current)
                seen.add(candidate)
                previous_number = candidate
                continue
            if current is not None:
                current.body = f"{current.body}\n{line}" if current.body else line
    for clause in clauses:
        if clause.body.strip():
            clause.confidence = min(0.98, clause.confidence + 0.05)
    return clauses


def overall_confidence(clauses: list[SplitClause]) -> float:
    """Mean clause confidence, 0 for an empty split."""
    return round(sum(c.confidence for c in clauses) / len(clauses), 2) if clauses else 0.0


__all__ = [
    "SplitClause",
    "depth_of",
    "is_clause_number",
    "normalize_number",
    "overall_confidence",
    "parent_number",
    "sort_key",
    "split_text",
]
