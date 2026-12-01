# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue anchors module permission definitions."""

from app.core.permissions import Role, permission_registry


def register_issue_anchor_permissions() -> None:
    """Viewers read pins and markers; editors raise issues at a place and move or remove pins."""
    permission_registry.register_module_permissions(
        "issue_anchors",
        {
            "issue_anchors.read": Role.VIEWER,
            "issue_anchors.write": Role.EDITOR,
        },
    )
