"""Transmittal items stay inside their project and print their drawing number and revision.

An item could name a document of any project, and the cover sheet listed items by
description only, so the recipient could not see which drawing at which revision
was sent. Updating the recipients also dropped their names and e-mail addresses.
"""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.register_export import ProjectHeader
from app.modules.documents.models import Document
from app.modules.projects.models import Project
from app.modules.transmittals.pdf_export import transmittal_record
from app.modules.transmittals.schemas import ItemCreate, RecipientCreate, TransmittalCreate, TransmittalUpdate
from app.modules.transmittals.service import TransmittalService, item_references
from app.modules.users.models import User
from tests._pg import transactional_session


@pytest_asyncio.fixture
async def session() -> AsyncSession:
    async with transactional_session() as s:
        yield s


async def _project(session: AsyncSession, owner: User) -> Project:
    project = Project(name=f"Tx {uuid.uuid4().hex[:4]}", owner_id=owner.id)
    session.add(project)
    await session.flush()
    return project


async def _setup(session: AsyncSession) -> tuple[User, Project, Project, Document, Document]:
    user = User(email=f"tx-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", full_name="Tx", role="admin")
    session.add(user)
    await session.flush()
    own, other = await _project(session, user), await _project(session, user)
    mine = Document(project_id=own.id, name="A-101.pdf", drawing_number="A-101", revision_code="C02")
    foreign = Document(project_id=other.id, name="S-201.pdf", drawing_number="S-201", revision_code="P01")
    session.add_all([mine, foreign])
    await session.flush()
    return user, own, other, mine, foreign


def _create(project_id: uuid.UUID, document_id: uuid.UUID) -> TransmittalCreate:
    return TransmittalCreate(
        project_id=project_id,
        subject="Issue for construction",
        purpose_code="for_construction",
        recipients=[RecipientCreate(recipient_name="Site office", recipient_email="site@example.com")],
        items=[ItemCreate(document_id=document_id, item_number=1, description="Ground floor plan")],
    )


@pytest.mark.asyncio
async def test_item_of_another_project_is_refused(session: AsyncSession) -> None:
    user, own, _other, _mine, foreign = await _setup(session)
    with pytest.raises(HTTPException) as exc:
        await TransmittalService(session).create_transmittal(_create(own.id, foreign.id), str(user.id))
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_update_refuses_an_item_of_another_project(session: AsyncSession) -> None:
    user, own, _other, mine, foreign = await _setup(session)
    svc = TransmittalService(session)
    tx = await svc.create_transmittal(_create(own.id, mine.id), str(user.id))
    with pytest.raises(HTTPException) as exc:
        await svc.update_transmittal(
            tx.id, TransmittalUpdate(items=[ItemCreate(document_id=foreign.id, item_number=1)])
        )
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_cover_sheet_prints_drawing_number_and_revision(session: AsyncSession) -> None:
    user, own, _other, mine, _foreign = await _setup(session)
    tx = await TransmittalService(session).create_transmittal(_create(own.id, mine.id), str(user.id))
    refs = await item_references(session, tx.items)
    assert list(refs.values()) == [("A-101", "C02")]
    record = transmittal_record(tx, project=ProjectHeader(name="Tx"), references=refs, locale="en")
    items_block = next(b for b in record.blocks if getattr(b, "kind", "") == "table" and "A-101" in str(b.rows))
    assert items_block.rows[1][:4] == ["1", "A-101", "C02", "Ground floor plan"]


@pytest.mark.asyncio
async def test_updating_recipients_keeps_name_and_email(session: AsyncSession) -> None:
    user, own, _other, mine, _foreign = await _setup(session)
    svc = TransmittalService(session)
    tx = await svc.create_transmittal(_create(own.id, mine.id), str(user.id))
    updated = await svc.update_transmittal(
        tx.id,
        TransmittalUpdate(recipients=[RecipientCreate(recipient_name="Architect", recipient_email="a@example.com")]),
    )
    assert [(r.recipient_name, r.recipient_email) for r in updated.recipients] == [("Architect", "a@example.com")]
