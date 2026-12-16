# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio permission definitions.

Everyone reads the company menu and keeps a personal one ("My menu"); only an
admin publishes, restores or imports the company menu, because it changes what
every colleague sees.
"""

from app.core.permissions import Role, permission_registry


def register_menu_studio_permissions() -> None:
    """Register permissions for the menu_studio module."""
    permission_registry.register_module_permissions(
        "menu_studio",
        {
            "menu_studio.read": Role.VIEWER,
            "menu_studio.personal": Role.VIEWER,
            "menu_studio.publish": Role.ADMIN,
        },
    )
