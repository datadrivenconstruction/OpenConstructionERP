# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Boot-path data repairs owned by the variations module.

Imported by :func:`app.core.data_repairs.discover_data_repairs`, which is what
makes the registration below take effect.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.data_repairs import DataRepair, register_data_repair

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


async def _run_final_value_gross(session: AsyncSession) -> int:
    """Imported inside so that importing this module costs only the registration."""
    from app.modules.variations.final_value_repair import repair_net_final_values

    return await repair_net_final_values(session)


#: Nature ``always_wrong``: ``amount_due`` takes the retention still held off
#: ``final_value``, so a value stored net of it is short by that amount again.
#: The account's components, retention and status are left as they were signed.
FINAL_ACCOUNT_VALUE_GROSS = register_data_repair(
    DataRepair(
        repair_id="variations_final_value_gross",
        revision="vvar01_final_value_gross",
        summary="Restate final account values stored net of retention as the gross contract value",
        run=_run_final_value_gross,
        nature="always_wrong",
    )
)
