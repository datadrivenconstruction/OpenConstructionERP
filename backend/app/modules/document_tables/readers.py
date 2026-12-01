# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read raw cell grids out of a stored document.

* PDF goes through the takeoff module's isolated parser: a memory-capped child
  process with the vector-density guard that skips the table finder on dense
  CAD sheets. No PDF is parsed in the API process.
* XLSX is read with openpyxl after the zip-bomb check; a merged range repeats
  its top-left value in every cell it covers, so a merged group header or a
  merged description reaches every row it belongs to.
* CSV is sniffed for its delimiter and decoded as UTF-8 (BOM allowed), falling
  back to cp1252.

DOCX tables are not read: python-docx is not a dependency of the platform.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Any

MAX_PDF_PAGES = 200
MAX_GRID_ROWS = 5000
MAX_GRID_COLS = 80

PDF_MIMES = {"application/pdf"}
XLSX_MIMES = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/zip",
}
CSV_MIMES = {"text/csv", "text/plain", "application/csv"}


def source_format(name: str, mime: str | None) -> str | None:
    """``"pdf"``, ``"xlsx"`` or ``"csv"`` for a document the extractor can read, else None."""
    suffix = Path(name or "").suffix.lower()
    if suffix == ".pdf" or (mime or "") in PDF_MIMES:
        return "pdf"
    if suffix in {".xlsx", ".xlsm"}:
        return "xlsx"
    if suffix in {".csv", ".tsv"}:
        return "csv"
    return None


async def read_pdf_grids(path: Path, *, filename: str | None = None) -> dict[str, Any]:
    """Tables of a PDF as ``{"grids": [(page, grid), ...], "page_count", "truncated", "error"}``."""
    from app.modules.takeoff.service import _parse_pdf_isolated

    parsed = await _parse_pdf_isolated(path, filename=filename, max_pages=MAX_PDF_PAGES)
    if parsed is None:
        return {"grids": [], "page_count": 0, "truncated": False, "error": "parser_failed"}
    page_count, pages, truncated, reader_error = parsed
    grids: list[tuple[int, list[list[str]]]] = []
    for page in pages:
        for table in page.get("tables") or []:
            if isinstance(table, list) and table:
                grids.append((int(page.get("page") or 0), _bounded(table)))
    return {"grids": grids, "page_count": page_count, "truncated": truncated, "error": reader_error}


def read_xlsx_grids(content: bytes) -> list[tuple[str, list[list[Any]]]]:
    """One grid per visible sheet, merged ranges filled with their top-left value."""
    import openpyxl

    from app.core.upload_guards import reject_if_xlsx_bomb

    reject_if_xlsx_bomb(content)
    # Not read_only: merged ranges are only known on a full worksheet.
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True)
    try:
        out: list[tuple[str, list[list[Any]]]] = []
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                continue
            max_row = min(int(ws.max_row or 0), MAX_GRID_ROWS)
            max_col = min(int(ws.max_column or 0), MAX_GRID_COLS)
            grid: list[list[Any]] = [
                list(r) for r in ws.iter_rows(min_row=1, max_row=max_row, max_col=max_col, values_only=True)
            ]
            for rng in ws.merged_cells.ranges:
                top = (
                    grid[rng.min_row - 1][rng.min_col - 1]
                    if rng.min_row <= max_row and rng.min_col <= max_col
                    else None
                )
                for r in range(rng.min_row, min(rng.max_row, max_row) + 1):
                    for c in range(rng.min_col, min(rng.max_col, max_col) + 1):
                        grid[r - 1][c - 1] = top
            out.append((ws.title, grid))
        return out
    finally:
        wb.close()


def read_csv_grid(content: bytes) -> list[list[str]]:
    """The rows of a CSV/TSV file."""
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1252", errors="replace")
    sample = text[:8192]
    try:
        dialect: Any = csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except csv.Error:
        dialect = csv.excel
    rows: list[list[str]] = []
    for i, row in enumerate(csv.reader(io.StringIO(text), dialect)):
        if i >= MAX_GRID_ROWS:
            break
        rows.append(row[:MAX_GRID_COLS])
    return rows


def _bounded(grid: list[list[Any]]) -> list[list[Any]]:
    return [list(r)[:MAX_GRID_COLS] for r in grid[:MAX_GRID_ROWS]]
