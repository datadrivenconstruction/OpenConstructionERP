# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""one record per reinforced member, and the link from its bars

Existing bars keep ``member_id`` empty: the member they belong to is a free
text name, and a person confirms the match on the member page.

Revision ID: v213_938_member
Revises: v212d_claim_quantity_recorded
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "v213_938_member"
down_revision: str | Sequence[str] | None = "v212d_claim_quantity_recorded"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MEMBER = "oe_rebar_member"
_ENTRY = "oe_rebar_bbs_entry"
_FK = "fk_oe_rebar_bbs_entry_member_id_oe_rebar_member"
_INDEX = "ix_oe_rebar_bbs_entry_member_id"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if _MEMBER not in tables:
        op.create_table(
            _MEMBER,
            sa.Column("id", GUID(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column(
                "project_id", GUID(), sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("sheet_id", GUID(), nullable=True),
            sa.Column("drawing_number", sa.String(100), nullable=True),
            sa.Column("drawing_revision", sa.String(50), nullable=True),
            *[
                sa.Column(name, sa.Numeric(10, 1), nullable=True)
                for name in ("width_mm", "depth_mm", "length_mm", "cover_mm")
            ],
            sa.Column("tie_zones", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("ties", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("lap_note", sa.Text(), nullable=True),
            sa.Column("inspection_ids", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("created_by", sa.String(36), nullable=True),
            sa.UniqueConstraint("project_id", "name", name="uq_rebar_member_project_name"),
        )
        op.create_index("ix_oe_rebar_member_project_id", _MEMBER, ["project_id"])
    if _ENTRY in tables and "member_id" not in {c["name"] for c in inspector.get_columns(_ENTRY)}:
        op.add_column(_ENTRY, sa.Column("member_id", GUID(), nullable=True))
        op.create_foreign_key(_FK, _ENTRY, _MEMBER, ["member_id"], ["id"], ondelete="SET NULL")
        op.create_index(_INDEX, _ENTRY, ["member_id"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if _ENTRY in tables and "member_id" in {c["name"] for c in inspector.get_columns(_ENTRY)}:
        # Dropping the column drops its index and foreign key, whatever a create_all named them.
        op.drop_column(_ENTRY, "member_id")
    if _MEMBER in tables:
        op.drop_table(_MEMBER)
