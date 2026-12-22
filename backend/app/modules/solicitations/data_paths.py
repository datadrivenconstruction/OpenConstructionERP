# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Data paths of the solicitations module (see app.core.data_paths)."""

from app.core.data_paths import DataPaths

DATA_PATHS = DataPaths(
    reason="Company-level pursuit records (solicitations, surety programs, bid bonds) that exist before any project; links to projects, tenders, opportunities and guarantees are plain UUIDs, no foreign key joins another module's tables",
)
