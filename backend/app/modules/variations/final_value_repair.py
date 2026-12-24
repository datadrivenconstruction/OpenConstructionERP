# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Restate final account values stored net of retention as gross.

Up to 21.0.0 ``final_value`` had the retention still held taken off. It is now
the gross contract value and ``amount_due`` takes the retention off, so an old
row has it deducted twice. Closed accounts are never recomputed, so nothing
else corrects them. This is the boot-path half of ``vvar01_final_value_gross``
and sets the same value: original + variations + daywork + claims.

Which rows
----------
A row is rewritten only when its value is the old net formula applied to its
own components and is not the gross one. The rewritten row is gross, so it no
longer matches and no marker is needed. A value that fits neither formula was
not written by the old recompute; it is logged and left alone.

Rounding
--------
The components are ``NUMERIC(18, 2)``, but 21.0.0 computed the value of a newly
created account from the amounts as typed. With a third decimal (KWD, BHD) the
stored value can therefore differ from the sum of the stored components:
by up to 0.02 for the net formula (three typed amounts and the result, half a
cent each) and by up to 0.01 for the gross one (one typed amount and the result).
A value within the gross bound is always treated as right.
"""

from __future__ import annotations

import logging
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.variations.models import FinalAccount

logger = logging.getLogger(__name__)

_NET_ROUNDING = Decimal("0.02")
_GROSS_ROUNDING = Decimal("0.01")


def _dec(value: object) -> Decimal:
    return Decimal("0") if value is None else Decimal(str(value))


async def repair_net_final_values(session: AsyncSession) -> int:
    """Rewrite final accounts whose value still has the held retention taken off.

    Args:
        session: An open session. The caller commits; the repair registry does.

    Returns:
        Number of rows rewritten, 0 on every pass after the first.
    """
    # With nothing still held the two formulas agree and there is nothing to restate.
    rows = (
        await session.execute(
            select(
                FinalAccount.id,
                FinalAccount.project_id,
                FinalAccount.status,
                FinalAccount.original_contract_value,
                FinalAccount.variations_total,
                FinalAccount.daywork_total,
                FinalAccount.claims_total,
                FinalAccount.retention_held,
                FinalAccount.retention_released,
                FinalAccount.final_value,
            ).where(FinalAccount.retention_held != FinalAccount.retention_released)
        )
    ).all()

    repaired = 0
    for row in rows:
        stored = _dec(row.final_value)
        gross = (
            _dec(row.original_contract_value)
            + _dec(row.variations_total)
            + _dec(row.daywork_total)
            + _dec(row.claims_total)
        )
        if abs(stored - gross) <= _GROSS_ROUNDING:
            continue
        net = gross - _dec(row.retention_held) + _dec(row.retention_released)
        if abs(stored - net) > _NET_ROUNDING:
            logger.info(
                "Left final account %s (project %s, %s) at %s: neither the gross value %s nor the old net value %s.",
                row.id,
                row.project_id,
                row.status,
                stored,
                gross,
                net,
            )
            continue
        # updated_at is pinned because its onupdate would date a signed record to
        # this restart. The old value in WHERE protects a concurrent edit.
        result = await session.execute(
            update(FinalAccount)
            .where(FinalAccount.id == row.id, FinalAccount.final_value == row.final_value)
            .values(final_value=gross, updated_at=FinalAccount.updated_at)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount:
            repaired += 1
            logger.info(
                "Restated final account %s (project %s, %s): final_value %s -> %s, gross of retention.",
                row.id,
                row.project_id,
                row.status,
                stored,
                gross,
            )
    return repaired
