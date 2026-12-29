"""Which BOQ revision a schedule baseline was captured against.

A baseline freezes the plan; the bill it prices moves on as new revisions are
raised. Stamping the revision label next to the baseline lets a reader say
"B1 was planned on estimate R2" and spot a plan that predates the current bill.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def boq_revisions_of(
    session: AsyncSession, project_id: uuid.UUID, position_ids: Iterable[Any]
) -> list[dict[str, Any]]:
    """One entry per bill the given positions belong to: id, name and revision label."""
    from app.modules.boq.models import BOQ, Position
    from app.modules.boq.revisions import RevisionService

    wanted: set[uuid.UUID] = set()
    for raw in position_ids:
        try:
            wanted.add(uuid.UUID(str(raw)))
        except ValueError:
            continue
    if not wanted:
        return []
    rows = await session.execute(
        select(BOQ.id)
        .join(Position, Position.boq_id == BOQ.id)
        .where(Position.id.in_(wanted), BOQ.project_id == project_id)
        .distinct()
    )
    out: list[dict[str, Any]] = []
    service = RevisionService(session)
    for boq_id in sorted(rows.scalars().all(), key=str):
        entry = next((e for e in (await service.lineage(boq_id, with_totals=False)).revisions if e.is_current), None)
        if entry is not None:
            out.append({"boq_id": str(boq_id), "name": entry.name, "revision": entry.label})
    return out
