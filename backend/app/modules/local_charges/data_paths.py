# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the local_charges module (see app.core.data_paths)."""

from app.core.data_paths import DataPath, DataPaths, Duty, Entity, Sum

DATA_PATHS = DataPaths(
    why="data_paths.why.local_charges",
    roles=("estimator", "project_manager"),
    duties=(
        Duty("estimator", "data_paths.duty.local_charges.estimator"),
        Duty("project_manager", "data_paths.duty.local_charges.project_manager"),
    ),
    entities=(
        Entity(
            "LocalChargeRule",
            label="data_paths.entity.local_charge_rule",
            route="/local-charges",
            scope="global",
        ),
        Entity(
            "LocalChargeCalculation",
            label="data_paths.entity.local_charge_calculation",
            route="/local-charges",
            measure=Sum("total"),
        ),
    ),
    inputs=(
        DataPath(
            "oe_projects",
            "Project",
            via="LocalChargeCalculation.project_id",
            label="data_paths.entity.project",
            route="/projects",
        ),
    ),
)
