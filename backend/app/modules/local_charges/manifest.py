# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Local charges module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.local_charges.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_local_charges",
    maturity="beta",
    version="0.1.0",
    display_name="Local Charges",
    description=(
        "Municipal and regional levies, licence taxes and permit fees with their source, validity dates and "
        "review: flat, bracketed or fixed, calculated for a site and a date without guessing a missing rate"
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_projects", "oe_users"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
