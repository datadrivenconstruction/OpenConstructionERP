# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""design: the editor's project number on each revision (``project_uid``).

A nullable column on ``oe_design_revision``; the first stored number binds the project and a later upload with
another one is refused. Guarded: a column already built from the models is left alone.

Revision ID: vdsn02_design_revision_project_uid
Revises: cde_n18_project_organisations
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vdsn02_design_revision_project_uid"
down_revision: str | Sequence[str] | None = "cde_n18_project_organisations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_T = "oe_design_revision"
_C = "project_uid"


def _has_column(inspector: sa.engine.reflection.Inspector) -> bool:
    return _T in inspector.get_table_names() and any(c["name"] == _C for c in inspector.get_columns(_T))


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if _T in inspector.get_table_names() and not _has_column(inspector):
        op.add_column(_T, sa.Column(_C, sa.String(64), nullable=True))


def downgrade() -> None:
    if _has_column(sa.inspect(op.get_bind())):
        op.drop_column(_T, _C)
