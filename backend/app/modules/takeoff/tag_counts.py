# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Count by text tag, read a schedule table, reconcile drawing vs schedule.

Planting plans, lighting layouts and fixture plans label every symbol with a
short code ("AC-3", "L1", "SP") and list the codes in a schedule table with a
quantity column. This module counts the tags on the text layer, reads the
schedule (from the PDF words or from spreadsheet rows) and compares the two.

Pure and DB-free: it consumes ``PdfPage.words()`` tuples ``(x0, y0, x1, y1,
text)`` in top-left page space, so tests feed plain tuples. Every pass is
linear in the number of words, so a dense sheet stays bounded.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

Word = tuple[float, float, float, float, str]

# Default tag shape: 1-4 letters, optional separator, 1-3 digits ("AC-3", "L1", "SP 12").
DEFAULT_TAG_PATTERN = r"\b[A-Z]{1,4}[-.]?\d{1,3}\b"
# Header words that name the code and the quantity column of a schedule. These
# are column vocabulary, not national data; a pack may pass its own lists.
DEFAULT_CODE_HEADERS = ("symbol", "code", "key", "tag", "mark", "type", "id", "pos", "kürzel", "zeichen", "обозн")
DEFAULT_QTY_HEADERS = ("quantity", "qty", "qty.", "count", "no.", "menge", "anzahl", "stk", "qté", "кол-во", "кол")
# Hard caps keep the response sane on a sheet with thousands of labels.
MAX_POSITIONS_PER_TAG = 2000
MAX_TAGS = 500
MAX_PATTERN_LEN = 200


@dataclass
class TagCount:
    """Occurrences of one tag on the searched pages."""

    tag: str
    count: int = 0
    positions: list[dict[str, float | int]] = field(default_factory=list)


