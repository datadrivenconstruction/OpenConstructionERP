# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""menu_studio: company menu versions and templates

Creates ``oe_menu_studio_version`` (one published company menu per row, the
highest version is live) and ``oe_menu_studio_template`` (saved menus). Both
are new tables, so the boot heal builds them on an existing install too.

Revision ID: vms01_menu_studio
Revises: v3332_merge_esign_actual_override
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vms01_menu_studio"
down_revision: str | Sequence[str] | None = "v3332_merge_esign_actual_override"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_VERSION = "oe_menu_studio_version"
_TEMPLATE = "oe_menu_studio_template"


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(_VERSION):
        op.create_table(
            _VERSION,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("tenant_id", sa.String(36), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("note", sa.String(200), nullable=False, server_default=""),
            sa.Column("restored_from", sa.Integer(), nullable=True),
            sa.Column(
                "created_by", sa.String(36), sa.ForeignKey("oe_users_user.id", ondelete="SET NULL"), nullable=True
            ),
            *_stamps(),
            sa.UniqueConstraint("tenant_id", "version", name="uq_menu_studio_version_tenant_version"),
        )
        op.create_index("ix_menu_studio_version_tenant", _VERSION, ["tenant_id"])
    if not inspector.has_table(_TEMPLATE):
        op.create_table(
            _TEMPLATE,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("tenant_id", sa.String(36), nullable=False),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("payload", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column(
                "created_by", sa.String(36), sa.ForeignKey("oe_users_user.id", ondelete="SET NULL"), nullable=True
            ),
            *_stamps(),
        )
        op.create_index("ix_menu_studio_template_tenant", _TEMPLATE, ["tenant_id"])


def downgrade() -> None:
    op.drop_index("ix_menu_studio_template_tenant", table_name=_TEMPLATE)
    op.drop_table(_TEMPLATE)
    op.drop_index("ix_menu_studio_version_tenant", table_name=_VERSION)
    op.drop_table(_VERSION)
