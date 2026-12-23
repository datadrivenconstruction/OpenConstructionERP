# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Agent rules module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.agent_rules.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_agent_rules",
    maturity="beta",
    version="0.1.0",
    display_name="Agent Rules",
    description=(
        "Build your own project agents without code: pick a trigger (an event, a schedule or a button), "
        "set conditions on BOQ lines, RFIs, budget lines, submittals or change orders, and choose what to "
        "propose. Every action is a proposal you preview, apply and roll back; rules run with your own "
        "permissions, are versioned and can be dry-run on the last 30 days"
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_users", "oe_projects", "oe_erp_chat"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
