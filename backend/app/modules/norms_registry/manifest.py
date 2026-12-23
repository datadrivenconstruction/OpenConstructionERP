# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Norms registry module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.norms_registry.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_norms_registry",
    maturity="beta",
    version="0.1.0",
    display_name="Building Codes & Norms Registry",
    description=(
        "Building codes and standards of every country down to the clause: full-text search, clause-number "
        "lookup, citations in each country's convention, project applicability and clause references from "
        "NCRs, inspections, instructions, requirements and compliance rules"
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_users", "oe_projects"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
