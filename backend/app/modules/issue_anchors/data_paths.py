# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the issue_anchors module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths

DATA_PATHS = DataPaths(
    why="data_paths.why.issue_anchors",
    reason=(
        "Owns no table: anchors are stored on the records of rfi, ncr, punchlist, inspections, tasks "
        "and bcf; reads documents, markups, bim_hub, file_versions and drawing_compare"
    ),
)
