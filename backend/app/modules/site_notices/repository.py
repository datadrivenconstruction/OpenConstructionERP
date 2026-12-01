# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Queries over site notices and their remarks."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.site_notices.models import SiteNotice, SiteNoticeRemark


class SiteNoticeRepository:
    """Reads; writes go through the ORM objects the service holds."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, notice_id: uuid.UUID) -> SiteNotice | None:
        return await self.session.get(SiteNotice, notice_id)

    async def list(
        self,
        project_ids: set[uuid.UUID] | None,
        *,
        project_id: uuid.UUID | None = None,
        status: str | None = None,
        kind: str | None = None,
        source_type: str | None = None,
        source_id: str | None = None,
        limit: int = 500,
    ) -> list[SiteNotice]:
        stmt = select(SiteNotice)
        if project_id is not None:
            stmt = stmt.where(SiteNotice.project_id == project_id)
        if project_ids is not None:
            stmt = stmt.where(SiteNotice.project_id.in_(project_ids))
        if status:
            stmt = stmt.where(SiteNotice.status == status)
        if kind:
            stmt = stmt.where(SiteNotice.kind == kind)
        if source_type and source_id:
            sub = select(SiteNoticeRemark.notice_id).where(
                SiteNoticeRemark.source_type == source_type,
                (SiteNoticeRemark.source_id == source_id) | SiteNoticeRemark.source_id.startswith(f"{source_id}:"),
            )
            stmt = stmt.where(SiteNotice.id.in_(sub))
        stmt = stmt.order_by(SiteNotice.created_at.desc()).limit(limit)
        return list((await self.session.execute(stmt)).scalars().all())

    async def max_sequence(self, project_id: uuid.UUID, kind: str) -> int:
        """Highest number given to *kind* on *project_id*; numbering runs per project and kind."""
        stmt = select(func.max(SiteNotice.sequence)).where(SiteNotice.project_id == project_id, SiteNotice.kind == kind)
        return int((await self.session.execute(stmt)).scalar() or 0)

    async def citations(self, project_id: uuid.UUID, source_type: str) -> list[tuple[str | None, str | None, str]]:
        """``(source_id, notice_number, notice_status)`` of every remark taken from *source_type*."""
        stmt = (
            select(SiteNoticeRemark.source_id, SiteNotice.notice_number, SiteNotice.status)
            .join(SiteNotice, SiteNotice.id == SiteNoticeRemark.notice_id)
            .where(SiteNotice.project_id == project_id, SiteNoticeRemark.source_type == source_type)
        )
        return [tuple(r) for r in (await self.session.execute(stmt)).all()]  # type: ignore[misc]