def _line_key_tolerance(words: Sequence[Word]) -> float:
    heights = sorted(w[3] - w[1] for w in words if w[3] > w[1])
    if not heights:
        return 2.0
    return max(1.0, heights[len(heights) // 2] * 0.5)


def group_lines(words: Sequence[Word]) -> list[list[Word]]:
    """Group words into text lines by vertical centre, each sorted left to right."""
    if not words:
        return []
    tol = _line_key_tolerance(words)
    ordered = sorted(words, key=lambda w: ((w[1] + w[3]) / 2.0, w[0]))
    lines: list[list[Word]] = []
    current: list[Word] = []
    current_y = None
    for w in ordered:
        cy = (w[1] + w[3]) / 2.0
        if current_y is None or abs(cy - current_y) <= tol:
            current.append(w)
            current_y = cy if current_y is None else (current_y + cy) / 2.0
        else:
            lines.append(sorted(current, key=lambda v: v[0]))
            current, current_y = [w], cy
    if current:
        lines.append(sorted(current, key=lambda v: v[0]))
    return lines


def compile_tag_pattern(pattern: str | None, *, regex: bool) -> re.Pattern[str]:
    """Compile the user's tag query. A literal tag matches as a whole token.

    Raises:
        ValueError: The pattern is empty, too long or not a valid expression.
    """
    text = (pattern or "").strip()
    if not text:
        text, regex = DEFAULT_TAG_PATTERN, True
    if len(text) > MAX_PATTERN_LEN:
        raise ValueError("pattern_too_long")
    if not regex:
        return re.compile(r"(?<![\w-])" + re.escape(text) + r"(?![\w-])", re.IGNORECASE)
    from app.modules.validation.rules.bim_element_rule import _is_pattern_safe

    try:
        compiled = re.compile(text)
    except re.error as exc:
        raise ValueError("invalid_pattern") from exc
    # A nested repeat can hold a worker for hours on one long word.
    if not _is_pattern_safe(text):
        raise ValueError("invalid_pattern")
    return compiled


def _normalise_tag(tag: str) -> str:
    return re.sub(r"\s+", " ", tag.strip()).upper()


def count_text_tags(
    pages: Iterable[tuple[int, Sequence[Word]]],
    pattern: re.Pattern[str],
    *,
    exclude_boxes: dict[int, tuple[float, float, float, float]] | None = None,
) -> list[TagCount]:
    """Count tag occurrences per tag across pages.

    Matches run on reconstructed lines so a tag split by a space ("AC 3") still
    matches a pattern that allows it. ``exclude_boxes`` maps a page to a box
    (usually the schedule table) whose words are not counted, so the legend's
    own "AC-3" row does not inflate the drawing count.
    """
    found: dict[str, TagCount] = {}
    for page, words in pages:
        skip = (exclude_boxes or {}).get(page)
        for line in group_lines(words):
            text_parts: list[str] = []
            spans: list[tuple[int, int, Word]] = []
            pos = 0
            for w in line:
                if text_parts:
                    pos += 1
                start = pos
                text_parts.append(w[4])
                pos += len(w[4])
                spans.append((start, pos, w))
            text = " ".join(text_parts)
            for m in pattern.finditer(text):
                if not m.group(0).strip():
                    continue
                hit = [w for s, e, w in spans if s < m.end() and e > m.start()]
                if not hit:
                    continue
                x0 = min(w[0] for w in hit)
                y0 = min(w[1] for w in hit)
                x1 = max(w[2] for w in hit)
                y1 = max(w[3] for w in hit)
                cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
                if skip and skip[0] <= cx <= skip[2] and skip[1] <= cy <= skip[3]:
                    continue
                tag = _normalise_tag(m.group("code") if "code" in pattern.groupindex else m.group(0))
                entry = found.get(tag)
                if entry is None:
                    if len(found) >= MAX_TAGS:
                        continue
                    entry = found[tag] = TagCount(tag=tag)
                entry.count += 1
                if len(entry.positions) < MAX_POSITIONS_PER_TAG:
                    entry.positions.append({"page": page, "x": round(cx, 2), "y": round(cy, 2)})
    return sorted(found.values(), key=lambda t: (-t.count, t.tag))


# ── schedule tables ──────────────────────────────────────────────────────────


@dataclass
class ScheduleRow:
    """One row of a schedule: a code, its scheduled quantity and the rest as text."""

    code: str
    quantity: Decimal | None
    description: str = ""


@dataclass
class Schedule:
    rows: list[ScheduleRow]
    bbox: tuple[float, float, float, float] | None = None
    code_header: str = ""
    qty_header: str = ""


def _parse_qty(text: str) -> Decimal | None:
    cleaned = re.sub(r"[^\d.,]", "", text or "")
    if not cleaned:
        return None
    if "," in cleaned and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")
    else:
        cleaned = cleaned.replace(",", "")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _header_index(cells: Sequence[str], vocab: Sequence[str]) -> int | None:
    for i, cell in enumerate(cells):
        token = cell.strip().lower().rstrip(":")
        if token and any(token == v or token.startswith(v) for v in vocab):
            return i
    return None


def parse_schedule_rows(
    rows: Sequence[Sequence[Any]],
    *,
    code_headers: Sequence[str] = DEFAULT_CODE_HEADERS,
    qty_headers: Sequence[str] = DEFAULT_QTY_HEADERS,
) -> Schedule:
    """Read a schedule from tabular rows (a spreadsheet sheet or CSV)."""
    for h_idx, raw in enumerate(rows):
        cells = ["" if c is None else str(c) for c in raw]
        ci = _header_index(cells, code_headers)
        qi = _header_index(cells, qty_headers)
        if ci is None or qi is None or ci == qi:
            continue
        out: list[ScheduleRow] = []
        for raw_row in rows[h_idx + 1 :]:
            vals = ["" if c is None else str(c).strip() for c in raw_row]
            code = vals[ci] if ci < len(vals) else ""
            if not code:
                continue
            qty = _parse_qty(vals[qi]) if qi < len(vals) else None
            desc = " ".join(v for i, v in enumerate(vals) if i not in (ci, qi) and v)
            out.append(ScheduleRow(code=_normalise_tag(code), quantity=qty, description=desc))
        return Schedule(rows=out, code_header=cells[ci], qty_header=cells[qi])
    return Schedule(rows=[])


def parse_schedule_words(
    words: Sequence[Word],
    *,
    code_headers: Sequence[str] = DEFAULT_CODE_HEADERS,
    qty_headers: Sequence[str] = DEFAULT_QTY_HEADERS,
) -> Schedule:
    """Find a schedule table on a page's text layer and read its rows.

    The header line is the first line holding both a code and a quantity
    header word. Column boundaries are the midpoints between header words; the
    table ends at the first vertical gap larger than three line heights.
    """
    lines = group_lines(words)
    for h_idx, line in enumerate(lines):
        labels = [w[4] for w in line]
        ci = _header_index(labels, code_headers)
        qi = _header_index(labels, qty_headers)
        if ci is None or qi is None or ci == qi:
            continue
        centres = [(w[0] + w[2]) / 2.0 for w in line]
        bounds = [(centres[i] + centres[i + 1]) / 2.0 for i in range(len(centres) - 1)]
        left = line[0][0] - (line[0][2] - line[0][0])
        right_edge = line[-1][2]
        row_h = max(1.0, line[0][3] - line[0][1])
        prev_bottom = line[0][3]
        out: list[ScheduleRow] = []
        bottom = prev_bottom
        for row in lines[h_idx + 1 :]:
            top = min(w[1] for w in row)
            if top - prev_bottom > row_h * 3:
                break
            in_table = [w for w in row if w[0] >= left]
            if not in_table:
                break
            cols = [""] * len(line)
            for w in in_table:
                cx = (w[0] + w[2]) / 2.0
                col = sum(1 for b in bounds if cx > b)
                cols[col] = (cols[col] + " " + w[4]).strip()
                right_edge = max(right_edge, w[2])
            prev_bottom = bottom = max(w[3] for w in row)
            code = cols[ci]
            if not code:
                continue
            desc = " ".join(c for i, c in enumerate(cols) if i not in (ci, qi) and c)
            out.append(ScheduleRow(code=_normalise_tag(code), quantity=_parse_qty(cols[qi]), description=desc))
        bbox = (left, line[0][1] - row_h, right_edge + row_h, bottom + row_h)
        return Schedule(rows=out, bbox=bbox, code_header=labels[ci], qty_header=labels[qi])
    return Schedule(rows=[])


# ── reconciliation ───────────────────────────────────────────────────────────


def reconcile(counts: Sequence[TagCount], schedule: Schedule) -> list[dict[str, Any]]:
    """Compare drawing counts with scheduled quantities, one row per code.

    Status is ``match``, ``over`` (more on the drawing), ``under`` (fewer on
    the drawing), ``not_on_drawing`` or ``not_in_schedule``. A scheduled code
    without a readable quantity is ``no_schedule_qty``.
    """
    by_tag = {c.tag: c for c in counts}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in schedule.rows:
        if row.code in seen:
            continue
        seen.add(row.code)
        drawn = by_tag[row.code].count if row.code in by_tag else 0
        if row.quantity is None:
            status = "no_schedule_qty"
            diff = None
        else:
            diff = Decimal(drawn) - row.quantity
            if drawn == 0:
                status = "not_on_drawing"
            elif diff == 0:
                status = "match"
            else:
                status = "over" if diff > 0 else "under"
        out.append(
            {
                "code": row.code,
                "description": row.description,
                "drawing_count": drawn,
                "schedule_quantity": None if row.quantity is None else str(row.quantity),
                "difference": None if diff is None else str(diff),
                "status": status,
            }
        )
    for c in counts:
        if c.tag not in seen:
            out.append(
                {
                    "code": c.tag,
                    "description": "",
                    "drawing_count": c.count,
                    "schedule_quantity": None,
                    "difference": None,
                    "status": "not_in_schedule",
                }
            )
    return out
