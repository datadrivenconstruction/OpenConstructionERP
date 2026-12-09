# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Boot-path data repairs owned by the design management module.

Imported by :func:`app.core.data_repairs.discover_data_repairs`, which is what
makes the registration below take effect.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.core.data_repairs import DataRepair, register_data_repair

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

_DELIVERABLE = "oe_design_deliverable"
_SETUP = "oe_design_setup"

#: Literals copied from ``cde_n2_design_sheet_sets``, which added these columns.
_DELIVERABLE_COLUMNS = {"completeness_state": "'no_plan'", "completeness": "'{}'"}
_SETUP_COLUMNS = {"completeness_gate": "'warn'"}


async def _run(session: AsyncSession) -> int:
    from app.core.not_null_repair import tighten_not_null

    rewritten = await tighten_not_null(session, _DELIVERABLE, _DELIVERABLE_COLUMNS)
    return rewritten + await tighten_not_null(session, _SETUP, _SETUP_COLUMNS)


#: Nature ``always_wrong``: the models declare these NOT NULL; the boot heal of
#: an upgrade from a release before the sheet sets added them nullable, which
#: held ``/api/health`` at degraded. NULL reads as the default, so the row is
#: repaired in place.
DESIGN_COMPLETENESS_NOT_NULL = register_data_repair(
    DataRepair(
        repair_id="design_completeness_not_null",
        revision="vdsn04_design_completeness_not_null",
        summary="Backfill and re-tighten the sheet-set completeness columns the boot heal left nullable",
        run=_run,
        nature="always_wrong",
    )
)
