# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""interface register - location anchor (sheet pin / BIM elements) on an interface.

Revision ID: v3331_interface_location_anchor
Revises: v3330_signing_native_evidence
Create Date: 2026-12-13
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "v3331_interface_location_anchor"
down_revision: Union[str, Sequence[str], None] = "v3330_signing_native_evidence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "oe_interface_mgmt_interface"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return
    have = {c["name"] for c in inspector.get_columns(_TABLE)}
    if "location_anchor" not in have:
        op.add_column(_TABLE, sa.Column("location_anchor", sa.JSON(), nullable=True))
    if "anchor_document_id" not in have:
        op.add_column(_TABLE, sa.Column("anchor_document_id", sa.String(36), nullable=True))
        op.create_index("ix_oe_interface_mgmt_interface_anchor_document_id", _TABLE, ["anchor_document_id"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        return
    have = {c["name"] for c in inspector.get_columns(_TABLE)}
    if "anchor_document_id" in have:
        op.drop_index("ix_oe_interface_mgmt_interface_anchor_document_id", table_name=_TABLE)
        op.drop_column(_TABLE, "anchor_document_id")
    if "location_anchor" in have:
        op.drop_column(_TABLE, "location_anchor")
