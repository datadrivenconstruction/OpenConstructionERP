# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Write tables to a branded workbook and read an edited one back.

Every table becomes one sheet. The last column is a hidden row id and a hidden
``_meta`` sheet records which table each sheet holds and the row its header
sits on, because the letterhead moves the table down by a number of rows that
depends on the company profile. Reading back trusts the meta sheet first, then
looks for the ``_row`` header cell, then falls back to sheet order, so a
workbook that lost its meta sheet still reads.
"""

from __future__ import annotations

import io
import re
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from app.core.csv_safety import neutralise_formula
from app.modules.document_tables.tables import (
    as_decimal,
    canonical_number,
    parse_cell_number,
)

META_SHEET = "_meta"
META_FORMAT = "oe.document_tables/1"
ROW_ID_HEADER = "_row"
MAX_UPLOAD_ROWS = 20000
_SHEET_FORBIDDEN = re.compile(r"[\[\]:*?/\\]")


def sheet_title(raw: str, taken: set[str]) -> str:
    """A valid, unique sheet name (31 chars, no ``[]:*?/\\``)."""
    base = _SHEET_FORBIDDEN.sub(" ", raw or "Table").strip().strip("'") or "Table"
    base = base[:31]
    name, n = base, 2
    while name.lower() in taken or name.lower() == META_SHEET:
        suffix = f" ({n})"
        name = base[: 31 - len(suffix)] + suffix
        n += 1
    taken.add(name.lower())
    return name


def build_workbook(
    tables: Sequence[dict[str, Any]],
    *,
    set_id: str,
    source_name: str,
    detail_lines: Sequence[str] = (),
    brand: bool = True,
) -> bytes:
    """Write ``tables`` to an xlsx, one sheet per table, and return the bytes."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    taken: set[str] = set()
    meta_rows: list[tuple[str, int, int]] = []
    header_fill = PatternFill(start_color="1F3864", end_color="1F3864", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    for table in tables:
        title = table.get("title") or f"Table {int(table.get('index', 0)) + 1}"
        page = table.get("page")
        name = sheet_title(f"P{page} T{int(table.get('index', 0)) + 1}" if page else str(title), taken)
        ws = wb.create_sheet(name)
        columns = table.get("columns") or []
        id_col = len(columns) + 1
        ws.cell(row=1, column=id_col, value=ROW_ID_HEADER)
        for c, col in enumerate(columns, start=1):
            cell = ws.cell(row=1, column=c, value=neutralise_formula(str(col.get("header") or "")))
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        for r, row in enumerate(table.get("rows") or [], start=2):
            ws.cell(row=r, column=id_col, value=str(row.get("id") or ""))
            cells = row.get("cells") or []
            for c, col in enumerate(columns):
                raw = cells[c] if c < len(cells) else ""
                value: Any = raw
                if col.get("kind") == "number" and raw != "":
                    number = as_decimal(raw)
                    value = number if number is not None else raw
                cell = ws.cell(row=r, column=c + 1, value=neutralise_formula(value))
                if isinstance(value, Decimal):
                    cell.number_format = "#,##0.###"
        ws.column_dimensions[get_column_letter(id_col)].hidden = True
        for c, col in enumerate(columns, start=1):
            width = max([len(str(col.get("header") or ""))] + [len(str(x)) for x in _column(table, c - 1)][:200])
            ws.column_dimensions[get_column_letter(c)].width = min(60, max(8, width + 2))
        ws.freeze_panes = "A2"
        last = get_column_letter(max(1, len(columns)))
        ws.auto_filter.ref = f"A1:{last}{max(1, len(table.get('rows') or []) + 1)}"
        header_row = 1
        if brand:
            from app.core.xlsx_branding import apply_company_header

            details = [source_name, *detail_lines]
            if page:
                details.append(f"p. {page}")
            header_row = apply_company_header(ws, title=str(title), details=details)
        meta_rows.append((name, int(table.get("index", 0)), header_row))

    meta = wb.create_sheet(META_SHEET)
    meta.append(["format", META_FORMAT])
    meta.append(["set_id", set_id])
    meta.append(["sheet", "table_index", "header_row"])
    for row in meta_rows:
        meta.append(list(row))
    meta.sheet_state = "hidden"
    if not tables:
        wb.create_sheet("Table")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _column(table: dict[str, Any], c: int) -> list[str]:
    return [(r.get("cells") or [""])[c] if c < len(r.get("cells") or []) else "" for r in table.get("rows") or []]


def _read_meta(wb: Any) -> tuple[str | None, dict[str, tuple[int, int]]]:
    if META_SHEET not in wb.sheetnames:
        return None, {}
    rows = list(wb[META_SHEET].iter_rows(values_only=True, max_row=1000))
    set_id: str | None = None
    sheets: dict[str, tuple[int, int]] = {}
    for row in rows:
        if not row or row[0] is None:
            continue
        if row[0] == "set_id" and len(row) > 1:
            set_id = str(row[1] or "") or None
        elif row[0] not in ("format", "sheet") and len(row) >= 3:
            try:
                sheets[str(row[0])] = (int(row[1]), int(row[2]))
            except (TypeError, ValueError):
                continue
    return set_id, sheets


def _find_header_row(rows: list[tuple[Any, ...]], hint: int) -> int:
    """0-based index of the header row: the meta hint if it still holds, else the ``_row`` cell."""
    if 0 <= hint - 1 < len(rows) and ROW_ID_HEADER in (rows[hint - 1] or ()):
        return hint - 1
    for i, row in enumerate(rows[:60]):
        if row and ROW_ID_HEADER in row:
            return i
    return -1


def _unguard(raw: str) -> str:
    """Undo the export's formula guard so a round trip keeps the original text."""
    return raw[1:] if raw[:1] == "'" and neutralise_formula(raw[1:]) == raw else raw


def _cell_text(value: Any, kind: str | None, mark: str | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float, Decimal)):
        number = Decimal(str(value))
        return canonical_number(number) if number.is_finite() else str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    text = " ".join(_unguard(str(value)).split())
    if kind == "number" and text:
        number = parse_cell_number(text, mark)
        if number is not None:
            return canonical_number(number)
    return text


