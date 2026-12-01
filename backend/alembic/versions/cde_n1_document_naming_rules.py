# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""CDE document naming masks: one row per project and per folder override.

Creates ``oe_cde_naming_rule``: ``scope_key`` is ``project`` or a folder id,
unique per project; ``scheme`` (JSON) holds the mask, ``mode`` off / warn /
block. Strictly additive; no existing row changes. Inspector-guarded so a
re-run on a partially migrated database skips what exists.

Revision ID: cde_n1_document_naming_rules
Revises: vqlk01_quantity_link_inherit
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cde_n1_document_naming_rules"
down_revision: str | Sequence[str] | None = "vqlk01_quantity_link_inherit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "oe_cde_naming_rule"


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _TABLE not in inspector.get_table_names():
        op.create_table(
            _TABLE,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.Column(
                "project_id",
                sa.String(36),
                sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("scope_key", sa.String(64), nullable=False),
            sa.Column("folder_id", sa.String(36), nullable=True),
            sa.Column("mode", sa.String(10), nullable=True),
            sa.Column("preset_id", sa.String(40), nullable=False, server_default="custom"),
            sa.Column("scheme", sa.JSON(), nullable=True),
            sa.Column("updated_by", sa.String(36), nullable=True),
            sa.UniqueConstraint("project_id", "scope_key", name="uq_oe_cde_naming_rule_scope"),
        )
    existing = {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(_TABLE)}
    for name, column in (
        ("ix_oe_cde_naming_rule_project_id", "project_id"),
        ("ix_oe_cde_naming_rule_folder_id", "folder_id"),
    ):
        if name not in existing:
            op.create_index(name, _TABLE, [column])


def downgrade() -> None:
    if _TABLE in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table(_TABLE)
