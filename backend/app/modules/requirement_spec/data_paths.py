# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the requirement_spec module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths, Entity

DATA_PATHS = DataPaths(
    entities=(
        Entity("SourceProfile"),
        Entity("Article"),
        Entity("Release"),
        Entity("Verification"),
    ),
    reason=(
        "Joins projects and the requirements module only: the requirements themselves stay rows of "
        "oe_requirements_item and a target addresses design elements through a selector, so nothing "
        "else reads or writes these tables yet"
    ),
)
