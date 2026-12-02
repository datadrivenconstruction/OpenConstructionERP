"""Project organisations (ISO 19650 parties) and the owning organisation of CDE records.

Adds ``oe_cde_project_org`` and an ``owner_org_id`` column on CDE containers and
Documents hub rows. WIP records of an owning organisation are visible to its task
team only. Guarded: tables built from the models on first start are left alone.

Revision ID: cde_n18_project_organisations
Revises: cde_n20_meeting_minutes_revisions
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cde_n18_project_organisations"
down_revision: str | Sequence[str] | None = "cde_n20_meeting_minutes_revisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ORG = "oe_cde_project_org"
_OWNER_COLUMNS = (
    ("oe_cde_container", "ix_oe_cde_container_owner_org_id"),
    ("oe_documents_document", "ix_oe_documents_document_owner_org_id"),
)


def _has_table(inspector: sa.engine.reflection.Inspector, name: str) -> bool:
    return name in inspector.get_table_names()


def _has_column(inspector: sa.engine.reflection.Inspector, table: str, column: str) -> bool:
    return _has_table(inspector, table) and any(c["name"] == column for c in inspector.get_columns(table))


def upgrade() -> None:
    """Create the organisation table and the owner columns (idempotent)."""
    inspector = sa.inspect(op.get_bind())
    if not _has_table(inspector, _ORG):
        op.create_table(
            _ORG,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column(
                "project_id",
                sa.String(36),
                sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(255), nullable=False),
            sa.Column("code", sa.String(20), nullable=False),
            sa.Column("role", sa.String(30), nullable=False, server_default="appointed_party"),
            sa.Column("status", sa.String(20), nullable=False, server_default="invited"),
            sa.Column("contact_id", sa.String(36), nullable=True),
            sa.Column("team_id", sa.String(36), sa.ForeignKey("oe_teams_team.id", ondelete="SET NULL"), nullable=True),
            sa.Column("lead_user_id", sa.String(36), nullable=True),
            sa.Column("invited_by", sa.String(36), nullable=True),
            sa.Column("metadata", sa.JSON(), nullable=False, server_default="{}"),
            sa.UniqueConstraint("project_id", "code", name="uq_oe_cde_project_org_code"),
        )
        op.create_index("ix_oe_cde_project_org_project_id", _ORG, ["project_id"])
    for table, index in _OWNER_COLUMNS:
        if _has_table(inspector, table) and not _has_column(inspector, table, "owner_org_id"):
            op.add_column(table, sa.Column("owner_org_id", sa.String(36), nullable=True))
            op.create_index(index, table, ["owner_org_id"])


def downgrade() -> None:
    """Drop the owner columns and the organisation table."""
    inspector = sa.inspect(op.get_bind())
    for table, index in _OWNER_COLUMNS:
        if _has_column(inspector, table, "owner_org_id"):
            op.drop_index(index, table_name=table)
            op.drop_column(table, "owner_org_id")
    if _has_table(inspector, _ORG):
        op.drop_table(_ORG)
