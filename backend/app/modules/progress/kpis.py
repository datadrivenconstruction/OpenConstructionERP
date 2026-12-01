# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Zone progress KPIs, registered with the BI dashboard registry when the progress module starts."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.bi_dashboards.kpis import KPIComputation, _scope_portfolio, register_kpi


async def _summaries(
    session: AsyncSession | None,
    project_id: uuid.UUID | None,
    allowed_project_ids: set[uuid.UUID] | None,
) -> list[dict[str, Any]]:
    """Leaf zone rows of every project in scope."""
    if session is None:
        return []
    from app.modules.locations.models import ProjectLocation
    from app.modules.progress.zones import ZoneProgressService

    if project_id is not None:
        project_ids = [project_id]
    else:
        stmt = _scope_portfolio(
            select(ProjectLocation.project_id).distinct(), ProjectLocation.project_id, None, allowed_project_ids
        )
        project_ids = list((await session.execute(stmt)).scalars().all())
    rows: list[dict[str, Any]] = []
    zones = ZoneProgressService(session)
    for pid in project_ids:
        summary = await zones.summary(pid)
        rows += [z for z in summary["zones"] if z["is_leaf"]]
    return rows


@register_kpi(
    "zone_progress_avg",
    name="Progress by zone",
    unit="percent",
    category="schedule",
    source_modules=["progress", "locations"],
    description="Mean actual percent complete over leaf zones that have readings.",
)
async def zone_progress_avg_kpi(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    **_: Any,
) -> KPIComputation:
    """Mean actual percent over measured leaf zones; per-zone figures in the breakdown."""
    rows = [z for z in await _summaries(session, project_id, allowed_project_ids) if z["actual_pct"] is not None]
    if not rows:
        return KPIComputation(unit="percent", unavailable_reason="no_zone_readings")
    value = sum(Decimal(str(z["actual_pct"])) for z in rows) / len(rows)
    return KPIComputation(
        value=value.quantize(Decimal("0.01")),
        unit="percent",
        source_record_count=len(rows),
        breakdown={"zones": {z["code"]: z["actual_pct"] for z in rows}},
    )


@register_kpi(
    "zones_behind_plan",
    name="Zones behind plan",
    unit="count",
    category="schedule",
    source_modules=["progress", "locations"],
    description="Leaf zones whose actual percent is below the planned percent of the current period.",
)
async def zones_behind_plan_kpi(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    **_: Any,
) -> KPIComputation:
    """Count of leaf zones behind their plan; the zones and their gap in the breakdown."""
    rows = await _summaries(session, project_id, allowed_project_ids)
    behind = [z for z in rows if z["behind_plan"]]
    return KPIComputation(
        value=Decimal(len(behind)),
        unit="count",
        source_record_count=len([z for z in rows if z["planned_pct"] is not None]),
        breakdown={"zones": {z["code"]: {"actual": z["actual_pct"], "planned": z["planned_pct"]} for z in behind}},
    )
