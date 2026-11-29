"""Bring rows the frozen import oracle recorded up to the current data revision.

The oracle (``tests/_cwicr_whole_frame_import.py``) is the streaming contract:
same rows, order and flushes. What a row holds has grown since (position facts,
resource attributes, variant statistics on the list's basis). Passing the
oracle's rows through the backfill's own row update states both promises at
once: the stream hands over what the whole frame did, and an old import plus a
backfill is a fresh import.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.modules.costs import cwicr_variants

# Recorded row tuple (without the id): code, description, unit, rate, currency,
# source, classification, tags, components, descriptions, is_active, region, metadata.
CLS, COMPONENTS, METADATA = 6, 8, 12


_INDEXES: dict[tuple[str, int, float], tuple[Any, Any]] = {}


def _indexes(parquet: Path | str) -> tuple[Any, Any]:
    stat = Path(parquet).stat()
    key = (str(parquet), stat.st_size, stat.st_mtime)
    if key not in _INDEXES:
        _INDEXES.clear()
        _INDEXES[key] = (cwicr_variants.build_variant_index(parquet), cwicr_variants.build_fact_index(parquet))
    return _INDEXES[key]


def canonical(row: tuple) -> tuple:
    """A recorded row with its JSON columns dumped with sorted keys."""
    values = list(row)
    for i in (CLS, COMPONENTS, METADATA):
        values[i] = json.dumps(json.loads(values[i]), sort_keys=True)
    return tuple(values)


def upgrade_recorded_rows(rows: list[tuple], parquet: Path | str) -> list[tuple]:
    index, facts = _indexes(parquet)
    out: list[tuple] = []
    for row in rows:
        code = row[0]
        plan = cwicr_variants.plan_row_update(
            code, json.loads(row[METADATA]), json.loads(row[COMPONENTS]), index, facts.get(code), json.loads(row[CLS])
        )
        values = list(row)
        if plan.metadata is not None:
            values[METADATA] = json.dumps(plan.metadata)
        if plan.components is not None:
            values[COMPONENTS] = json.dumps(plan.components)
        if plan.classification is not None:
            values[CLS] = json.dumps(plan.classification)
        out.append(canonical(tuple(values)))
    return out
