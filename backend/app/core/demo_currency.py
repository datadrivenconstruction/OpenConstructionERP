# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The currency a demo seed writes into the rows of a project."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

#: Only for a project that names no currency; the seeds priced in it before.
FALLBACK = "EUR"


async def demo_project_currency(session: AsyncSession, project_id: uuid.UUID | None) -> str:
    """The project's own currency, so its demo rows agree with the rest of its money."""
    from app.modules.projects.models import Project

    if project_id is None:
        return FALLBACK
    raw = (await session.execute(select(Project.currency).where(Project.id == project_id))).scalar_one_or_none()
    return (raw or "").strip().upper() or FALLBACK
