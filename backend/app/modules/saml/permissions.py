# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SAML permissions. Identity provider configuration is admin-only, like SCIM."""

from app.core.permissions import Role, permission_registry


def register_saml_permissions() -> None:
    """Register permissions for the saml module."""
    permission_registry.register_module_permissions(
        "saml",
        {
            "saml.idp.read": Role.ADMIN,
            "saml.idp.write": Role.ADMIN,
        },
    )
