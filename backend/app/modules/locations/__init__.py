# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project locations module: the shared site > building > level > zone tree."""


async def on_startup() -> None:
    """Module startup hook - register RBAC permissions and validation rules."""
    from app.modules.locations.permissions import register_locations_permissions

    register_locations_permissions()
    from app.modules.locations.validators import register_locations_validation_rules

    register_locations_validation_rules()
