# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Normalise a raw cell grid into a typed table.

A grid is what a reader hands over: rows of strings, title lines and header
rows mixed in, empty spacer rows, header cells that a merge left blank. This
module turns it into the stored shape every other step works on::

    {
        "index": 0, "page": 1, "title": "...",
        "columns": [{"key": "c0", "header": "Pos.", "kind": "text|number|unit", "decimal_mark": ","}],
        "rows": [{"id": "r1", "cells": ["1", "Concrete C30/37", "m3", "12.5"]}],
        "warnings": [...],
    }

Numeric cells are stored canonical (``"1234.56"``, point decimal, no
grouping). The decimal mark of each column is decided from the cells of that
column that are unambiguous, so ``1.234`` in a column that elsewhere prints
``2.345,50`` reads as one thousand two hundred thirty-four. Only when the
column itself cannot tell does the caller's locale hint decide.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from app.modules.quote_capture.numbers import parse_number

# Share of a column's non-empty body cells that must parse for the column to
# count as numeric. Below this a stray "n/a" is a sign of a text column.
NUMERIC_SHARE = 0.7
UNIT_SHARE = 0.6
MAX_HEADER_ROWS = 3

# Header words that name a unit column. Language words, not country rules:
# the list is what a schedule prints in its header cell.
_UNIT_HEADER_WORDS = frozenset(
    {
        "unit", "units", "uom", "u.o.m.", "einheit", "eh", "me", "unité", "unite", "u.", "ud", "ud.",
        "unidad", "unità", "unita", "eenheid", "jednostka", "j.m.", "jm", "ед.", "ед", "ед. изм.",
        "ед.изм.", "единица", "единица измерения", "birim", "单位", "単位", "단위", "وحدة", "өлшем бірлігі",
    }
)  # fmt: skip
_TOKEN_ONLY = re.compile(r"^[\s\d.,'’  +\-()]+$")
_CURRENCY_EDGE = re.compile(r"^(?:[A-Z]{3}|[€$£¥₹₽₺])\s*|\s*(?:[A-Z]{3}|[€$£¥₹₽₺])$")
_MARK_LOCALE = {",": "de", ".": "en"}


def _is_blank(value: Any) -> bool:
    return value is None or str(value).strip() == ""


