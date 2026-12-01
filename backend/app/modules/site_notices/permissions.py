# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site notice permission definitions."""

from app.core.permissions import Role, permission_registry


def register_site_notices_permissions() -> None:
    """Register permissions for the site notices module.

    ``verify`` closes a remark; it is a manager's call, separate from issuing.
    """
    permission_registry.register_module_permissions(
        "site_notices",
        {
            "site_notices.read": Role.VIEWER,
            "site_notices.create": Role.EDITOR,
            "site_notices.update": Role.EDITOR,
            "site_notices.issue": Role.EDITOR,
            "site_notices.respond": Role.EDITOR,
            "site_notices.verify": Role.MANAGER,
            "site_notices.delete": Role.MANAGER,
        },
    )
