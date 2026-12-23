# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document tables module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.document_tables.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_document_tables",
    maturity="beta",
    version="1.0.0",
    display_name="Document Tables",
    description=(
        "Extract schedules and tables from documents or model quantities to Excel, take the edited "
        "workbook back as a new schedule version after a row and cell diff, and map rows into a BOQ"
    ),
    author="OpenConstructionERP",
    category="extension",
    depends=["oe_projects", "oe_users", "oe_documents"],
    # Storing, linking and pushing are read fail-soft or through lazy imports.
    optional_depends=[
        "oe_file_versions",
        "oe_file_references",
        "oe_takeoff",
        "oe_bim_hub",
        "oe_boq",
        "oe_requirements",
        "oe_procurement",
    ],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
