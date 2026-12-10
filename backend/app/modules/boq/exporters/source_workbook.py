# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Write quantities and prices back into the workbook a bill was imported from.

The client's own file stays the container: every sheet, style, column width,
merged range and formula outside the filled cells is kept as it was. Only the
quantity, unit rate and total cells of the lines that match a position of the
bill (by item number) are written. A cell that holds a formula is never
overwritten, so the client's own arithmetic keeps working.
"""

from __future__ import annotations

import io
from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import Any

from app.modules.boq.exchange_source import _is_line, _ordinal_key

#: Bill field -> the canonical column the importer reads it from.
_FIELDS = ("quantity", "unit_rate", "total")


def _number(value: Any) -> int | float | None:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite():
        return None
    return int(d) if d == d.to_integral_value() else float(d)


def fill_source_workbook(content: bytes, positions: Iterable[Any]) -> tuple[bytes, dict[str, int]]:
    """Fill the priced bill into a copy of the imported ``.xlsx``.

    Returns:
        ``(workbook bytes, {"written": cells, "matched": lines, "unmatched": lines
        of the bill with no row in the file})``.

    Raises:
        ValueError: the file is not an ``.xlsx`` workbook or has no item sheet.
    """
    from openpyxl import load_workbook

    from app.modules.boq.importers._workbook import is_legacy_workbook
    from app.modules.boq.importers.excel import _pick_item_sheets, _read_sheet_rows

    if is_legacy_workbook(content[:8]):
        raise ValueError("legacy_workbook")
    try:
        book = load_workbook(io.BytesIO(content))
    except Exception as exc:  # noqa: BLE001 - any unreadable container is one answer
        raise ValueError("unreadable_workbook") from exc

    queues: dict[str, list[Any]] = defaultdict(list)
    for position in positions:
        if _is_line(position):
            queues[_ordinal_key(getattr(position, "ordinal", ""))].append(position)
    total_lines = sum(len(q) for q in queues.values())

    sheets, _notes = _pick_item_sheets(book)
    written = matched = 0
    for sheet in sheets:
        read = _read_sheet_rows(sheet)
        if not read:
            continue
        columns = {canonical: idx for idx, canonical in read["column_map"].items()}
        if "ordinal" not in columns or not any(f in columns for f in _FIELDS):
            continue
        for row, number in zip(read["rows"], read["row_numbers"], strict=True):
            queue = queues.get(_ordinal_key(row.get("ordinal")))
            if not queue:
                continue
            position = queue.pop(0)
            matched += 1
            for field in _FIELDS:
                idx = columns.get(field)
                value = _number(getattr(position, field, None))
                if idx is None or value is None:
                    continue
                cell = sheet.cell(row=number, column=idx + 1)
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    continue
                try:
                    cell.value = value
                except AttributeError:  # a non-anchor cell of a merged range
                    continue
                written += 1
    if not matched:
        raise ValueError("no_matching_rows")
    out = io.BytesIO()
    book.save(out)
    return out.getvalue(), {"written": written, "matched": matched, "unmatched": total_lines - matched}
