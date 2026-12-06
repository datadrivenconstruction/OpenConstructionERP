"""One design match session per project.

Adds a partial unique index on ``oe_match_elements_session (project_id) WHERE
source = 'design'``. Older duplicates (from concurrent estimates) are archived
under source ``design_dup`` so the index can be built. The session that already
owns BOQ positions stays (the newest when several or none do).

Revision ID: vdsn02_design_session_unique
Revises: cde_n18_project_organisations
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vdsn02_design_session_unique"
down_revision: str | Sequence[str] | None = "vdsn02_design_revision_project_uid"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "oe_match_elements_session"
_GROUPS = "oe_match_elements_group"
_INDEX = "uq_match_session_design_project"
_WHERE = sa.text("source = 'design'")


def _present(inspector: sa.engine.reflection.Inspector) -> tuple[bool, bool]:
    if _TABLE not in inspector.get_table_names():
        return False, False
    return True, any(i["name"] == _INDEX for i in inspector.get_indexes(_TABLE))


# data-rewrite-ack: table=oe_match_elements_session growth=tenure rows=at most one duplicate design session per project, archived once so the unique index can be built
# boot-repair: gap - archives duplicate design sessions so the partial unique index can be created; the boot heal creates indexes and cannot do the archive half, so on a database already holding duplicates the index is refused
def upgrade() -> None:
    bind = op.get_bind()
    has_table, has_index = _present(sa.inspect(bind))
    if not has_table or has_index:
        return
    rows = bind.execute(
        sa.text(f"SELECT id, project_id FROM {_TABLE} WHERE source = 'design' ORDER BY created_at DESC, id DESC")
    ).fetchall()
    if _GROUPS in sa.inspect(bind).get_table_names():
        used = {
            r[0]
            for r in bind.execute(
                sa.text(f"SELECT DISTINCT session_id FROM {_GROUPS} WHERE boq_position_id IS NOT NULL")
            )
        }
        # Stable: a session with applied positions first, newest first within each class.
        rows = sorted(rows, key=lambda r: r[0] not in used)
    seen: set = set()
    for row_id, project_id in rows:
        if project_id in seen:
            bind.execute(
                sa.text(f"UPDATE {_TABLE} SET source = 'design_dup', is_archived = :t WHERE id = :id"),
                {"id": row_id, "t": True},
            )
        seen.add(project_id)
    op.create_index(_INDEX, _TABLE, ["project_id"], unique=True, postgresql_where=_WHERE, sqlite_where=_WHERE)


def downgrade() -> None:
    has_table, has_index = _present(sa.inspect(op.get_bind()))
    if has_table and has_index:
        op.drop_index(_INDEX, table_name=_TABLE)
