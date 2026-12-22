# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""A bill of quantities as a requirement source (#603).

Each priced item becomes one requirement row in the shape the ingest takes, so the BOQ joins the same
preview and review as a spreadsheet. Only the technical text leaves the BOQ (code, wording, unit and
classification); rates, quantities and totals stay behind, because the specification workspace is
technical-only.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.boq.models import BOQ, Position
from app.modules.requirement_spec.errors import not_found
from app.modules.requirement_spec.xlsx_source import MAX_ROWS

BOQ_COLUMNS = ["entity", "attribute", "constraint_type", "constraint_value", "unit", "category", "source_ref"]


def _classification(value: Any) -> str:
    """The first classification code the item carries, e.g. ``330``; empty when it has none."""
    if isinstance(value, dict):
        for code in value.values():
            if str(code or "").strip():
                return str(code).strip()
    return ""


def position_row(position: Position) -> dict[str, str] | None:
    """One requirement row for an item; sections (no unit) and items without wording have none."""
    text = " ".join(str(position.description or "").split())
    unit = str(position.unit or "").strip()
    ordinal = str(position.ordinal or "").strip()
    if not text or not unit or not ordinal:
        return None
    return {
        "entity": ordinal,
        "attribute": "description",
        "constraint_type": "equals",
        "constraint_value": text,
        "unit": unit,
        "category": _classification(position.classification),
        "source_ref": f"boq:{ordinal}",
    }


async def read_boq(session: AsyncSession, project_id: uuid.UUID, boq_id: uuid.UUID) -> dict[str, Any]:
    """The rows of one BOQ of this project for the preview; 404 when it belongs to another project."""
    boq = (
        await session.execute(select(BOQ).where(BOQ.id == boq_id, BOQ.project_id == project_id))
    ).scalar_one_or_none()
    if boq is None:
        raise not_found("boq_not_found")
    positions = (
        (
            await session.execute(
                select(Position).where(Position.boq_id == boq_id).order_by(Position.sort_order, Position.ordinal)
            )
        )
        .scalars()
        .all()
    )
    rows: list[dict[str, str]] = []
    skipped = 0
    for p in positions:
        row = position_row(p)
        if row is None:
            skipped += 1
        else:
            rows.append(row)
    truncated = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return {
        "boq_id": str(boq.id),
        "name": boq.name,
        "source_ref": f"boq:{boq.id}",
        "columns": BOQ_COLUMNS,
        "rows": rows,
        "skipped": skipped,
        "truncated": truncated,
        "source_hash": digest,
    }
