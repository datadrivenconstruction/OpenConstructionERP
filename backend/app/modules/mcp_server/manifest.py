# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""MCP server module manifest."""

from app.core.module_loader import ModuleManifest

manifest = ModuleManifest(
    name="oe_mcp_server",
    version="1.0.0",
    display_name="MCP Server",
    description=(
        "Model Context Protocol endpoint at /mcp so AI agents can read projects, bills of quantities, "
        "cost data, schedules, documents, validation results, change orders and invoices with the "
        "caller's own permissions, and leave draft suggestions that a person accepts or rejects"
    ),
    author="OpenConstructionERP Core Team",
    category="integration",
    depends=["oe_users", "oe_projects"],
    auto_install=True,
    enabled=True,
)
