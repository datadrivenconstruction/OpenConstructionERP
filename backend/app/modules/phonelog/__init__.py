# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction

"""Phonelog module - capture of phone-call and voice-note verbal instructions as dispute-ready records."""


async def on_startup() -> None:
    """Register this module's permissions once the module is loaded."""
    from app.modules.phonelog.permissions import register_phonelog_permissions

    register_phonelog_permissions()
