# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Routes of the request workspace, included by the module router.

Endpoints:
    GET  /workspace/boq/{boq_id}/           - The bill as a tree with what is already requested
    GET  /workspace/boq/{boq_id}/targets/   - The requests that can still take lines of the bill
    GET  /workspace/boq/{boq_id}/budget/    - The budget of the bill by contract
    POST /workspace/boq/{boq_id}/requests/  - Create or extend requests from every draft, or none
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.dependencies import (
    CurrentUserId,
    CurrentUserPayload,
    RequirePermission,
    SessionDep,
    verify_project_access,
)
from app.modules.bid_management.legacy_adapter import LegacyRFQRoute
from app.modules.rfq_bidding.boq_resources import boq_project_id
from app.modules.rfq_bidding.workspace_schemas import (
    BudgetSplitResponse,
    RequestTargetListResponse,
    WorkspaceResponse,
    WorkspaceSave,
    WorkspaceSaveResponse,
)
from app.modules.rfq_bidding.workspace_service import RequestWorkspaceService

workspace_router = APIRouter(prefix="/workspace", route_class=LegacyRFQRoute)


async def _verify_boq_access(session: SessionDep, boq_id: uuid.UUID, user_id: str) -> None:
    project_id = await boq_project_id(session, boq_id)
    if project_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BOQ not found")
    await verify_project_access(project_id, user_id, session)


@workspace_router.get(
    "/boq/{boq_id}/",
    response_model=WorkspaceResponse,
    response_model_exclude_none=True,
    dependencies=[Depends(RequirePermission("rfq.read"))],
)
async def read_request_workspace(boq_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep) -> WorkspaceResponse:
    """The sections, lines and resources of a bill, with the requests that already ask for them."""
    await _verify_boq_access(session, boq_id, user_id)
    return await RequestWorkspaceService(session).read(boq_id)


@workspace_router.get(
    "/boq/{boq_id}/targets/",
    response_model=RequestTargetListResponse,
    dependencies=[Depends(RequirePermission("rfq.read")), Depends(RequirePermission("tendering.read"))],
)
async def list_request_targets(
    boq_id: uuid.UUID,
    user_id: CurrentUserId,
    session: SessionDep,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
) -> RequestTargetListResponse:
    """The RFQs and tender packages that can still take lines of this bill."""
    await _verify_boq_access(session, boq_id, user_id)
    items, total = await RequestWorkspaceService(session).targets(boq_id, offset=offset, limit=limit)
    return RequestTargetListResponse(items=items, total=total, offset=offset, limit=limit)


@workspace_router.get(
    "/boq/{boq_id}/budget/",
    response_model=BudgetSplitResponse,
    response_model_exclude_none=True,
    dependencies=[Depends(RequirePermission("rfq.read")), Depends(RequirePermission("tendering.read"))],
)
async def read_budget_split(boq_id: uuid.UUID, user_id: CurrentUserId, session: SessionDep) -> BudgetSplitResponse:
    """The budget of the bill by contract; the parts add up to its direct cost."""
    await _verify_boq_access(session, boq_id, user_id)
    return await RequestWorkspaceService(session).budget(boq_id)


@workspace_router.post(
    "/boq/{boq_id}/requests/",
    response_model=WorkspaceSaveResponse,
    status_code=201,
    dependencies=[Depends(RequirePermission("rfq.create"))],
)
async def save_request_workspace(
    boq_id: uuid.UUID,
    data: WorkspaceSave,
    user_id: CurrentUserId,
    payload: CurrentUserPayload,
    session: SessionDep,
) -> WorkspaceSaveResponse:
    """Create the drafts as RFQs and tender packages in one transaction, or add them to existing ones.

    409 ``requested_twice`` lists the quantities beyond the bill until the caller
    accepts them; 422 ``bill_changed`` names drafts over rows that are gone.
    """
    await _verify_boq_access(session, boq_id, user_id)
    if any(draft.kind == "tender_package" and draft.target_id is None for draft in data.drafts):
        await RequirePermission("tendering.create")(payload)
    if any(draft.kind == "tender_package" and draft.target_id is not None for draft in data.drafts):
        # An issued package takes the lines as a draft addendum.
        await RequirePermission("tendering.update")(payload)
        await RequirePermission("tendering.addendum.create")(payload)
    if any(draft.kind == "rfq" and draft.target_id is not None for draft in data.drafts):
        await RequirePermission("rfq.update")(payload)
    return await RequestWorkspaceService(session).save(boq_id, data, user_id)
