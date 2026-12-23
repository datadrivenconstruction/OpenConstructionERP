# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project skills module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.project_skills.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_project_skills",
    maturity="beta",
    version="0.1.0",
    display_name="Project Skills",
    description=(
        "The rules of a project for people and AI: naming, status codes, sheet sets, approval stages, "
        "document control procedures and house style, versioned and seeded per country. Every agent reads "
        "them, and the document controller agent checks CDE uploads against them"
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_projects", "oe_ai_agents", "oe_cde"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
