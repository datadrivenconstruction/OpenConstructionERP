# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Requirement specification: requirements from documents become the specification of an article."""

from __future__ import annotations


async def on_startup() -> None:
    """Register permissions and validation rules."""
    from app.modules.requirement_spec.permissions import register_requirement_spec_permissions
    from app.modules.requirement_spec.validators import register_requirement_spec_rules

    register_requirement_spec_permissions()
    register_requirement_spec_rules()
