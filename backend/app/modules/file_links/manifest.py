# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signed file links module manifest."""

from app.core.module_loader import ModuleManifest
from app.modules.file_links.data_paths import DATA_PATHS

manifest = ModuleManifest(
    name="oe_file_links",
    maturity="beta",
    version="1.0.0",
    display_name="Signed File Links",
    description=(
        "Expiring, HMAC-signed download links for files on local disk or S3, with key rotation, "
        "one-time links, per-file revocation and an audit row for every download."
    ),
    author="OpenConstructionERP Core Team",
    category="core",
    depends=["oe_users"],
    auto_install=True,
    enabled=True,
    data_paths=DATA_PATHS,
)
