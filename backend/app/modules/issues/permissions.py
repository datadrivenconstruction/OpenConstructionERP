# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issues register permissions.

Reading the register also needs each source's own read permission: a source
the caller can not read is left out of the union, not shown.
"""

from app.core.permissions import Role, permission_registry


def register_issues_permissions() -> None:
    permission_registry.register_module_permissions(
        "issues",
        {
            "issues.read": Role.VIEWER,
            "issues.views.write": Role.EDITOR,
            "issues.export": Role.EDITOR,
            # Guest links put project data in front of outsiders: a manager decision.
            "issues.share": Role.MANAGER,
            "issues.respond_ack": Role.EDITOR,
        },
    )
