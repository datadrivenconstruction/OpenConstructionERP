# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""projects: optional IANA time zone for the project's "today".

Nullable column, additive. NULL keeps the UTC day. Inspector-guarded.

Revision ID: vtz01_project_timezone
Revises: vres04_levelling_scenario
Create Date: 2026-12-20
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vtz01_project_timezone"
down_revision: str | Sequence[str] | None = "vres04_levelling_scenario"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_T = "oe_projects_project"
_C = "timezone"


def _columns() -> set[str]:
    inspector = sa.inspect(op.get_bind())
    if _T not in set(inspector.get_table_names()):
        return {_C}
    return {c["name"] for c in inspector.get_columns(_T)}


def upgrade() -> None:
    if _C in _columns():
        return
    op.add_column(_T, sa.Column(_C, sa.String(length=64), nullable=True))


def downgrade() -> None:
    if _C not in _columns():
        return
    with op.batch_alter_table(_T) as batch:
        batch.drop_column(_C)
