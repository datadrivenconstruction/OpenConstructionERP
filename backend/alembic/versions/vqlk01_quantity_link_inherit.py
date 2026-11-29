# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Quantity link - inherit the elements of a BIM-linked section (Issue #592).

Adds two columns to ``oe_boq_quantity_link``:

* ``element_source`` (String(16), NOT NULL, server_default 'own') - 'own'
  reads the link's own ``element_stable_ids`` (the behaviour so far);
  'inherit' reads the elements of the nearest ancestor section linked to the
  model, at compute time.
* ``variable_overrides`` (JSON, NOT NULL, server_default '{}') - formula
  variables the estimator imposes, which win over the element's own value.

Strictly additive: both columns carry a server_default, so existing rows read
as before with no data rewrite.

This migration MUST be RUN (``alembic upgrade``), not merely stamped: prod
builds the schema with ``create_all`` + ``alembic stamp <head>``, and
create_all never adds columns to an already-existing table, so a stamp-only
deploy would leave the columns missing.

Idempotent - inspector-guarded so a re-run on a partially-migrated DB skips
already-present columns.

Revision ID: vqlk01_quantity_link_inherit
Revises: vpo02_po_lines_allocations_release
Create Date: 2026-11-29
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vqlk01_quantity_link_inherit"
down_revision: str | Sequence[str] | None = "vpo02_po_lines_allocations_release"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _safe_ident(name: str) -> str:
    if not isinstance(name, str) or not _IDENT_RE.match(name):
        raise ValueError(f"unsafe SQL identifier: {name!r}")
    return name


_TABLE = _safe_ident("oe_boq_quantity_link")
_COL_SOURCE = _safe_ident("element_source")
_COL_OVERRIDES = _safe_ident("variable_overrides")


def _has_table(inspector: sa.engine.reflection.Inspector, name: str) -> bool:
    return name in inspector.get_table_names()


def _has_column(inspector: sa.engine.reflection.Inspector, table: str, column: str) -> bool:
    if not _has_table(inspector, table):
        return False
    return any(c["name"] == column for c in inspector.get_columns(table))


def upgrade() -> None:
    """Add ``element_source`` + ``variable_overrides`` (idempotent)."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not _has_table(inspector, _TABLE):
        return
    if not _has_column(inspector, _TABLE, _COL_SOURCE):
        op.add_column(
            _TABLE,
            sa.Column(_COL_SOURCE, sa.String(length=16), nullable=False, server_default="own"),
        )
    if not _has_column(inspector, _TABLE, _COL_OVERRIDES):
        op.add_column(
            _TABLE,
            sa.Column(_COL_OVERRIDES, sa.JSON(), nullable=False, server_default="{}"),
        )


def downgrade() -> None:
    """Drop both columns (batch mode for SQLite compatibility)."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    has_source = _has_column(inspector, _TABLE, _COL_SOURCE)
    has_overrides = _has_column(inspector, _TABLE, _COL_OVERRIDES)
    if has_source or has_overrides:
        with op.batch_alter_table(_TABLE) as batch_op:
            if has_overrides:
                batch_op.drop_column(_COL_OVERRIDES)
            if has_source:
                batch_op.drop_column(_COL_SOURCE)
