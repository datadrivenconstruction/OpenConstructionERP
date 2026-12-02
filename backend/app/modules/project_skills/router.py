# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project skills API (mounted at ``/api/v1/project-skills``).

* ``GET    /?project_id=``            - the project's rules (viewer).
* ``POST   /``                        - add a rule (editor).
* ``GET    /presets``                 - country presets to seed from.
* ``POST   /seed``                    - copy a preset into the project (editor).
* ``GET    /context?project_id=&q=``  - the block an agent receives, for preview.
* ``GET    /validation?project_id=``  - the ``project_skills`` rule set.
* ``POST   /try``                     - test an unsaved rule against a sample.
* ``GET    /{id}`` / ``PATCH`` / ``DELETE`` - one rule; every edit is a new version.
* ``GET    /{id}/versions``           - version history.
* ``POST   /{id}/try``                - test a saved rule against a sample.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.project_skills import skill_provider_names, skills_budget
from app.core.validation.engine import validation_engine
from app.dependencies import CurrentUserPayload, RequirePermission, SessionDep, verify_project_access
from app.modules.project_skills import logic
from app.modules.project_skills.schemas import (
    SeedRequest,
    SeedResponse,
    SkillCreate,
    SkillListResponse,
    SkillOut,
    SkillUpdate,
    SkillVersionListResponse,
    SkillVersionOut,
    TrySkillRequest,
)
from app.modules.project_skills.service import ProjectSkillService, skill_to_dict
from app.modules.project_skills.validators import PROJECT_SKILLS_RULE_SET

router = APIRouter(tags=["project_skills"])


def _user(payload: dict) -> uuid.UUID:
    try:
        return uuid.UUID(str(payload.get("sub")))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user") from exc


async def _skill_in_reach(skill_id: uuid.UUID, payload: dict, session: Any) -> Any:
    service = ProjectSkillService(session)
    row = await service.get(skill_id)
    await verify_project_access(row.project_id, str(_user(payload)), session)
    return row


@router.get("/", response_model=SkillListResponse, dependencies=[Depends(RequirePermission("project_skills.read"))])
async def list_skills(
    payload: CurrentUserPayload,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    include_inactive: bool = Query(default=True),
) -> SkillListResponse:
    """Every rule of the project, highest priority first, and the live rule providers installed."""
    await verify_project_access(project_id, str(_user(payload)), session)
    rows = await ProjectSkillService(session).list_skills(project_id, active_only=not include_inactive)
    return SkillListResponse(
        items=[SkillOut.model_validate(r) for r in rows], total=len(rows), providers=skill_provider_names()
    )


@router.post(
    "/",
    response_model=SkillOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("project_skills.write"))],
)
async def create_skill(body: SkillCreate, payload: CurrentUserPayload, session: SessionDep) -> SkillOut:
    """Add a rule to the project."""
    user_id = _user(payload)
    await verify_project_access(body.project_id, str(user_id), session)
    row = await ProjectSkillService(session).create(body, user_id)
    return SkillOut.model_validate(row)


@router.get("/presets", dependencies=[Depends(RequirePermission("project_skills.read"))])
async def list_presets() -> dict[str, Any]:
    """Country presets a project can seed its rules from."""
    return {
        "items": [
            {**p, "skills": [{"key": s["key"], "title": s["title"]} for s in logic.preset_skills(p["key"])]}
            for p in logic.preset_names()
        ]
    }


@router.post("/seed", response_model=SeedResponse, dependencies=[Depends(RequirePermission("project_skills.write"))])
async def seed_skills(body: SeedRequest, payload: CurrentUserPayload, session: SessionDep) -> SeedResponse:
    """Copy a preset's rules into the project (the project's country picks the preset when none is given)."""
    user_id = _user(payload)
    await verify_project_access(body.project_id, str(user_id), session)
    result = await ProjectSkillService(session).seed(body.project_id, body.preset, user_id, overwrite=body.overwrite)
    return SeedResponse(**result)


