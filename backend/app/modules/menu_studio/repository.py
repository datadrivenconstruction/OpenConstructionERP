# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio data access. Every query is bounded by the caller's tenant."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.menu_studio.models import MenuTemplate, MenuVersion


class MenuRepository:
    """Queries for menu versions and templates of one tenant."""

    def __init__(self, session: AsyncSession, tenant_id: str) -> None:
        self.session = session
        self.tenant_id = tenant_id

    async def live(self) -> MenuVersion | None:
        """The highest published version, or None when the company has no menu yet."""
        stmt = (
            select(MenuVersion)
            .where(MenuVersion.tenant_id == self.tenant_id)
            .order_by(MenuVersion.version.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def versions(self, limit: int = 50) -> list[MenuVersion]:
        """Newest first."""
        stmt = (
            select(MenuVersion)
            .where(MenuVersion.tenant_id == self.tenant_id)
            .order_by(MenuVersion.version.desc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_version(self, version_id: uuid.UUID) -> MenuVersion | None:
        stmt = select(MenuVersion).where(MenuVersion.id == version_id, MenuVersion.tenant_id == self.tenant_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def by_number(self, number: int) -> MenuVersion | None:
        stmt = select(MenuVersion).where(MenuVersion.tenant_id == self.tenant_id, MenuVersion.version == number)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def next_number(self) -> int:
        stmt = select(func.max(MenuVersion.version)).where(MenuVersion.tenant_id == self.tenant_id)
        return int((await self.session.execute(stmt)).scalar() or 0) + 1

    async def add(self, row: MenuVersion | MenuTemplate) -> None:
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)

    async def templates(self) -> list[MenuTemplate]:
        stmt = select(MenuTemplate).where(MenuTemplate.tenant_id == self.tenant_id).order_by(MenuTemplate.name)
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_template(self, template_id: uuid.UUID) -> MenuTemplate | None:
        stmt = select(MenuTemplate).where(MenuTemplate.id == template_id, MenuTemplate.tenant_id == self.tenant_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def delete(self, row: MenuTemplate) -> None:
        await self.session.delete(row)
        await self.session.flush()
