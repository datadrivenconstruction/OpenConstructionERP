# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Product specs module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.product_specs.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_product_specs",
    maturity="beta",
    version="0.1.0",
    display_name="Product Specs",
    description=(
        "Placeholder products that BOQ positions are priced against before a product is chosen, "
        "equivalent catalogue candidates checked parameter by parameter, human approval with "
        "history, and the cost still exposed on unconfirmed products"
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_projects", "oe_boq", "oe_supplier_catalogs", "oe_allowances", "oe_estimate_basis", "oe_submittals"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
