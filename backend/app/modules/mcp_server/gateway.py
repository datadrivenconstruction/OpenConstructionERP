# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""In-process gateway from MCP tools to the platform's own REST endpoints.

Every tool reads and writes through the same REST route a browser uses, in the
same process, with the caller's own credential. That is the whole permission
story: project access, folder grants, role checks and tenant scoping are the
route's, not a second copy kept here, so an agent can never reach more than its
user can.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.validation.messages import translate

logger = logging.getLogger(__name__)

#: Seconds one REST call may take before the tool gives up.
CALL_TIMEOUT_SECONDS = 20.0

#: Peer address the in-process client reports. Deliberately not loopback, so no
#: desktop-only path that trusts 127.0.0.1 ever treats a tool call as local.
_INTERNAL_CLIENT = ("192.0.2.10", 0)


class McpToolError(Exception):
    """A tool failed in a way the caller should read. ``key`` is ``mcp_server.*``."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params

    def message(self, locale: str = "en") -> str:
        """The user-facing sentence for ``locale``."""
        return translate(self.key, locale, **self.params)


@dataclass
class Principal:
    """Who is calling: the user, their role, an API key's scopes, and the bearer to forward."""

    user_id: str
    role: str
    bearer: str
    scopes: list[str] | None = None
    locale: str = "en"
    client_name: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:300]
    detail = body.get("detail") if isinstance(body, dict) else body
    if isinstance(detail, list):
        parts = []
        for item in detail[:5]:
            if isinstance(item, dict):
                loc = ".".join(str(p) for p in item.get("loc", [])[1:])
                parts.append(f"{loc}: {item.get('msg', '')}".strip(": "))
        return "; ".join(parts)[:300]
    return str(detail)[:300]


class Gateway:
    """Calls REST routes of ``app`` in-process as ``principal``."""

    def __init__(self, app: Any, principal: Principal, *, timeout: float = CALL_TIMEOUT_SECONDS) -> None:
        self.app = app
        self.principal = principal
        self.timeout = timeout

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
    ) -> Any:
        """Call a route and return its JSON, or raise :class:`McpToolError`."""
        clean = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        headers = {
            "Authorization": f"Bearer {self.principal.bearer}",
            "Accept-Language": self.principal.locale,
            "X-OE-Client": "mcp",
        }
        transport = httpx.ASGITransport(app=self.app, client=_INTERNAL_CLIENT)
        try:
            async with httpx.AsyncClient(transport=transport, base_url="http://mcp.internal") as client:
                response = await asyncio.wait_for(
                    client.request(method, path, params=clean, json=json, headers=headers),
                    timeout=self.timeout,
                )
        except TimeoutError as exc:
            raise McpToolError("mcp_server.timeout", seconds=int(self.timeout)) from exc
        return self._unwrap(response)

    async def get(self, path: str, **params: Any) -> Any:
        """GET ``path`` with query ``params``."""
        return await self.request("GET", path, params=params)

    async def post(self, path: str, body: Any) -> Any:
        """POST ``body`` as JSON to ``path``."""
        return await self.request("POST", path, json=body)

    @staticmethod
    def _unwrap(response: httpx.Response) -> Any:
        code = response.status_code
        if code < 400:
            if not response.content:
                return None
            return response.json()
        if code == 401:
            raise McpToolError("mcp_server.auth_required")
        if code == 403:
            raise McpToolError("mcp_server.permission_denied", detail=_detail(response))
        if code == 404:
            raise McpToolError("mcp_server.not_found")
        if code in (400, 409, 422):
            raise McpToolError("mcp_server.invalid_input", detail=_detail(response))
        logger.warning("MCP gateway call failed with %s: %s", code, _detail(response))
        raise McpToolError("mcp_server.upstream_error", status=code)
