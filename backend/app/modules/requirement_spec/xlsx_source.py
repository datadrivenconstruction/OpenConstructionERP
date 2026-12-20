# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read a requirement table from an Excel workbook (.xlsx) into the rows the ingest takes.

Nothing is written here: the rows come back for a preview, and the person commits them through the ingest.
The header is the first row that names two or more known columns (a letterhead above the table is skipped,
see :mod:`app.core.sheet_header`), else row 1. Every value becomes text, so a cell typed as a number reads
the same as the CSV export of the same sheet.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from app.core.sheet_header import find_header_row
from app.modules.requirement_spec.errors import RequirementSpecError
from app.modules.requirement_spec.resolver import SOURCE_FIELDS

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 5000
_ZIP_MAGIC = b"PK\x03\x04"


@dataclass
class SheetRows:
    """The rows of one sheet under its header, each with the sheet's own row number."""

    sheet: str
    sheets: list[str]
    header_row: int
    columns: list[str]
    rows: list[dict[str, str]] = field(default_factory=list)
    row_numbers: list[int] = field(default_factory=list)
    truncated: bool = False
    source_hash: str = ""


def cell_text(value: Any) -> str:
    """A cell as the text a person sees: whole numbers without ``.0``, dates without a midnight time."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == datetime.min.time() else value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def header_matcher(known_columns: Iterable[str]) -> Any:
    """A header cell is known when it is a requirement field or a column a profile maps, case ignored."""
    known = {c.strip().casefold() for c in (*SOURCE_FIELDS, *known_columns) if c and c.strip()}
    return lambda text: text.strip().casefold() in known


def read_xlsx(content: bytes, *, known_columns: Iterable[str] = (), sheet: str | None = None) -> SheetRows:
    """Parse one sheet of ``content``; refuse a file that is not an .xlsx or has no table."""
    if len(content) > MAX_BYTES:
        raise RequirementSpecError("xlsx_too_large", 413)
    if not content.startswith(_ZIP_MAGIC):
        raise RequirementSpecError("xlsx_unreadable")
    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises zipfile, KeyError and its own errors on broken packages
        raise RequirementSpecError("xlsx_unreadable") from exc
    try:
        names = list(book.sheetnames)
        if sheet is not None and sheet not in names:
            raise RequirementSpecError("xlsx_sheet_not_found", 404)
        ws = book[sheet] if sheet is not None else book[names[0]] if names else None
        if ws is None:
            raise RequirementSpecError("xlsx_empty")
        found = find_header_row(ws.iter_rows(values_only=True), header_matcher(known_columns))
        header = [cell_text(v) for v in (found.values or ())]
        if not any(header):
            raise RequirementSpecError("xlsx_empty")
        out = SheetRows(sheet=ws.title, sheets=names, header_row=found.number, columns=[h for h in header if h])
        for offset, values in enumerate(found.rows, start=1):
            cells = [cell_text(v) for v in values]
            if not any(cells):
                continue
            if len(out.rows) >= MAX_ROWS:
                out.truncated = True
                break
            out.rows.append({col: (cells[i] if i < len(cells) else "") for i, col in enumerate(header) if col})
            out.row_numbers.append(found.number + offset)
    finally:
        book.close()
    out.source_hash = hashlib.sha256(content).hexdigest()
    return out
