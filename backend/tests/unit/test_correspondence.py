"""Baseline unit tests for the correspondence module.

Scope (intentionally tight — one happy path per security concern):
    1. Service-level create: a correspondence row is persisted with the
       sanitised subject and an auto-generated ``COR-001`` reference.
    2. Subject sanitisation strips CRLF (email-header-injection guard).
    3. Attachment upload via the router rejects a fake-image whose
       extension claims PNG but whose magic bytes are HTML (XSS attempt).
    4. Project-scope IDOR: a caller hitting another tenant's
       correspondence ID gets 404, not the row.

The suite uses a PostgreSQL session wrapped in an outer transaction that is
rolled back on teardown (see ``tests._pg.transactional_session``) and the
FastAPI ``TestClient`` for the upload + IDOR assertions so the magic-byte
gate, permission gate, and ``verify_project_access`` are exercised
end-to-end. The ``TestClient`` runs in the same event loop and the
``get_session`` override hands the app this same transactional session, so
service commits (savepoint releases) are visible to the router. Heavy
services (events, audit) are not registered in unit suites, so the router
runs against the bare module.
"""

from __future__ import annotations

import uuid
from typing import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from app.dependencies import (
    get_current_user_id,
    get_current_user_payload,
    get_session,
    verify_project_access,
)
from app.modules.correspondence.router import router as correspondence_router
from app.modules.correspondence.schemas import CorrespondenceCreate
from app.modules.correspondence.service import CorrespondenceService
from app.modules.projects.models import Project
from app.modules.users.models import User
from tests._pg import transactional_session

# ── Fixtures ──────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator:
    """PostgreSQL session isolated by an outer transaction.

    The shared ``oe_test_unit`` database already carries the full schema,
    so no ``create_all`` is needed. The session runs inside a transaction
    that is rolled back on teardown, so each test starts from an empty
    database. ``Project.owner_id`` FKs to ``oe_users_user`` and PostgreSQL
    enforces that natively.
    """
    async with transactional_session() as s:
        yield s


async def _make_user(session, *, email: str | None = None) -> uuid.UUID:
    user = User(
        email=email or f"u{uuid.uuid4().hex[:8]}@example.com",
        hashed_password="x",
    )
    session.add(user)
    await session.flush()
    await session.refresh(user)
    return user.id


async def _make_project(session, owner_id: uuid.UUID) -> uuid.UUID:
    """Insert a project owned by ``owner_id`` and return its id."""
    project = Project(name="Test Project", owner_id=owner_id)
    session.add(project)
    await session.flush()
    await session.refresh(project)
    return project.id


# ── 1. Service layer — create + reference autogen ────────────────────────


class TestServiceCreate:
    @pytest.mark.asyncio
    async def test_create_persists_row_with_ref_number(self, db_session):
        owner_id = await _make_user(db_session)
        owner = str(owner_id)
        project_id = await _make_project(db_session, owner_id)
        service = CorrespondenceService(db_session)

        item = await service.create_correspondence(
            CorrespondenceCreate(
                project_id=project_id,
                direction="outgoing",
                subject="Project kickoff",
                correspondence_type="email",
            ),
            user_id=owner,
        )

        assert item.reference_number == "COR-001"
        assert item.subject == "Project kickoff"
        assert item.attachments == []
        assert item.created_by == owner


# ── 2. Schema — email-header-injection guard ──────────────────────────────


