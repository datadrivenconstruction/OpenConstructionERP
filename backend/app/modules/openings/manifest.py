# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Openings module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.openings.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_openings",
    maturity="beta",
    version="0.1.0",
    display_name="Openings and Penetrations",
    description="Inter-discipline opening and penetration requests from clashes, BCF topics and sheet markups, with review, register and site verification",
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_users", "oe_projects"],
    optional_depends=[
        "oe_clash",
        "oe_bcf",
        "oe_bim_hub",
        "oe_documents",
        "oe_inspections",
        "oe_punchlist",
        "oe_markups",
    ],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
