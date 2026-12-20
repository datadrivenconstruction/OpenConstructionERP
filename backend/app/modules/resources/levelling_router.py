# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Finite-capacity levelling routes: preview, saved scenarios, apply, undo.

Preview is read-only and open to ``resources.read``. Saving a scenario needs
``resources.update``. Apply and undo move schedule dates, so they need
``schedule.update`` and access to every project whose dates would change.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.dependencies import (
    CurrentUserId,
    RequirePermission,
    SessionDep,
    accessible_project_ids,
    get_current_user_payload,
    verify_project_access,
)
from app.modules.resources.levelling_schemas import (
    LevellingPreview,
    LevellingRequest,
    LevellingScenarioCreate,
    LevellingScenarioDetail,
    LevellingScenarioListResponse,
    LevellingScenarioSummary,
)
from app.modules.resources.levelling_service import LevellingError, LevellingParams, LevellingService

levelling_router = APIRouter(tags=["resources"])

UserPayload = Annotated[dict[str, Any], Depends(get_current_user_payload)]


def _params(body: LevellingRequest) -> LevellingParams:
    return LevellingParams(body.start, body.end, body.project_id, body.max_delay_days, tuple(body.project_priority))


def _has(payload: dict[str, Any], permission: str) -> bool:
    from app.core.permissions import permission_registry

    role = payload.get("role", "")
    return (
        role == "admin"
        or permission in payload.get("permissions", [])
        or permission_registry.role_has_permission(role, permission)
    )


async def _may_edit(session: Any, user_id: str, payload: dict[str, Any], projects: set[uuid.UUID]) -> bool:
    if not _has(payload, "schedule.update"):
        return False
    allowed = await accessible_project_ids(session, user_id)
    return allowed is None or projects <= allowed


def _visible_preview(data: dict[str, Any], allowed: set[uuid.UUID] | None) -> dict[str, Any]:
    """The preview without rows of projects the caller cannot reach; resource load stays whole."""
    if allowed is None:
        return data
    keep = {str(p) for p in allowed}

    def _ok(row: dict[str, Any]) -> bool:
        pid = row.get("project_id")
        return not pid or str(pid) in keep

    return {
        **data,
        "moves": [m for m in data.get("moves", []) if _ok(m)],
        "unresolved": [u for u in data.get("unresolved", []) if _ok(u)],
        "affected_project_ids": [p for p in data.get("affected_project_ids", []) if str(p) in keep],
        "projects": [p for p in data.get("projects", []) if str(p.get("id")) in keep],
    }


def _scoped_to(row: Any) -> uuid.UUID | None:
    pid = (row.params or {}).get("project_id")
    return uuid.UUID(str(pid)) if pid else None


async def _readable_scenario(svc: LevellingService, scenario_id: uuid.UUID, session: Any, user_id: str) -> Any:
    """A scenario pinned to one project is 404 for a caller outside that project."""
    try:
        row = await svc.get_scenario(scenario_id)
    except LevellingError as exc:
        _raise(exc)
    pid = _scoped_to(row)
    if pid is not None:
        try:
            await verify_project_access(pid, user_id, session)
        except HTTPException:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail={"code": "not_found", "message": "Scenario not found"}
            ) from None
    return row


def _raise(exc: LevellingError) -> None:
    raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)}) from exc


@levelling_router.post("/portfolio/leveling/preview", response_model=LevellingPreview)
async def levelling_preview(
    body: LevellingRequest,
    session: SessionDep,
    user_id: CurrentUserId,
    payload: UserPayload,
    _perm: None = Depends(RequirePermission("resources.read")),
) -> LevellingPreview:
    """Compute a levelled plan without moving anything."""
    if body.project_id is not None:
        await verify_project_access(body.project_id, user_id, session)
    data = await LevellingService(session).preview(_params(body))
    projects = {uuid.UUID(p) for p in data["affected_project_ids"]}
    data["can_apply"] = await _may_edit(session, user_id, payload, projects)
    return LevellingPreview.model_validate(_visible_preview(data, await accessible_project_ids(session, user_id)))


@levelling_router.get("/portfolio/leveling/scenarios", response_model=LevellingScenarioListResponse)
async def levelling_scenarios(
    session: SessionDep,
    user_id: CurrentUserId,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    _perm: None = Depends(RequirePermission("resources.read")),
) -> LevellingScenarioListResponse:
    rows, total = await LevellingService(session).list_scenarios(
        offset=offset, limit=limit, project_ids=await accessible_project_ids(session, user_id)
    )
    items = [LevellingScenarioSummary.model_validate(r) for r in rows]
    return LevellingScenarioListResponse(items=items, total=total, offset=offset, limit=limit)


