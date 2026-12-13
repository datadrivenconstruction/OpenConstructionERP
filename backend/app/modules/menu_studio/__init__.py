# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Menu Studio module.

The company menu: which modules sit in the sidebar, in what order, under which
names, at which density, and how each job role narrows it. Every publish is a
numbered version; restoring an old one publishes it again as a new version.
The menu never enables, disables or deletes a module: whatever is not in the
menu stays reachable under "More modules" and the command palette.
"""


async def on_startup() -> None:
    """Module startup hook - permissions and validation rules."""
    from app.modules.menu_studio.permissions import register_menu_studio_permissions
    from app.modules.menu_studio.validators import register_menu_studio_rules

    register_menu_studio_permissions()
    register_menu_studio_rules()
