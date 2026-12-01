# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Opening request permissions: viewers read, editors raise and edit, managers decide."""

from app.core.permissions import Role, permission_registry


def register_openings_permissions() -> None:
    permission_registry.register_module_permissions(
        "openings",
        {
            "openings.read": Role.VIEWER,
            "openings.create": Role.EDITOR,
            "openings.update": Role.EDITOR,
            "openings.verify": Role.EDITOR,
            "openings.approve": Role.MANAGER,
            "openings.delete": Role.MANAGER,
            "openings.settings": Role.MANAGER,
        },
    )
