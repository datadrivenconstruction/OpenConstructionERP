# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""SAML single sign-on module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.saml.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_saml",
    maturity="beta",
    version="1.0.0",
    display_name="SAML Single Sign-On",
    description=(
        "SAML 2.0 service provider for any standards-compliant identity provider: SP and IdP-initiated "
        "sign-in, per-IdP metadata, attribute and group-to-role mapping, just-in-time accounts and single "
        "logout. Needs the optional extra openconstructionerp[saml]; without it the module reports itself off."
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_users"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
