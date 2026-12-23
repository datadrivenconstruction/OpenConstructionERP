# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.menu_studio.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_menu_studio",
    maturity="beta",
    version="1.0.0",
    display_name="Menu Studio",
    description=(
        "The company menu: which modules the sidebar shows, their order, local names and density, "
        "narrower views per job role, versions with rollback, and JSON import with a dry-run diff. "
        "It never switches a module on or off; modules outside the menu stay under More modules."
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_users"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
