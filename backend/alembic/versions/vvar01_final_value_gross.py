# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""variations final account: final_value becomes the gross contract value.

Data only, no schema change. ``final_value`` used to have the retention still
held taken off; it now holds original + variations + daywork + claims, and
the API derives ``amount_due`` from it. Rewrites every stored row, closed ones
included, from its own frozen components, so the result is idempotent.
Arithmetic runs in Decimal in Python because SQLite stores money as text.

Revision ID: vvar01_final_value_gross
Revises: vsol03_solicitation_estimates
Create Date: 2026-12-20
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

import sqlalchemy as sa
from alembic import op

revision: str = "vvar01_final_value_gross"
down_revision: str | Sequence[str] | None = "vsol03_solicitation_estimates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_T = "oe_variations_final_account"

# data-rewrite-ack: table=oe_variations_final_account growth=bounded rows=one final account per contract, a few per project
# boot-repair: gap - rows already closed keep the retention-net final_value on an install that boots without running this revision; the API derives amount_due from final_value, so they are re-derived on the next recompute


def _dec(value: object) -> Decimal:
    return Decimal("0") if value is None else Decimal(str(value))


def _rewrite(*, gross: bool) -> None:
    bind = op.get_bind()
    if _T not in set(sa.inspect(bind).get_table_names()):
        return
    rows = bind.execute(
        sa.text(
            f"SELECT id, original_contract_value, variations_total, daywork_total, claims_total, "  # noqa: S608
            f"retention_held, retention_released FROM {_T}"
        )
    ).fetchall()
    for row in rows:
        value = _dec(row[1]) + _dec(row[2]) + _dec(row[3]) + _dec(row[4])
        if not gross:
            value = value - _dec(row[5]) + _dec(row[6])
        bind.execute(
            sa.text(f"UPDATE {_T} SET final_value = :v WHERE id = :id"),  # noqa: S608
            {"v": str(value) if bind.dialect.name == "sqlite" else value, "id": row[0]},
        )


def upgrade() -> None:
    _rewrite(gross=True)


def downgrade() -> None:
    _rewrite(gross=False)
