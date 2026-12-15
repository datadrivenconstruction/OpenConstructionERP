# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""merge heads: interface location anchor + assignment actual override.

Revision ID: v3332_merge_esign_actual_override
Revises: v3331_interface_location_anchor, vres03_actual_override
Create Date: 2026-12-14
"""

from __future__ import annotations

from typing import Sequence, Union

revision: str = "v3332_merge_esign_actual_override"
down_revision: Union[str, Sequence[str], None] = (
    "v3331_interface_location_anchor",
    "vres03_actual_override",
)
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
