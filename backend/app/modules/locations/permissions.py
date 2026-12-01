# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project locations permission definitions."""

from app.core.permissions import Role, permission_registry


def register_locations_permissions() -> None:
    """Register permissions for the locations module."""
    permission_registry.register_module_permissions(
        "locations",
        {
            "locations.read": Role.VIEWER,
            "locations.create": Role.EDITOR,
            "locations.update": Role.EDITOR,
            "locations.import": Role.EDITOR,
            "locations.delete": Role.MANAGER,
            "locations.settings": Role.MANAGER,
        },
    )
