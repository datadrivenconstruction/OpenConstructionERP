# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Local charges module.

Levies, licence taxes and permit fees set by a country, region or municipality: a dated,
sourced and reviewed table the user maintains, and the calculation that reads it. The module
ships no rate of any place; a market pack may only name the charges its country knows.
"""


async def on_startup() -> None:
    """Register permissions and the local_charges validation rules."""
    from app.modules.local_charges.permissions import register_local_charges_permissions
    from app.modules.local_charges.validators import register_local_charges_rules

    register_local_charges_permissions()
    register_local_charges_rules()
