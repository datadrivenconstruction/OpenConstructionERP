# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""Site notices and firm Word templates of document kinds.

Creates ``oe_site_notices_notice``, ``oe_site_notices_remark`` and
``oe_doc_templates_docx``. Every step is inspector-guarded, so running it on a
database whose tables came from the models is a no-op.

Revision ID: cde_n8_site_notices
Revises: vqlk01_quantity_link_inherit
Create Date: 2026-12-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "cde_n8_site_notices"
down_revision = "vqlk01_quantity_link_inherit"
branch_labels = None
depends_on = None

_TABLES = ("oe_doc_templates_docx", "oe_site_notices_notice", "oe_site_notices_remark")


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if all(insp.has_table(t) for t in _TABLES):
        return
    from app.database import Base
    from app.modules.doc_templates import models as _dt  # noqa: F401 - registers the tables on Base.metadata
    from app.modules.site_notices import models as _sn  # noqa: F401

    for name in _TABLES:
        if not insp.has_table(name):
            Base.metadata.tables[name].create(bind)


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for name in reversed(_TABLES):
        if insp.has_table(name):
            op.drop_table(name)