@levelling_router.post("/portfolio/leveling/scenarios", response_model=LevellingScenarioDetail, status_code=201)
async def levelling_scenario_create(
    body: LevellingScenarioCreate,
    session: SessionDep,
    user_id: CurrentUserId,
    payload: UserPayload,
    _perm: None = Depends(RequirePermission("resources.update")),
) -> LevellingScenarioDetail:
    """Save the preview for these parameters under a name, to apply later."""
    if body.project_id is not None:
        await verify_project_access(body.project_id, user_id, session)
    svc = LevellingService(session)
    row = await svc.create_scenario(_params(body), body.name, user_id)
    return await _detail(svc, row, session, user_id, payload, stale=False)


async def _detail(
    svc: LevellingService, row: Any, session: Any, user_id: str, payload: dict[str, Any], *, stale: bool | None = None
) -> LevellingScenarioDetail:
    is_stale = await svc.is_stale(row) if stale is None else stale
    can = row.status in ("preview", "applied") and await _may_edit(
        session, user_id, payload, svc.affected_projects(row)
    )
    base = LevellingScenarioSummary.model_validate(row).model_dump()
    changes = row.changes or {}
    return LevellingScenarioDetail(
        **base,
        stale=is_stale,
        can_apply=can and not is_stale,
        preview=LevellingPreview.model_validate(
            _visible_preview(row.result or {}, await accessible_project_ids(session, user_id))
        ),
        changed_rows=len(changes.get("activities", [])) + len(changes.get("assignments", [])),
    )


@levelling_router.get("/portfolio/leveling/scenarios/{scenario_id}", response_model=LevellingScenarioDetail)
async def levelling_scenario_get(
    scenario_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    payload: UserPayload,
    _perm: None = Depends(RequirePermission("resources.read")),
) -> LevellingScenarioDetail:
    """The saved preview and whether the plan has changed since (``stale``)."""
    svc = LevellingService(session)
    row = await _readable_scenario(svc, scenario_id, session, user_id)
    return await _detail(svc, row, session, user_id, payload)


async def _guard_edit(svc: LevellingService, scenario_id: uuid.UUID, session: Any, user_id: str, payload: dict) -> None:
    row = await _readable_scenario(svc, scenario_id, session, user_id)
    if not await _may_edit(session, user_id, payload, svc.affected_projects(row)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "forbidden", "message": "You cannot edit the schedules of every affected project."},
        )


@levelling_router.post("/portfolio/leveling/scenarios/{scenario_id}/apply", response_model=LevellingScenarioDetail)
async def levelling_scenario_apply(
    scenario_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    payload: UserPayload,
    _perm: None = Depends(RequirePermission("schedule.update")),
) -> LevellingScenarioDetail:
    """Write the scenario's dates in one transaction. Refused with 409 ``stale`` when the plan changed."""
    svc = LevellingService(session)
    await _guard_edit(svc, scenario_id, session, user_id, payload)
    try:
        row = await svc.apply(scenario_id, user_id)
    except LevellingError as exc:
        _raise(exc)
    return await _detail(svc, row, session, user_id, payload, stale=False)


@levelling_router.post("/portfolio/leveling/scenarios/{scenario_id}/undo", response_model=LevellingScenarioDetail)
async def levelling_scenario_undo(
    scenario_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    payload: UserPayload,
    _perm: None = Depends(RequirePermission("schedule.update")),
) -> LevellingScenarioDetail:
    """Restore the dates an applied scenario replaced, unless they were edited since."""
    svc = LevellingService(session)
    await _guard_edit(svc, scenario_id, session, user_id, payload)
    try:
        row = await svc.undo(scenario_id, user_id)
    except LevellingError as exc:
        _raise(exc)
    return await _detail(svc, row, session, user_id, payload, stale=False)


@levelling_router.delete("/portfolio/leveling/scenarios/{scenario_id}", status_code=204)
async def levelling_scenario_delete(
    scenario_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    _perm: None = Depends(RequirePermission("resources.update")),
) -> Response:
    svc = LevellingService(session)
    row = await _readable_scenario(svc, scenario_id, session, user_id)
    allowed = await accessible_project_ids(session, user_id)
    if allowed is not None and not svc.affected_projects(row) <= allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "forbidden", "message": "You cannot edit the schedules of every affected project."},
        )
    try:
        await svc.delete_scenario(scenario_id)
    except LevellingError as exc:
        _raise(exc)
    return Response(status_code=204)
