# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Scope list endpoints: what the takeoff must cover, who does it, and what is still open."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.takeoff.models import TakeoffScopeItem
from app.modules.takeoff.schemas import ScopeBoqOption, ScopeItemCreate, ScopeItemUpdate, ScopeListResponse
from app.modules.takeoff.scope_service import ScopeService

router = APIRouter(tags=["takeoff-scope"])


def _service(session: SessionDep) -> ScopeService:
    return ScopeService(session)


async def _item(service: ScopeService, item_id: uuid.UUID, user_id: str) -> TakeoffScopeItem:
    item = await service.get(item_id)
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "scope_item_not_found", "message": "Scope item not found."},
        )
    await verify_project_access(item.project_id, user_id, service.session)
    return item


@router.get("/scope/", response_model=ScopeListResponse, dependencies=[Depends(RequirePermission("takeoff.read"))])
async def scope_list(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    service: ScopeService = Depends(_service),
) -> dict[str, Any]:
    """The scope list of a project with state, quantity, progress and findings."""
    await verify_project_access(project_id, str(user_id), session)
    return await service.view(project_id)


@router.get(
    "/scope/boq-lines/",
    response_model=list[ScopeBoqOption],
    dependencies=[Depends(RequirePermission("takeoff.read")), Depends(RequirePermission("boq.read"))],
)
async def scope_boq_lines(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    q: str = Query("", max_length=200),
    service: ScopeService = Depends(_service),
) -> list[dict[str, Any]]:
    """BOQ lines of the project by code or wording, for the line of a scope item."""
    await verify_project_access(project_id, str(user_id), session)
    return await service.search_lines(project_id, q)


@router.post(
    "/scope/",
    response_model=ScopeListResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("takeoff.create"))],
)
async def create_scope_item(
    body: ScopeItemCreate,
    user_id: CurrentUserId,
    session: SessionDep,
    service: ScopeService = Depends(_service),
) -> dict[str, Any]:
    """Add an item; answers with the whole list, because progress and findings change with it."""
    await verify_project_access(body.project_id, str(user_id), session)
    await service.create(body, str(user_id))
    return await service.view(body.project_id)


@router.patch(
    "/scope/{item_id}/",
    response_model=ScopeListResponse,
    dependencies=[Depends(RequirePermission("takeoff.update"))],
)
async def update_scope_item(
    item_id: uuid.UUID,
    body: ScopeItemUpdate,
    user_id: CurrentUserId,
    service: ScopeService = Depends(_service),
) -> dict[str, Any]:
    """Change an item; answers with the whole list."""
    item = await _item(service, item_id, str(user_id))
    await service.update(item, body)
    return await service.view(item.project_id)


@router.delete(
    "/scope/{item_id}/",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(RequirePermission("takeoff.delete"))],
)
async def delete_scope_item(
    item_id: uuid.UUID,
    user_id: CurrentUserId,
    service: ScopeService = Depends(_service),
) -> None:
    """Take an item off the list; its measurements stay."""
    await service.delete(await _item(service, item_id, str(user_id)))


@router.post(
    "/scope/copy-exclusions/",
    dependencies=[Depends(RequirePermission("takeoff.read")), Depends(RequirePermission("estimate_basis.write"))],
)
async def copy_scope_exclusions(
    user_id: CurrentUserId,
    session: SessionDep,
    project_id: uuid.UUID = Query(...),
    service: ScopeService = Depends(_service),
) -> dict[str, int]:
    """Copy the excluded items to the exclusions of the newest basis of estimate, each one once."""
    await verify_project_access(project_id, str(user_id), session)
    return await service.copy_exclusions(project_id)
