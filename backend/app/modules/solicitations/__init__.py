# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Solicitations: one record per bid invitation, before any execution project exists."""


async def on_startup() -> None:
    """Module startup hook - register permissions and validation rules."""
    from app.modules.solicitations.permissions import register_solicitations_permissions
    from app.modules.solicitations.validators import register_solicitations_rules

    register_solicitations_permissions()
    register_solicitations_rules()
