# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue location anchors on RFI, NCR, inspection, task and punch rows.

Adds to ``oe_rfi_rfi``, ``oe_ncr_ncr``, ``oe_inspections_inspection`` and
``oe_tasks_task``:

* ``location_anchor`` (JSON, NULL) - the sheet and/or model anchor of the record.
* ``anchor_document_id`` (String(36), NULL, indexed) - the anchored sheet's
  document id, so a sheet view finds its pins through an index.

Adds ``location_anchor`` to ``oe_punchlist_item`` (its sheet pin already lives
in ``document_id`` / ``page`` / ``location_x`` / ``location_y``) and indexes
``oe_punchlist_item.document_id``.

Strictly additive and nullable: existing rows read as "not pinned". Idempotent:
inspector-guarded so a re-run on a partially migrated database skips what is
already there.

Revision ID: cde_n5_issue_location_anchors
Revises: vqlk01_quantity_link_inherit
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "cde_n5_issue_location_anchors"
down_revision: str | Sequence[str] | None = "vqlk01_quantity_link_inherit"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ANCHORED_TABLES = ("oe_rfi_rfi", "oe_ncr_ncr", "oe_inspections_inspection", "oe_tasks_task")
_PUNCH = "oe_punchlist_item"


def _columns(inspector: sa.engine.reflection.Inspector, table: str) -> set[str] | None:
    if table not in inspector.get_table_names():
        return None
    return {c["name"] for c in inspector.get_columns(table)}


def _indexes(inspector: sa.engine.reflection.Inspector, table: str) -> set[str]:
    return {ix["name"] for ix in inspector.get_indexes(table)}


def upgrade() -> None:
    """Add the anchor columns and indexes (idempotent)."""
    inspector = sa.inspect(op.get_bind())
    for table in _ANCHORED_TABLES:
        cols = _columns(inspector, table)
        if cols is None:
            continue
        if "location_anchor" not in cols:
            op.add_column(table, sa.Column("location_anchor", sa.JSON(), nullable=True))
        if "anchor_document_id" not in cols:
            op.add_column(table, sa.Column("anchor_document_id", sa.String(length=36), nullable=True))
        index = f"ix_{table}_anchor_document_id"
        if index not in _indexes(inspector, table):
            op.create_index(index, table, ["anchor_document_id"])
    cols = _columns(inspector, _PUNCH)
    if cols is not None:
        if "location_anchor" not in cols:
            op.add_column(_PUNCH, sa.Column("location_anchor", sa.JSON(), nullable=True))
        index = f"ix_{_PUNCH}_document_id"
        if index not in _indexes(inspector, _PUNCH):
            op.create_index(index, _PUNCH, ["document_id"])


def downgrade() -> None:
    """Drop the anchor columns and indexes."""
    inspector = sa.inspect(op.get_bind())
    for table in _ANCHORED_TABLES:
        cols = _columns(inspector, table)
        if cols is None:
            continue
        index = f"ix_{table}_anchor_document_id"
        if index in _indexes(inspector, table):
            op.drop_index(index, table_name=table)
        for col in ("anchor_document_id", "location_anchor"):
            if col in cols:
                op.drop_column(table, col)
    cols = _columns(inspector, _PUNCH)
    if cols is not None:
        index = f"ix_{_PUNCH}_document_id"
        if index in _indexes(inspector, _PUNCH):
            op.drop_index(index, table_name=_PUNCH)
        if "location_anchor" in cols:
            op.drop_column(_PUNCH, "location_anchor")
