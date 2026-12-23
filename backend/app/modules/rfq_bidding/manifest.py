# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""RFQ Bidding module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.rfq_bidding.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_rfq_bidding",
    maturity="beta",
    version="0.1.0",
    display_name="Supplier RFQ",
    description="Requests for quotation to suppliers for materials and services, quote evaluation and award to a purchase order",
    author="OpenConstructionERP Core Team",
    category="enterprise",
    depends=["oe_users", "oe_projects", "oe_contacts", "oe_procurement", "oe_bid_management"],
    auto_install=False,
    enabled=True,
    data_paths=DATA_PATHS,
)
