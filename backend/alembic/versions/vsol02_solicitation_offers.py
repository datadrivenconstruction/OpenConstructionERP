# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""solicitation offers, offer lines, documents and awards; our own result on the solicitation

Revision ID: vsol02_solicitation_offers
Revises: vsol01_solicitations_bonds
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vsol02_solicitation_offers"
down_revision: str | Sequence[str] | None = "vsol01_solicitations_bonds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = (
    "oe_solicitation_award",
    "oe_solicitation_offer_line",
    "oe_solicitation_document",
    "oe_solicitation_offer",
)


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ]


def _fk(target: str, ondelete: str) -> sa.ForeignKey:
    return sa.ForeignKey(target, ondelete=ondelete)


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    columns = {c["name"] for c in sa.inspect(bind).get_columns("oe_solicitation")}
    if "our_result" not in columns:
        op.add_column(
            "oe_solicitation", sa.Column("our_result", sa.String(20), nullable=False, server_default="pending")
        )
        op.add_column("oe_solicitation", sa.Column("our_result_reason", sa.Text(), nullable=False, server_default=""))
    if "oe_solicitation_offer" not in existing:
        op.create_table(
            "oe_solicitation_offer",
            *_base(),
            sa.Column("solicitation_id", sa.String(36), _fk("oe_solicitation.id", "CASCADE"), nullable=False),
            sa.Column("parent_offer_id", sa.String(36), _fk("oe_solicitation_offer.id", "SET NULL"), nullable=True),
            sa.Column("proponent_name", sa.String(255), nullable=False),
            sa.Column("is_ours", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("revision_label", sa.String(60), nullable=False, server_default=""),
            sa.Column("currency", sa.String(3), nullable=False, server_default=""),
            sa.Column("amount", sa.Numeric(18, 4), nullable=True),
            sa.Column("amount_status", sa.String(20), nullable=False, server_default="unknown"),
            sa.Column("published_rank", sa.Integer(), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="submitted"),
            sa.Column("responsiveness", sa.String(20), nullable=False, server_default="unknown"),
            sa.Column("status_reason", sa.Text(), nullable=False, server_default=""),
            sa.Column("source_document_id", sa.String(36), nullable=True),
            sa.Column("source_page", sa.Integer(), nullable=True),
            sa.Column("verification", sa.String(20), nullable=False, server_default="unverified"),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        )
        op.create_index("ix_oe_solicitation_offer_solicitation_id", "oe_solicitation_offer", ["solicitation_id"])
    if "oe_solicitation_document" not in existing:
        op.create_table(
            "oe_solicitation_document",
            *_base(),
            sa.Column("solicitation_id", sa.String(36), _fk("oe_solicitation.id", "CASCADE"), nullable=False),
            sa.Column("offer_id", sa.String(36), _fk("oe_solicitation_offer.id", "SET NULL"), nullable=True),
            sa.Column("kind", sa.String(30), nullable=False),
            sa.Column("title", sa.String(255), nullable=False, server_default=""),
            sa.Column("file_ref", sa.String(500), nullable=False, server_default=""),
            sa.Column("published_on", sa.Date(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        )
        op.create_index("ix_oe_solicitation_document_solicitation_id", "oe_solicitation_document", ["solicitation_id"])
        op.create_index("ix_oe_solicitation_document_offer_id", "oe_solicitation_document", ["offer_id"])
    if "oe_solicitation_offer_line" not in existing:
        op.create_table(
            "oe_solicitation_offer_line",
            *_base(),
            sa.Column("offer_id", sa.String(36), _fk("oe_solicitation_offer.id", "CASCADE"), nullable=False),
            sa.Column("lot_code", sa.String(60), nullable=False, server_default=""),
            sa.Column("item_code", sa.String(60), nullable=False, server_default=""),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("unit", sa.String(20), nullable=False, server_default=""),
            sa.Column("quantity", sa.Numeric(18, 4), nullable=True),
            sa.Column("unit_price", sa.Numeric(18, 4), nullable=True),
            sa.Column("amount", sa.Numeric(18, 4), nullable=True),
            sa.Column("currency", sa.String(3), nullable=False, server_default=""),
            sa.Column("price_kind", sa.String(12), nullable=False, server_default="submitted"),
            sa.Column("source_document_id", sa.String(36), nullable=True),
            sa.Column("source_page", sa.Integer(), nullable=True),
            sa.Column("verification", sa.String(20), nullable=False, server_default="unverified"),
        )
        op.create_index("ix_oe_solicitation_offer_line_offer_id", "oe_solicitation_offer_line", ["offer_id"])
    if "oe_solicitation_award" not in existing:
        op.create_table(
            "oe_solicitation_award",
            *_base(),
            sa.Column("solicitation_id", sa.String(36), _fk("oe_solicitation.id", "CASCADE"), nullable=False),
            sa.Column("lot_code", sa.String(60), nullable=False, server_default=""),
            sa.Column("offer_id", sa.String(36), _fk("oe_solicitation_offer.id", "SET NULL"), nullable=True),
            sa.Column("awardee_name", sa.String(255), nullable=False, server_default=""),
            sa.Column("amount", sa.Numeric(18, 4), nullable=True),
            sa.Column("currency", sa.String(3), nullable=False, server_default=""),
            sa.Column("awarded_on", sa.Date(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        )
        op.create_index("ix_oe_solicitation_award_solicitation_id", "oe_solicitation_award", ["solicitation_id"])
        op.create_index(
            "ux_solicitation_award_lot", "oe_solicitation_award", ["solicitation_id", "lot_code"], unique=True
        )


def downgrade() -> None:
    for table in _TABLES:
        op.drop_table(table)
    op.drop_column("oe_solicitation", "our_result_reason")
    op.drop_column("oe_solicitation", "our_result")
