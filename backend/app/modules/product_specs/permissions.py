# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Product specs permission definitions."""

from app.core.permissions import Role, permission_registry


def register_product_specs_permissions() -> None:
    """Viewers read; editors create specs and propose candidates; managers approve."""
    permission_registry.register_module_permissions(
        "product_specs",
        {
            "product_specs.read": Role.VIEWER,
            "product_specs.write": Role.EDITOR,
            "product_specs.approve": Role.MANAGER,
        },
    )
