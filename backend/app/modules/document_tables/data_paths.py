# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the document_tables module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths, Entity

DATA_PATHS = DataPaths(
    why="data_paths.why.document_tables",
    entities=(
        Entity("DocumentTableSet", label="data_paths.entity.document_table_set"),
        Entity("TableMappingTemplate", label="data_paths.entity.table_mapping_template"),
    ),
    reason=(
        "No foreign key joins its tables to another module's tables; reads code of documents, takeoff, "
        "bim_hub, file_versions, file_references, boq, requirements, procurement"
    ),
)
