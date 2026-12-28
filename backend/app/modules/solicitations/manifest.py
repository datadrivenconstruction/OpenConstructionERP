# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitations module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.solicitations.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_solicitations",
    maturity="beta",
    version="0.1.0",
    display_name="Solicitations and Pursuit Bonds",
    description=(
        "One record per bid invitation before any project exists, with bid bonds registered on the pursuit "
        "and company-wide surety capacity that counts bonds on bids still awaiting the owner's decision"
    ),
    author="OpenConstructionERP Core Team",
    category="business",
    depends=["oe_users", "oe_guarantees", "oe_projects", "oe_boq", "oe_win_loss"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
