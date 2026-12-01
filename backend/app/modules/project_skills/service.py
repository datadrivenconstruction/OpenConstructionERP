# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project skills service: store, version, seed and serve the rules of a project.

Every edit bumps ``version`` and appends a snapshot row, so a draft made by
the document controller can name the exact rule version it applied. Reads
are open to every project member; the router gates writes.

Events (after commit):
    project_skills.skill.created   {project_id, skill_id, key, version}
    project_skills.skill.updated   {project_id, skill_id, key, version}
    project_skills.skill.deleted   {project_id, skill_id, key}
    project_skills.preset.seeded   {project_id, preset, created, updated}
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.modules.project_skills import logic
from app.modules.project_skills.models import ProjectSkill, ProjectSkillVersion
from app.modules.project_skills.repository import ProjectSkillRepository
from app.modules.project_skills.schemas import SkillCreate, SkillUpdate

_SNAPSHOT_FIELDS = ("key", "kind", "title", "rule", "instructions", "examples", "tags", "priority", "is_active")


def skill_to_dict(row: ProjectSkill) -> dict[str, Any]:
    """A skill as the plain dict the pure logic, tools and passages use."""
    return {
        "id": str(row.id),
        "key": row.key,
        "kind": row.kind,
        "title": row.title,
        "rule": dict(row.rule or {}),
        "instructions": row.instructions or "",
        "examples": list(row.examples or []),
        "tags": list(row.tags or []),
        "priority": row.priority,
        "is_active": row.is_active,
        "version": row.version,
        "source": row.source,
        "status": (row.rule or {}).get("_status") if isinstance(row.rule, dict) else None,
    }


def _snapshot(row: ProjectSkill) -> dict[str, Any]:
    return {f: getattr(row, f) for f in _SNAPSHOT_FIELDS}


