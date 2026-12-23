# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issues register module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.issues.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_issues",
    maturity="beta",
    version="0.1.0",
    display_name="Issues Register",
    description="One register over every issue-like record (punch, NCR, RFI, clash, BCF, inspections, supervision remarks, issue tasks, defects, commissioning, neighbour complaints, markups, opening requests, site notices) with saved views, export and guest links",
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_users", "oe_projects", "oe_documents"],
    optional_depends=[
        "oe_punchlist",
        "oe_ncr",
        "oe_rfi",
        "oe_clash",
        "oe_bcf",
        "oe_inspections",
        "oe_site_supervision",
        "oe_tasks",
        "oe_defects_liability",
        "oe_commissioning",
        "oe_site_logistics",
        "oe_markups",
        "oe_openings",
        "oe_site_notices",
        "oe_notifications",
        "oe_teams",
    ],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
