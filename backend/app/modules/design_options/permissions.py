# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Design Options permission definitions.

Every write route also checks project access, which only says the caller is on
the project. These permissions add the role: a viewer reads, an editor writes.
"""

from app.core.permissions import Role, permission_registry


def register_design_options_permissions() -> None:
    """Register permissions for the Design Options module."""
    permission_registry.register_module_permissions(
        "design_options",
        {
            "design_options.read": Role.VIEWER,
            "design_options.create": Role.EDITOR,
            "design_options.update": Role.EDITOR,
            "design_options.delete": Role.EDITOR,
        },
    )
