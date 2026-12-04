"""Design: shared intent texts and the editor's last save problem.

Guarded: tables built from the models on first start are left alone.

Revision ID: vdsn02_design_intents
Revises: cde_n18_project_organisations
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vdsn02_design_intents"
down_revision: str | Sequence[str] | None = "cde_n18_project_organisations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("oe_design_intent", "oe_design_save_problem")


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    from app.database import Base
    from app.modules.design import models  # noqa: F401 - registers the tables on Base.metadata

    for table in Base.metadata.sorted_tables:
        if table.name in _TABLES and not insp.has_table(table.name):
            table.create(bind)


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for name in reversed(_TABLES):
        if insp.has_table(name):
            op.drop_table(name)
