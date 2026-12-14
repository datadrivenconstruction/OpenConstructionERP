"""The DB connection must not be held while the PDF parse subprocess runs.

A long parse (minutes) with a checked-out connection ended in "connection is
closed" on the INSERT afterwards. The session is a small stand-in that models
the one thing under test: a transaction opens on use and only commit/rollback
close it.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.modules.takeoff import service as takeoff_service

PAGES = (1, [{"page": 1, "text": "hello", "tables": [], "has_text": True}], False, None)


class _Repo:
    def __init__(self, doc=None):
        self.doc = doc
        self.created = []

    async def create(self, doc):
        self.created.append(doc)
        self.doc = self.doc or doc
        return doc

    async def list_processing(self, *_a, **_k):
        return []

    async def update_fields(self, doc_id, **fields):
        for k, v in fields.items():
            setattr(self.doc, k, v)

    async def get_by_id(self, doc_id):
        return self.doc


class _Session:
    """Tracks transaction state like AsyncSession: use opens it, commit/rollback end it."""

    def __init__(self):
        self._open = False

    def in_transaction(self):
        return self._open

    async def execute(self, *_a, **_k):
        self._open = True

    async def flush(self, *_a, **_k):
        self._open = True

    async def commit(self):
        self._open = False

    async def rollback(self):
        self._open = False


@pytest.fixture
def session():
    return _Session()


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
    await session.execute()  # an earlier read opens the transaction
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
    await session.execute()

    svc = _service(session, _Repo(doc))
    await svc._reparse_degraded(doc)
    assert seen == [False]
    assert doc.pages == 1
