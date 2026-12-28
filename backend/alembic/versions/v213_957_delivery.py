# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""offers sent by e-mail, text blocks with a place of their own, who invited a portal user

One row per attempt to e-mail an offer, and on a library text the standard
text it prints after. The position only matters to blocks of kind ``custom``,
of which there are none yet, so existing rows take the default. A portal user keeps who invited them;
for existing rows that is unknown and stays empty.

Revision ID: v213_957_delivery
Revises: v212d_claim_quantity_recorded
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "v213_957_delivery"
down_revision: str | Sequence[str] | None = "v212d_claim_quantity_recorded"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DELIVERY = "oe_offers_delivery"
_OFFER = "oe_offers_offer"
_TEXT = "oe_offers_text_block"
_PORTAL = "oe_portal_user"


def _columns(insp: sa.Inspector, table: str) -> set[str]:
    return {c["name"] for c in insp.get_columns(table)} if insp.has_table(table) else set()


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table(_TEXT) and "position" not in _columns(insp, _TEXT):
        op.add_column(_TEXT, sa.Column("position", sa.String(20), nullable=False, server_default="conditions"))
    if insp.has_table(_PORTAL) and "invited_by" not in _columns(insp, _PORTAL):
        op.add_column(_PORTAL, sa.Column("invited_by", sa.String(36), nullable=True))
    if insp.has_table(_OFFER) and not insp.has_table(_DELIVERY):
        op.create_table(
            _DELIVERY,
            sa.Column("id", GUID(), primary_key=True),
            sa.Column("offer_id", GUID(), sa.ForeignKey(f"{_OFFER}.id", ondelete="CASCADE"), nullable=False),
            sa.Column("recipient", sa.String(320), nullable=False),
            sa.Column("subject", sa.String(200), nullable=False),
            sa.Column("message", sa.Text(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="sending"),
            sa.Column("reason", sa.String(20), nullable=False, server_default=""),
            sa.Column("pdf_sha256", sa.String(64), nullable=False),
            sa.Column("sent_by", sa.String(36), nullable=False),
            sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_oe_offers_delivery_offer_id", _DELIVERY, ["offer_id"])
        op.create_index("ix_offers_delivery_sender_time", _DELIVERY, ["sent_by", "requested_at"])


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table(_DELIVERY):
        op.drop_table(_DELIVERY)
    if "position" in _columns(insp, _TEXT):
        op.drop_column(_TEXT, "position")
    if "invited_by" in _columns(insp, _PORTAL):
        op.drop_column(_PORTAL, "invited_by")
