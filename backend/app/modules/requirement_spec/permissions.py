# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Requirement specification permission definitions.

``requirement_spec.edit`` opens profiles, sources, articles, targets and verification records;
``requirement_spec.manage`` issues a release, which fixes the specification an article is built to.
"""

from app.core.permissions import Role, permission_registry

MANAGE = "requirement_spec.manage"


def register_requirement_spec_permissions() -> None:
    """Register permissions for the requirement specification module."""
    permission_registry.register_module_permissions(
        "requirement_spec",
        {
            "requirement_spec.read": Role.VIEWER,
            "requirement_spec.edit": Role.EDITOR,
            "requirement_spec.manage": Role.MANAGER,
        },
    )
