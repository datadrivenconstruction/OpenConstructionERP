# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Read tool for one schedule activity (the schedule overview is ``get_schedule``)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.mcp.auth import McpPrincipal
from app.modules.mcp.registry import register_read_tool
from app.modules.mcp.tools import _PROJECT_ID, McpTool, ToolError, ToolOutcome, _schema, _uuid_arg, require_project


async def _get_activity(session: AsyncSession, args: dict[str, Any], principal: McpPrincipal) -> ToolOutcome:
    from app.modules.erp_chat.project_reads import critical_flag
    from app.modules.schedule.models import Activity, Schedule

    project_id = _uuid_arg(args, "project_id")
    await require_project(session, project_id, principal)
    activity = await session.get(Activity, _uuid_arg(args, "activity_id"))
    schedule = await session.get(Schedule, activity.schedule_id) if activity is not None else None
    if activity is None or schedule is None or schedule.project_id != project_id:
        raise ToolError("activity_not_found", "Activity not found in this project.")
    data = {
        "id": str(activity.id),
        "schedule": {"id": str(schedule.id), "name": schedule.name},
        "code": activity.activity_code,
        "name": activity.name,
        "wbs_code": activity.wbs_code,
        "start_date": activity.start_date,
        "end_date": activity.end_date,
        "duration_days": activity.duration_days,
        "progress_pct": activity.progress_pct,
        "status": activity.status,
        "total_float": activity.total_float,
        "is_critical": critical_flag(activity.is_critical, activity.total_float),
    }
    return ToolOutcome(
        data={"project_id": str(project_id), "activity": data},
        summary=f"Activity '{activity.name}': {activity.progress_pct}% done.",
        project_id=str(project_id),
    )


register_read_tool(
    McpTool(
        name="get_activity",
        title="Get a schedule activity",
        description=(
            "One schedule activity: dates, duration, progress, float and whether it is on the critical path (null "
            "while the critical path has not been calculated)."
        ),
        input_schema=_schema(
            {"project_id": _PROJECT_ID, "activity_id": {"type": "string", "format": "uuid"}},
            ["project_id", "activity_id"],
        ),
        kind="read",
        handler=_get_activity,
        permissions=("schedule.read",),
        modules=("oe_schedule",),
        stage="revise",
        keywords=("task", "wbs", "float"),
    )
)
