# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""boq position quantity factor: net quantity, factor and its reason

Additive nullable columns only, no data rewrite: an existing line keeps its
quantity as entered directly (net_quantity NULL), so nothing is re-priced.

Revision ID: vqf01_boq_quantity_factor
Revises: vinv01_invoice_category_docs
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vqf01_boq_quantity_factor"
down_revision: str | Sequence[str] | None = "vinv01_invoice_category_docs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_T = "oe_boq_position"
_COLUMNS = (
    ("net_quantity", sa.String(50)),
    ("quantity_factor", sa.String(20)),
    ("quantity_factor_note", sa.String(500)),
)


def upgrade() -> None:
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_T)}
    for name, type_ in _COLUMNS:
        if name not in existing:
            op.add_column(_T, sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_T)}
    with op.batch_alter_table(_T) as batch:
        for name, _type in reversed(_COLUMNS):
            if name in existing:
                batch.drop_column(name)
