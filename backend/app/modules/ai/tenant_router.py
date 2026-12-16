# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Instance-wide AI defaults: read, save, test (R16)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.dependencies import CurrentUserId, RequirePermission, SessionDep
from app.modules.ai import assistant_settings as assistant
from app.modules.ai import tenant_settings as ts

router = APIRouter(tags=["ai"])


class TenantSettingsUpdate(BaseModel):
    provider: str = Field(default="", max_length=40)
    model: str = Field(default="", max_length=120)
    api_key: str | None = Field(default=None, max_length=500, description="None keeps the stored key, '' clears it")
    azure_endpoint: str = Field(default="", max_length=300)
    azure_api_version: str = Field(default="", max_length=32)
    cost_cap_usd: float | None = Field(default=None, ge=0)


@router.get("/tenant-settings/", dependencies=[Depends(RequirePermission("ai.settings.read"))])
async def get_tenant_settings(session: SessionDep) -> dict[str, Any]:
    return ts.tenant_view(await ts.get_tenant_row(session))


@router.put("/tenant-settings/", dependencies=[Depends(RequirePermission("ai.tenant.update"))])
async def put_tenant_settings(
    body: TenantSettingsUpdate, user_id: CurrentUserId, session: SessionDep
) -> dict[str, Any]:
    err = ts.validate_tenant_input(body.provider, body.model, body.azure_endpoint)
    if err:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=err)
    row = await ts.save_tenant_settings(
        session,
        user_id=str(user_id),
        provider=body.provider,
        model=body.model,
        api_key=body.api_key,
        azure_endpoint=body.azure_endpoint,
        azure_api_version=body.azure_api_version,
        cost_cap_usd=body.cost_cap_usd,
    )
    return ts.tenant_view(row)


@router.post("/tenant-settings/test/", dependencies=[Depends(RequirePermission("ai.tenant.update"))])
async def test_tenant_settings(session: SessionDep) -> dict[str, Any]:
    """Test the saved instance default; the key never leaves the server."""
    resolved = ts._tenant_resolved(await ts.get_tenant_row(session))
    if resolved is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ai_not_configured")
    return await ts.test_connection(resolved)


@router.get("/effective/", dependencies=[Depends(RequirePermission("ai.settings.read"))])
async def effective_ai(user_id: CurrentUserId, session: SessionDep) -> dict[str, Any]:
    """Which provider this user will actually hit, and whether it is their own or the instance's."""
    try:
        r = await ts.resolve_for_user(session, str(user_id))
    except ts.AINotConfiguredError:
        return {"configured": False, "provider": None, "model": None, "source": None}
    return {"configured": True, "provider": r.provider, "model": r.model, "source": r.source}


# ── company behaviour of the document chat and the AI takeoff ──────────────


@router.get("/assistant-settings/", dependencies=[Depends(RequirePermission("ai.settings.read"))])
async def get_assistant_settings(session: SessionDep) -> dict[str, Any]:
    return assistant.view(await assistant.get_row(session))


@router.put("/assistant-settings/", dependencies=[Depends(RequirePermission("ai.tenant.update"))])
async def put_assistant_settings(body: dict[str, Any], user_id: CurrentUserId, session: SessionDep) -> dict[str, Any]:
    cfg = assistant.normalize(body)
    errors = assistant.validate(cfg)
    if errors:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"errors": errors})
    row = await assistant.save(session, cfg, user_id=str(user_id))
    return assistant.view(row)


@router.post("/assistant-settings/undo/", dependencies=[Depends(RequirePermission("ai.tenant.update"))])
async def undo_assistant_settings(user_id: CurrentUserId, session: SessionDep) -> dict[str, Any]:
    row = await assistant.undo(session, user_id=str(user_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="nothing_to_undo")
    return assistant.view(row)
