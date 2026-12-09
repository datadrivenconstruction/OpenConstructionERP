# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""company activity: site dimension, energy carrier, period and confirmation state

Revision ID: vesg01_company_activity_site
Revises: vsch05_activity_actual_dates
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "vesg01_company_activity_site"
down_revision: str | Sequence[str] | None = "vsch05_activity_actual_dates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_T = "oe_carbon_company_activity"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _T not in set(insp.get_table_names()):
        return
    have = {c["name"] for c in insp.get_columns(_T)}
    adds = [
        sa.Column("project_id", sa.String(36), sa.ForeignKey("oe_projects_project.id", ondelete="SET NULL")),
        sa.Column("carrier", sa.String(24), nullable=False, server_default=""),
        sa.Column("period", sa.String(7), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False, server_default="confirmed"),
        sa.Column("confidence", sa.Numeric(5, 3)),
        sa.Column("document_ref", sa.String(255), nullable=False, server_default=""),
        sa.Column("confirmed_by", sa.String(36)),
    ]
    for col in adds:
        if col.name not in have:
            op.add_column(_T, col)
    if "ix_oe_carbon_company_activity_project_id" not in {i["name"] for i in insp.get_indexes(_T)}:
        op.create_index("ix_oe_carbon_company_activity_project_id", _T, ["project_id"])


def downgrade() -> None:
    for name in ("project_id", "carrier", "period", "status", "confidence", "document_ref", "confirmed_by"):
        op.drop_column(_T, name)
