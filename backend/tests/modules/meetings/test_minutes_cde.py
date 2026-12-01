# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issued minutes are filed in the project CDE, linked, immutable, and revised as new revisions."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.cde.models import DocumentContainer, DocumentRevision
from app.modules.doc_templates.models import DocTemplateIssue
from app.modules.documents.models import Document, DocumentFolder
from app.modules.file_references.models import FileReference
from app.modules.meetings import minutes_cde
from app.modules.meetings.schemas import (
    ActionRegisterItemCreate,
    MeetingCreate,
    MinutesGenerateRequest,
    MinutesIssueRequest,
    MinutesReference,
    MinutesSettings,
    MinutesUpdate,
)
from app.modules.meetings.service import MeetingService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncSession]:
    monkeypatch.setattr(minutes_cde, "minutes_storage_dir", lambda project_id: tmp_path / str(project_id))
    async with transactional_session() as sess:
        yield sess


async def _setup(session: AsyncSession, *, series: bool = False) -> tuple[MeetingService, Project, str, list]:
    user = User(email=f"u{uuid.uuid4().hex[:6]}@test.com", hashed_password="x", full_name="Site Manager")
    session.add(user)
    await session.flush()
    project = Project(name="Minutes CDE", owner_id=user.id)
    session.add(project)
    await session.flush()
    svc = MeetingService(session)
    attendees = [{"name": "Site Manager", "user_id": str(user.id), "status": "present"}]
    meetings = []
    for date in ("2026-11-20", "2026-11-27"):
        data = MeetingCreate(
            project_id=project.id,
            meeting_type="progress",
            title="Weekly site",
            meeting_date=date,
            attendees=attendees,
        )
        meetings.append(await svc.create_meeting(data, user_id=str(user.id)))
    if series:
        for m in meetings:
            m.series_id = str(meetings[0].id)
        meetings[0].is_series_master = True
        await session.flush()
    return svc, project, str(user.id), meetings


async def _draft(svc: MeetingService, meeting: object) -> object:
    return await svc.generate_minutes(meeting, MinutesGenerateRequest())


async def _doc_for(session: AsyncSession, document_id: str) -> Document:
    doc = await session.get(Document, uuid.UUID(document_id))
    assert doc is not None
    return doc


@pytest.mark.asyncio
async def test_issue_files_a_cde_revision_in_the_series_folder_and_links_it(session: AsyncSession) -> None:
    svc, project, uid, meetings = await _setup(session, series=True)
    meeting = meetings[0]
    action = await svc.add_action(
        meeting,
        ActionRegisterItemCreate(
            description="Answer RFI",
            owner_id=uid,
            due_date="2026-12-05",
            references=[MinutesReference(type="rfi", id=str(uuid.uuid4()), label="RFI-7")],
        ),
        user_id=uid,
    )
    row = await _draft(svc, meeting)
    issued = await svc.issue_minutes(row, user_id=uid, options=MinutesIssueRequest(distribute=False))

    assert issued.status == "issued"
    assert issued.revision_number == 1
    templated = (
        (
            await session.execute(
                select(DocTemplateIssue).where(
                    DocTemplateIssue.kind == "meetings.minutes", DocTemplateIssue.record_id == str(meeting.id)
                )
            )
        )
        .scalars()
        .all()
    )
    assert templated, "the PDF must come from the document-template minutes kind"
    assert issued.storage_folder == "Meetings/Weekly site"
    assert issued.document_id and issued.cde_container_id and issued.cde_revision_id

    container = await session.get(DocumentContainer, issued.cde_container_id)
    assert container is not None
    assert container.cde_state == "shared"
    assert container.suitability_code == "S2"
    revision = await session.get(DocumentRevision, issued.cde_revision_id)
    assert revision is not None and revision.document_id == issued.document_id
    assert revision.revision_code == "C.01"

    doc = await _doc_for(session, issued.document_id)
    assert Path(doc.file_path).read_bytes()[:4] == b"%PDF"
    folder = await session.get(DocumentFolder, doc.folder_id)
    assert folder is not None and folder.name == "Weekly site"
    assert issued.document_id in meeting.document_ids

    refs = (
        (await session.execute(select(FileReference).where(FileReference.file_id == issued.document_id)))
        .scalars()
        .all()
    )
    targets = {(r.target_type, r.relation) for r in refs}
    assert ("meeting", "minutes_of") in targets
    assert ("task", "action") in targets
    assert ("rfi", "references") in targets
    task_ref = next(r for r in refs if r.target_type == "task")
    assert task_ref.target_id == action["task_id"]


@pytest.mark.asyncio
async def test_issued_minutes_are_immutable(session: AsyncSession) -> None:
    svc, _project, uid, meetings = await _setup(session)
    row = await _draft(svc, meetings[0])
    await svc.issue_minutes(row, user_id=uid, options=MinutesIssueRequest(distribute=False))

    with pytest.raises(HTTPException) as edit:
        await svc.update_minutes(row, MinutesUpdate(next_meeting_date="2026-12-01"))
    assert edit.value.status_code == 400
    with pytest.raises(HTTPException) as again:
        await svc.issue_minutes(row, user_id=uid)
    assert again.value.status_code == 409
    with pytest.raises(HTTPException) as regen:
        await svc.generate_minutes(meetings[0], MinutesGenerateRequest(regenerate=True))
    assert regen.value.status_code == 400


