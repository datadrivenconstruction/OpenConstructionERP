"""A new revision never inherits the approval of the bytes it replaces.

``upload_document_revision`` swaps the file of an existing Document row in place.
It used to leave ``cde_state`` and ``suitability_code`` untouched, so an unreviewed
upload onto a published drawing was served as published, and an archived record
could have its bytes replaced.
"""

from __future__ import annotations

import io
import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.documents.models import Document  # noqa: F401
from app.modules.documents.service import DocumentService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as s:
        yield s


async def _published_doc(
    session: AsyncSession, state: str, suitability: str | None
) -> tuple[DocumentService, str, Document]:
    user = User(
        email=f"rev-state-{uuid.uuid4().hex[:6]}@example.com",
        hashed_password="hashed",
        full_name="Rev State",
        role="admin",
    )
    session.add(user)
    await session.flush()
    project = Project(name="Revision state", owner_id=user.id)
    session.add(project)
    await session.flush()
    svc = DocumentService(session)
    first = UploadFile(filename="A-101.pdf", file=io.BytesIO(b"%PDF-1.4\nfirst"))
    doc = await svc.upload_document(project.id, first, "drawing", str(user.id))
    doc.cde_state = state
    doc.suitability_code = suitability
    await session.flush()
    return svc, str(user.id), doc


@pytest.mark.asyncio
async def test_revision_on_published_document_returns_to_wip(session: AsyncSession) -> None:
    svc, user_id, doc = await _published_doc(session, "published", "A1")
    rev = UploadFile(filename="A-101.pdf", file=io.BytesIO(b"%PDF-1.4\nsecond"))
    updated = await svc.upload_document_revision(doc.id, rev, user_id)
    assert updated.cde_state == "wip"
    assert updated.suitability_code is None


@pytest.mark.asyncio
async def test_revision_on_wip_document_keeps_its_suitability(session: AsyncSession) -> None:
    svc, user_id, doc = await _published_doc(session, "wip", "S0")
    rev = UploadFile(filename="A-101.pdf", file=io.BytesIO(b"%PDF-1.4\nsecond"))
    updated = await svc.upload_document_revision(doc.id, rev, user_id)
    assert updated.cde_state == "wip"
    assert updated.suitability_code == "S0"


@pytest.mark.asyncio
async def test_revision_on_archived_document_is_refused(session: AsyncSession) -> None:
    svc, user_id, doc = await _published_doc(session, "archived", "AR")
    path_before = doc.file_path
    rev = UploadFile(filename="A-101.pdf", file=io.BytesIO(b"%PDF-1.4\nsecond"))
    with pytest.raises(HTTPException) as exc:
        await svc.upload_document_revision(doc.id, rev, user_id)
    assert exc.value.status_code == 409
    assert doc.file_path == path_before
