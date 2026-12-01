# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue anchors module.

A shared location anchor for issue-like records: a point (and region) on a
sheet revision and/or elements of a BIM model with the viewpoint they were seen
from. Raises RFIs, NCRs, punch items, inspections, tasks and BCF topics from a
sheet click, a markup or a model selection; overlays them on sheets (carrying
pins over to newer revisions) and in models; resolves and validates anchors.
"""


async def on_startup() -> None:
    """Module startup hook - register permissions and validation rules."""
    from app.modules.issue_anchors.permissions import register_issue_anchor_permissions
    from app.modules.issue_anchors.validators import register_issue_anchor_validation_rules

    register_issue_anchor_permissions()
    register_issue_anchor_validation_rules()
