# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""solicitation submission checklist, decision history the bond expiry notice, and the result link

Nothing is backfilled: a decision older than the history is shown from the
columns of ``oe_solicitation``, marked as recorded before the history was kept.
A ledger entry is linked to its solicitation by a person, never by guessing here.
The ledger prices get two more decimals for three-decimal currencies; the
downgrade rounds them back to two.

Revision ID: v213_860_bids
Revises: v212d_claim_quantity_recorded
Create Date: 2026-12-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "v213_860_bids"
down_revision: str | Sequence[str] | None = "v212d_claim_quantity_recorded"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ITEM = "oe_solicitation_requirement"
_EVENT = "oe_solicitation_event"
_SOLICITATION = "oe_solicitation"
_LEDGER = "oe_win_loss_entry"
_PRICES = {"our_price": False, "winning_price": True, "second_price": True}


def _base() -> list[sa.Column]:
    return [
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column(
            "solicitation_id",
            sa.String(36),
            sa.ForeignKey("oe_solicitation.id", ondelete="CASCADE"),
            nullable=False,
        ),
    ]


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str | None]:
    return {i["name"] for i in sa.inspect(op.get_bind()).get_indexes(table)}


def _price_type(wanted: sa.Numeric) -> None:
    current = {c["name"]: c["type"] for c in sa.inspect(op.get_bind()).get_columns(_LEDGER)}
    for name, nullable in _PRICES.items():
        if (current[name].precision, current[name].scale) != (wanted.precision, wanted.scale):
            op.alter_column(_LEDGER, name, type_=wanted, existing_type=current[name], existing_nullable=nullable)


def upgrade() -> None:
    present = _tables()
    if _ITEM not in present:
        op.create_table(
            _ITEM,
            *_base(),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False, server_default="other"),
            sa.Column("mandatory", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("due_timezone", sa.String(64), nullable=False, server_default="UTC"),
            sa.Column("responsible", sa.String(255), nullable=False, server_default=""),
            sa.Column("status", sa.String(20), nullable=False, server_default="open"),
            sa.Column("reason", sa.Text(), nullable=False, server_default=""),
            sa.Column("file_ref", sa.String(500), nullable=False, server_default=""),
            sa.Column("prepared_by", sa.String(36), nullable=True),
            sa.Column("checked_by", sa.String(36), nullable=True),
            sa.Column("created_by", sa.String(36), nullable=True),
        )
        op.create_index("ix_oe_solicitation_requirement_solicitation_id", _ITEM, ["solicitation_id"])
    if _EVENT not in present:
        op.create_table(
            _EVENT,
            *_base(),
            sa.Column("kind", sa.String(30), nullable=False),
            sa.Column("subject", sa.String(255), nullable=False, server_default=""),
            sa.Column("from_value", sa.String(255), nullable=False, server_default=""),
            sa.Column("to_value", sa.String(255), nullable=False, server_default=""),
            sa.Column("reason", sa.Text(), nullable=False, server_default=""),
            sa.Column("user_id", sa.String(36), nullable=True),
            sa.Column("user_name", sa.String(255), nullable=False, server_default=""),
            sa.Column("before_history", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("decided_on", sa.Date(), nullable=True),
        )
        op.create_index("ix_solicitation_event_sol_created", _EVENT, ["solicitation_id", "created_at"])
    if "bond_notice_days" not in _columns(_SOLICITATION):
        op.add_column(_SOLICITATION, sa.Column("bond_notice_days", sa.Integer(), nullable=True))
    if _LEDGER in present:
        if "solicitation_id" not in _columns(_LEDGER):
            op.add_column(_LEDGER, sa.Column("solicitation_id", sa.String(36), nullable=True))
        if "ux_win_loss_solicitation" not in _indexes(_LEDGER):
            op.create_index("ux_win_loss_solicitation", _LEDGER, ["solicitation_id"], unique=True)
        _price_type(sa.Numeric(20, 4))


def downgrade() -> None:
    present = _tables()
    if _LEDGER in present:
        _price_type(sa.Numeric(18, 2))
        if "ux_win_loss_solicitation" in _indexes(_LEDGER):
            op.drop_index("ux_win_loss_solicitation", table_name=_LEDGER)
        if "solicitation_id" in _columns(_LEDGER):
            op.drop_column(_LEDGER, "solicitation_id")
    if "bond_notice_days" in _columns(_SOLICITATION):
        op.drop_column(_SOLICITATION, "bond_notice_days")
    for table in (_EVENT, _ITEM):
        if table in present:
            op.drop_table(table)
