# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""takeoff recognition profiles and instance-wide AI settings

Additive: two new tables only, no change to an existing one.

Revision ID: vai12
Revises: vtk01_takeoff_scale_version
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vai12"
down_revision: str | Sequence[str] | None = "vtk01_takeoff_scale_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROFILE = "oe_takeoff_recognition_profile"
_TENANT = "oe_ai_tenant_settings"


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ]


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if _PROFILE not in existing:
        op.create_table(
            _PROFILE,
            *_stamps(),
            sa.Column("key", sa.String(48), nullable=False),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("trade", sa.String(64), nullable=False, server_default=""),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("data", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("updated_by", sa.String(64), nullable=False, server_default=""),
        )
        op.create_index("ix_takeoff_recog_profile_key", _PROFILE, ["key"], unique=True)
    if _TENANT not in existing:
        op.create_table(
            _TENANT,
            *_stamps(),
            sa.Column("scope", sa.String(32), nullable=False, unique=True),
            sa.Column("provider", sa.String(40), nullable=False, server_default=""),
            sa.Column("model", sa.String(120), nullable=False, server_default=""),
            sa.Column("api_key", sa.String(500), nullable=True),
            sa.Column("azure_endpoint", sa.String(300), nullable=False, server_default=""),
            sa.Column("azure_api_version", sa.String(32), nullable=False, server_default=""),
            sa.Column("cost_cap_usd", sa.Float(), nullable=True),
            sa.Column("updated_by", sa.String(64), nullable=False, server_default=""),
        )


def downgrade() -> None:
    op.drop_table(_TENANT)
    op.drop_index("ix_takeoff_recog_profile_key", table_name=_PROFILE)
    op.drop_table(_PROFILE)
