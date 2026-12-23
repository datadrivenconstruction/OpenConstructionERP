# OpenConstructionERP - DataDrivenConstruction (DDC)
# DDC-CWICR-OE-2026
"""Progress module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.progress.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_progress",
    maturity="beta",
    version="1.0.0",
    display_name="Progress Tracking",
    description=(
        "Site-execution progress measurement: percent-complete per BOQ position, "
        "per-period deltas, cumulative rollup, S-curve generation, parent rollup "
        "from children, geo-tagged field entries, progress by zone on plan and in 3D."
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_projects", "oe_boq", "oe_locations"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
