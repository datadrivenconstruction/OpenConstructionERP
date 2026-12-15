# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""MCP server module: a Model Context Protocol door onto the platform.

Nothing from the ``mcp`` SDK is imported at startup. The SDK loads on the
first request to ``/mcp``, so an instance nobody connects an agent to pays no
memory for it.
"""

from typing import Any


async def on_startup() -> None:
    """Register the module's permissions."""
    from app.modules.mcp_server.permissions import register_mcp_server_permissions

    register_mcp_server_permissions()


def mount_app_routes(app: Any) -> None:
    """Attach ``/mcp`` and ``/.well-known/mcp.json`` to the application."""
    from app.modules.mcp_server.endpoint import mount

    mount(app)
