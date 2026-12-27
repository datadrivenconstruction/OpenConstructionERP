# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""local charges: rules with source, validity and review, and saved calculations

Two new tables, both empty: the platform ships no rate of any place.

Revision ID: v213_863_charges
Revises: v212d_claim_quantity_recorded
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v213_863_charges"
down_revision: str | Sequence[str] | None = "v212d_claim_quantity_recorded"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RULE = "oe_local_charges_rule"
_CALCULATION = "oe_local_charges_calculation"
_INDEXES = (
    ("ix_oe_local_charges_rule_supersedes_id", _RULE, ["supersedes_id"]),
    ("ix_oe_local_charges_rule_country", _RULE, ["country"]),
    ("ix_oe_local_charges_calculation_project_id", _CALCULATION, ["project_id"]),
    # A fresh install gets this one from app.core.pg_optimizations, which the alembic path does not run.
    ("ix_oe_local_charges_calculation_project_id_created_at", _CALCULATION, ["project_id", "created_at"]),
)
_ID = sa.String(36)
_MONEY = sa.Numeric(18, 4)


def _base_columns() -> list[sa.Column]:
    return [
        sa.Column("id", _ID, primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def _text(name: str, length: int) -> sa.Column:
    return sa.Column(name, sa.String(length), nullable=False, server_default="")


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if _RULE not in tables:
        op.create_table(
            _RULE,
            *_base_columns(),
            sa.Column("chain_id", _ID, nullable=False),
            sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("supersedes_id", _ID, sa.ForeignKey(f"{_RULE}.id", ondelete="SET NULL"), nullable=True),
            sa.Column("country", sa.String(2), nullable=False),
            _text("region", 120),
            _text("municipality", 160),
            sa.Column("charge_code", sa.String(80), nullable=False),
            sa.Column("charge_name", sa.String(200), nullable=False),
            sa.Column("base", sa.String(40), nullable=False),
            sa.Column("currency", sa.String(3), nullable=False),
            sa.Column("method", sa.String(20), nullable=True),
            sa.Column("rate_pct", sa.Numeric(12, 6), nullable=True),
            sa.Column("fixed_amount", _MONEY, nullable=True),
            sa.Column("brackets", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("exempt_amount", _MONEY, nullable=True),
            sa.Column("minimum", _MONEY, nullable=True),
            sa.Column("maximum", _MONEY, nullable=True),
            sa.Column("exemptions", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("valid_from", sa.Date(), nullable=False),
            sa.Column("valid_until", sa.Date(), nullable=True),
            _text("source_title", 500),
            _text("source_article", 200),
            _text("source_url", 1000),
            sa.Column("notes", sa.Text(), nullable=False, server_default=""),
            sa.Column("entered_by", sa.String(36), nullable=True),
            sa.Column("reviewed_by", sa.String(36), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("withdrawn_by", sa.String(36), nullable=True),
            sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("withdrawn_reason", sa.Text(), nullable=True),
            sa.UniqueConstraint("chain_id", "version", name="uq_oe_local_charges_rule_chain_version"),
        )
    if _CALCULATION not in tables:
        op.create_table(
            _CALCULATION,
            *_base_columns(),
            sa.Column("project_id", _ID, sa.ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False),
            sa.Column("country", sa.String(2), nullable=False),
            _text("region", 120),
            _text("municipality", 160),
            sa.Column("on_date", sa.Date(), nullable=False),
            sa.Column("currency", sa.String(3), nullable=False),
            sa.Column("bases", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("exemptions", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("charges", sa.JSON(), nullable=False, server_default="[]"),
            sa.Column("total", _MONEY, nullable=False),
            sa.Column("provisional_total", _MONEY, nullable=False),
            sa.Column("complete", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("created_by", sa.String(36), nullable=True),
        )
    inspector = sa.inspect(op.get_bind())
    for name, table, columns in _INDEXES:
        if name not in {index["name"] for index in inspector.get_indexes(table)}:
            op.create_index(name, table, columns)


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    for table in (_CALCULATION, _RULE):
        if table in tables:
            op.drop_table(table)
