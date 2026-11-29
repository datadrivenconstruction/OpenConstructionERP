"""The DB connection must not be held while the PDF parse subprocess runs.

A long parse (minutes) with a checked-out connection ended in "connection is
closed" on the INSERT afterwards. Uses a real AsyncSession so the transaction
state is the real one.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.modules.takeoff import service as takeoff_service

PAGES = (1, [{"page": 1, "text": "hello", "tables": [], "has_text": True}], False, None)


class _Repo:
    def __init__(self, doc=None):
        self.doc = doc
        self.created = []

    async def create(self, doc):
        self.created.append(doc)
        return doc

    async def update_fields(self, doc_id, **fields):
        for k, v in fields.items():
            setattr(self.doc, k, v)

    async def get_by_id(self, doc_id):
        return self.doc


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


def _service(session, repo):
    svc = object.__new__(takeoff_service.TakeoffService)
    svc.session = session
    svc.repo = repo
    return svc


def _spy_parse(monkeypatch, session, seen):
    async def _parse(*_a, **_k):
        seen.append(session.in_transaction())
        return PAGES

    monkeypatch.setattr(takeoff_service, "_parse_pdf_isolated", _parse)


@pytest.mark.asyncio
async def test_upload_document_holds_no_transaction_during_parse(session, monkeypatch, tmp_path):
    monkeypatch.setattr(takeoff_service, "_takeoff_documents_dir", lambda: tmp_path)
    seen: list[bool] = []
    _spy_parse(monkeypatch, session, seen)
    await session.execute(text("select 1"))  # an earlier read opens the transaction
    assert session.in_transaction()

    svc = _service(session, _Repo())
    await svc.upload_document(
        filename="a.pdf",
        content=b"%PDF-1.4\nbody",
        size_bytes=13,
        owner_id=str(uuid.uuid4()),
        project_id=str(uuid.uuid4()),
    )
    assert seen == [False]


@pytest.mark.asyncio
async def test_reparse_degraded_holds_no_transaction_during_parse(session, monkeypatch, tmp_path):
    seen: list[bool] = []
    _spy_parse(monkeypatch, session, seen)
    doc = SimpleNamespace(
        id=uuid.uuid4(), file_path=str(tmp_path / "x.pdf"), filename="x.pdf", metadata_={"parse_degraded": True}
    )
    await session.execute(text("select 1"))

    svc = _service(session, _Repo(doc))
    await svc._reparse_degraded(doc)
    assert seen == [False]
    assert doc.pages == 1
