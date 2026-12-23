# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Webhook Leads module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.webhook_leads.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_webhook_leads",
    maturity="beta",
    version="0.1.0",
    display_name="Webhook Leads",
    description=(
        "Secure incoming webhook endpoints that auto-create CRM leads from "
        "external sources (marketing forms, ad platforms, other CRMs). "
        "Per-source API key / HMAC / JWT auth, IP allowlisting, rate "
        "limiting, payload mapping, and full audit logging. A source with a JSON "
        "field map records external time entries as draft field timesheets, "
        "idempotent by external id."
    ),
    author="OpenConstructionERP Core Team",
    category="business",
    depends=["oe_crm"],
    optional_depends=["oe_field_time", "oe_resources"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
