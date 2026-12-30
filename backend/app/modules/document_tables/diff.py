# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Row and cell diff between a stored table and the one a user sent back.

Rows are matched by the hidden row id the export writes into every sheet. A
user who deletes that column, or pastes rows in from elsewhere, still gets a
diff: rows without an id are matched by sequence alignment of their content.
Columns are matched by header text, so a renamed header reads as one column
removed and one added, which is what it is to every importer downstream.
"""

from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any

from app.modules.document_tables.tables import as_decimal


def cells_equal(old: Any, new: Any) -> bool:
    """Equal as numbers when both are numbers (``12.50`` == ``12.5``), else as trimmed text."""
    a, b = as_decimal(old), as_decimal(new)
    if a is not None and b is not None:
        return a == b
    return str(old or "").strip() == str(new or "").strip()


def _by_header(table: dict[str, Any], row: dict[str, Any]) -> dict[str, str]:
    cells = row.get("cells") or []
    return {
        str(col.get("header")): (cells[i] if i < len(cells) else "") for i, col in enumerate(table.get("columns") or [])
    }


def _row_changes(old: dict[str, str], new: dict[str, str], headers: list[str]) -> list[dict[str, str]]:
    return [
        {"column": h, "old": old.get(h, ""), "new": new.get(h, "")}
        for h in headers
        if not cells_equal(old.get(h, ""), new.get(h, ""))
    ]


def diff_tables(base: dict[str, Any], upload: dict[str, Any]) -> dict[str, Any]:
    """Compare ``upload`` against ``base`` (both in the stored table shape).

    Returns a dict with ``columns_added``, ``columns_removed``, ``rows_added``,
    ``rows_removed``, ``rows_changed``, ``unchanged`` and ``matched_by``. A row
    of ``rows_changed`` lists each changed cell as ``{column, old, new}``.
    """
    base_headers = [str(c.get("header")) for c in base.get("columns") or []]
    up_headers = [str(c.get("header")) for c in upload.get("columns") or []]
    shared = [h for h in base_headers if h in up_headers]
    result: dict[str, Any] = {
        "columns_added": [h for h in up_headers if h not in base_headers],
        "columns_removed": [h for h in base_headers if h not in up_headers],
        "rows_added": [],
        "rows_removed": [],
        "rows_changed": [],
        "unchanged": 0,
        "matched_by": "row_id",
    }
    base_rows = [(str(r.get("id") or ""), _by_header(base, r)) for r in base.get("rows") or []]
    up_rows = [(str(r.get("id") or ""), _by_header(upload, r)) for r in upload.get("rows") or []]
    base_index = {rid: cells for rid, cells in base_rows if rid}

    seen: set[str] = set()
    loose: list[dict[str, str]] = []
    for rid, cells in up_rows:
        if rid and rid in base_index and rid not in seen:
            seen.add(rid)
            changes = _row_changes(base_index[rid], cells, shared)
            if changes:
                result["rows_changed"].append({"id": rid, "changes": changes})
            else:
                result["unchanged"] += 1
        else:
            loose.append(cells)

    leftover = [(rid, cells) for rid, cells in base_rows if rid not in seen]
    if loose and leftover:
        # Rows the id could not place: align the rest by content.
        result["matched_by"] = "row_id+sequence" if seen else "sequence"
        _align(leftover, loose, shared, result)
    else:
        result["rows_removed"] = [{"id": rid, "cells": cells} for rid, cells in leftover]
        result["rows_added"] = [{"cells": cells} for cells in loose]
    return result


def _align(
    base_rows: list[tuple[str, dict[str, str]]],
    up_rows: list[dict[str, str]],
    headers: list[str],
    result: dict[str, Any],
) -> None:
    def key(cells: dict[str, str]) -> tuple[str, ...]:
        out: list[str] = []
        for h in headers:
            value = cells.get(h, "")
            number = as_decimal(value)
            out.append(format(number.normalize(), "f") if number is not None else str(value).strip())
        return tuple(out)

    a = [key(c) for _, c in base_rows]
    b = [key(c) for c in up_rows]
    for tag, i1, i2, j1, j2 in SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            result["unchanged"] += i2 - i1
            continue
        pairs = min(i2 - i1, j2 - j1) if tag == "replace" else 0
        removed = list(base_rows[i1 + pairs : i2])
        added = list(up_rows[j1 + pairs : j2])
        for k in range(pairs):
            rid, old = base_rows[i1 + k]
            new = up_rows[j1 + k]
            changes = _row_changes(old, new, headers)
            if not changes:
                result["unchanged"] += 1
            elif len(changes) * 2 <= len(headers):
                result["rows_changed"].append({"id": rid, "changes": changes})
            else:
                # More than half the row differs: another row took its place.
                removed.append((rid, old))
                added.append(new)
        for rid, old in removed:
            result["rows_removed"].append({"id": rid, "cells": old})
        for new in added:
            result["rows_added"].append({"cells": new})


def diff_is_empty(diff: dict[str, Any]) -> bool:
    """True when the upload changed nothing."""
    return not any(
        diff.get(k) for k in ("columns_added", "columns_removed", "rows_added", "rows_removed", "rows_changed")
    )


def summarise(diffs: list[dict[str, Any]]) -> dict[str, int]:
    """Totals over the per-table diffs, for the confirm dialog and the event payload."""
    return {
        "rows_added": sum(len(d.get("rows_added") or []) for d in diffs),
        "rows_removed": sum(len(d.get("rows_removed") or []) for d in diffs),
        "rows_changed": sum(len(d.get("rows_changed") or []) for d in diffs),
        "cells_changed": sum(len(r.get("changes") or []) for d in diffs for r in d.get("rows_changed") or []),
        "columns_added": sum(len(d.get("columns_added") or []) for d in diffs),
        "columns_removed": sum(len(d.get("columns_removed") or []) for d in diffs),
    }
