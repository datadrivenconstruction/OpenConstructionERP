# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""KPI: document-control findings still waiting for a person (pending document controller drafts)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.bi_dashboards.kpis import KPIComputation, register_kpi


@register_kpi(
    "document_control_open_findings",
    name="Open document control findings",
    unit="count",
    category="quality",
    source_modules=["project_skills", "ai_agents", "cde"],
    target_default=Decimal("0"),
    description="Pending document controller drafts: names, status codes or sheets that break the project rules.",
)
async def document_control_open_findings_kpi(
    session: AsyncSession,
    project_id: uuid.UUID | None = None,
    allowed_project_ids: set[uuid.UUID] | None = None,
    **_: Any,
) -> KPIComputation:
    from app.modules.ai_agents.models import AgentDraft

    if allowed_project_ids is not None and not allowed_project_ids:
        return KPIComputation(value=Decimal("0"), unit="count", source_record_count=0)
    stmt = select(func.count()).where(AgentDraft.agent_name == "document_controller", AgentDraft.status == "pending")
    if project_id is not None:
        stmt = stmt.where(AgentDraft.project_id == project_id)
    elif allowed_project_ids is not None:
        stmt = stmt.where(AgentDraft.project_id.in_(allowed_project_ids))
    count = int((await session.execute(stmt)).scalar() or 0)
    return KPIComputation(value=Decimal(count), unit="count", source_record_count=count)
