# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signed file link permissions.

* ``file_links.read`` - see which links exist for a file (VIEWER).
* ``file_links.create`` - mint a link through a module that owns the file (EDITOR).
* ``file_links.revoke`` - kill every link of a file at once (MANAGER).
"""

from app.core.permissions import Role, permission_registry


def register_file_links_permissions() -> None:
    """Register permissions for the file_links module."""
    permission_registry.register_module_permissions(
        "file_links",
        {
            "file_links.read": Role.VIEWER,
            "file_links.create": Role.EDITOR,
            "file_links.revoke": Role.MANAGER,
        },
    )
