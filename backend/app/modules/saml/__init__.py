# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SAML 2.0 single sign-on: service provider for any standards-compliant identity provider."""

from app.modules.saml.manifest import manifest

__all__ = ["manifest", "on_startup"]


async def on_startup() -> None:
    """Register permissions and rules; say plainly when the optional extra is missing."""
    import logging

    from app.modules.saml.permissions import register_saml_permissions
    from app.modules.saml.protocol import saml_available
    from app.modules.saml.validators import register_saml_rules

    register_saml_permissions()
    register_saml_rules()
    ok, reason = saml_available()
    if not ok:
        logging.getLogger(__name__).info("SAML sign-in is off: %s", reason)