@router.get("/context", dependencies=[Depends(RequirePermission("project_skills.read"))])
async def preview_context(
    payload: CurrentUserPayload,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    q: str = Query(default="", max_length=2000),
    max_total_tokens: int = Query(default=8_000, ge=500, le=200_000),
) -> dict[str, Any]:
    """The rules block an agent with this token cap receives for question ``q``."""
    await verify_project_access(project_id, str(_user(payload)), session)
    budget = skills_budget(max_total_tokens)
    text = await ProjectSkillService(session).context(project_id, query=q, budget_tokens=budget)
    from app.core.project_skills import estimate_tokens

    return {"budget_tokens": budget, "estimated_tokens": estimate_tokens(text), "context": text}


@router.get("/validation", dependencies=[Depends(RequirePermission("project_skills.read"))])
async def validate_skills(
    payload: CurrentUserPayload,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    locale: str = Query(default="en", max_length=12),
) -> dict[str, Any]:
    """Run the ``project_skills`` rule set over the project's active rules."""
    await verify_project_access(project_id, str(_user(payload)), session)
    skills = await ProjectSkillService(session).entries(project_id)
    report = await validation_engine.validate(
        data={"skills": skills},
        rule_sets=[PROJECT_SKILLS_RULE_SET],
        target_type="project_skills",
        target_id=str(project_id),
        project_id=str(project_id),
        metadata={"locale": locale},
    )
    return {
        "checked": len(skills),
        "findings": [
            {"rule_id": r.rule_id, "severity": str(r.severity), "message": r.message, "skill": r.element_ref}
            for r in report.results
            if not r.passed and not r.is_engine_error
        ],
    }


@router.post("/try", dependencies=[Depends(RequirePermission("project_skills.read"))])
async def try_unsaved(body: TrySkillRequest) -> dict[str, Any]:
    """Test an unsaved rule (the editor's current form) against a sample."""
    if not body.skill:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="skill is required")
    return logic.try_skill(body.skill, body.sample, state=body.state)


@router.get("/{skill_id}", response_model=SkillOut, dependencies=[Depends(RequirePermission("project_skills.read"))])
async def get_skill(skill_id: uuid.UUID, payload: CurrentUserPayload, session: SessionDep) -> SkillOut:
    return SkillOut.model_validate(await _skill_in_reach(skill_id, payload, session))


@router.patch("/{skill_id}", response_model=SkillOut, dependencies=[Depends(RequirePermission("project_skills.write"))])
async def update_skill(
    skill_id: uuid.UUID, body: SkillUpdate, payload: CurrentUserPayload, session: SessionDep
) -> SkillOut:
    """Edit a rule; a real change bumps its version and keeps a snapshot."""
    row = await _skill_in_reach(skill_id, payload, session)
    row = await ProjectSkillService(session).update(row, body, _user(payload))
    return SkillOut.model_validate(row)


@router.delete(
    "/{skill_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(RequirePermission("project_skills.write"))],
)
async def delete_skill(skill_id: uuid.UUID, payload: CurrentUserPayload, session: SessionDep) -> None:
    row = await _skill_in_reach(skill_id, payload, session)
    await ProjectSkillService(session).delete(row)


@router.get(
    "/{skill_id}/versions",
    response_model=SkillVersionListResponse,
    dependencies=[Depends(RequirePermission("project_skills.read"))],
)
async def skill_versions(
    skill_id: uuid.UUID,
    payload: CurrentUserPayload,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
) -> SkillVersionListResponse:
    await _skill_in_reach(skill_id, payload, session)
    versions = await ProjectSkillService(session).versions(skill_id)
    return SkillVersionListResponse(
        items=[SkillVersionOut.model_validate(v) for v in versions[offset : offset + limit]],
        total=len(versions),
        offset=offset,
        limit=limit,
    )


@router.post("/{skill_id}/try", dependencies=[Depends(RequirePermission("project_skills.read"))])
async def try_saved(
    skill_id: uuid.UUID, body: TrySkillRequest, payload: CurrentUserPayload, session: SessionDep
) -> dict[str, Any]:
    """Test a saved rule against a sample value."""
    row = await _skill_in_reach(skill_id, payload, session)
    return logic.try_skill(skill_to_dict(row), body.sample, state=body.state)
