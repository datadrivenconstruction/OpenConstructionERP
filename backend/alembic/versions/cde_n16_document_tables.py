# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document tables: extracted table sets and saved column mappings.

Creates ``oe_document_tables_set`` (the tables of one source revision, the
schedule document they were exported to and its current content) and
``oe_document_tables_mapping`` (named header -> field mappings into a BOQ or a
requirement set). GUID columns are VARCHAR(36), the ``app.database.GUID`` impl.

Idempotent - inspector-guarded so a re-run on a partially-migrated DB skips
tables that already exist.

Revision ID: cde_n16_document_tables
Revises: vqlk01_quantity_link_inherit
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cde_n16_document_tables"
down_revision: str | Sequence[str] | None = "vqlk01_quantity_link_inherit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SET = "oe_document_tables_set"
_MAPPING = "oe_document_tables_mapping"


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ]


def _project_fk() -> sa.Column:
    return sa.Column(
        "project_id",
        sa.String(length=36),
        sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
        nullable=False,
    )


def upgrade() -> None:
    """Create both tables (idempotent)."""
    inspector = sa.inspect(op.get_bind())
    existing = set(inspector.get_table_names())
    if _SET not in existing:
        op.create_table(
            _SET,
            sa.Column("id", sa.String(length=36), primary_key=True),
            _project_fk(),
            sa.Column("source_kind", sa.String(length=16), nullable=False, server_default="document"),
            sa.Column("source_id", sa.String(length=64), nullable=False),
            sa.Column("source_name", sa.String(length=255), nullable=False, server_default=""),
            sa.Column("source_format", sa.String(length=16), nullable=False, server_default="pdf"),
            sa.Column("source_version", sa.Integer(), nullable=True),
            sa.Column("status", sa.String(length=16), nullable=False, server_default="extracted"),
            sa.Column("decimal_hint", sa.String(length=1), nullable=True),
            sa.Column("tables", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("selected", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("current_tables", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
            sa.Column("info", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("schedule_document_id", sa.String(length=36), nullable=True),
            sa.Column("schedule_version", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_by", sa.String(length=36), nullable=False, server_default=""),
            *_timestamps(),
        )
        op.create_index("ix_oe_document_tables_set_project_id", _SET, ["project_id"])
        op.create_index("ix_oe_document_tables_set_schedule_document_id", _SET, ["schedule_document_id"])
        op.create_index("ix_oe_document_tables_set_source", _SET, ["project_id", "source_kind", "source_id"])
    if _MAPPING not in existing:
        op.create_table(
            _MAPPING,
            sa.Column("id", sa.String(length=36), primary_key=True),
            _project_fk(),
            sa.Column("name", sa.String(length=255), nullable=False),
            sa.Column("target", sa.String(length=32), nullable=False),
            sa.Column("column_map", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
            sa.Column("created_by", sa.String(length=36), nullable=False, server_default=""),
            *_timestamps(),
            sa.UniqueConstraint("project_id", "target", "name", name="uq_oe_document_tables_mapping_name"),
        )
        op.create_index("ix_oe_document_tables_mapping_project_id", _MAPPING, ["project_id"])


def downgrade() -> None:
    """Drop both tables."""
    inspector = sa.inspect(op.get_bind())
    existing = set(inspector.get_table_names())
    for table in (_MAPPING, _SET):
        if table in existing:
            op.drop_table(table)
