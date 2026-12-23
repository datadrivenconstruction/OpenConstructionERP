# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Validation Engine module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.validation.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_validation",
    maturity="stable",
    version="1.0.0",
    display_name="Validation Engine",
    description=("Data quality validation with configurable rule sets (DIN 276, GAEB, NRM, MasterFormat, BOQ quality)"),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_projects", "oe_boq"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
