# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data access for MCP drafts."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.mcp_server.models import McpDraft


class DraftRepository:
    """CRUD for :class:`McpDraft`."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, draft: McpDraft) -> McpDraft:
        """Insert and flush ``draft``."""
        self.session.add(draft)
        await self.session.flush()
        return draft

    async def get(self, draft_id: uuid.UUID) -> McpDraft | None:
        """One draft by id."""
        return await self.session.get(McpDraft, draft_id)

    async def list_for_project(
        self,
        project_id: uuid.UUID | None,
        *,
        project_ids: set[uuid.UUID] | None = None,
        status: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[McpDraft], int]:
        """Drafts of one project, or of ``project_ids`` (``None`` = every project), newest first."""
        base = select(McpDraft)
        if project_id is not None:
            base = base.where(McpDraft.project_id == project_id)
        elif project_ids is not None:
            base = base.where(McpDraft.project_id.in_(project_ids))
        if status:
            base = base.where(McpDraft.status == status)
        total = (await self.session.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
        rows = (
            await self.session.execute(base.order_by(McpDraft.created_at.desc()).offset(offset).limit(limit))
        ).scalars()
        return list(rows), int(total)
