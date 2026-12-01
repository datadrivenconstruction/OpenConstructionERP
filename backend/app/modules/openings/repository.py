# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Opening request data access."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.openings.models import OpeningRequest, OpeningSettings

# A handful of concurrent writers need one or two retries; the cap stops a hot loop.
_NUMBER_RETRY_LIMIT = 5


class OpeningRepository:
    """Data access for opening requests and their per-project settings."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, opening_id: uuid.UUID) -> OpeningRequest | None:
        return await self.session.get(OpeningRequest, opening_id)

    async def list_for_project(
        self,
        project_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
        statuses: Sequence[str] | None = None,
        level: str | None = None,
        host_stable_id: str | None = None,
        source_kind: str | None = None,
        source_id: str | None = None,
        search: str | None = None,
    ) -> tuple[list[OpeningRequest], int]:
        base = select(OpeningRequest).where(OpeningRequest.project_id == project_id)
        if statuses:
            base = base.where(OpeningRequest.status.in_(list(statuses)))
        if level is not None:
            base = base.where(OpeningRequest.level == level)
        if host_stable_id is not None:
            base = base.where(OpeningRequest.host_stable_id == host_stable_id)
        if source_kind is not None:
            base = base.where(OpeningRequest.source_kind == source_kind)
        if source_id is not None:
            base = base.where(OpeningRequest.source_id == source_id)
        if search:
            like = f"%{search.strip()}%"
            base = base.where(
                OpeningRequest.title.ilike(like)
                | OpeningRequest.number.ilike(like)
                | OpeningRequest.host_element_name.ilike(like)
            )
        total = (await self.session.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
        rows = await self.session.execute(base.order_by(OpeningRequest.seq.desc()).offset(offset).limit(limit))
        return list(rows.scalars().all()), int(total)

    async def all_for_project(
        self, project_id: uuid.UUID, statuses: Sequence[str] | None = None
    ) -> list[OpeningRequest]:
        stmt = select(OpeningRequest).where(OpeningRequest.project_id == project_id)
        if statuses:
            stmt = stmt.where(OpeningRequest.status.in_(list(statuses)))
        return list((await self.session.execute(stmt.order_by(OpeningRequest.seq))).scalars().all())

    async def find_by_source(self, project_id: uuid.UUID, source_kind: str, source_id: str) -> OpeningRequest | None:
        stmt = (
            select(OpeningRequest)
            .where(
                OpeningRequest.project_id == project_id,
                OpeningRequest.source_kind == source_kind,
                OpeningRequest.source_id == source_id,
                OpeningRequest.status.not_in(("withdrawn", "resolved", "rejected")),
            )
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalars().first()

    async def linked_to_clash_issues(self, project_id: uuid.UUID) -> list[OpeningRequest]:
        stmt = select(OpeningRequest).where(
            OpeningRequest.project_id == project_id, OpeningRequest.clash_issue_id.is_not(None)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def _next_seq(self, project_id: uuid.UUID) -> int:
        stmt = select(func.coalesce(func.max(OpeningRequest.seq), 0)).where(OpeningRequest.project_id == project_id)
        return int((await self.session.execute(stmt)).scalar_one()) + 1

    async def create(self, opening: OpeningRequest, prefix: str) -> OpeningRequest:
        """Insert with the next per-project sequence number, retrying on a concurrent collision."""
        project_id = opening.project_id
        for _ in range(_NUMBER_RETRY_LIMIT):
            seq = await self._next_seq(project_id)
            opening.seq = seq
            opening.number = f"{prefix}-{seq:04d}"
            savepoint = await self.session.begin_nested()
            self.session.add(opening)
            try:
                await self.session.flush()
            except IntegrityError:
                await savepoint.rollback()
                continue
            return opening
        raise RuntimeError(f"Could not allocate a unique opening number for project {project_id}")

    async def delete(self, opening: OpeningRequest) -> None:
        await self.session.delete(opening)
        await self.session.flush()

    async def get_settings(self, project_id: uuid.UUID) -> OpeningSettings | None:
        stmt = select(OpeningSettings).where(OpeningSettings.project_id == project_id)
        return (await self.session.execute(stmt)).scalars().first()

    async def get_or_create_settings(self, project_id: uuid.UUID) -> OpeningSettings:
        found = await self.get_settings(project_id)
        if found is not None:
            return found
        row = OpeningSettings(project_id=project_id)
        self.session.add(row)
        await self.session.flush()
        return row
