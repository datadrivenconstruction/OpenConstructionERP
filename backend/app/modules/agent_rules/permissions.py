# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Agent rule permissions."""

from app.core.permissions import Role, permission_registry


def register_agent_rules_permissions() -> None:
    """Reading rules and run history is a view; building and running a rule is an editor's job."""
    permission_registry.register_module_permissions(
        "agent_rules",
        {
            "agent_rules.read": Role.VIEWER,
            "agent_rules.manage": Role.EDITOR,
        },
    )
