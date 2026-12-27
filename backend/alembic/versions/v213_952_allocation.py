# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""the share of a BOQ position each payment line covers

A new, empty table. A line linked to one position in its metadata keeps that
link and needs no row here.

Revision ID: v213_952_allocation
Revises: v212d_claim_quantity_recorded
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "v213_952_allocation"
down_revision: str | Sequence[str] | None = "v212d_claim_quantity_recorded"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "oe_contracts_sov_allocation"
_INDEXED = ("contract_id", "contract_line_id", "boq_position_id")


def upgrade() -> None:
    if _TABLE in sa.inspect(op.get_bind()).get_table_names():
        return
    now = sa.text("CURRENT_TIMESTAMP")
    op.create_table(
        _TABLE,
        sa.Column("id", GUID(), nullable=False),
        sa.Column("contract_id", GUID(), nullable=False),
        sa.Column("contract_line_id", GUID(), nullable=False),
        sa.Column("boq_position_id", GUID(), nullable=False),
        sa.Column("basis", sa.String(10), nullable=False, server_default="percent"),
        sa.Column("share_percent", sa.Numeric(10, 6), nullable=False),
        sa.Column("amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("source_total", sa.Numeric(18, 4), nullable=False),
        sa.Column("source_currency", sa.String(3), nullable=False, server_default=""),
        sa.Column("source_quantity", sa.String(50), nullable=False, server_default="0"),
        sa.Column("source_unit", sa.String(20), nullable=False, server_default=""),
        sa.Column("source_ordinal", sa.String(50), nullable=False, server_default=""),
        sa.Column("source_version", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=now),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{_TABLE}")),
        sa.ForeignKeyConstraint(
            ["contract_id"],
            ["oe_contracts_contract.id"],
            name=op.f("fk_oe_contracts_sov_allocation_contract_id_oe_contracts_b5ab"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["contract_line_id"],
            ["oe_contracts_contract_line.id"],
            name=op.f("fk_oe_contracts_sov_allocation_contract_line_id_oe_cont_b7ff"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("contract_line_id", "boq_position_id", name="uq_oe_contracts_sov_allocation_line_position"),
    )
    for column in _INDEXED:
        op.create_index(op.f(f"ix_{_TABLE}_{column}"), _TABLE, [column])


def downgrade() -> None:
    if _TABLE in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table(_TABLE)
