# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Module manifest for oe_uk_pack."""

from app.core.module_loader import ModuleManifest
from app.modules.uk_pack.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_uk_pack",
    maturity="stable",
    version="1.0.0",
    display_name="Regional Pack - United Kingdom",
    display_name_i18n={
        "de": "Regionalpaket - Vereinigtes Königreich",
        "ru": "Региональный пакет - Великобритания",
    },
    description=(
        "UK construction standards: JCT/NEC4 contract forms, NRM2 measurement rules, "
        "CIS tax deductions, Interim Valuations, VAT rates, and GBP."
    ),
    author="OpenConstructionERP Core Team",
    category="regional",
    depends=[],
    markets=["GB"],
    auto_install=False,
    enabled=True,
    data_paths=DATA_PATHS,
)
