# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Users & Authentication module.

Provides user registration, JWT auth, API keys, and RBAC.
"""


async def on_startup() -> None:
    """Module startup hook - register permissions."""
    from app.modules.users.permissions import register_user_permissions

    register_user_permissions()

    from app.config import get_settings
    from app.modules.users.sso_enforce import count_enabled_saml_idps, enforced_domains, warn_if_misconfigured

    settings = get_settings()
    saml_idps = await count_enabled_saml_idps() if enforced_domains(settings) else 0
    warn_if_misconfigured(settings, saml_idps=saml_idps)
