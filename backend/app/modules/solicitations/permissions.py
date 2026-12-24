# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitations permission definitions."""

from app.core.permissions import Role, permission_registry


def register_solicitations_permissions() -> None:
    permission_registry.register_module_permissions(
        "solicitations",
        {
            "solicitations.read": Role.VIEWER,
            "solicitations.create": Role.EDITOR,
            "solicitations.update": Role.EDITOR,
            "solicitations.delete": Role.MANAGER,
            # Decisions the company answers for, at the same tier as tendering.award.
            "solicitations.estimate.approve": Role.MANAGER,
            "solicitations.award": Role.MANAGER,
            "solicitations.bond.release": Role.MANAGER,
        },
    )
