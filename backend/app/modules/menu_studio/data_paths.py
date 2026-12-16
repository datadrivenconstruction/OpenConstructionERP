# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the menu_studio module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths, Duty, Entity

DATA_PATHS = DataPaths(
    why="data_paths.why.menu_studio",
    roles=("project_manager",),
    duties=(Duty("project_manager", "data_paths.duty.menu_studio.project_manager"),),
    entities=(Entity("MenuVersion", label="data_paths.entity.menu_version"),),
)
