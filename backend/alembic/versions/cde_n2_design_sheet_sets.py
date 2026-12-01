# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""design management - expected sheet sets of packages and their completeness.

One new table, ``oe_design_expected_sheet`` (the sheets a design schedule line
is expected to contain), and three columns: the cached completeness verdict on
``oe_design_deliverable`` and the release gate mode on ``oe_design_setup``.

Same conventions as v74: names written out and equal to the model, every step
inspector-guarded so a database ``create_all`` already built is left as it is.

Revision ID: cde_n2_design_sheet_sets
Revises: cde_n1_document_naming_rules
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "cde_n2_design_sheet_sets"
down_revision: str | Sequence[str] | None = "cde_n1_document_naming_rules"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", GUID(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


_TABLES: list[tuple[str, Callable[[], list], list[tuple[str, list[str]]]]] = [
    (
        "oe_design_expected_sheet",
        lambda: [
            sa.Column(
                "project_id",
                GUID(),
                sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE", name="fk_oe_dsg_sheet_project"),
                nullable=False,
            ),
            sa.Column(
                "deliverable_id",
                GUID(),
                sa.ForeignKey("oe_design_deliverable.id", ondelete="CASCADE", name="fk_oe_dsg_sheet_deliverable"),
                nullable=False,
            ),
            sa.Column("code", sa.String(length=255), nullable=False),
            sa.Column("title", sa.String(length=500), nullable=False, server_default=""),
            sa.Column("required_suitability", sa.String(length=10), nullable=True),
            sa.Column("due_date", sa.String(length=10), nullable=True),
            sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("container_id", GUID(), nullable=True),
            sa.Column("note", sa.Text(), nullable=False, server_default=""),
            sa.UniqueConstraint("deliverable_id", "code", name="uq_oe_dsg_sheet_code"),
        ],
        [("ix_oe_dsg_sheet_project", ["project_id"])],
    ),
]

#: Columns added to v74 tables: ``(table, column factory)``.
_COLUMNS: list[tuple[str, Callable[[], sa.Column]]] = [
    (
        "oe_design_setup",
        lambda: sa.Column("completeness_gate", sa.String(length=10), nullable=False, server_default="warn"),
    ),
    (
        "oe_design_deliverable",
        lambda: sa.Column("completeness_state", sa.String(length=20), nullable=False, server_default="no_plan"),
    ),
    (
        "oe_design_deliverable",
        lambda: sa.Column("completeness", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    ),
]


def upgrade() -> None:
    """Add the columns and the table, each only when missing."""
    bind = op.get_bind()
    for table, column in _COLUMNS:
        col = column()
        if col.name not in {c["name"] for c in sa.inspect(bind).get_columns(table)}:
            op.add_column(table, col)
    for table, columns, indexes in _TABLES:
        if table not in sa.inspect(bind).get_table_names():
            op.create_table(table, *_base(), *columns())
        existing = {ix["name"] for ix in sa.inspect(bind).get_indexes(table)}
        for name, cols in indexes:
            if name not in existing:
                op.create_index(name, table, cols)


def downgrade() -> None:
    """Drop the table and the added columns."""
    bind = op.get_bind()
    for table, _columns, _indexes in reversed(_TABLES):
        if table in sa.inspect(bind).get_table_names():
            op.drop_table(table)
    for table, column in reversed(_COLUMNS):
        name = column().name
        if table in sa.inspect(bind).get_table_names() and name in {
            c["name"] for c in sa.inspect(bind).get_columns(table)
        }:
            op.drop_column(table, name)
