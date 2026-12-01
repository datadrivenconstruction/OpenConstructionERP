# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site notices: remark -> notice from a country preset -> rectification control.

Site instructions, notices of non-conformance, stop-work orders and defect
notices are drafted from remarks picked out of the NCR, inspection, punch and
supervision registers (or typed in), printed with a country preset, issued as
an immutable CDE document, answered by the contractor with photo evidence and
closed remark by remark by a verifier.
"""


async def on_startup() -> None:
    """Register permissions, validation rules, document kinds and event subscribers."""
    from app.modules.site_notices.documents import register_notice_kinds
    from app.modules.site_notices.events import register_site_notices_subscriptions
    from app.modules.site_notices.permissions import register_site_notices_permissions
    from app.modules.site_notices.validators import register_site_notice_validation_rules

    register_site_notices_permissions()
    register_site_notice_validation_rules()
    register_notice_kinds()
    register_site_notices_subscriptions()
