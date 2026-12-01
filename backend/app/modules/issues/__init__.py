# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issues register: one paged, filtered, permission-aware view over every issue source."""


async def on_startup() -> None:
    from app.modules.issues.events import register_subscribers
    from app.modules.issues.permissions import register_issues_permissions
    from app.modules.issues.validators import register_issues_validation_rules

    register_issues_permissions()
    register_subscribers()
    register_issues_validation_rules()
