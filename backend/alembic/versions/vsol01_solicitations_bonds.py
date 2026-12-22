# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""solicitations, surety programs and pursuit bid bonds

Revision ID: vsol01_solicitations_bonds
Revises: vmfa01_user_mfa
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vsol01_solicitations_bonds"
down_revision: str | Sequence[str] | None = "vmfa01_user_mfa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("oe_pursuit_bond", "oe_surety_program", "oe_solicitation")


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ]


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "oe_solicitation" not in existing:
        op.create_table(
            "oe_solicitation",
            *_base(),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("reference", sa.String(120), nullable=False, server_default=""),
            sa.Column("owner_name", sa.String(255), nullable=False, server_default=""),
            sa.Column("country", sa.String(2), nullable=False, server_default=""),
            sa.Column("currency", sa.String(3), nullable=False, server_default=""),
            sa.Column("status", sa.String(20), nullable=False, server_default="screening"),
            sa.Column("bid_due_date", sa.Date(), nullable=True),
            sa.Column("bid_validity_until", sa.Date(), nullable=True),
            sa.Column("bond_required_pct", sa.Numeric(7, 4), nullable=True),
            sa.Column("opportunity_id", sa.String(36), nullable=True),
            sa.Column("tender_id", sa.String(36), nullable=True),
            sa.Column("project_id", sa.String(36), nullable=True),
            sa.Column("sources", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
            sa.Column("created_by", sa.String(36), nullable=True),
        )
        for col in ("opportunity_id", "tender_id", "project_id"):
            op.create_index(f"ix_oe_solicitation_{col}", "oe_solicitation", [col])
    if "oe_surety_program" not in existing:
        op.create_table(
            "oe_surety_program",
            *_base(),
            sa.Column("surety_name", sa.String(255), nullable=False),
            sa.Column("program_name", sa.String(120), nullable=False, server_default=""),
            sa.Column("currency", sa.String(3), nullable=False),
            sa.Column("aggregate_limit", sa.Numeric(18, 4), nullable=True),
            sa.Column("single_job_limit", sa.Numeric(18, 4), nullable=True),
            sa.Column("capacity_confirmed_on", sa.Date(), nullable=True),
            sa.Column("facility_id", sa.String(36), nullable=True),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        )
        op.create_index(
            "ux_surety_program_name", "oe_surety_program", ["surety_name", "program_name", "currency"], unique=True
        )
    if "oe_pursuit_bond" not in existing:
        op.create_table(
            "oe_pursuit_bond",
            *_base(),
            sa.Column(
                "solicitation_id",
                sa.String(36),
                sa.ForeignKey("oe_solicitation.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "program_id", sa.String(36), sa.ForeignKey("oe_surety_program.id", ondelete="SET NULL"), nullable=True
            ),
            sa.Column("reference", sa.String(60), nullable=False),
            sa.Column("issuer", sa.String(255), nullable=False, server_default=""),
            sa.Column("obligee", sa.String(255), nullable=False, server_default=""),
            sa.Column("currency", sa.String(3), nullable=False),
            sa.Column("bid_amount", sa.Numeric(18, 4), nullable=True),
            sa.Column("face_amount", sa.Numeric(18, 4), nullable=True),
            sa.Column("premium", sa.Numeric(18, 4), nullable=True),
            sa.Column("premium_covers_payment_performance", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("reserved_amount", sa.Numeric(18, 4), nullable=True),
            sa.Column("bid_validity_until", sa.Date(), nullable=True),
            sa.Column("expiry_date", sa.Date(), nullable=True),
            sa.Column("extensions", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("outcome", sa.String(20), nullable=False, server_default="pending"),
            sa.Column("release_status", sa.String(24), nullable=False, server_default="held"),
            sa.Column("release_confirmed_on", sa.Date(), nullable=True),
            sa.Column("last_owner_followup", sa.Date(), nullable=True),
            sa.Column("next_followup_date", sa.Date(), nullable=True),
            sa.Column("awarded_guarantee_ids", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("created_by", sa.String(36), nullable=True),
        )
        op.create_index("ix_oe_pursuit_bond_solicitation_id", "oe_pursuit_bond", ["solicitation_id"])
        op.create_index("ix_oe_pursuit_bond_program_id", "oe_pursuit_bond", ["program_id"])
        op.create_index("ux_pursuit_bond_ref", "oe_pursuit_bond", ["solicitation_id", "reference"], unique=True)


def downgrade() -> None:
    for table in _TABLES:
        op.drop_table(table)
