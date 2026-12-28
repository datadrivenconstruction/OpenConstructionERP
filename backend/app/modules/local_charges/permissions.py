# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Local charges permission definitions."""

from app.core.permissions import Role, permission_registry


def register_local_charges_permissions() -> None:
    """Viewers read and calculate; editors enter rules and save calculations; managers review and withdraw."""
    permission_registry.register_module_permissions(
        "local_charges",
        {
            "local_charges.read": Role.VIEWER,
            "local_charges.write": Role.EDITOR,
            "local_charges.review": Role.MANAGER,
        },
    )
