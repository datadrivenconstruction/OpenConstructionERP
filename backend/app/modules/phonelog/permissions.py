# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Phonelog permission definitions.

Every write route also checks project access, which only says the caller is on
the project. These permissions add the role: a viewer reads, an editor writes.
"""

from app.core.permissions import Role, permission_registry


def register_phonelog_permissions() -> None:
    """Register permissions for the Phonelog module."""
    permission_registry.register_module_permissions(
        "phonelog",
        {
            "phonelog.read": Role.VIEWER,
            "phonelog.create": Role.EDITOR,
            "phonelog.update": Role.EDITOR,
            "phonelog.delete": Role.EDITOR,
        },
    )
