# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Boot-path data repairs owned by the guarantees register.

Imported by :func:`app.core.data_repairs.discover_data_repairs`, which is what
makes the registration below take effect. Nothing else imports this file.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.core.data_repairs import DataRepair, register_data_repair

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


async def _run_payment_bond_type(session: AsyncSession) -> int:
    """Give a register entry back the payment bond type its contract row still states.

    ``vg01_guarantees_register`` copied a contract's payment bond into the
    register as a performance bond and left the contract row as it was, so the
    two disagree and the contract row is the original. Once the register wrote
    that row again, or when the bond was added after the register existed, both
    say performance bond and nothing stored tells it from a real one: those
    stay as they are, for a person to correct.
    """
    from sqlalchemy import select, update

    from app.modules.contracts.models import ContractSecurity
    from app.modules.guarantees.models import Guarantee

    proven = select(ContractSecurity.guarantee_id).where(
        ContractSecurity.guarantee_id == Guarantee.id,
        ContractSecurity.id == Guarantee.contract_security_id,
        ContractSecurity.security_type == "payment_bond",
    )
    result = await session.execute(
        update(Guarantee)
        .where(Guarantee.guarantee_type == "performance_bond", proven.exists())
        .values(guarantee_type="payment_bond")
        .execution_options(synchronize_session=False)
    )
    changed = result.rowcount or 0
    if changed:
        logger.info("Restored the payment bond type on %d guarantee(s) from their contract row.", changed)
    return changed


#: Nature ``always_wrong``: a payment bond never was a performance bond, and the
#: first payment gate accepted it as one. Idempotent: a repaired entry no longer
#: matches, and the register now projects the type it holds.
GUARANTEE_PAYMENT_BOND_TYPE = register_data_repair(
    DataRepair(
        repair_id="guarantee_payment_bond_type",
        revision="",
        summary="Restore the payment bond type on register entries whose contract row still says payment bond",
        run=_run_payment_bond_type,
        nature="always_wrong",
    )
)
