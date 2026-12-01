# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Openings module: inter-discipline opening and penetration requests."""


async def on_startup() -> None:
    """Register permissions, event subscribers and validation rules."""
    from app.modules.openings.events import register_subscribers
    from app.modules.openings.permissions import register_openings_permissions
    from app.modules.openings.validators import register_openings_validation_rules

    register_openings_permissions()
    register_subscribers()
    register_openings_validation_rules()
