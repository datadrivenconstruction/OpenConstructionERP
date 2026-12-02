# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Federation coordination workspace endpoints.

Mounted into the BIM Hub router. Reads need ``bim.read`` (viewer), anything that
changes a federation needs ``bim.update`` (editor); a clash run additionally
needs ``clash.create``. Project membership is checked like every other
federation route.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status

from app.dependencies import CurrentUserId, RequirePermission, SessionDep
from app.modules.bim_hub.federation_workspace import FederationWorkspaceService
from app.modules.bim_hub.federation_workspace_schemas import (
    FederationAlignmentResponse,
    FederationClashRunCreate,
    FederationContext,
    FederationMemberPatch,
    FederationSwitchRequest,
    FederationUpdatesResponse,
    FederationVersionCreate,
    FederationVersionDetail,
    FederationVersionListResponse,
    FederationVersionSummary,
)
from app.modules.bim_hub.schemas import FederationFullResponse, FederationModelResponse
from app.modules.bim_hub.service import BIMHubService

workspace_router = APIRouter(tags=["bim_hub"])


async def _guard(session: SessionDep, federation_id: uuid.UUID, user_id: str) -> FederationWorkspaceService:
    """404 unless the caller can access the federation's project; return the service."""
    from app.modules.bim_hub.router import _verify_project_access

    federation = await BIMHubService(session).get_federation(federation_id)
    await _verify_project_access(session, federation.project_id, user_id)
    return FederationWorkspaceService(session)


@workspace_router.patch(
    "/federations/{federation_id}/models/{model_id}",
    response_model=FederationModelResponse,
    dependencies=[Depends(RequirePermission("bim.update"))],
)
async def patch_federation_member(
    federation_id: uuid.UUID,
    model_id: uuid.UUID,
    payload: FederationMemberPatch,
    session: SessionDep,
    user_id: CurrentUserId,
) -> FederationModelResponse:
    """Change a member's discipline, colour, opacity, visibility, order or pin mode."""
    svc = await _guard(session, federation_id, user_id)
    member = await svc.update_member(federation_id, model_id, payload)
    return FederationModelResponse.model_validate(member)


@workspace_router.post(
    "/federations/{federation_id}/autolink-cde",
    dependencies=[Depends(RequirePermission("bim.update"))],
)
async def autolink_federation_cde(
    federation_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
) -> dict[str, int]:
    """Fill the CDE container and revision of members whose model file is filed in the CDE."""
    svc = await _guard(session, federation_id, user_id)
    return {"linked": await svc.autolink_cde(federation_id)}


@workspace_router.get(
    "/federations/{federation_id}/versions",
    response_model=FederationVersionListResponse,
    dependencies=[Depends(RequirePermission("bim.read"))],
)
async def list_federation_versions(
    federation_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
) -> FederationVersionListResponse:
    svc = await _guard(session, federation_id, user_id)
    versions = await svc.list_versions(federation_id)
    return FederationVersionListResponse(
        items=versions[offset : offset + limit], total=len(versions), offset=offset, limit=limit
    )


@workspace_router.post(
    "/federations/{federation_id}/versions",
    response_model=FederationVersionSummary,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("bim.update"))],
)
async def save_federation_version(
    federation_id: uuid.UUID,
    payload: FederationVersionCreate,
    session: SessionDep,
    user_id: CurrentUserId,
) -> FederationVersionSummary:
    """Freeze the current composition (model versions, look, pins) as the next version."""
    svc = await _guard(session, federation_id, user_id)
    row = await svc.save_version(federation_id, payload.label, payload.note, user_id)
    return svc._summary(row)


@workspace_router.get(
    "/federations/{federation_id}/versions/{version_number}",
    response_model=FederationVersionDetail,
    dependencies=[Depends(RequirePermission("bim.read"))],
)
async def get_federation_version(
    federation_id: uuid.UUID, version_number: int, session: SessionDep, user_id: CurrentUserId
) -> FederationVersionDetail:
    svc = await _guard(session, federation_id, user_id)
    return await svc.get_version(federation_id, version_number)