class TestSubjectSanitisation:
    def test_crlf_in_subject_is_stripped(self):
        """``\\r\\nBcc: attacker@example.com`` must not survive validation."""
        payload = CorrespondenceCreate(
            project_id=uuid.uuid4(),
            direction="outgoing",
            subject="Hello\r\nBcc: attacker@example.com",
            correspondence_type="email",
        )
        # CR/LF stripped by the validator. The resulting subject is a
        # single safe line — no fragment that the outgoing SMTP path
        # could interpret as a new header.
        assert "\r" not in payload.subject
        assert "\n" not in payload.subject
        # The control chars are removed (not replaced with spaces) so the
        # subject collapses without introducing a leading whitespace.
        assert payload.subject == "HelloBcc: attacker@example.com"

    def test_only_control_chars_rejected(self):
        """A subject made entirely of control chars must error, not save empty."""
        with pytest.raises(ValueError):
            CorrespondenceCreate(
                project_id=uuid.uuid4(),
                direction="outgoing",
                subject="\r\n\t\t",
                correspondence_type="email",
            )


# ── 3 + 4. Router — magic-byte rejection + project-scope IDOR ────────────


def _build_app(db_session, *, caller_id: str) -> FastAPI:
    """Mount the correspondence router with auth + session overrides.

    ``RequirePermission`` and ``verify_project_access`` use a real
    user / RBAC pipeline in production. For unit scope we override them
    so the test isolates the magic-byte gate and the project ownership
    check on ``upload_attachment`` / ``get_correspondence``.
    """
    app = FastAPI()
    app.include_router(correspondence_router, prefix="/v1/correspondence")

    async def _session_override():
        yield db_session

    async def _user_override() -> str:
        return caller_id

    async def _project_access_override(project_id, user_id, session) -> None:
        # Mirror production semantics: a missing project (or one the
        # caller doesn't own) surfaces as 404 so we don't leak ids.
        from fastapi import HTTPException
        from fastapi import status as st

        from app.modules.projects.models import Project as _P

        row = await session.get(_P, project_id)
        if row is None:
            raise HTTPException(status_code=st.HTTP_404_NOT_FOUND, detail="Project not found")
        if str(row.owner_id) != str(user_id):
            raise HTTPException(status_code=st.HTTP_404_NOT_FOUND, detail="Project not found")

    async def _payload_override() -> dict:
        # Admin-role payload short-circuits ``RequirePermission`` for every
        # ``correspondence.*`` permission — we're not testing RBAC here.
        return {"sub": caller_id, "role": "admin", "permissions": []}

    app.dependency_overrides[get_session] = _session_override
    app.dependency_overrides[get_current_user_id] = _user_override
    app.dependency_overrides[get_current_user_payload] = _payload_override
    app.dependency_overrides[verify_project_access] = _project_access_override
    return app


