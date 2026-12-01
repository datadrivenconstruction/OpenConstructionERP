# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Meeting minutes become revisioned and carry their stored CDE document.

``oe_meetings_minutes`` held one row per meeting. A correction after issue is a
new revision row, so the unique key moves from ``meeting_id`` to
``(meeting_id, revision_number)``, and each row remembers the Documents hub row,
CDE container and CDE revision the issued PDF was stored as.

Guarded: a database where the table was never created (it is built from the
models on first start) is left alone.

Revision ID: cde_n20_meeting_minutes_revisions
Revises: vqlk01_quantity_link_inherit
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "cde_n20_meeting_minutes_revisions"
down_revision: Union[str, Sequence[str], None] = "vqlk01_quantity_link_inherit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "oe_meetings_minutes"
_OLD_UQ = "uq_oe_meetings_minutes_meeting_id"
_NEW_UQ = "uq_oe_meetings_minutes_meeting_revision"
_IX_DOC = "ix_oe_meetings_minutes_document_id"

_COLUMNS: list[tuple[str, sa.types.TypeEngine, dict]] = [
    ("revision_number", sa.Integer(), {"nullable": False, "server_default": "1"}),
    ("is_current", sa.Boolean(), {"nullable": False, "server_default": sa.true()}),
    ("change_summary", sa.Text(), {"nullable": True}),
    ("document_id", sa.String(36), {"nullable": True}),
    ("cde_container_id", sa.String(36), {"nullable": True}),
    ("cde_revision_id", sa.String(36), {"nullable": True}),
    ("storage_folder", sa.String(500), {"nullable": True}),
]


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _TABLE not in insp.get_table_names():
        return
    existing = {c["name"] for c in insp.get_columns(_TABLE)}
    for name, type_, kw in _COLUMNS:
        if name not in existing:
            op.add_column(_TABLE, sa.Column(name, type_, **kw))
    uniques = {u.get("name") for u in insp.get_unique_constraints(_TABLE)}
    if _OLD_UQ in uniques:
        op.drop_constraint(_OLD_UQ, _TABLE, type_="unique")
    if _NEW_UQ not in uniques:
        op.create_unique_constraint(_NEW_UQ, _TABLE, ["meeting_id", "revision_number"])
    if _IX_DOC not in {i["name"] for i in insp.get_indexes(_TABLE)}:
        op.create_index(_IX_DOC, _TABLE, ["document_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _TABLE not in insp.get_table_names():
        return
    if _IX_DOC in {i["name"] for i in insp.get_indexes(_TABLE)}:
        op.drop_index(_IX_DOC, table_name=_TABLE)
    if _NEW_UQ in {u.get("name") for u in insp.get_unique_constraints(_TABLE)}:
        op.drop_constraint(_NEW_UQ, _TABLE, type_="unique")
    existing = {c["name"] for c in insp.get_columns(_TABLE)}
    for name, _t, _kw in reversed(_COLUMNS):
        if name in existing:
            op.drop_column(_TABLE, name)
