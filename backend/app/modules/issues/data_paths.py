# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the issues module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths, Entity

DATA_PATHS = DataPaths(
    why="data_paths.why.issues",
    entities=(
        Entity("IssueSavedView", label="data_paths.entity.issue_saved_view"),
        Entity("IssueGuestResponse", label="data_paths.entity.issue_guest_response"),
    ),
    reason="Owns no issue rows: reads the issue tables of punchlist, ncr, rfi, clash, bcf, inspections, site_supervision, tasks, defects_liability, commissioning, site_logistics, markups, openings and site_notices at request time; stores an exported register as a documents row; publishes issues.guest_response.created, issues.register.exported, issues.share_link.created, issues.share_link.revoked",
)
