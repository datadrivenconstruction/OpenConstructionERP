# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signed, expiring file links shared by share links, guest access, digests and exports."""

from app.modules.file_links.manifest import manifest

__all__ = ["manifest", "on_startup"]


async def on_startup() -> None:
    """Register permissions, validation rules and the built-in ``storage`` resolver."""
    import app.modules.file_links.service  # noqa: F401  (registers the storage resolver)
    from app.modules.file_links.permissions import register_file_links_permissions
    from app.modules.file_links.validators import register_file_links_rules

    register_file_links_permissions()
    register_file_links_rules()
