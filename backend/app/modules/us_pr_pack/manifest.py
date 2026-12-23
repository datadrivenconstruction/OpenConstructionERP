# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Module manifest for oe_us_pr_pack."""

from app.core.module_loader import ModuleManifest
from app.modules.us_pr_pack.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_us_pr_pack",
    maturity="experimental",
    version="1.0.0",
    display_name="Regional Pack - Puerto Rico",
    display_name_i18n={
        "de": "Regionalpaket - Puerto Rico",
        "ru": "Региональный пакет - Пуэрто-Рико",
        "es": "Paquete regional - Puerto Rico",
    },
    description=(
        "Puerto Rico rules on top of the US pack: construction excise (arbitrios de construccion), municipal "
        "licence tax (patentes) and the sales and use tax (IVU) kept separate, with municipality rules, "
        "effective dates, exemptions and source ordinances; dated local labour, material, equipment, freight "
        "and subcontractor rates; and EPSG:32161 as the survey default."
    ),
    author="OpenConstructionERP Core Team",
    category="regional",
    depends=["oe_us_pack"],
    markets=["PR"],
    auto_install=False,
    enabled=True,
    data_paths=DATA_PATHS,
)
