# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site notices module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.site_notices.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_site_notices",
    maturity="beta",
    version="0.1.0",
    display_name="Site Notices",
    description=(
        "Turn remarks from NCRs, inspection findings, punch items and supervision "
        "entries into a site instruction, notice of non-conformance, stop-work "
        "order or defect notice printed from a country preset (PDF and Word), "
        "issue it as a CDE document by transmittal, take the contractor reply "
        "with photo evidence and close each remark only after verification. "
        "Due dates feed the deadline sweep."
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_users", "oe_projects", "oe_documents"],
    optional_depends=["oe_ncr", "oe_inspections", "oe_punchlist", "oe_site_supervision", "oe_cde", "oe_transmittals"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
