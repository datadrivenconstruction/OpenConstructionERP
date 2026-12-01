# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the file_links module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths, Entity

DATA_PATHS = DataPaths(
    why="data_paths.why.file_links",
    entities=(
        Entity("FileLinkNonce", label="data_paths.entity.file_link_nonce"),
        Entity("FileLinkUse", label="data_paths.entity.file_link_use"),
    ),
    reason="Links name files as (kind, id) pairs like file_references, with no foreign key",
)
