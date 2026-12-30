# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""cover per kind of a combined bond, bond premium estimated and charged

Every column is nullable and stays empty for existing rows: an unknown cover
means the face amount, an unknown premium is not zero.

Revision ID: v214_955_surety
Revises: v214_861_offer_files
Create Date: 2026-12-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "v214_955_surety"
down_revision: str | Sequence[str] | None = "v214_861_offer_files"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LINE = "oe_solicitation_estimate_line"
_LINE_INDEX = "ux_solicitation_estimate_line_bond"


def _columns() -> dict[str, list[sa.Column]]:
    def money(name: str) -> sa.Column:
        return sa.Column(name, sa.Numeric(18, 4), nullable=True)

    return {
        "oe_guarantees_guarantee": [
            money("performance_cover"),
            money("payment_cover"),
            money("premium_estimated"),
            sa.Column("premium_source", sa.JSON(), nullable=True),
            money("premium_actual"),
        ],
        "oe_contracts_security": [money("performance_cover"), money("payment_cover")],
        "oe_changeorders_order": [
            sa.Column("bond_premium_estimate", sa.JSON(), nullable=True),
            money("bond_premium_actual"),
        ],
        _LINE: [sa.Column("source_bond_id", GUID(), nullable=True)],
    }


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    for table, columns in _columns().items():
        if table not in tables:
            continue
        present = {c["name"] for c in inspector.get_columns(table)}
        for column in columns:
            if column.name not in present:
                op.add_column(table, column)
    if _LINE in tables and _LINE_INDEX not in {i["name"] for i in inspector.get_indexes(_LINE)}:
        op.create_index(_LINE_INDEX, _LINE, ["estimate_id", "source_bond_id"], unique=True)


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if _LINE in tables and _LINE_INDEX in {i["name"] for i in inspector.get_indexes(_LINE)}:
        op.drop_index(_LINE_INDEX, table_name=_LINE)
    for table, columns in _columns().items():
        if table not in tables:
            continue
        present = {c["name"] for c in inspector.get_columns(table)}
        for column in columns:
            if column.name in present:
                op.drop_column(table, column.name)
