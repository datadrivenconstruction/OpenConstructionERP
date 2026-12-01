# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project skills permissions: everyone on the project reads the rules, editors (document controllers) keep them."""

from app.core.permissions import Role, permission_registry


def register_project_skills_permissions() -> None:
    """Register ``project_skills.read`` (viewer) and ``project_skills.write`` (editor)."""
    permission_registry.register_module_permissions(
        "project_skills",
        {
            "project_skills.read": Role.VIEWER,
            "project_skills.write": Role.EDITOR,
        },
    )
