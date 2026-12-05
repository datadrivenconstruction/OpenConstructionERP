"""One optional representative image per BOQ position (issue #601).

Adds ``oe_boq_position.image_document_id``, a soft reference to a Documents hub
row of the same project. Guarded: tables built from the models are left alone.

Revision ID: boq_img01_position_image
Revises: cde_n18_project_organisations
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "boq_img01_position_image"
down_revision: str | Sequence[str] | None = "cde_n18_project_organisations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "oe_boq_position"
_COLUMN = "image_document_id"
_INDEX = "ix_oe_boq_position_image_document_id"


def _columns(inspector: sa.engine.reflection.Inspector) -> set[str]:
    if _TABLE not in inspector.get_table_names():
        return set()
    return {c["name"] for c in inspector.get_columns(_TABLE)}


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    cols = _columns(inspector)
    if not cols or _COLUMN in cols:
        return
    op.add_column(_TABLE, sa.Column(_COLUMN, GUID(), nullable=True))
    op.create_index(_INDEX, _TABLE, [_COLUMN])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _COLUMN not in _columns(inspector):
        return
    op.drop_index(_INDEX, table_name=_TABLE)
    op.drop_column(_TABLE, _COLUMN)
