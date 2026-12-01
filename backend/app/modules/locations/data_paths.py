# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the locations module (see app.core.data_paths)."""

from app.core.data_paths import DataPath, DataPaths, Entity

DATA_PATHS = DataPaths(
    why="data_paths.why.locations",
    entities=(Entity("ProjectLocation", label="data_paths.entity.project_location"),),
    inputs=(
        DataPath(
            "oe_bim_hub", "ProjectLocation", via="ProjectLocation.bim_storey", label="data_paths.entity.bim_storey"
        ),
        DataPath(
            "oe_schedule_advanced",
            "ProjectLocation",
            via="ProjectLocation.takt_location_id",
            label="data_paths.entity.takt_location",
        ),
    ),
)
