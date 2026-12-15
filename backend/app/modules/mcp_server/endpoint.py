# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""``/mcp`` (Streamable HTTP) and ``/.well-known/mcp.json`` (server card).

The transport runs stateless with JSON responses: every POST is answered on its
own, nothing is kept between requests, and there is no background stream to
hold memory. The SDK and its session manager start on the first request.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from app.modules.mcp_server import permissions as perms
from app.modules.mcp_server.auth import allowed, request_locale, resolve_principal
from app.modules.mcp_server.content import DOCS_URL, PROMPTS, RESOURCES, SERVER_NAME, SERVER_TITLE
from app.modules.mcp_server.gateway import McpToolError
from app.modules.mcp_server.tools import tool_card

logger = logging.getLogger(__name__)

MODULE_NAME = "oe_mcp_server"
MCP_PATH = "/mcp"
CARD_PATH = "/.well-known/mcp.json"
AUTH_SCHEMES = ["bearer-access-token", "bearer-api-key", "x-api-key"]


def module_enabled() -> bool:
    """Whether an administrator has the module switched on."""
    from app.core.module_loader import module_loader

    return module_loader.is_enabled(MODULE_NAME)


def app_version() -> str:
    """Running platform version."""
    from app.config import get_settings

    return str(get_settings().app_version)


def protocol_version() -> str:
    """Newest MCP protocol revision the installed SDK speaks."""
    try:
        from mcp.types import LATEST_PROTOCOL_VERSION
    except ImportError:
        return ""
    return str(LATEST_PROTOCOL_VERSION)


def server_card(base_url: str) -> dict[str, Any]:
    """Machine-readable description of this server for discovery."""
    endpoint = base_url.rstrip("/") + MCP_PATH
    return {
        "name": SERVER_NAME,
        "title": SERVER_TITLE,
        "description": (
            "Construction estimating and project data: projects, bills of quantities, cost database, "
            "schedules, documents, validation, change orders, invoices. Read tools plus draft-only writes "
            "that a person confirms."
        ),
        "version": app_version(),
        "protocolVersion": protocol_version(),
        "endpoint": endpoint,
        "transport": {"type": "streamable-http", "url": endpoint},
        "authentication": {
            "required": True,
            "schemes": AUTH_SCHEMES,
            "instructions": (
                "Create a personal API key in the app (Settings > API keys) and send it as "
                "'Authorization: Bearer oe_...'. Every tool runs with that user's permissions."
            ),
        },
        "capabilities": {"tools": True, "resources": True, "prompts": True},
        "tools": tool_card(),
        "resources": [r.uri for r in RESOURCES],
        "prompts": [p.name for p in PROMPTS],
        "documentation": DOCS_URL,
    }


def _error(status: int, message: str, **headers: str) -> JSONResponse:
    # JSON-RPC shaped so MCP clients show the message instead of a parse error.
    body = {"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": message}}
    return JSONResponse(body, status_code=status, headers=headers or None)


class McpEndpoint:
    """ASGI app behind ``/mcp``: gate, authenticate, then hand to the SDK."""

    def __init__(self) -> None:
        self._manager: Any = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._lock: asyncio.Lock | None = None
        self._lock_loop: asyncio.AbstractEventLoop | None = None

    async def _ensure_manager(self) -> Any:
        loop = asyncio.get_running_loop()
        if self._manager is not None and self._loop is loop and self._task is not None and not self._task.done():
            return self._manager
        if self._lock is None or self._lock_loop is not loop:
            self._lock, self._lock_loop = asyncio.Lock(), loop
        async with self._lock:
            if self._manager is not None and self._loop is loop and self._task is not None and not self._task.done():
                return self._manager
            from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

            from app.modules.mcp_server.server import build_server

            manager = StreamableHTTPSessionManager(app=build_server(app_version()), json_response=True, stateless=True)
            ready = asyncio.Event()

            async def _run() -> None:
                async with manager.run():
                    ready.set()
                    await asyncio.Event().wait()

            self._task = loop.create_task(_run(), name="mcp-session-manager")
            await ready.wait()
            self._manager, self._loop = manager, loop
            logger.info("MCP server started at %s", MCP_PATH)
            return manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        if not module_enabled():
            await _error(404, "Not Found")(scope, receive, send)
            return
        request = Request(scope, receive)
        try:
            principal = await resolve_principal(request)
        except McpToolError as exc:
            message = exc.message(request_locale(request))
            realm = 'Bearer realm="OpenConstructionERP", error="invalid_token"'
            await _error(401, message, **{"WWW-Authenticate": realm})(scope, receive, send)
            return
        missing = allowed(principal, (perms.USE,))
        if missing is not None:
            message = McpToolError("mcp_server.permission_denied", detail=missing).message(principal.locale)
            await _error(403, message)(scope, receive, send)
            return
        from app.modules.mcp_server.server import APP_KEY, PRINCIPAL_KEY

        state = scope.setdefault("state", {})
        state[PRINCIPAL_KEY] = principal
        state[APP_KEY] = scope.get("app")
        try:
            manager = await self._ensure_manager()
        except ImportError:
            logger.warning("MCP request refused: the 'mcp' package is not installed")
            message = McpToolError("mcp_server.sdk_missing").message(principal.locale)
            await _error(503, message)(scope, receive, send)
            return
        await manager.handle_request(scope, receive, send)


async def well_known(request: Request) -> JSONResponse:
    """``GET /.well-known/mcp.json``."""
    if not module_enabled():
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    return JSONResponse(server_card(str(request.base_url)), headers={"Cache-Control": "public, max-age=300"})


_ENDPOINT = McpEndpoint()


def mount(app: Any) -> None:
    """Insert the routes ahead of the SPA fallback. Idempotent."""
    paths = {getattr(r, "path", None) for r in app.router.routes}
    routes = []
    if MCP_PATH not in paths:
        routes.append(Route(MCP_PATH, endpoint=_ENDPOINT, methods=["GET", "POST", "DELETE"], include_in_schema=False))
        routes.append(
            Route(MCP_PATH + "/", endpoint=_ENDPOINT, methods=["GET", "POST", "DELETE"], include_in_schema=False)
        )
    if CARD_PATH not in paths:
        routes.append(Route(CARD_PATH, endpoint=well_known, methods=["GET"], include_in_schema=False))
    for route in reversed(routes):
        app.router.routes.insert(0, route)
