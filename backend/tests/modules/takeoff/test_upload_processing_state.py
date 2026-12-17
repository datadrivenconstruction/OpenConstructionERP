"""A takeoff PDF is listed as ``processing`` while it parses, then settles.

Worked example: a user uploads a 2 MB PDF on a slow server, the parse takes
minutes. The row must exist (committed) before the parse starts so it survives
a refresh, a second upload of the same file must be refused with a clear
message, and a failed parse must leave a row that says why.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.modules.takeoff import service as takeoff_service

PAGES = (1, [{"page": 1, "text": "hello", "tables": [], "has_text": True}], False, None)


class _Repo:
    def __init__(self, pending=(), session=None):
        self.session = session
        self.doc = None
        self.pending = list(pending)

    async def create(self, doc):
        self.doc = doc
        if self.session is not None:
            self.session._open = True
        return doc

    async def list_processing(self, *_a, **_k):
        return self.pending

    async def update_fields(self, doc_id, **fields):
        for k, v in fields.items():
            setattr(self.doc, k, v)

    async def get_by_id(self, doc_id):
        return self.doc


class _Session:
    def __init__(self):
        self.commits = 0
        self._open = False

    def in_transaction(self):
        return self._open

    async def flush(self, *_a, **_k):
        self._open = True

    async def commit(self):
        self._open = False
        self.commits += 1


def _service(repo, session):
    svc = object.__new__(takeoff_service.TakeoffService)
    svc.session = session
    svc.repo = repo
    return svc


def _upload(svc):
    return svc.upload_document(
        filename="plan.pdf",
        content=b"%PDF-1.4\nbody",
        size_bytes=13,
        owner_id=str(uuid.uuid4()),
        project_id=str(uuid.uuid4()),
    )


@pytest.mark.asyncio
async def test_processing_row_is_committed_before_parse_and_settles_after(monkeypatch, tmp_path):
    monkeypatch.setattr(takeoff_service, "_takeoff_documents_dir", lambda: tmp_path)
    session = _Session()
    repo = _Repo(session=session)
    seen: list[tuple[str, str, int]] = []

    async def _parse(*_a, **_k):
        seen.append((repo.doc.status, repo.doc.metadata_["stage"], session.commits))
        return PAGES

    monkeypatch.setattr(takeoff_service, "_parse_pdf_isolated", _parse)
    doc = await _upload(_service(repo, session))

    assert seen == [("processing", "parsing", 1)]
    assert doc.status == "uploaded"
    assert doc.pages == 1
    assert doc.extracted_text == "hello"


@pytest.mark.asyncio
async def test_same_file_still_processing_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(takeoff_service, "_takeoff_documents_dir", lambda: tmp_path)
    running = SimpleNamespace(status="processing", metadata_={"processing_started_at": datetime.now(UTC).isoformat()})
    with pytest.raises(HTTPException) as exc:
        await _upload(_service(_Repo([running]), _Session()))
    assert exc.value.status_code == 409
    assert "already being processed" in exc.value.detail


@pytest.mark.asyncio
async def test_stale_processing_row_does_not_block_a_new_upload(monkeypatch, tmp_path):
    monkeypatch.setattr(takeoff_service, "_takeoff_documents_dir", lambda: tmp_path)

    async def _parse(*_a, **_k):
        return PAGES

    monkeypatch.setattr(takeoff_service, "_parse_pdf_isolated", _parse)
    old = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    stale = SimpleNamespace(status="processing", metadata_={"processing_started_at": old})
    doc = await _upload(_service(_Repo([stale]), _Session()))
    assert doc.status == "uploaded"


@pytest.mark.asyncio
async def test_unreadable_pdf_leaves_an_error_row_with_the_reason(monkeypatch, tmp_path):
    monkeypatch.setattr(takeoff_service, "_takeoff_documents_dir", lambda: tmp_path)

    async def _parse(*_a, **_k):
        return (0, [], False, "broken xref")

    monkeypatch.setattr(takeoff_service, "_parse_pdf_isolated", _parse)
    session = _Session()
    repo = _Repo(session=session)
    with pytest.raises(HTTPException) as exc:
        await _upload(_service(repo, session))

    assert exc.value.status_code == 400
    assert repo.doc.status == "error"
    assert repo.doc.metadata_["error_code"] == "unreadable"
    assert repo.doc.file_path is None
    assert session.commits == 2  # placeholder, then the failure
    assert list(tmp_path.iterdir()) == []


def test_processing_is_stale_reads_the_start_time():
    fresh = SimpleNamespace(status="processing", metadata_={"processing_started_at": datetime.now(UTC).isoformat()})
    old = SimpleNamespace(
        status="processing",
        metadata_={"processing_started_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat()},
    )
    no_stamp = SimpleNamespace(status="processing", metadata_={})
    done = SimpleNamespace(status="uploaded", metadata_={})
    assert not takeoff_service.processing_is_stale(fresh)
    assert takeoff_service.processing_is_stale(old)
    assert takeoff_service.processing_is_stale(no_stamp)
    assert not takeoff_service.processing_is_stale(done)


@pytest.mark.asyncio
async def test_second_parse_waits_for_the_heavy_slot_and_shows_queued(monkeypatch, tmp_path):
    import asyncio

    from app.core.heavy_work import heavy_slot

    monkeypatch.setattr(takeoff_service, "_takeoff_documents_dir", lambda: tmp_path)
    session = _Session()
    repo = _Repo(session=session)
    parsed = asyncio.Event()

    async def _parse(*_a, **_k):
        parsed.set()
        return PAGES

    monkeypatch.setattr(takeoff_service, "_parse_pdf_isolated", _parse)
    async with heavy_slot("another heavy load"):
        task = asyncio.create_task(_upload(_service(repo, session)))
        await asyncio.sleep(0.05)
        assert not parsed.is_set()
        assert repo.doc.status == "processing"
        assert repo.doc.metadata_["stage"] == "queued"
    doc = await task
    assert parsed.is_set()
    assert doc.status == "uploaded"


@pytest.mark.asyncio
async def test_long_queue_wait_never_reads_as_failed(monkeypatch, tmp_path):
    import asyncio

    from app.core.heavy_work import heavy_slot

    monkeypatch.setattr(takeoff_service, "_takeoff_documents_dir", lambda: tmp_path)
    monkeypatch.setattr(takeoff_service, "_parse_timeout_s", lambda: 1)
    session = _Session()
    repo = _Repo(session=session)
    release = asyncio.Event()

    async def _parse(*_a, **_k):
        # The parse starts long after the upload joined the queue.
        assert not takeoff_service.processing_is_stale(repo.doc)
        await release.wait()
        return PAGES

    monkeypatch.setattr(takeoff_service, "_parse_pdf_isolated", _parse)
    async with heavy_slot("another upload"):
        task = asyncio.create_task(_upload(_service(repo, session)))
        await asyncio.sleep(0.05)
        repo.doc.metadata_ = {**repo.doc.metadata_, "processing_started_at": "2000-01-01T00:00:00+00:00"}
        assert takeoff_service.parse_queue_ahead(repo.doc.id) == 0
        assert not takeoff_service.processing_is_stale(repo.doc)
    await asyncio.sleep(0.05)
    assert repo.doc.metadata_["stage"] == "parsing"
    assert "parse_started_at" in repo.doc.metadata_
    release.set()
    doc = await task
    assert doc.status == "uploaded"
    assert takeoff_service.parse_queue_ahead(doc.id) is None


def test_stale_counts_from_the_parse_start_not_the_queue_time():
    now = datetime.now(UTC)
    row = SimpleNamespace(
        id=uuid.uuid4(),
        status="processing",
        metadata_={
            "processing_started_at": (now - timedelta(hours=1)).isoformat(),
            "parse_started_at": now.isoformat(),
        },
    )
    assert not takeoff_service.processing_is_stale(row)
