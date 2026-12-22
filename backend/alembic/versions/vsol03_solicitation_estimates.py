# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""pre-bid estimate revisions on a solicitation; estimating approval and bid decision

Revision ID: vsol03_solicitation_estimates
Revises: vsol02_solicitation_offers
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vsol03_solicitation_estimates"
down_revision: str | Sequence[str] | None = "vsol02_solicitation_offers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_COLUMNS = (
    ("assigned_to", sa.String(36), True, None),
    ("estimating_approved_at", sa.Date(), True, None),
    ("estimating_approved_by", sa.String(36), True, None),
    ("bid_decision", sa.String(10), False, "pending"),
    ("bid_decision_reason", sa.Text(), False, ""),
    ("bid_decided_at", sa.Date(), True, None),
    ("bid_decided_by", sa.String(36), True, None),
)


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ]


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    have = {c["name"] for c in sa.inspect(bind).get_columns("oe_solicitation")}
    for name, kind, nullable, default in _NEW_COLUMNS:
        if name not in have:
            op.add_column(
                "oe_solicitation",
                sa.Column(name, kind, nullable=nullable, server_default=default),
            )
    if "oe_solicitation_estimate" not in existing:
        op.create_table(
            "oe_solicitation_estimate",
            *_base(),
            sa.Column(
                "solicitation_id",
                sa.String(36),
                sa.ForeignKey("oe_solicitation.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("revision_no", sa.Integer(), nullable=False),
            sa.Column("method", sa.String(12), nullable=False, server_default="hybrid"),
            sa.Column("status", sa.String(12), nullable=False, server_default="draft"),
            sa.Column("currency", sa.String(3), nullable=False, server_default=""),
            sa.Column("assumptions", sa.Text(), nullable=False, server_default=""),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
            sa.Column("approved_at", sa.Date(), nullable=True),
            sa.Column("approved_by", sa.String(36), nullable=True),
            sa.Column("promoted_boq_id", sa.String(36), nullable=True),
            sa.Column("created_by", sa.String(36), nullable=True),
        )
        op.create_index("ix_oe_solicitation_estimate_solicitation_id", "oe_solicitation_estimate", ["solicitation_id"])
        op.create_index(
            "ux_solicitation_estimate_rev", "oe_solicitation_estimate", ["solicitation_id", "revision_no"], unique=True
        )
    if "oe_solicitation_estimate_line" not in existing:
        op.create_table(
            "oe_solicitation_estimate_line",
            *_base(),
            sa.Column(
                "estimate_id",
                sa.String(36),
                sa.ForeignKey("oe_solicitation_estimate.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("line_no", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("kind", sa.String(14), nullable=False, server_default="other"),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("unit", sa.String(20), nullable=False, server_default=""),
            sa.Column("quantity", sa.Numeric(18, 4), nullable=True),
            sa.Column("unit_cost", sa.Numeric(18, 4), nullable=True),
            sa.Column("amount", sa.Numeric(18, 4), nullable=True),
            sa.Column("assumptions", sa.Text(), nullable=False, server_default=""),
            sa.Column("attachments", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("wbs_code", sa.String(60), nullable=False, server_default=""),
            sa.Column("schedule_ref", sa.String(120), nullable=False, server_default=""),
            sa.Column("baseline_ref", sa.String(120), nullable=False, server_default=""),
        )
        op.create_index(
            "ix_oe_solicitation_estimate_line_estimate_id", "oe_solicitation_estimate_line", ["estimate_id"]
        )


def downgrade() -> None:
    op.drop_table("oe_solicitation_estimate_line")
    op.drop_table("oe_solicitation_estimate")
    for name, *_ in reversed(_NEW_COLUMNS):
        op.drop_column("oe_solicitation", name)
