# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""project skills: per-project rules for people and AI, with version snapshots

Revision ID: cde_n13_project_skills
Revises: vqlk01_quantity_link_inherit
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cde_n13_project_skills"
down_revision: str | Sequence[str] | None = "vqlk01_quantity_link_inherit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SKILL = "oe_project_skills_skill"
_VERSION = "oe_project_skills_version"


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ]


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if _SKILL not in tables:
        op.create_table(
            _SKILL,
            *_stamps(),
            sa.Column(
                "project_id",
                sa.String(36),
                sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("key", sa.String(80), nullable=False),
            sa.Column("kind", sa.String(40), nullable=False, server_default="custom"),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("rule", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("instructions", sa.Text(), nullable=False, server_default=""),
            sa.Column("examples", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("tags", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("priority", sa.Integer(), nullable=False, server_default="50"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("source", sa.String(40), nullable=False, server_default="custom"),
            sa.Column("updated_by", sa.String(36), nullable=True),
            sa.UniqueConstraint("project_id", "key", name="uq_project_skills_skill_key"),
        )
        op.create_index("ix_oe_project_skills_skill_project_id", _SKILL, ["project_id"])
        op.create_index("ix_oe_project_skills_skill_kind", _SKILL, ["kind"])
    if _VERSION not in tables:
        op.create_table(
            _VERSION,
            *_stamps(),
            sa.Column("skill_id", sa.String(36), sa.ForeignKey(f"{_SKILL}.id", ondelete="CASCADE"), nullable=False),
            sa.Column("project_id", sa.String(36), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("snapshot", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("changed_by", sa.String(36), nullable=True),
            sa.Column("change_note", sa.String(500), nullable=False, server_default=""),
            sa.UniqueConstraint("skill_id", "version", name="uq_project_skills_version"),
        )
        op.create_index("ix_oe_project_skills_version_skill_id", _VERSION, ["skill_id"])
        op.create_index("ix_oe_project_skills_version_project_id", _VERSION, ["project_id"])


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if _VERSION in tables:
        op.drop_table(_VERSION)
    if _SKILL in tables:
        op.drop_table(_SKILL)
