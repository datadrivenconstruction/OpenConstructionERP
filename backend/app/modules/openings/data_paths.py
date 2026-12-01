# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the openings module (see app.core.data_paths)."""

from app.core.data_paths import DataPath, DataPaths, Entity, Where

DATA_PATHS = DataPaths(
    why="data_paths.why.openings",
    roles=("engineer", "architect", "site_manager", "inspector"),
    entities=(
        Entity("OpeningRequest", label="data_paths.entity.opening_request", route="/openings"),
        Entity(
            "OpeningRequest",
            label="data_paths.entity.approved_opening",
            route="/openings",
            where=(Where("status", "in", ("approved", "approved_with_changes", "built", "verified")),),
        ),
    ),
    inputs=(
        DataPath(
            "oe_clash",
            "OpeningRequest",
            via="OpeningRequest.clash_issue_id",
            label="data_paths.entity.clash_issue",
            route="/clash",
            importance="high",
            breaks="data_paths.breaks.opening_without_clash",
        ),
        DataPath(
            "oe_bim_hub",
            "OpeningRequest",
            via="OpeningRequest.host_element_id",
            label="data_paths.entity.bim_element",
            route="/bim",
        ),
        DataPath(
            "oe_documents",
            "OpeningRequest",
            via="OpeningRequest.document_id",
            label="data_paths.entity.document",
            route="/documents",
        ),
    ),
    outputs=(
        DataPath(
            "oe_inspections",
            "OpeningRequest",
            via="OpeningRequest.inspection_id",
            label="data_paths.entity.inspection",
            route="/inspections",
            importance="high",
            breaks="data_paths.breaks.opening_unchecked",
        ),
        DataPath(
            "oe_punchlist",
            "OpeningRequest",
            via="OpeningRequest.punch_item_id",
            label="data_paths.entity.punch_item",
            route="/punchlist",
        ),
    ),
)
