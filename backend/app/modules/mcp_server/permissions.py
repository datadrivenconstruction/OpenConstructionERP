# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""MCP server permission definitions.

The MCP permissions only gate the door. Every tool additionally needs the
permission of the REST endpoint it reads through, so connecting an agent never
reaches more than the same person could reach in the browser.
"""

from app.core.permissions import Role, permission_registry

USE = "mcp_server.use"
DRAFT = "mcp_server.draft"
REVIEW = "mcp_server.review"


def register_mcp_server_permissions() -> None:
    """Register permissions for the MCP server module."""
    permission_registry.register_module_permissions(
        "mcp_server",
        {
            USE: Role.VIEWER,
            DRAFT: Role.EDITOR,
            REVIEW: Role.EDITOR,
        },
    )