class TestAttachmentMagicByteGate:
    @pytest.mark.asyncio
    async def test_fake_png_with_html_payload_is_rejected(self, db_session, tmp_path, monkeypatch):
        # Redirect on-disk writes into the pytest tmp dir so the suite
        # never touches the real ``uploads/`` tree.
        from app.modules.correspondence import router as corr_router

        monkeypatch.setattr(corr_router, "ATTACHMENTS_DIR", tmp_path / "attachments")

        owner_id = await _make_user(db_session)
        # The test app's user-override always returns ``str(owner_id)``
        # so the IDOR / ownership gate sees the same caller as the row.
        nonlocal_owner = str(owner_id)
        project_id = await _make_project(db_session, owner_id)
        service = CorrespondenceService(db_session)
        item = await service.create_correspondence(
            CorrespondenceCreate(
                project_id=project_id,
                direction="outgoing",
                subject="Attach this",
                correspondence_type="email",
            ),
            user_id=nonlocal_owner,
        )
        await db_session.commit()

        app = _build_app(db_session, caller_id=nonlocal_owner)
        transport = httpx.ASGITransport(app=app)

        # ``evil.png`` whose body is HTML with a <script> payload —
        # extension + Content-Type are the attacker's; only magic bytes
        # decide what we accept. Note that the file_signature detector
        # *would* classify this as ``xml`` (its branch tolerates any
        # ``<tag>``), but ``ALLOWED_ATTACHMENT_TYPES`` deliberately
        # excludes ``xml`` to keep the XSS-prone HTML payload out, so the
        # upload gate returns 415.
        fake_png = b"<html><script>alert('xss')</script></html>"
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                f"/v1/correspondence/{item.id}/attachments/",
                files={"file": ("evil.png", fake_png, "image/png")},
            )
        assert resp.status_code == 415, resp.text
        # And nothing was written to disk.
        attachments_dir = tmp_path / "attachments"
        if attachments_dir.exists():
            assert list(attachments_dir.iterdir()) == []

    @pytest.mark.asyncio
    async def test_real_pdf_is_accepted(self, db_session, tmp_path, monkeypatch):
        """Positive case: a real PDF (correct magic bytes) goes through."""
        from app.modules.correspondence import router as corr_router

        monkeypatch.setattr(corr_router, "ATTACHMENTS_DIR", tmp_path / "attachments")

        owner_id = await _make_user(db_session)
        owner = str(owner_id)
        project_id = await _make_project(db_session, owner_id)
        service = CorrespondenceService(db_session)
        item = await service.create_correspondence(
            CorrespondenceCreate(
                project_id=project_id,
                direction="outgoing",
                subject="With attachment",
                correspondence_type="email",
            ),
            user_id=owner,
        )
        await db_session.commit()

        app = _build_app(db_session, caller_id=owner)
        transport = httpx.ASGITransport(app=app)

        pdf_body = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n...rest of file..."
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                f"/v1/correspondence/{item.id}/attachments/",
                files={"file": ("contract.pdf", pdf_body, "application/pdf")},
            )
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert len(payload["attachments"]) == 1
        # Server-derived filename, not attacker-controlled "contract.pdf".
        stored = payload["attachments"][0]
        assert stored.startswith("correspondence/attachments/")
        assert stored.endswith(".pdf")

    @pytest.mark.asyncio
    async def test_download_keeps_the_original_file_name(self, db_session, tmp_path, monkeypatch):
        """The sender's file name survives storage and comes back RFC 5987 encoded."""
        from urllib.parse import quote

        from app.modules.correspondence import router as corr_router

        monkeypatch.setattr(corr_router, "ATTACHMENTS_DIR", tmp_path / "correspondence" / "attachments")
        monkeypatch.setattr(corr_router, "_UPLOADS_BASE", tmp_path)

        owner_id = await _make_user(db_session)
        owner = str(owner_id)
        project_id = await _make_project(db_session, owner_id)
        item = await CorrespondenceService(db_session).create_correspondence(
            CorrespondenceCreate(
                project_id=project_id, direction="incoming", subject="Letter", correspondence_type="letter"
            ),
            user_id=owner,
        )
        await db_session.commit()

        name = "Письмо подрядчику №5.pdf"
        transport = httpx.ASGITransport(app=_build_app(db_session, caller_id=owner))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            up = await client.post(
                f"/v1/correspondence/{item.id}/attachments/",
                files={"file": ("../../" + name, b"%PDF-1.7\nbody", "application/pdf")},
            )
            assert up.status_code == 200, up.text
            stored = up.json()["attachments"][0]
            assert stored.endswith("__" + name)
            assert ".." not in stored
            down = await client.get(f"/v1/correspondence/{item.id}/attachments/0")
        assert down.status_code == 200, down.text
        assert f"filename*=UTF-8''{quote(name, safe='')}" in down.headers["content-disposition"]

    def test_original_name_is_bounded_and_cleaned(self):
        from app.modules.correspondence.router import _original_name, attachment_download_name

        assert _original_name('a<b>:c"|?*.pdf') == "a_b__c____.pdf"
        assert _original_name(None) == "attachment.bin"
        long_name = _original_name("x" * 300 + ".pdf")
        assert len(long_name) == 120 and long_name.endswith(".pdf")
        legacy = "3f2a7c1e-0b9d-4e55-8a61-2c4d9e0f1a2b_1a2b3c4d.pdf"
        assert attachment_download_name(legacy) == legacy

    @pytest.mark.asyncio
    async def test_attachment_over_the_cap_is_refused_with_413(self, db_session, tmp_path, monkeypatch):
        """The body is spooled with a ceiling; past it the upload is a 413, nothing is stored."""
        from app.modules.correspondence import router as corr_router

        monkeypatch.setattr(corr_router, "ATTACHMENTS_DIR", tmp_path / "attachments")
        monkeypatch.setattr(corr_router, "MAX_ATTACHMENT_BYTES", 32)

        owner_id = await _make_user(db_session)
        owner = str(owner_id)
        project_id = await _make_project(db_session, owner_id)
        item = await CorrespondenceService(db_session).create_correspondence(
            CorrespondenceCreate(
                project_id=project_id,
                direction="incoming",
                subject="Large scan",
                correspondence_type="letter",
            ),
            user_id=owner,
        )
        await db_session.commit()

        transport = httpx.ASGITransport(app=_build_app(db_session, caller_id=owner))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                f"/v1/correspondence/{item.id}/attachments/",
                files={"file": ("scan.pdf", b"%PDF-1.7\n" + b"0" * 64, "application/pdf")},
            )
        assert resp.status_code == 413, resp.text
        attachments_dir = tmp_path / "attachments"
        assert not attachments_dir.exists() or list(attachments_dir.iterdir()) == []


