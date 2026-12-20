"""Permit-to-work authorisation rules (window, four eyes, re-approval, JSA scope) and toolbox attendance."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException

from app.modules.hse_advanced.models import JobSafetyAnalysis, PermitToWork
from app.modules.hse_advanced.schemas import PermitUpdate
from tests.unit.test_hse_advanced import PROJECT_ID, _make_service


def _permit(status: str, *, start: datetime, end: datetime, applicant: uuid.UUID | None = None) -> PermitToWork:
    return PermitToWork(
        id=uuid.uuid4(),
        project_id=PROJECT_ID,
        permit_number="PTW-AUTH-1",
        permit_type="other",
        work_start=start,
        work_end=end,
        status=status,
        applicant_id=applicant or uuid.uuid4(),
        description="",
        conditions="",
        closure_checklist_passed=False,
        closure_notes="",
    )


@pytest.mark.asyncio
async def test_activate_refuses_a_permit_whose_window_has_ended() -> None:
    svc = _make_service()
    now = datetime.now(UTC)
    permit = _permit("approved", start=now - timedelta(days=2), end=now - timedelta(hours=1))
    await svc.permit_repo.create(permit)

    with pytest.raises(HTTPException) as exc:
        await svc.activate_permit(permit.id)
    assert exc.value.status_code == 409
    assert permit.status == "approved"


@pytest.mark.asyncio
async def test_applicant_cannot_approve_own_permit() -> None:
    svc = _make_service()
    now = datetime.now(UTC)
    applicant = uuid.uuid4()
    permit = _permit("requested", start=now, end=now + timedelta(hours=4), applicant=applicant)
    await svc.permit_repo.create(permit)

    with pytest.raises(HTTPException) as exc:
        await svc.approve_permit(permit.id, approver_id=applicant)
    assert exc.value.status_code == 409
    assert permit.status == "requested"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["approved", "suspended"])
async def test_editing_an_authorised_permit_sends_it_back_for_approval(status: str) -> None:
    svc = _make_service()
    now = datetime.now(UTC)
    permit = _permit(status, start=now, end=now + timedelta(hours=4))
    permit.approved_by = uuid.uuid4()
    permit.approved_at = now
    await svc.permit_repo.create(permit)

    await svc.update_permit(permit.id, PermitUpdate(location="Level 3, east core"))

    assert permit.status == "requested"
    assert permit.approved_by is None
    assert permit.approved_at is None


@pytest.mark.asyncio
async def test_editing_a_requested_permit_keeps_its_status() -> None:
    svc = _make_service()
    now = datetime.now(UTC)
    permit = _permit("requested", start=now, end=now + timedelta(hours=4))
    await svc.permit_repo.create(permit)

    await svc.update_permit(permit.id, PermitUpdate(location="Level 3"))
    assert permit.status == "requested"


@pytest.mark.asyncio
async def test_permit_cannot_link_a_jsa_of_another_project() -> None:
    svc = _make_service()
    now = datetime.now(UTC)
    foreign = JobSafetyAnalysis(id=uuid.uuid4(), project_id=uuid.uuid4(), status="approved")
    await svc.jsa_repo.create(foreign)
    permit = _permit("requested", start=now, end=now + timedelta(hours=4))
    await svc.permit_repo.create(permit)

    with pytest.raises(HTTPException) as exc:
        await svc.update_permit(permit.id, PermitUpdate(jsa_id=foreign.id))
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_toolbox_attendance_count_leaves_out_absentees() -> None:
    from app.modules.hse_advanced.models import ToolboxTalk
    from app.modules.hse_advanced.schemas import ToolboxAttendanceEntry

    svc = _make_service()
    talk = ToolboxTalk(
        id=uuid.uuid4(),
        project_id=PROJECT_ID,
        topic_code="TBT-01",
        topic_title="Working at height",
        conducted_at=datetime.now(UTC),
        attendance_count=0,
    )
    await svc.talk_repo.create(talk)

    await svc.add_attendance(
        talk.id,
        [
            ToolboxAttendanceEntry(attendee_name="Crew A", attendance_status="present"),
            ToolboxAttendanceEntry(attendee_name="Crew B", attendance_status="late"),
            ToolboxAttendanceEntry(attendee_name="Crew C", attendance_status="absent"),
        ],
    )
    assert talk.attendance_count == 2
