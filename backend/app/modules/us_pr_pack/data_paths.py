# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the us_pr_pack module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths

DATA_PATHS = DataPaths(
    reason="Owns no tables (Puerto Rico municipal charges kept apart from each other and from the sales and use tax, dated local rate validation, and the survey coordinate preset on top of the US pack); reads code of us_pack and the rules of local_charges",
)
