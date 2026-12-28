# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data access for local charges."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.local_charges.models import LocalChargeCalculation, LocalChargeRule
from app.modules.users.models import User


class LocalChargeRepository:
    """Queries for the rule and calculation tables."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def rules(self, country: str | None = None) -> list[LocalChargeRule]:
        """Every version, withdrawn ones included, optionally of one country."""
        stmt = select(LocalChargeRule)
        if country:
            stmt = stmt.where(LocalChargeRule.country == country.strip().upper())
        stmt = stmt.order_by(LocalChargeRule.chain_id, LocalChargeRule.version)
        return list((await self.session.execute(stmt)).scalars().all())

    async def rule(self, rule_id: uuid.UUID) -> LocalChargeRule | None:
        return await self.session.get(LocalChargeRule, rule_id)

    async def chain(self, chain_id: uuid.UUID) -> list[LocalChargeRule]:
        stmt = select(LocalChargeRule).where(LocalChargeRule.chain_id == chain_id).order_by(LocalChargeRule.version)
        return list((await self.session.execute(stmt)).scalars().all())

    async def calculation(self, calculation_id: uuid.UUID) -> LocalChargeCalculation | None:
        return await self.session.get(LocalChargeCalculation, calculation_id)

    async def calculations(
        self, project_id: uuid.UUID, offset: int, limit: int
    ) -> tuple[list[LocalChargeCalculation], int]:
        mine = LocalChargeCalculation.project_id == project_id
        total = (
            await self.session.execute(select(func.count()).select_from(LocalChargeCalculation).where(mine))
        ).scalar_one()
        stmt = (
            select(LocalChargeCalculation)
            .where(mine)
            .order_by(LocalChargeCalculation.created_at.desc(), LocalChargeCalculation.id)
            .offset(offset)
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all()), total

    async def user_names(self, user_ids: Iterable[str | None]) -> dict[str, str]:
        """Full names by user id, for the "entered by" and "reviewed by" columns."""
        wanted: list[uuid.UUID] = []
        for value in {v for v in user_ids if v}:
            try:
                wanted.append(uuid.UUID(value))
            except ValueError:
                continue
        if not wanted:
            return {}
        rows = await self.session.execute(select(User.id, User.full_name).where(User.id.in_(wanted)))
        return {str(user_id): name for user_id, name in rows.all() if name}