def read_workbook(content: bytes, base_tables: Sequence[dict[str, Any]]) -> tuple[str | None, list[dict[str, Any]]]:
    """Read an edited workbook back into the stored table shape.

    Args:
        content: The uploaded xlsx bytes (already checked for a zip bomb).
        base_tables: The tables the workbook was exported from; supply the
            column kinds and decimal marks used to read typed-in text.

    Returns:
        ``(set_id, tables)``. ``set_id`` comes from the meta sheet (None when it
        is gone). Each returned table carries the ``index`` of the base table it
        belongs to; rows the user added have an empty ``id``.
    """
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    try:
        set_id, meta = _read_meta(wb)
        by_index = {int(t.get("index", 0)): t for t in base_tables}
        data_sheets = [n for n in wb.sheetnames if n != META_SHEET]
        out: list[dict[str, Any]] = []
        for position, name in enumerate(data_sheets):
            if name in meta:
                index, header_hint = meta[name]
            elif position < len(base_tables) and not meta:
                index, header_hint = int(base_tables[position].get("index", position)), 1
            else:
                continue
            base = by_index.get(index)
            if base is None:
                continue
            rows = list(wb[name].iter_rows(values_only=True, max_row=MAX_UPLOAD_ROWS))
            out.append(_read_sheet(rows, base, header_hint))
        return set_id, out
    finally:
        wb.close()


def _read_sheet(rows: list[tuple[Any, ...]], base: dict[str, Any], header_hint: int) -> dict[str, Any]:
    base_cols = {str(c.get("header")): c for c in base.get("columns") or []}
    h = _find_header_row(rows, header_hint)
    has_ids = h >= 0
    if not has_ids:
        # The id column is gone: the header is the first row that names a base column.
        for i, row in enumerate(rows[:60]):
            if row and sum(1 for v in row if v is not None and _unguard(str(v)).strip() in base_cols) >= max(
                1, len(base_cols) // 2
            ):
                h = i
                break
    if h < 0:
        return {"index": base.get("index"), "columns": [], "rows": [], "warnings": ["header_not_found"]}
    header = list(rows[h])
    id_pos = header.index(ROW_ID_HEADER) if has_ids else -1
    col_positions: list[int] = []
    columns: list[dict[str, Any]] = []
    for pos in range(len(header)):
        if pos == id_pos:
            continue
        label = " ".join(_unguard(str(header[pos])).split()) if header[pos] is not None else ""
        if not label:
            continue
        ref = base_cols.get(label, {})
        columns.append(
            {
                "key": f"c{len(columns)}",
                "header": label,
                "kind": ref.get("kind", "text"),
                "decimal_mark": ref.get("decimal_mark"),
            }
        )
        col_positions.append(pos)
    out_rows: list[dict[str, Any]] = []
    for row in rows[h + 1 :]:
        if not row:
            continue
        cells = [
            _cell_text(row[p] if p < len(row) else None, col["kind"], col["decimal_mark"])
            for p, col in zip(col_positions, columns, strict=True)
        ]
        if not any(cells):
            continue
        raw_id = row[id_pos] if 0 <= id_pos < len(row) else None
        rid = str(raw_id).strip() if raw_id is not None else ""
        out_rows.append({"id": rid, "cells": cells})
    return {
        "index": base.get("index"),
        "page": base.get("page"),
        "title": base.get("title"),
        "columns": columns,
        "rows": out_rows,
        "warnings": [] if has_ids else ["row_ids_missing"],
    }