@pytest.mark.asyncio
async def test_reissue_creates_a_new_revision_and_supersedes_the_old_one(session: AsyncSession) -> None:
    svc, _project, uid, meetings = await _setup(session)
    meeting = meetings[0]
    first = await svc.issue_minutes(
        await _draft(svc, meeting), user_id=uid, options=MinutesIssueRequest(distribute=False)
    )
    draft2 = await svc.revise_minutes(meeting, user_id=uid, change_summary="Fixed the due date")
    assert draft2.revision_number == 2 and draft2.status == "draft"
    assert draft2.content["revision_of"] == 1
    assert first.status == "issued"  # the issued one stays untouched until the new one is issued

    second = await svc.issue_minutes(draft2, user_id=uid, options=MinutesIssueRequest(distribute=False))
    await session.refresh(first)
    assert first.status == "superseded" and first.is_current is False
    assert second.revision_number == 2
    assert second.cde_container_id == first.cde_container_id
    assert second.cde_revision_id != first.cde_revision_id
    rev2 = await session.get(DocumentRevision, second.cde_revision_id)
    assert rev2 is not None and rev2.revision_code == "C.02"

    old_doc = await _doc_for(session, first.document_id)
    new_doc = await _doc_for(session, second.document_id)
    assert old_doc.is_current_revision is False and new_doc.is_current_revision is True
    assert new_doc.parent_document_id == old_doc.id
    revisions = await svc.list_minutes_revisions(meeting.id)
    assert [r.revision_number for r in revisions] == [2, 1]
    assert (await svc.get_minutes_row(meeting.id)).id == second.id


@pytest.mark.asyncio
async def test_open_actions_carry_over_to_the_next_meeting_of_the_series(session: AsyncSession) -> None:
    svc, _project, uid, meetings = await _setup(session, series=True)
    first, second = meetings
    await svc.add_action(
        first, ActionRegisterItemCreate(description="Order rebar", owner_id=uid, due_date="2026-12-10"), user_id=uid
    )
    issued = await svc.issue_minutes(
        await _draft(svc, first), user_id=uid, options=MinutesIssueRequest(distribute=False)
    )
    assert issued.metadata_["carry_over"] == {"count": 1, "next_meeting_id": str(second.id)}

    next_minutes = await _draft(svc, second)
    carried = [a for a in next_minutes.content["action_items"] if a["brought_forward"]]
    assert [a["description"] for a in carried] == ["Order rebar"]
    assert carried[0]["origin_meeting_number"] == first.meeting_number


@pytest.mark.asyncio
async def test_folder_template_is_configurable_per_project_and_previewed(session: AsyncSession) -> None:
    svc, project, uid, meetings = await _setup(session, series=True)
    row = await _draft(svc, meetings[0])
    default = await minutes_cde.preview(session, meetings[0], row)
    assert default.folder == "Meetings/Weekly site"
    assert default.container_code.startswith("MIN-") and default.next_revision == 1
    assert default.file_name == minutes_cde.file_name_for(default.container_code, 1)
    assert default.suitability_code == "S2" and default.recipients == 1

    await minutes_cde.save_settings(session, project.id, MinutesSettings(folder_template="Site/{series}/Minutes"))
    custom = await minutes_cde.preview(session, meetings[0], row)
    assert custom.folder == "Site/Weekly site/Minutes"
    issued = await svc.issue_minutes(row, user_id=uid, options=MinutesIssueRequest(distribute=False))
    assert issued.storage_folder == "Site/Weekly site/Minutes"
    assert minutes_cde.folder_path("Meetings/{series}", "a/b\\c") == "Meetings/a-b-c"


@pytest.mark.asyncio
async def test_issue_notifies_attendees_and_records_a_transmittal(session: AsyncSession) -> None:
    svc, _project, uid, meetings = await _setup(session)
    issued = await svc.issue_minutes(
        await _draft(svc, meetings[0]),
        user_id=uid,
        options=MinutesIssueRequest(distribute=True, create_transmittal=True),
    )
    assert issued.distributed_at is not None
    assert issued.distributed_to == [uid]
    assert issued.metadata_.get("transmittal_id")


@pytest.mark.asyncio
async def test_series_register_rolls_up_actions(session: AsyncSession) -> None:
    svc, project, uid, meetings = await _setup(session, series=True)
    await svc.add_action(
        meetings[0],
        ActionRegisterItemCreate(description="Old item", owner_id=uid, due_date="2026-11-01"),
        user_id=uid,
    )
    rows = await svc.list_series(project.id, reference_date="2026-11-25")
    assert len(rows) == 1
    assert rows[0]["meetings"] == 2
    assert rows[0]["open_actions"] == 1 and rows[0]["overdue_actions"] == 1
    assert rows[0]["next_meeting_date"] == "2026-11-27"
    assert rows[0]["folder"] == "Meetings/Weekly site"
