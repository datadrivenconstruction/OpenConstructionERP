# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the product_specs module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths, Duty, Entity

DATA_PATHS = DataPaths(
    why="data_paths.why.product_specs",
    roles=("estimator", "project_manager"),
    duties=(
        Duty("estimator", "data_paths.duty.product_specs.estimator"),
        Duty("project_manager", "data_paths.duty.product_specs.project_manager"),
    ),
    entities=(
        Entity("ProductSpec", label="data_paths.entity.product_spec", route="/product-specs"),
        Entity("ProductSpecCandidate", label="data_paths.entity.product_spec_candidate", route="/product-specs"),
    ),
)
