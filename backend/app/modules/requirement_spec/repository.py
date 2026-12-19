# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Queries of the requirement specification module. Every read is scoped to a project."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.engineering_brief.models import SpecificationIssue
from app.modules.requirement_spec.models import Article, Release, SourceProfile, SourceState, Target, Verification
from app.modules.requirements.models import Requirement, RequirementSet


class RequirementSpecRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, row: Any) -> Any:
        self.session.add(row)
        await self.session.flush()
        return row

    async def delete(self, row: Any) -> None:
        await self.session.delete(row)
        await self.session.flush()

    async def one(self, model: type, project_id: uuid.UUID, row_id: uuid.UUID) -> Any:
        stmt = select(model).where(model.project_id == project_id, model.id == row_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def listing(self, model: type, project_id: uuid.UUID, *order: Any) -> list[Any]:
        stmt = select(model).where(model.project_id == project_id).order_by(*order)
        return list((await self.session.execute(stmt)).scalars())

    async def profile_by_code(self, project_id: uuid.UUID, code: str) -> SourceProfile | None:
        stmt = select(SourceProfile).where(SourceProfile.project_id == project_id, SourceProfile.code == code)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def source(self, profile_id: uuid.UUID, source_ref: str) -> SourceState | None:
        stmt = select(SourceState).where(SourceState.profile_id == profile_id, SourceState.source_ref == source_ref)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def article_by_code(self, project_id: uuid.UUID, code: str) -> Article | None:
        stmt = select(Article).where(Article.project_id == project_id, Article.code == code)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def targets(self, article_id: uuid.UUID) -> list[Target]:
        stmt = select(Target).where(Target.article_id == article_id).order_by(Target.created_at, Target.id)
        return list((await self.session.execute(stmt)).scalars())

    async def project_targets(self, project_id: uuid.UUID) -> list[Target]:
        stmt = select(Target).where(Target.project_id == project_id).order_by(Target.created_at, Target.id)
        return list((await self.session.execute(stmt)).scalars())

    async def releases(self, article_id: uuid.UUID) -> list[Release]:
        stmt = select(Release).where(Release.article_id == article_id).order_by(Release.version_no.desc())
        return list((await self.session.execute(stmt)).scalars())

    async def verifications(self, article_id: uuid.UUID) -> list[Verification]:
        stmt = select(Verification).where(Verification.article_id == article_id).order_by(Verification.verified_at)
        return list((await self.session.execute(stmt)).scalars())

    async def requirements(self, project_id: uuid.UUID, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Requirement]:
        """The requirements of this project among ``ids``: a requirement of another project is simply absent."""
        wanted = set(ids)
        if not wanted:
            return {}
        stmt = (
            select(Requirement)
            .join(RequirementSet, RequirementSet.id == Requirement.requirement_set_id)
            .where(RequirementSet.project_id == project_id, Requirement.id.in_(wanted))
        )
        return {r.id: r for r in (await self.session.execute(stmt)).scalars()}

    async def source_requirements(self, project_id: uuid.UUID) -> list[Requirement]:
        """The requirements of the sets this project's sources were read into."""
        sets = select(SourceState.requirement_set_id).where(
            SourceState.project_id == project_id, SourceState.requirement_set_id.is_not(None)
        )
        stmt = (
            select(Requirement)
            .join(RequirementSet, RequirementSet.id == Requirement.requirement_set_id)
            .where(RequirementSet.project_id == project_id, Requirement.requirement_set_id.in_(sets))
        )
        return list((await self.session.execute(stmt)).scalars())

    async def requirement_targets(self, project_id: uuid.UUID, requirement_id: uuid.UUID) -> list[Target]:
        stmt = select(Target).where(Target.project_id == project_id, Target.requirement_id == requirement_id)
        return list((await self.session.execute(stmt)).scalars())

    async def requirement_set(self, project_id: uuid.UUID, set_id: uuid.UUID) -> RequirementSet | None:
        stmt = select(RequirementSet).where(RequirementSet.project_id == project_id, RequirementSet.id == set_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def set_requirements(self, set_id: uuid.UUID) -> list[Requirement]:
        stmt = select(Requirement).where(Requirement.requirement_set_id == set_id)
        return list((await self.session.execute(stmt)).scalars())

    async def default_set(self, project_id: uuid.UUID, name: str) -> RequirementSet | None:
        stmt = (
            select(RequirementSet)
            .where(RequirementSet.project_id == project_id, RequirementSet.name == name)
            .order_by(RequirementSet.created_at)
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def latest_brief_issue(self, project_id: uuid.UUID) -> SpecificationIssue | None:
        stmt = (
            select(SpecificationIssue)
            .where(SpecificationIssue.project_id == project_id)
            .order_by(SpecificationIssue.version_no.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()
