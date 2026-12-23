# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Module manifest for oe_india_pack."""

from app.core.module_loader import ModuleManifest
from app.modules.india_pack.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_india_pack",
    maturity="experimental",
    version="1.0.0",
    display_name="Regional Pack - India",
    display_name_i18n={
        "de": "Regionalpaket - Indien",
        "ru": "Региональный пакет - Индия",
    },
    description=(
        "Indian construction standards: IS codes, CPWD/MES rate references, "
        "multi-rate GST (28/18/12/5/0%), INR, and Indian contract forms."
    ),
    author="OpenConstructionERP Core Team",
    category="regional",
    depends=[],
    markets=["IN"],
    auto_install=False,
    enabled=True,
    data_paths=DATA_PATHS,
)
