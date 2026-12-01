# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document tables data access layer."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.document_tables.models import DocumentTableSet, TableMappingTemplate


class TableSetRepository:
    """Data access for :class:`DocumentTableSet` and :class:`TableMappingTemplate`."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, set_id: uuid.UUID) -> DocumentTableSet | None:
        return await self.session.get(DocumentTableSet, set_id)

    async def list_for_project(
        self,
        project_id: uuid.UUID,
        *,
        source_id: str | None = None,
        schedule_document_id: uuid.UUID | None = None,
        limit: int = 100,
    ) -> list[DocumentTableSet]:
        """Table sets of a project, newest first, optionally of one source or one schedule."""
        stmt = select(DocumentTableSet).where(DocumentTableSet.project_id == project_id)
        if source_id:
            stmt = stmt.where(DocumentTableSet.source_id == source_id)
        if schedule_document_id:
            stmt = stmt.where(DocumentTableSet.schedule_document_id == schedule_document_id)
        stmt = stmt.order_by(DocumentTableSet.created_at.desc()).limit(limit)
        return list((await self.session.execute(stmt)).scalars().all())

    async def add(self, row: DocumentTableSet | TableMappingTemplate) -> None:
        self.session.add(row)
        await self.session.flush()

    async def get_template(self, template_id: uuid.UUID) -> TableMappingTemplate | None:
        return await self.session.get(TableMappingTemplate, template_id)

    async def find_template(self, project_id: uuid.UUID, target: str, name: str) -> TableMappingTemplate | None:
        stmt = select(TableMappingTemplate).where(
            TableMappingTemplate.project_id == project_id,
            TableMappingTemplate.target == target,
            TableMappingTemplate.name == name,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_templates(self, project_id: uuid.UUID, target: str | None = None) -> list[TableMappingTemplate]:
        stmt = select(TableMappingTemplate).where(TableMappingTemplate.project_id == project_id)
        if target:
            stmt = stmt.where(TableMappingTemplate.target == target)
        stmt = stmt.order_by(TableMappingTemplate.name)
        return list((await self.session.execute(stmt)).scalars().all())

    async def delete(self, row: TableMappingTemplate) -> None:
        await self.session.delete(row)
        await self.session.flush()
