# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the saml module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths, Entity

DATA_PATHS = DataPaths(
    why="data_paths.why.saml",
    entities=(
        Entity("SamlIdentityProvider", label="data_paths.entity.saml_idp", route="/settings"),
        Entity("SamlIdentity", label="data_paths.entity.saml_identity"),
    ),
    reason="Identity tables link only to users; no other module reads them",
)