class TestLifecycleAndDeadline:
    """status + response_required_by + contract_clause_ref round-trip, and the
    router-computed ``is_overdue`` / ``days_until_due`` fields.

    A record only reads as overdue while it still awaits a reply (status
    ``open`` or ``awaiting_response``) and its deadline has passed; a responded
    or closed record never flags overdue even with a deadline in the past, and
    a record with no deadline reports ``days_until_due`` as ``None``.
    """

    async def _create(self, db_session, **kwargs):
        owner_id = await _make_user(db_session)
        owner = str(owner_id)
        project_id = await _make_project(db_session, owner_id)
        service = CorrespondenceService(db_session)
        item = await service.create_correspondence(
            CorrespondenceCreate(
                project_id=project_id,
                direction="incoming",
                subject="Notice under the contract",
                correspondence_type="notice",
                **kwargs,
            ),
            user_id=owner,
        )
        await db_session.commit()
        return owner, item

    @pytest.mark.asyncio
    async def test_awaiting_past_deadline_is_overdue(self, db_session):
        owner, item = await self._create(
            db_session,
            status="awaiting_response",
            response_required_by="2020-01-01",
            contract_clause_ref="NEC cl. 61.3",
        )
        app = _build_app(db_session, caller_id=owner)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"/v1/correspondence/{item.id}")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "awaiting_response"
        assert body["response_required_by"] == "2020-01-01"
        assert body["contract_clause_ref"] == "NEC cl. 61.3"
        assert body["is_overdue"] is True
        assert body["days_until_due"] is not None and body["days_until_due"] < 0

    @pytest.mark.asyncio
    async def test_open_future_deadline_not_overdue(self, db_session):
        owner, item = await self._create(
            db_session,
            status="open",
            response_required_by="2999-12-31",
        )
        app = _build_app(db_session, caller_id=owner)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"/v1/correspondence/{item.id}")
        body = resp.json()
        assert body["is_overdue"] is False
        assert body["days_until_due"] is not None and body["days_until_due"] > 0

    @pytest.mark.asyncio
    async def test_responded_past_deadline_not_overdue(self, db_session):
        owner, item = await self._create(
            db_session,
            status="responded",
            response_required_by="2020-01-01",
        )
        app = _build_app(db_session, caller_id=owner)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"/v1/correspondence/{item.id}")
        # Deadline is in the past but the reply is in, so it is not overdue.
        assert resp.json()["is_overdue"] is False

    @pytest.mark.asyncio
    async def test_no_deadline_reports_none(self, db_session):
        owner, item = await self._create(db_session, status="open")
        app = _build_app(db_session, caller_id=owner)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"/v1/correspondence/{item.id}")
        body = resp.json()
        assert body["status"] == "open"
        assert body["response_required_by"] is None
        assert body["is_overdue"] is False
        assert body["days_until_due"] is None

    def test_clause_ref_control_chars_scrubbed(self):
        payload = CorrespondenceCreate(
            project_id=uuid.uuid4(),
            direction="outgoing",
            subject="Served notice",
            correspondence_type="notice",
            contract_clause_ref="NEC\r\ncl. 61.3",
        )
        assert payload.contract_clause_ref == "NEC cl. 61.3"