def _text(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


# ── Numbers ────────────────────────────────────────────────────────────────


def number_token(raw: str) -> str | None:
    """The bare numeric token of a cell (currency signs stripped), or None if it is not one."""
    text = _CURRENCY_EDGE.sub("", raw.strip())
    if not text or not _TOKEN_ONLY.match(text) or not any(ch.isdigit() for ch in text):
        return None
    return text if _plausible_number(text) else None


def _plausible_number(token: str) -> bool:
    """Reject ordinals and dates that look numeric: ``01.02.003``, ``12.03.2024``, ``007``."""
    body = re.sub(r"[\s'’  ]", "", token).strip("()+-")
    if not body or not body[0].isdigit():
        return False
    parts = re.split(r"[.,]", body)
    if len(parts[0]) > 1 and parts[0].startswith("0"):
        return False
    seps = re.findall(r"[.,]", body)
    if len(seps) >= 2:
        # Groups between separators are thousands groups: exactly three digits,
        # except the last one when it follows the other mark (the decimals).
        last_is_decimal = seps[-1] != seps[0]
        middle = parts[1:-1] if last_is_decimal else parts[1:]
        if any(len(p) != 3 for p in middle):
            return False
    return all(p.isdigit() for p in parts if p) and all(parts)


def unambiguous_mark(token: str) -> str | None:
    """The decimal mark a single token proves, or None when it could be either.

    ``1.234,56`` proves ``,``; ``1,234.56`` proves ``.``; ``12,5`` proves ``,``;
    ``1,234,567`` proves ``.`` (a repeated separator is a group). ``1.234`` and
    ``1234`` prove nothing.
    """
    body = re.sub(r"[\s'’  ]", "", token).strip("()+-")
    commas, points = body.count(","), body.count(".")
    if commas and points:
        return "," if body.rfind(",") > body.rfind(".") else "."
    if commas > 1:
        return "."
    if points > 1:
        return ","
    if commas == 1 or points == 1:
        sep = "," if commas else "."
        if len(body.rsplit(sep, 1)[1]) != 3:
            return sep
    return None


def decide_decimal_mark(tokens: Sequence[str], hint: str | None = None) -> str | None:
    """The decimal mark of a column: majority of unambiguous tokens, else the hint."""
    votes = Counter(m for m in (unambiguous_mark(t) for t in tokens) if m)
    if votes:
        return votes.most_common(1)[0][0]
    return hint if hint in (",", ".") else None


def parse_cell_number(raw: Any, decimal_mark: str | None = None) -> Decimal | None:
    """Parse one cell to Decimal with a known decimal mark (``","``, ``"."`` or None)."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float, Decimal)):
        try:
            return Decimal(str(raw))
        except InvalidOperation:
            return None
    token = number_token(str(raw))
    if token is None:
        return None
    return parse_number(token, _MARK_LOCALE.get(decimal_mark or ""))


def canonical_number(value: Decimal) -> str:
    """Plain point-decimal text without grouping or trailing zeros (``"1234.5"``)."""
    if value == value.to_integral_value():
        return str(value.quantize(Decimal(1)))
    return format(value.normalize(), "f")


# ── Units ──────────────────────────────────────────────────────────────────


def _known_units() -> frozenset[str]:
    try:
        from app.modules.boq.units import _UNIT_ALIASES, APPROVED_UNITS

        return frozenset({u.lower() for u in APPROVED_UNITS} | set(_UNIT_ALIASES))
    except Exception:  # noqa: BLE001 - BOQ module absent: a minimal vocabulary still detects most columns
        return frozenset({"m", "m2", "m²", "m3", "m³", "kg", "t", "pcs", "nr", "ea", "lsum", "hr", "h", "l"})


def is_unit_token(value: str) -> bool:
    """True when a cell reads like a unit of measurement (``m2``, ``Stk``, ``шт``)."""
    text = value.strip().lower().rstrip(".")
    if not text or len(text) > 12 or any(ch.isdigit() for ch in text[:1]):
        return False
    return text in _known_units() or text in {"stk", "st", "шт", "м", "м2", "м²", "м3", "м³", "кг", "т", "компл", "ens"}


def is_unit_header(header: str) -> bool:
    """True when a header cell names a unit column."""
    return header.strip().lower() in _UNIT_HEADER_WORDS


# ── Header ─────────────────────────────────────────────────────────────────


def _numeric_share(row: Sequence[str]) -> float:
    filled = [c for c in row if c]
    if not filled:
        return 0.0
    return sum(1 for c in filled if number_token(c) is not None) / len(filled)


def _fill_right(row: list[str]) -> list[str]:
    """Carry a header cell into the blank cells a horizontal merge left beside it."""
    out: list[str] = []
    last = ""
    for cell in row:
        last = cell or last
        out.append(cell or last)
    return out


def detect_header(grid: list[list[str]]) -> tuple[int, int]:
    """Return ``(first_header_row, header_row_count)``; ``(0, 0)`` when the table has no header.

    The header is the first row that fills at least half the width with text
    (rows above it are title lines). A following text row joins it when the row
    above had blanks, which is how a two-level merged header looks in a grid.
    """
    if not grid:
        return 0, 0
    width = max(len(r) for r in grid)
    start = -1
    for i, row in enumerate(grid[:6]):
        filled = [c for c in row if c]
        if len(filled) >= max(1, (width + 1) // 2) and _numeric_share(row) < 0.34:
            start = i
            break
    if start < 0:
        return 0, 0
    count = 1
    while count < MAX_HEADER_ROWS and start + count < len(grid):
        above = grid[start + count - 1]
        row = grid[start + count]
        if _numeric_share(row) >= 0.34 or not any(row):
            break
        if not any(not c for c in above):
            break
        count += 1
    if start + count >= len(grid):
        # A lone text row with nothing under it is data, not a header.
        return (start, count) if len(grid) > count else (0, 0)
    return start, count


def _header_labels(rows: list[list[str]], width: int) -> list[str]:
    padded = [r + [""] * (width - len(r)) for r in rows]
    levels = [_fill_right(r) if i < len(padded) - 1 else r for i, r in enumerate(padded)]
    labels: list[str] = []
    for col in range(width):
        parts: list[str] = []
        for level in levels:
            part = level[col]
            if part and (not parts or parts[-1] != part):
                parts.append(part)
        labels.append(" / ".join(parts))
    return labels


def _unique_headers(labels: list[str]) -> list[str]:
    seen: Counter[str] = Counter()
    out: list[str] = []
    for i, label in enumerate(labels):
        base = label or f"Column {i + 1}"
        seen[base] += 1
        out.append(base if seen[base] == 1 else f"{base} ({seen[base]})")
    return out


# ── Normalise ──────────────────────────────────────────────────────────────


def clean_grid(grid: Sequence[Sequence[Any]]) -> list[list[str]]:
    """Strip cells, drop empty rows and empty columns, pad rows to one width."""
    rows = [[_text(c) for c in row] for row in grid]
    rows = [r for r in rows if any(r)]
    if not rows:
        return []
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    keep = [c for c in range(width) if any(r[c] for r in rows)]
    return [[r[c] for c in keep] for r in rows]


def normalise_table(
    grid: Sequence[Sequence[Any]],
    *,
    index: int = 0,
    page: int | None = None,
    sheet: str | None = None,
    decimal_hint: str | None = None,
) -> dict[str, Any]:
    """Turn a raw grid into the stored table shape (see the module docstring).

    Args:
        grid: Rows of cell values as the reader produced them.
        index: Position of the table in the document.
        page: 1-based page the table sits on (PDF), else None.
        sheet: Source sheet name (XLSX), else None.
        decimal_hint: ``","`` or ``"."`` from the document or project locale,
            used only for columns whose own cells cannot tell.
    """
    rows = clean_grid(grid)
    warnings: list[str] = []
    title_lines: list[str] = []
    if not rows:
        return {
            "index": index,
            "page": page,
            "sheet": sheet,
            "title": sheet or "",
            "columns": [],
            "rows": [],
            "warnings": ["empty_table"],
        }
    width = len(rows[0])
    start, count = detect_header(rows)
    if count:
        title_lines = [" ".join(c for c in r if c) for r in rows[:start]]
        labels = _unique_headers(_header_labels(rows[start : start + count], width))
        body = rows[start + count :]
    else:
        labels = _unique_headers([""] * width)
        body = rows
        warnings.append("no_header")

    columns: list[dict[str, Any]] = []
    for c in range(width):
        values = [r[c] for r in body if r[c]]
        kind = "text"
        mark: str | None = None
        if values:
            unit_hits = sum(1 for v in values if is_unit_token(v))
            if is_unit_header(labels[c]) or unit_hits / len(values) >= UNIT_SHARE:
                kind = "unit"
            else:
                tokens = [t for t in (number_token(v) for v in values) if t is not None]
                if len(tokens) / len(values) >= NUMERIC_SHARE:
                    kind = "number"
                    mark = decide_decimal_mark(tokens, decimal_hint)
        columns.append({"key": f"c{c}", "header": labels[c], "kind": kind, "decimal_mark": mark})

    out_rows: list[dict[str, Any]] = []
    for n, row in enumerate(body, start=1):
        cells: list[str] = []
        for c, col in enumerate(columns):
            raw = row[c]
            if col["kind"] == "number" and raw:
                value = parse_cell_number(raw, col["decimal_mark"])
                cells.append(canonical_number(value) if value is not None else raw)
            else:
                cells.append(raw)
        out_rows.append({"id": f"r{n}", "cells": cells})

    title = " ".join(t for t in title_lines if t) or sheet or ""
    return {
        "index": index,
        "page": page,
        "sheet": sheet,
        "title": title,
        "columns": columns,
        "rows": out_rows,
        "warnings": warnings,
    }


def non_numeric_cells(table: dict[str, Any]) -> list[tuple[str, str, str]]:
    """``(row_id, header, value)`` of every cell in a numeric column that is not a number."""
    found: list[tuple[str, str, str]] = []
    columns = table.get("columns") or []
    for row in table.get("rows") or []:
        cells = row.get("cells") or []
        for c, col in enumerate(columns):
            if col.get("kind") != "number" or c >= len(cells) or not cells[c]:
                continue
            if as_decimal(cells[c]) is None:
                found.append((str(row.get("id")), str(col.get("header")), cells[c]))
    return found


def as_decimal(value: Any) -> Decimal | None:
    """A stored canonical cell as a finite Decimal, else None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None
