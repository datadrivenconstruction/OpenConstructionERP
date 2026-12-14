# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Requirement specification module manifest."""

from app.core.module_loader import ModuleManifest

manifest = ModuleManifest(
    name="oe_requirement_spec",
    version="0.1.0",
    display_name="Requirement specification",
    description=(
        "Turns requirements found in documents into the specification of an engineering article: source "
        "profiles and their processing state, articles, requirement targets that address design elements by "
        "element key or IFC class, immutable releases and verification records"
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_users", "oe_projects", "oe_requirements", "oe_engineering_brief"],
    auto_install=True,
    enabled=True,
)
