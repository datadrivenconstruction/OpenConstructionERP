# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Protocol objects over the pure catalogues. Imports the ``mcp`` SDK, so it is
only imported on the first request to ``/mcp``."""

from __future__ import annotations

import json
import logging
from typing import Any

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.lowlevel.helper_types import ReadResourceContents

from app.modules.mcp_server.auth import allowed
from app.modules.mcp_server.content import (
    DOCS_URL,
    INSTRUCTIONS,
    PROMPTS,
    PROMPTS_BY_NAME,
    RESOURCES,
    RESOURCES_BY_URI,
    SERVER_TITLE,
)
from app.modules.mcp_server.gateway import Gateway, McpToolError, Principal
from app.modules.mcp_server.tools import TOOLS, TOOLS_BY_NAME, ToolSpec, run_tool

logger = logging.getLogger(__name__)

PRINCIPAL_KEY = "mcp_principal"
APP_KEY = "mcp_app"


def _to_tool(spec: ToolSpec) -> types.Tool:
    return types.Tool(
        name=spec.name,
        title=spec.title,
        description=spec.description,
        inputSchema=spec.input_schema,
        outputSchema=spec.output_schema or None,
        annotations=types.ToolAnnotations(
            title=spec.title,
            readOnlyHint=spec.read_only,
            destructiveHint=False,
            idempotentHint=spec.read_only,
            openWorldHint=False,
        ),
    )


def _caller(server: Server) -> tuple[Principal, Any]:
    request = server.request_context.request
    state = getattr(request, "scope", {}).get("state", {}) if request is not None else {}
    principal = state.get(PRINCIPAL_KEY)
    app = state.get(APP_KEY)
    if principal is None or app is None:
        raise McpToolError("mcp_server.auth_required")
    session = server.request_context.session
    params = getattr(session, "client_params", None)
    info = getattr(params, "clientInfo", None)
    if info is not None and not principal.client_name:
        principal.client_name = str(getattr(info, "name", "") or "")[:200]
    return principal, app


def _visible(principal: Principal) -> list[ToolSpec]:
    return [t for t in TOOLS if allowed(principal, t.permissions) is None]


def build_server(version: str) -> Server:
    """The low-level MCP server with every handler registered."""
    server: Server = Server(SERVER_TITLE, version=version, instructions=INSTRUCTIONS, website_url=DOCS_URL)

    @server.list_tools()
    async def _list_tools() -> list[types.Tool]:
        try:
            principal, _ = _caller(server)
        except McpToolError:
            return [_to_tool(t) for t in TOOLS]
        return [_to_tool(t) for t in _visible(principal)]

    @server.call_tool()
    async def _call_tool(name: str, arguments: dict[str, Any]) -> Any:
        principal, app = _caller(server)
        spec = TOOLS_BY_NAME.get(name)
        if spec is None:
            raise ValueError(McpToolError("mcp_server.tool_unknown", name=name).message(principal.locale))
        try:
            result = await run_tool(spec, Gateway(app, principal), arguments or {})
        except McpToolError as exc:
            raise ValueError(exc.message(principal.locale)) from exc
        text = json.dumps(result, ensure_ascii=False, separators=(",", ":"), default=str)
        return [types.TextContent(type="text", text=text)], result

    @server.list_resources()
    async def _list_resources() -> list[types.Resource]:
        return [
            types.Resource(uri=r.uri, name=r.name, title=r.title, description=r.description, mimeType=r.mime_type)
            for r in RESOURCES
        ]

    @server.read_resource()
    async def _read_resource(uri: Any) -> list[ReadResourceContents]:
        spec = RESOURCES_BY_URI.get(str(uri))
        if spec is None:
            raise ValueError(f"Unknown resource: {uri}")
        return [ReadResourceContents(content=spec.text, mime_type=spec.mime_type)]

    @server.list_prompts()
    async def _list_prompts() -> list[types.Prompt]:
        return [
            types.Prompt(
                name=p.name,
                title=p.title,
                description=p.description,
                arguments=[
                    types.PromptArgument(name=a.name, description=a.description, required=a.required)
                    for a in p.arguments
                ],
            )
            for p in PROMPTS
        ]

    @server.get_prompt()
    async def _get_prompt(name: str, arguments: dict[str, str] | None) -> types.GetPromptResult:
        spec = PROMPTS_BY_NAME.get(name)
        if spec is None:
            raise ValueError(f"Unknown prompt: {name}")
        missing = [a.name for a in spec.arguments if a.required and not (arguments or {}).get(a.name)]
        if missing:
            raise ValueError(f"Missing prompt argument(s): {', '.join(missing)}")
        return types.GetPromptResult(
            description=spec.description,
            messages=[
                types.PromptMessage(
                    role="user", content=types.TextContent(type="text", text=spec.render(arguments or {}))
                )
            ],
        )

    return server


__all__ = ["APP_KEY", "PRINCIPAL_KEY", "build_server"]
