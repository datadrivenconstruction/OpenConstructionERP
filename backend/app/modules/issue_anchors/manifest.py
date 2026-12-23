# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue anchors module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.issue_anchors.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_issue_anchors",
    maturity="experimental",
    version="1.0.0",
    display_name="Issue Locations",
    description=(
        "Pins RFIs, NCRs, punch items, inspections, tasks and BCF topics to a sheet point or model "
        "elements, raises them from markups or a model selection, and overlays them on sheets and models"
    ),
    author="OpenConstructionERP",
    category="business",
    depends=["oe_projects", "oe_users", "oe_documents"],
    # Every anchored record type is read and created fail-soft.
    optional_depends=[
        "oe_rfi",
        "oe_ncr",
        "oe_punchlist",
        "oe_inspections",
        "oe_tasks",
        "oe_bcf",
        "oe_markups",
        "oe_bim_hub",
        "oe_file_versions",
        "oe_drawing_compare",
    ],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
