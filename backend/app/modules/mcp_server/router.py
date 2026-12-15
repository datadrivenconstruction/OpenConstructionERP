# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""REST surface of the MCP server module (mounted at /api/v1/mcp-server).

GET  /status                    - endpoint, auth schemes and tool list for the settings page
GET  /drafts                    - AI drafts of a project
POST /drafts/{draft_id}/accept  - create the suggested record as the reviewer
POST /drafts/{draft_id}/reject  - decline the suggestion
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.core.i18n import get_locale, t
from app.dependencies import (
    CurrentUserPayload,
    RequirePermission,
    SessionDep,
    accessible_project_ids,
    verify_project_access,
)
from app.modules.mcp_server import permissions as perms
from app.modules.mcp_server.auth import request_locale
from app.modules.mcp_server.content import PROMPTS, RESOURCES
from app.modules.mcp_server.endpoint import AUTH_SCHEMES, MCP_PATH, module_enabled, protocol_version
from app.modules.mcp_server.gateway import Gateway, McpToolError, Principal
from app.modules.mcp_server.schemas import DraftAccept, DraftListResponse, DraftResponse, ServerStatus, ToolInfo
from app.modules.mcp_server.service import DraftService
from app.modules.mcp_server.tools import tool_card
from app.modules.mcp_server.validators import McpValidationError

router = APIRouter()

_STATUS_BY_KEY = {
    "mcp_server.auth_required": status.HTTP_401_UNAUTHORIZED,
    "mcp_server.permission_denied": status.HTTP_403_FORBIDDEN,
    "mcp_server.not_found": status.HTTP_404_NOT_FOUND,
    "mcp_server.timeout": status.HTTP_504_GATEWAY_TIMEOUT,
    "mcp_server.upstream_error": status.HTTP_502_BAD_GATEWAY,
}


def _http_error(exc: McpToolError | McpValidationError, locale: str) -> HTTPException:
    message = McpToolError(exc.key, **exc.params).message(locale)
    code = _STATUS_BY_KEY.get(exc.key, status.HTTP_422_UNPROCESSABLE_CONTENT)
    return HTTPException(status_code=code, detail=message)


@router.get("/status", response_model=ServerStatus, dependencies=[Depends(RequirePermission(perms.USE))])
async def server_status(request: Request) -> ServerStatus:
    """What a person needs to connect an MCP client to this instance."""
    return ServerStatus(
        enabled=module_enabled(),
        endpoint=str(request.base_url).rstrip("/") + MCP_PATH,
        auth=AUTH_SCHEMES,
        protocol_version=protocol_version(),
        tools=[ToolInfo(**t) for t in tool_card()],
        resources=[r.uri for r in RESOURCES],
        prompts=[p.name for p in PROMPTS],
    )


@router.get("/drafts", response_model=DraftListResponse, dependencies=[Depends(RequirePermission(perms.USE))])
async def list_drafts(
    session: SessionDep,
    payload: CurrentUserPayload,
    project_id: uuid.UUID | None = Query(default=None),
    draft_status: str | None = Query(default=None, alias="status", pattern="^(pending|accepted|rejected)$"),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
) -> DraftListResponse:
    """Drafts of one project, or of every project the caller can open, newest first."""
    user_id = str(payload["sub"])
    scope: set[uuid.UUID] | None = None
    if project_id is not None:
        await verify_project_access(project_id, user_id, session)
    else:
        scope = await accessible_project_ids(session, user_id)
    rows, total = await DraftService(session).list(
        project_id, project_ids=scope, status=draft_status, offset=offset, limit=limit
    )
    return DraftListResponse(
        items=[DraftResponse.model_validate(r) for r in rows], total=total, offset=offset, limit=limit
    )


async def _load(session: SessionDep, draft_id: uuid.UUID, user_id: str):  # noqa: ANN202
    draft = await DraftService(session).get(draft_id)
    if draft is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=t("mcp.errors.draft_not_found", get_locale()))
    await verify_project_access(draft.project_id, user_id, session)
    return draft


@router.post(
    "/drafts/{draft_id}/accept",
    response_model=DraftResponse,
    dependencies=[Depends(RequirePermission(perms.REVIEW))],
)
async def accept_draft(
    draft_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    payload: CurrentUserPayload,
    body: DraftAccept | None = None,
) -> DraftResponse:
    """Create the suggested record with the reviewer's own permissions."""
    user_id = str(payload["sub"])
    draft = await _load(session, draft_id, user_id)
    bearer = request.headers.get("authorization", "").partition(" ")[2].strip()
    locale = request_locale(request)
    reviewer = Principal(user_id=user_id, role=str(payload.get("role", "")), bearer=bearer, locale=locale)
    try:
        draft = await DraftService(session).accept(
            draft, user_id, Gateway(request.app, reviewer), (body.payload if body else None)
        )
    except (McpToolError, McpValidationError) as exc:
        raise _http_error(exc, locale) from exc
    await session.commit()
    return DraftResponse.model_validate(draft)


@router.post(
    "/drafts/{draft_id}/reject",
    response_model=DraftResponse,
    dependencies=[Depends(RequirePermission(perms.REVIEW))],
)
async def reject_draft(
    draft_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    payload: CurrentUserPayload,
) -> DraftResponse:
    """Decline a suggestion; it stays listed as rejected."""
    user_id = str(payload["sub"])
    draft = await _load(session, draft_id, user_id)
    try:
        draft = await DraftService(session).reject(draft, user_id)
    except McpValidationError as exc:
        raise _http_error(exc, request_locale(request)) from exc
    await session.commit()
    return DraftResponse.model_validate(draft)