class ProjectSkillService:
    """Stateless operations over one session."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ProjectSkillRepository(session)

    # ── Reads ───────────────────────────────────────────────────────────────

    async def list_skills(self, project_id: uuid.UUID, *, active_only: bool = False) -> list[ProjectSkill]:
        return await self.repo.list_for_project(project_id, active_only=active_only)

    async def get(self, skill_id: uuid.UUID) -> ProjectSkill:
        row = await self.repo.get(skill_id)
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project skill not found")
        return row

    async def versions(self, skill_id: uuid.UUID) -> list[ProjectSkillVersion]:
        return await self.repo.versions(skill_id)

    async def entries(self, project_id: uuid.UUID) -> list[dict[str, Any]]:
        """Active skills as dicts, highest priority first."""
        return [skill_to_dict(r) for r in await self.repo.list_for_project(project_id, active_only=True)]

    async def skill_of_kind(self, project_id: uuid.UUID, kind: str) -> dict[str, Any] | None:
        for entry in await self.entries(project_id):
            if entry["kind"] == kind:
                return entry
        return None

    async def context(self, project_id: uuid.UUID, *, query: str, budget_tokens: int) -> str:
        return logic.render_context(await self.entries(project_id), query, budget_tokens)

    # ── Writes ──────────────────────────────────────────────────────────────

    async def _record_version(self, row: ProjectSkill, user_id: uuid.UUID | None, note: str) -> None:
        await self.repo.add(
            ProjectSkillVersion(
                skill_id=row.id,
                project_id=row.project_id,
                version=row.version,
                snapshot=_snapshot(row),
                changed_by=user_id,
                change_note=note[:500],
            )
        )

    async def create(self, data: SkillCreate, user_id: uuid.UUID | None, *, source: str = "custom") -> ProjectSkill:
        if await self.repo.get_by_key(data.project_id, data.key) is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A skill with this key already exists")
        row = ProjectSkill(
            project_id=data.project_id,
            key=data.key,
            kind=data.kind,
            title=data.title,
            rule=data.rule,
            instructions=data.instructions,
            examples=[e.model_dump() for e in data.examples],
            tags=list(data.tags),
            priority=data.priority,
            is_active=data.is_active,
            version=1,
            source=source,
            updated_by=user_id,
        )
        await self.repo.add(row)
        await self._record_version(row, user_id, "created")
        publish_after_commit(
            self.session,
            "project_skills.skill.created",
            {"project_id": str(row.project_id), "skill_id": str(row.id), "key": row.key, "version": 1},
            source_module="project_skills",
        )
        return row

    async def update(self, row: ProjectSkill, data: SkillUpdate, user_id: uuid.UUID | None) -> ProjectSkill:
        fields = data.model_dump(exclude_unset=True, exclude={"change_note"})
        if "examples" in fields and data.examples is not None:
            fields["examples"] = [e.model_dump() for e in data.examples]
        changed = {k: v for k, v in fields.items() if getattr(row, k) != v}
        if not changed:
            return row
        for k, v in changed.items():
            setattr(row, k, v)
        row.version = (row.version or 1) + 1
        row.updated_by = user_id
        await self.session.flush()
        await self._record_version(row, user_id, data.change_note or ", ".join(sorted(changed)))
        publish_after_commit(
            self.session,
            "project_skills.skill.updated",
            {"project_id": str(row.project_id), "skill_id": str(row.id), "key": row.key, "version": row.version},
            source_module="project_skills",
        )
        return row

    async def delete(self, row: ProjectSkill) -> None:
        payload = {"project_id": str(row.project_id), "skill_id": str(row.id), "key": row.key}
        await self.repo.delete(row)
        publish_after_commit(self.session, "project_skills.skill.deleted", payload, source_module="project_skills")

    async def seed(
        self, project_id: uuid.UUID, preset: str | None, user_id: uuid.UUID | None, *, overwrite: bool = False
    ) -> dict[str, Any]:
        """Copy a preset's skills into the project; existing keys are kept unless ``overwrite``."""
        if not preset:
            from app.modules.projects.models import Project

            project = await self.session.get(Project, project_id)
            preset = logic.preset_for_country(getattr(project, "country_code", None))
        try:
            templates = logic.preset_skills(preset)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        created: list[str] = []
        updated: list[str] = []
        skipped: list[str] = []
        for tpl in templates:
            rule = {**tpl.get("rule", {}), "_reference": tpl.get("reference", ""), "_status": tpl.get("status", "")}
            existing = await self.repo.get_by_key(project_id, tpl["key"])
            if existing is not None and not overwrite:
                skipped.append(tpl["key"])
                continue
            if existing is not None:
                await self.update(
                    existing,
                    SkillUpdate(
                        title=tpl["title"],
                        rule=rule,
                        instructions=tpl.get("instructions", ""),
                        examples=tpl.get("examples", []),
                        priority=int(tpl.get("priority", 50)),
                        change_note=f"reseeded from preset {preset}",
                    ),
                    user_id,
                )
                existing.source = preset
                updated.append(tpl["key"])
                continue
            await self.create(
                SkillCreate(
                    project_id=project_id,
                    key=tpl["key"],
                    kind=tpl.get("kind", "custom"),
                    title=tpl["title"],
                    rule=rule,
                    instructions=tpl.get("instructions", ""),
                    examples=tpl.get("examples", []),
                    priority=int(tpl.get("priority", 50)),
                ),
                user_id,
                source=preset,
            )
            created.append(tpl["key"])
        publish_after_commit(
            self.session,
            "project_skills.preset.seeded",
            {"project_id": str(project_id), "preset": preset, "created": created, "updated": updated},
            source_module="project_skills",
        )
        return {"preset": preset, "created": created, "updated": updated, "skipped": skipped}


class SkillsSourceImpl:
    """The project skills module as the core hook's one skills source."""

    async def context(self, session: Any, project_id: uuid.UUID, *, query: str, budget_tokens: int) -> str:
        return await ProjectSkillService(session).context(project_id, query=query, budget_tokens=budget_tokens)

    async def entries(self, session: Any, project_id: uuid.UUID) -> list[dict[str, Any]]:
        return await ProjectSkillService(session).entries(project_id)


__all__ = ["ProjectSkillService", "SkillsSourceImpl", "skill_to_dict"]
