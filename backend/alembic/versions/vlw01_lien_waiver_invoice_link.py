# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""lien waiver invoice link - ``invoice_id`` on ``oe_subcontractors_lien_waiver``.

A waiver filed against a pay application is also tied to the payable raised from it, so the
payable shows which waivers cover it. Nullable soft link (no foreign key), inspector-guarded.

Revision ID: vlw01_lien_waiver_invoice_link
Revises: vsol03_solicitation_estimates
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.database import GUID

revision: str = "vlw01_lien_waiver_invoice_link"
down_revision: str | Sequence[str] | None = "vsol03_solicitation_estimates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_T = "oe_subcontractors_lien_waiver"
_IX = "ix_oe_subcontractors_lien_waiver_invoice_id"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _T not in insp.get_table_names():
        return
    if "invoice_id" not in {c["name"] for c in insp.get_columns(_T)}:
        op.add_column(_T, sa.Column("invoice_id", GUID(), nullable=True))
    if _IX not in {i["name"] for i in insp.get_indexes(_T)}:
        op.create_index(_IX, _T, ["invoice_id"])


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _T not in insp.get_table_names():
        return
    if _IX in {i["name"] for i in insp.get_indexes(_T)}:
        op.drop_index(_IX, table_name=_T)
    if "invoice_id" in {c["name"] for c in insp.get_columns(_T)}:
        op.drop_column(_T, "invoice_id")
