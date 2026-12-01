# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Remarks taken from other registers: NCRs, inspection findings, punch items, supervision entries.

Each source is read softly (its module may be disabled) and turned into a
neutral remark draft. The remark copies the text at the moment the notice is
drafted and keeps ``(source_type, source_id)`` so the register can link back.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

__all__ = ["SOURCE_TYPES", "candidates", "remark_from_source"]

SOURCE_TYPES: tuple[str, ...] = ("ncr", "inspection", "punch_item", "supervision_entry", "manual")

_NCR_CLOSED = {"closed", "resolved", "verified", "cancelled", "void"}
_PUNCH_CLOSED = {"closed", "verified"}
_ENTRY_CLOSED = {"closed", "refused_motivated"}
_FAILED = {"no", "fail", "false", "0", "failed"}


def _day(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _draft(
    source_type: str,
    source_id: Any,
    label: str,
    description: str,
    *,
    location: str = "",
    norm_ref: str = "",
    required_action: str = "",
    due: Any = None,
) -> dict[str, Any]:
    return {
        "source_type": source_type,
        "source_id": str(source_id),
        "source_label": (label or "")[:255],
        "description": (description or label or "").strip(),
        "location": (location or "")[:500],
        "norm_ref": (norm_ref or "")[:500],
        "required_action": required_action or "",
        "due_date": _day(due),
    }


async def _ncr(session: AsyncSession, project_id: uuid.UUID, ids: set[str] | None) -> list[dict[str, Any]]:
    from app.modules.ncr.models import NCR

    stmt = select(NCR).where(NCR.project_id == project_id).order_by(NCR.created_at.desc()).limit(200)
    out = []
    for n in (await session.execute(stmt)).scalars():
        if ids is not None and str(n.id) not in ids:
            continue
        if ids is None and (n.status or "") in _NCR_CLOSED:
            continue
        meta = n.metadata_ or {}
        out.append(
            _draft(
                "ncr",
                n.id,
                f"{n.ncr_number} {n.title}",
                f"{n.title}\n{n.description}".strip() if n.description and n.description != n.title else n.title,
                location=n.location_description or "",
                norm_ref=str(meta.get("norm_ref") or ""),
                required_action=n.corrective_action or "",
                due=n.due_date,
            )
        )
    return out


async def _inspection(session: AsyncSession, project_id: uuid.UUID, ids: set[str] | None) -> list[dict[str, Any]]:
    """One remark per failed checklist answer; ``<inspection id>:<item index>`` as the source id."""
    from app.modules.inspections.models import QualityInspection

    stmt = (
        select(QualityInspection)
        .where(QualityInspection.project_id == project_id)
        .order_by(QualityInspection.created_at.desc())
        .limit(200)
    )
    out = []
    for insp in (await session.execute(stmt)).scalars():
        for idx, item in enumerate(insp.checklist_data or []):
            if not isinstance(item, dict):
                continue
            if str(item.get("response") or "").strip().lower() not in _FAILED:
                continue
            sid = f"{insp.id}:{idx}"
            if ids is not None and sid not in ids and str(insp.id) not in ids:
                continue
            question = str(item.get("question") or "")
            notes = str(item.get("notes") or "")
            out.append(
                _draft(
                    "inspection",
                    sid,
                    f"{insp.inspection_number} {insp.title}: {question}"[:255],
                    f"{question}\n{notes}".strip(),
                    location=insp.location or "",
                    norm_ref=str(item.get("norm_ref") or item.get("reference") or ""),
                )
            )
    return out


async def _punch(session: AsyncSession, project_id: uuid.UUID, ids: set[str] | None) -> list[dict[str, Any]]:
    from app.modules.punchlist.models import PunchItem

    stmt = select(PunchItem).where(PunchItem.project_id == project_id).order_by(PunchItem.created_at.desc()).limit(300)
    out = []
    for p in (await session.execute(stmt)).scalars():
        if ids is not None and str(p.id) not in ids:
            continue
        if ids is None and (p.status or "") in _PUNCH_CLOSED:
            continue
        out.append(
            _draft(
                "punch_item",
                p.id,
                p.title,
                f"{p.title}\n{p.description}".strip() if p.description else p.title,
                location=p.area or p.asset_label or "",
                due=p.due_date,
            )
        )
    return out


async def _supervision(session: AsyncSession, project_id: uuid.UUID, ids: set[str] | None) -> list[dict[str, Any]]:
    from app.modules.site_supervision.models import SupervisionEntry

    stmt = (
        select(SupervisionEntry)
        .where(SupervisionEntry.project_id == project_id)
        .order_by(SupervisionEntry.created_at.desc())
        .limit(300)
    )
    out = []
    for e in (await session.execute(stmt)).scalars():
        if ids is not None and str(e.id) not in ids:
            continue
        if ids is None and ((e.status or "") in _ENTRY_CLOSED or e.category == "conformance"):
            continue
        sf = e.structured_fields if isinstance(e.structured_fields, dict) else {}
        out.append(
            _draft(
                "supervision_entry",
                e.id,
                f"{e.ordinal} {e.observation}".strip()[:255],
                e.observation,
                location=str(sf.get("location") or sf.get("element") or ""),
                norm_ref=str(sf.get("norm_ref") or ""),
                required_action=str(sf.get("required_action") or ""),
            )
        )
    return out


_READERS: dict[str, Callable[[AsyncSession, uuid.UUID, set[str] | None], Awaitable[list[dict[str, Any]]]]] = {
    "ncr": _ncr,
    "inspection": _inspection,
    "punch_item": _punch,
    "supervision_entry": _supervision,
}


async def candidates(
    session: AsyncSession, project_id: uuid.UUID, source_type: str, ids: list[str] | None = None
) -> list[dict[str, Any]]:
    """Remark drafts from one source. Without ``ids``: every open record; with them: exactly those.

    A disabled or failing source yields an empty list, never an error.
    """
    reader = _READERS.get(source_type)
    if reader is None:
        return []
    try:
        async with session.begin_nested():
            return await reader(session, project_id, set(ids) if ids is not None else None)
    except Exception:  # noqa: BLE001 - a disabled module must not break notice drafting
        logger.warning("site_notices: source %s unavailable", source_type, exc_info=True)
        return []


async def remark_from_source(
    session: AsyncSession, project_id: uuid.UUID, source_type: str, source_id: str
) -> dict[str, Any] | None:
    """The remark draft of one source record in *project_id*, or ``None`` when it is not there."""
    rows = await candidates(session, project_id, source_type, [source_id])
    return next((r for r in rows if r["source_id"] == source_id), rows[0] if rows else None)
