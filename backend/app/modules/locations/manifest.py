# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Locations module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.locations.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_locations",
    maturity="beta",
    version="1.0.0",
    display_name="Project Locations",
    description=(
        "Shared project location tree (site, building, level, zone, room, grid area) with codes, "
        "sheet outlines and model mapping, used by NCRs, punch items, RFIs, inspections, as-built "
        "records, photos and zone progress."
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_projects"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