@workspace_router.post(
    "/federations/{federation_id}/versions/{version_number}/restore",
    response_model=FederationFullResponse,
    dependencies=[Depends(RequirePermission("bim.update"))],
)
async def restore_federation_version(
    federation_id: uuid.UUID, version_number: int, session: SessionDep, user_id: CurrentUserId
) -> FederationFullResponse:
    """Make a saved composition live again (recorded as a new version)."""
    svc = await _guard(session, federation_id, user_id)
    await svc.restore_version(federation_id, version_number, user_id)
    session.expire_all()
    return await BIMHubService(session).get_federation_full(federation_id)


@workspace_router.get(
    "/federations/{federation_id}/updates",
    response_model=FederationUpdatesResponse,
    dependencies=[Depends(RequirePermission("bim.read"))],
)
async def get_federation_updates(
    federation_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> FederationUpdatesResponse:
    """Members that have a newer ready model version or a newer published CDE revision."""
    svc = await _guard(session, federation_id, user_id)
    return await svc.compute_updates(federation_id)


@workspace_router.post(
    "/federations/{federation_id}/models/{model_id}/switch",
    response_model=FederationModelResponse,
    dependencies=[Depends(RequirePermission("bim.update"))],
)
async def switch_federation_member(
    federation_id: uuid.UUID,
    model_id: uuid.UUID,
    payload: FederationSwitchRequest,
    session: SessionDep,
    user_id: CurrentUserId,
) -> FederationModelResponse:
    """Switch a member to a newer model version; issues keep the version they recorded."""
    svc = await _guard(session, federation_id, user_id)
    member = await svc.switch_member(federation_id, model_id, payload.target_model_id, user_id)
    return FederationModelResponse.model_validate(member)


@workspace_router.get(
    "/federations/{federation_id}/context",
    response_model=FederationContext,
    dependencies=[Depends(RequirePermission("bim.read"))],
)
async def get_federation_context(
    federation_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> FederationContext:
    """The model versions currently loaded, as an issue records them."""
    svc = await _guard(session, federation_id, user_id)
    return await svc.get_context(federation_id)


@workspace_router.get(
    "/federations/{federation_id}/alignment",
    response_model=FederationAlignmentResponse,
    dependencies=[Depends(RequirePermission("bim.read"))],
)
async def get_federation_alignment(
    federation_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> FederationAlignmentResponse:
    """Check that member boxes share one origin and one unit scale."""
    svc = await _guard(session, federation_id, user_id)
    return await svc.alignment(federation_id)


@workspace_router.get(
    "/federations/{federation_id}/validation",
    dependencies=[Depends(RequirePermission("bim.read"))],
)
async def validate_federation(
    federation_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    stale_pin_days: int = 14,
) -> dict:
    """Coordination checks: empty federation, misaligned members, stale pins."""
    svc = await _guard(session, federation_id, user_id)
    report = await svc.validate(federation_id, max(stale_pin_days, 0))
    return {
        "federation_id": str(federation_id),
        "passed": all(r.passed for r in report.results),
        "findings": [
            {
                "rule_id": r.rule_id,
                "severity": str(r.severity),
                "message": r.message,
                "element_ref": r.element_ref,
                "details": r.details,
            }
            for r in report.results
            if not r.passed
        ],
    }


@workspace_router.post(
    "/federations/{federation_id}/clash-runs",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("clash.create"))],
)
async def create_federation_clash_run(
    federation_id: uuid.UUID,
    payload: FederationClashRunCreate,
    session: SessionDep,
    user_id: CurrentUserId,
) -> dict:
    """Run clash detection over the federation's visible, ready members."""
    from app.modules.clash.schemas import ClashRunResponse

    svc = await _guard(session, federation_id, user_id)
    run = await svc.run_clash(federation_id, payload, user_id)
    return ClashRunResponse.model_validate(run).model_dump(mode="json")


@workspace_router.get(
    "/federations/{federation_id}/clash-runs",
    dependencies=[Depends(RequirePermission("clash.read"))],
)
async def list_federation_clash_runs(
    federation_id: uuid.UUID,
    session: SessionDep,
    user_id: CurrentUserId,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=500, ge=1, le=500),
) -> dict:
    """Clash runs launched from this federation, newest first."""
    from app.modules.clash.schemas import ClashRunListItem

    svc = await _guard(session, federation_id, user_id)
    runs = await svc.list_clash_runs(federation_id)
    items = [ClashRunListItem.model_validate(r).model_dump(mode="json") for r in runs[offset : offset + limit]]
    return {"items": items, "total": len(runs), "offset": offset, "limit": limit}
