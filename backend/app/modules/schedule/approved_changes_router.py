# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Approved changes awaiting planning, under the shared ``/api/v1/schedule`` prefix.

* ``GET  /schedules/{id}/approved-changes``          - awaiting and handled changes;
* ``POST /schedules/{id}/approved-changes/handled``  - the planner marks changes as handled;
* ``POST /schedules/{id}/approved-changes/assign``   - the planner says which schedule a change belongs to;
* ``POST /schedules/{id}/approved-changes/link``     - two records are the same extension, or no longer.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from app.dependencies import CurrentUserId, RequirePermission, SessionDep, verify_project_access
from app.modules.schedule.approved_changes import ApprovedChangesService
from app.modules.schedule.granted_time import CHANGE_ORDER
from app.modules.schedule.schemas import (
    ApprovedChangeAssignRequest,
    ApprovedChangeLinkRequest,
    ApprovedChangesHandledRequest,
    ApprovedChangesResponse,
)
from app.modules.schedule.service import ScheduleService

approved_changes_router = APIRouter(tags=["schedule"])


@approved_changes_router.get(
    "/schedules/{schedule_id}/approved-changes",
    response_model=ApprovedChangesResponse,
    summary="Approved changes and granted extensions of time, awaiting planning or handled",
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
    changes = [(c.kind, c.id) for c in data.changes] + [(CHANGE_ORDER, cid) for cid in data.change_order_ids]
    return await ApprovedChangesService(session).mark_handled(schedule_id, changes, user_id=user_id, note=data.note)


@approved_changes_router.post(
    "/schedules/{schedule_id}/approved-changes/assign",
    response_model=ApprovedChangesResponse,
    summary="Say which schedule an approved change belongs to",
    dependencies=[Depends(RequirePermission("schedule.update"))],
)
async def assign_approved_change(
    schedule_id: uuid.UUID,
    data: ApprovedChangeAssignRequest,
    session: SessionDep,
    user_id: CurrentUserId,
) -> ApprovedChangesResponse:
    """The change then waits on this schedule only, until it is handled or given back."""
    schedule = await ScheduleService(session).get_schedule(schedule_id)
    await verify_project_access(schedule.project_id, user_id, session)
    return await ApprovedChangesService(session).assign(
        schedule_id, (data.change.kind, data.change.id), assigned=data.assigned
    )


@approved_changes_router.post(
    "/schedules/{schedule_id}/approved-changes/link",
    response_model=ApprovedChangesResponse,
    summary="Link two records of the same extension of time, or take the link back",
    dependencies=[Depends(RequirePermission("schedule.update"))],
)
async def link_approved_change(
    schedule_id: uuid.UUID,
    data: ApprovedChangeLinkRequest,
    session: SessionDep,
    user_id: CurrentUserId,
) -> ApprovedChangesResponse:
    """Linked records are one extension everywhere: listed once, counted once, handled once."""
    schedule = await ScheduleService(session).get_schedule(schedule_id)
    await verify_project_access(schedule.project_id, user_id, session)
    same_as = (data.same_as.kind, data.same_as.id) if data.same_as else None
    return await ApprovedChangesService(session).link(
        schedule_id, (data.change.kind, data.change.id), same_as, user_id=user_id
    )
