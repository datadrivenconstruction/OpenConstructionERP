# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Norms registry permission definitions.

Reading norms and citing them is open to viewers; editing the registry and
project applicability needs an editor; installing shared presets, deleting
documents and accepting an import split (which turns a machine-proposed split
into norms) are manager actions.
"""

from app.core.permissions import Role, permission_registry


def register_norms_registry_permissions() -> None:
    """Register permissions for the norms registry."""
    permission_registry.register_module_permissions(
        "norms_registry",
        {
            "norms_registry.read": Role.VIEWER,
            "norms_registry.create": Role.EDITOR,
            "norms_registry.update": Role.EDITOR,
            "norms_registry.link": Role.EDITOR,
            "norms_registry.import": Role.EDITOR,
            "norms_registry.approve_import": Role.MANAGER,
            "norms_registry.manage": Role.MANAGER,
            "norms_registry.delete": Role.MANAGER,
        },
    )