class TestProjectScopeIDOR:
    @pytest.mark.asyncio
    async def test_cross_tenant_get_returns_404(self, db_session):
        # Two real users; victim owns the project, attacker is logged in.
        victim_id = await _make_user(db_session, email="victim@example.com")
        attacker_id = await _make_user(db_session, email="attacker@example.com")
        victim_project_id = await _make_project(db_session, victim_id)
        service = CorrespondenceService(db_session)
        victim_corr = await service.create_correspondence(
            CorrespondenceCreate(
                project_id=victim_project_id,
                direction="incoming",
                subject="Confidential litigation update",
                correspondence_type="letter",
            ),
            user_id=str(victim_id),
        )
        await db_session.commit()

        # The HTTP client runs as the attacker.
        app = _build_app(db_session, caller_id=str(attacker_id))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"/v1/correspondence/{victim_corr.id}")
        assert resp.status_code == 404, resp.text
        assert "Confidential" not in resp.text


class TestListStatusFilter:
    """The list endpoint filters by lifecycle status (?status=), so a user can
    narrow a busy log to just the open items or the closed ones.
    """

    async def _seed(self, db_session):
        owner_id = await _make_user(db_session)
        project_id = await _make_project(db_session, owner_id)
        service = CorrespondenceService(db_session)
        for subject, st in (
            ("First open item", "open"),
            ("Second open item", "open"),
            ("A closed item", "closed"),
        ):
            await service.create_correspondence(
                CorrespondenceCreate(
                    project_id=project_id,
                    direction="incoming",
                    subject=subject,
                    correspondence_type="letter",
                    status=st,
                ),
                user_id=str(owner_id),
            )
        await db_session.commit()
        return str(owner_id), project_id

    @pytest.mark.asyncio
    async def test_status_filter_narrows_the_list(self, db_session):
        owner, project_id = await self._seed(db_session)
        app = _build_app(db_session, caller_id=owner)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            all_resp = await client.get(f"/v1/correspondence/?project_id={project_id}")
            open_resp = await client.get(f"/v1/correspondence/?project_id={project_id}&status=open")
            closed_resp = await client.get(f"/v1/correspondence/?project_id={project_id}&status=closed")
        assert all_resp.status_code == 200, all_resp.text
        all_page = all_resp.json()
        assert len(all_page["items"]) == 3
        # `total` counts what the filter matched, not what the page holds, so
        # it has to move with the filter rather than with the page size.
        assert all_page["total"] == 3
        assert open_resp.status_code == 200, open_resp.text
        open_page = open_resp.json()
        open_rows = open_page["items"]
        assert len(open_rows) == 2
        assert open_page["total"] == 2
        assert {r["status"] for r in open_rows} == {"open"}
        closed_page = closed_resp.json()
        closed_rows = closed_page["items"]
        assert len(closed_rows) == 1
        assert closed_page["total"] == 1
        assert closed_rows[0]["status"] == "closed"

    @pytest.mark.asyncio
    async def test_unknown_status_value_is_rejected(self, db_session):
        owner, project_id = await self._seed(db_session)
        app = _build_app(db_session, caller_id=owner)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get(f"/v1/correspondence/?project_id={project_id}&status=bogus")
        # The status query param is regex-validated, so an unknown value is a
        # 422 rather than a silent full-list fallback.
        assert resp.status_code == 422, resp.text
