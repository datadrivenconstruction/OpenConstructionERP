# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the site_notices module (see app.core.data_paths)."""

from app.core.data_paths import DataPath, DataPaths, Duty, Entity

DATA_PATHS = DataPaths(
    why="data_paths.why.site_notices",
    roles=("inspector", "site_manager", "contractor"),
    duties=(
        Duty("inspector", "data_paths.duty.site_notices.inspector"),
        Duty("site_manager", "data_paths.duty.site_notices.site_manager"),
        Duty("contractor", "data_paths.duty.site_notices.contractor"),
    ),
    entities=(Entity("SiteNotice", label="data_paths.entity.site_notice", route="/site-notices"),),
    inputs=(
        DataPath(
            "oe_projects",
            "Project",
            via="SiteNotice.project_id",
            label="data_paths.entity.project",
            route="/projects",
        ),
    ),
    outputs=(),
)
