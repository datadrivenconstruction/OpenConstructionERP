# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Approved changes awaiting planning, under the shared ``/api/v1/schedule`` prefix.

* ``GET  /schedules/{id}/approved-changes``          - awaiting and handled changes;
* ``POST /schedules/{id}/approved-changes/handled``  - the planner marks changes as handled.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.schedule.approved_changes import ApprovedChangesService
from app.modules.schedule.schemas import ApprovedChangesHandledRequest, ApprovedChangesResponse
from app.modules.schedule.service import ScheduleService

approved_changes_router = APIRouter(tags=["schedule"])


@approved_changes_router.get(
    "/schedules/{schedule_id}/approved-changes",
    response_model=ApprovedChangesResponse,
    summary="Approved change orders with a time impact, awaiting planning or handled",
    dependencies=[Depends(RequirePermission("schedule.read"))],
)
async def list_approved_changes(
    schedule_id: uuid.UUID, session: SessionDep, user_id: CurrentUserId
) -> ApprovedChangesResponse:
    """Empty with ``working: false`` on a baseline, what-if, completed, frozen or archived schedule."""
    schedule = await ScheduleService(session).get_schedule(schedule_id)
    await verify_project_access(schedule.project_id, user_id, session)
    return await ApprovedChangesService(session).overview(schedule)


@approved_changes_router.post(
    "/schedules/{schedule_id}/approved-changes/handled",
    response_model=ApprovedChangesResponse,
    summary="Mark approved changes as handled in the schedule",
    dependencies=[Depends(RequirePermission("schedule.update"))],
)
async def mark_approved_changes_handled(
    schedule_id: uuid.UUID,
    data: ApprovedChangesHandledRequest,
    session: SessionDep,
    user_id: CurrentUserId,
) -> ApprovedChangesResponse:
    """Record who handled the changes and when. Activities, dates and baselines stay as they are."""
    schedule = await ScheduleService(session).get_schedule(schedule_id)
    await verify_project_access(schedule.project_id, user_id, session)
    return await ApprovedChangesService(session).mark_handled(
        schedule_id, data.change_order_ids, user_id=user_id, note=data.note
    )
