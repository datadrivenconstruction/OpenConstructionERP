# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site walk KPIs for executive dashboards, registered with ``bi_dashboards``.

Imported for its side effect by the photos module's ``on_startup``.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.bi_dashboards.kpis import KPIComputation, register_kpi
from app.modules.photos.walk_logic import walks_per_week

logger = logging.getLogger(__name__)

#: Window used when the caller gives no period.
DEFAULT_WEEKS = 4


def _window(period_start: date | None, period_end: date | None) -> tuple[date, date]:
    end = period_end or datetime.now(UTC).date()
    start = period_start or end - timedelta(days=DEFAULT_WEEKS * 7 - 1)
    return start, end


def _scope(project_id: uuid.UUID | None, allowed: set[uuid.UUID] | None) -> set[uuid.UUID] | None:
    if project_id is not None:
        return {project_id}
    return allowed


@register_kpi(
    "site_walks_per_week",
    name="Site walks per week",
    unit="count",
    category="quality",
    source_modules=["photos"],
    description="Completed 360 site walks per week over the period (default: last 4 weeks).",
)
async def site_walks_per_week_kpi(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    period_start: date | None = None,
    period_end: date | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    **_: Any,
) -> KPIComputation:
    """Average completed walks per ISO week in the period."""
    start, end = _window(period_start, period_end)
    try:
        from app.modules.photos.walks_repository import WalksRepository

        dates = await WalksRepository(session).walk_dates(_scope(project_id, allowed_project_ids), start, end)
    except Exception:  # noqa: BLE001 - a KPI read never raises at its caller
        logger.exception("site_walks_per_week: query failed")
        return KPIComputation(unit="count")
    stats = walks_per_week(dates, start, end)
    return KPIComputation(
        value=Decimal(str(stats["average"])),
        unit="count",
        source_record_count=stats["count"],
        breakdown={"weeks": stats["weeks"], "by_week": stats["by_week"]},
    )


@register_kpi(
    "site_walk_issues_raised",
    name="Issues raised from site walks",
    unit="count",
    category="quality",
    source_modules=["photos", "punchlist", "ncr", "rfi"],
    description="Punch items, NCRs and RFIs created from a 360 site walk point in the period.",
)
async def site_walk_issues_raised_kpi(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    period_start: date | None = None,
    period_end: date | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    **_: Any,
) -> KPIComputation:
    """Issues raised from walk points on walks dated in the period, by kind."""
    start, end = _window(period_start, period_end)
    try:
        from app.modules.photos.walks_repository import WalksRepository

        rows = await WalksRepository(session).walk_point_rows(_scope(project_id, allowed_project_ids), start, end)
    except Exception:  # noqa: BLE001 - a KPI read never raises at its caller
        logger.exception("site_walk_issues_raised: query failed")
        return KPIComputation(unit="count")
    by_kind: dict[str, int] = {}
    for _photo_id, issues in rows:
        for issue in issues:
            kind = str(issue.get("kind") or "other") if isinstance(issue, dict) else "other"
            by_kind[kind] = by_kind.get(kind, 0) + 1
    total = sum(by_kind.values())
    return KPIComputation(value=Decimal(total), unit="count", source_record_count=total, breakdown={"by_kind": by_kind})
