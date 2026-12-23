# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bill of Quantities module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.boq.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_boq",
    maturity="stable",
    version="0.1.0",
    display_name="Bill of Quantities",
    description="Core BOQ editor with hierarchical structure, positions, and cost calculations",
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_projects", "oe_measurement", "oe_price_breakdown"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
