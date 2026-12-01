# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""CDE module permission definitions."""

from app.core.permissions import Role, permission_registry


def register_cde_permissions() -> None:
    """Register permissions for the CDE module."""
    permission_registry.register_module_permissions(
        "cde",
        {
            "cde.create": Role.EDITOR,
            "cde.read": Role.VIEWER,
            "cde.update": Role.EDITOR,
            "cde.delete": Role.MANAGER,
            "cde.transition": Role.MANAGER,
            # Setting the project's document naming mask binds every upload.
            "cde.naming.manage": Role.MANAGER,
        },
    )
