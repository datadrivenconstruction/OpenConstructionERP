# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project skills data access."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.project_skills.models import ProjectSkill, ProjectSkillVersion


class ProjectSkillRepository:
    """Skills and their version snapshots."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_for_project(self, project_id: uuid.UUID, *, active_only: bool = False) -> list[ProjectSkill]:
        stmt = select(ProjectSkill).where(ProjectSkill.project_id == project_id)
        if active_only:
            stmt = stmt.where(ProjectSkill.is_active.is_(True))
        stmt = stmt.order_by(ProjectSkill.priority.desc(), ProjectSkill.key)
        return list((await self.session.execute(stmt)).scalars().all())

    async def get(self, skill_id: uuid.UUID) -> ProjectSkill | None:
        return await self.session.get(ProjectSkill, skill_id)

    async def get_by_key(self, project_id: uuid.UUID, key: str) -> ProjectSkill | None:
        stmt = select(ProjectSkill).where(ProjectSkill.project_id == project_id, ProjectSkill.key == key)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def add(self, row: ProjectSkill | ProjectSkillVersion) -> None:
        self.session.add(row)
        await self.session.flush()

    async def delete(self, row: ProjectSkill) -> None:
        await self.session.delete(row)
        await self.session.flush()

    async def versions(self, skill_id: uuid.UUID) -> list[ProjectSkillVersion]:
        stmt = (
            select(ProjectSkillVersion)
            .where(ProjectSkillVersion.skill_id == skill_id)
            .order_by(ProjectSkillVersion.version.desc())
        )
        return list((await self.session.execute(stmt)).scalars().all())
