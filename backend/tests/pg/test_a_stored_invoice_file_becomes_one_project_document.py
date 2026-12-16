# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A file another module stores is registered once as a project document, copied without loading it into RAM."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from app.modules.documents import service as documents_service
from app.modules.documents.service import DocumentService
from app.modules.projects.models import Project
from app.modules.users.models import User

pytestmark = pytest.mark.asyncio


async def _project(session) -> Project:
    owner = User(email=f"doc-{uuid.uuid4().hex[:8]}@example.test", hashed_password="x", full_name="Owner")
    session.add(owner)
    await session.flush()
    project = Project(name="Docs", owner_id=owner.id, currency="EUR")
    session.add(project)
    await session.flush()
    return project


async def test_registering_twice_gives_one_document_and_the_bytes_are_copied(pg_session, tmp_path, monkeypatch):
    monkeypatch.setattr(documents_service, "UPLOAD_BASE", tmp_path / "uploads")
    project = await _project(pg_session)
    source = tmp_path / "scan.pdf"
    source.write_bytes(b"%PDF-1.4 invoice bytes")
    svc = DocumentService(pg_session)
    first = await svc.register_stored_file(
        project.id,
        name="scan.pdf",
        mime_type="application/pdf",
        user_id="u1",
        source_ref="captured_invoice:1",
        local_path=source,
    )
    again = await svc.register_stored_file(
        project.id,
        name="scan.pdf",
        mime_type="application/pdf",
        user_id="u1",
        source_ref="captured_invoice:1",
        local_path=source,
    )
    assert again.id == first.id
    assert first.file_size == len(b"%PDF-1.4 invoice bytes")
    assert first.file_path != str(source)
    assert Path(first.file_path).read_bytes() == source.read_bytes()
    assert first.project_id == project.id


async def test_the_same_reference_in_another_project_is_a_separate_document(pg_session, tmp_path, monkeypatch):
    monkeypatch.setattr(documents_service, "UPLOAD_BASE", tmp_path / "uploads")
    a, b = await _project(pg_session), await _project(pg_session)
    source = tmp_path / "scan.png"
    source.write_bytes(b"\x89PNG data")
    svc = DocumentService(pg_session)
    kw = {"name": "scan.png", "mime_type": "image/png", "user_id": "u1", "source_ref": "captured_invoice:9"}
    da = await svc.register_stored_file(a.id, local_path=source, **kw)
    db = await svc.register_stored_file(b.id, local_path=source, **kw)
    assert da.id != db.id
    assert (da.project_id, db.project_id) == (a.id, b.id)


async def test_chunks_from_a_remote_backend_are_written_and_a_blocked_name_is_refused(
    pg_session, tmp_path, monkeypatch
):
    from fastapi import HTTPException

    monkeypatch.setattr(documents_service, "UPLOAD_BASE", tmp_path / "uploads")
    project = await _project(pg_session)
    svc = DocumentService(pg_session)

    async def _chunks():
        yield b"abc"
        yield b"def"

    doc = await svc.register_stored_file(
        project.id, name="remote.pdf", mime_type="application/pdf", user_id="u1", source_ref="r:1", chunks=_chunks()
    )
    assert doc.file_size == 6
    assert Path(doc.file_path).read_bytes() == b"abcdef"
    with pytest.raises(HTTPException):
        await svc.register_stored_file(
            project.id, name="run.exe", mime_type="", user_id="u1", source_ref="r:2", local_path=tmp_path
        )
