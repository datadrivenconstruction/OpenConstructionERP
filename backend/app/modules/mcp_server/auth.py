# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Who is calling the MCP endpoint, and what they may do.

Accepted credentials, in the order they are tried:
    * ``Authorization: Bearer <access token>`` - a normal sign-in token.
    * ``Authorization: Bearer oe_...`` - a personal API key. Most MCP clients
      can only set an Authorization header, so the key is accepted there too.
    * ``X-API-Key: oe_...`` - the platform's existing API key header.

An API key is exchanged for a short-lived access token of its owner that never
leaves the process; it is what the in-process REST calls carry. The key's own
scope list still narrows every tool (see :func:`allowed`), because the REST
routes behind the tools only know about bearer tokens.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from fastapi import HTTPException
from starlette.requests import Request

from app.modules.mcp_server.gateway import McpToolError, Principal

logger = logging.getLogger(__name__)

API_KEY_PREFIX = "oe_"


def request_locale(request: Request) -> str:
    """Primary language of ``Accept-Language`` (``en`` when absent)."""
    raw = request.headers.get("accept-language", "") or "en"
    return raw.split(",")[0].split(";")[0].strip().split("-")[0].lower() or "en"


async def _from_api_key(key: str, locale: str) -> Principal:
    from app.config import get_settings
    from app.dependencies import resolve_api_key_principal
    from app.modules.users.service import create_access_token

    shim = Request({"type": "http", "headers": [(b"x-api-key", key.encode())]})
    principal = await resolve_api_key_principal(shim)
    token = create_access_token(principal.user, get_settings(), extra_claims={"via": "mcp_api_key"})
    return Principal(
        user_id=str(principal.user.id),
        role=str(getattr(principal.user, "role", "") or ""),
        bearer=token,
        scopes=list(principal.scopes),
        locale=locale,
    )


async def _from_access_token(token: str, locale: str) -> Principal:
    from app.config import get_settings
    from app.dependencies import decode_access_token, verify_user_exists_and_active

    payload = decode_access_token(token, get_settings())
    user = await verify_user_exists_and_active(
        payload["sub"],
        issued_at=payload.get("iat"),
        session_id=payload.get("sid"),
    )
    return Principal(
        user_id=str(user.id),
        role=str(getattr(user, "role", "") or ""),
        bearer=token,
        scopes=None,
        locale=locale,
    )


async def resolve_principal(request: Request) -> Principal:
    """Authenticate the request or raise ``McpToolError('mcp_server.auth_required')``."""
    locale = request_locale(request)
    auth = request.headers.get("authorization", "")
    scheme, _, value = auth.partition(" ")
    value = value.strip()
    try:
        if scheme.lower() == "bearer" and value:
            if value.startswith(API_KEY_PREFIX):
                return await _from_api_key(value, locale)
            return await _from_access_token(value, locale)
        header_key = request.headers.get("x-api-key", "").strip()
        if header_key:
            return await _from_api_key(header_key, locale)
    except HTTPException as exc:
        logger.debug("MCP authentication refused: %s", exc.detail)
        raise McpToolError("mcp_server.auth_required") from exc
    raise McpToolError("mcp_server.auth_required")


def allowed(principal: Principal, permissions: Sequence[str]) -> str | None:
    """Return the first permission ``principal`` lacks, or ``None`` when all are held.

    Same decision as ``RequirePermissionOrApiKey``: an API key's declared scopes
    narrow first (also for admins), then admin passes, then the live
    role -> permission registry decides.
    """
    from app.core.permissions import permission_registry
    from app.dependencies import key_scopes_allow

    for permission in permissions:
        if principal.scopes is not None and not key_scopes_allow(principal.scopes, permission):
            return permission
        if principal.role == "admin":
            continue
        if not permission_registry.role_has_permission(principal.role, permission):
            return permission
    return None
