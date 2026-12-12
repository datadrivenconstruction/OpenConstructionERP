"""Webhook time entries: per-source field map and external-id idempotency refs.

Adds ``oe_webhook_leads_time_map`` (one JSON field map per source) and
``oe_webhook_leads_time_ref`` (external id -> created timesheet). Existing
tables are untouched. Idempotent: skips tables that already exist.

Revision ID: vtw02_webhook_time_entries
Revises: vsch05_activity_actual_dates
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "vtw02_webhook_time_entries"
down_revision: Union[str, Sequence[str], None] = "vsch06_schedule_logic_review"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SOURCE = "oe_webhook_leads_source"
_MAP = "oe_webhook_leads_time_map"
_REF = "oe_webhook_leads_time_ref"


def _ts_columns() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def _source_fk() -> sa.Column:
    return sa.Column(
        "source_id", sa.String(length=36), sa.ForeignKey(f"{_SOURCE}.id", ondelete="CASCADE"), nullable=False
    )


def upgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    if _MAP not in names:
        op.create_table(
            _MAP,
            sa.Column("id", sa.String(length=36), primary_key=True),
            *_ts_columns(),
            _source_fk(),
            sa.Column("field_map", sa.JSON(), nullable=False, server_default="{}"),
            sa.UniqueConstraint("source_id", name="uq_oe_webhook_leads_time_map_source_id"),
        )
    if _REF not in names:
        op.create_table(
            _REF,
            sa.Column("id", sa.String(length=36), primary_key=True),
            *_ts_columns(),
            _source_fk(),
            sa.Column("external_id", sa.String(length=255), nullable=False),
            sa.Column("timesheet_id", sa.String(length=36), nullable=False),
            sa.Column("line_id", sa.String(length=36), nullable=True),
            sa.UniqueConstraint("source_id", "external_id", name="uq_oe_webhook_leads_time_ref_ext"),
        )
        op.create_index("ix_oe_webhook_leads_time_ref_source_id", _REF, ["source_id"])


def downgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    if _REF in names:
        op.drop_table(_REF)
    if _MAP in names:
        op.drop_table(_MAP)
