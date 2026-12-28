# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Integration tests for the Field Diary MVP (task #113 / Epic F).

End-to-end exercises:
    * PIN-gated magic-link request → consume → session-bearer flow.
    * Diary FSM (draft → submit; can't edit after submit; idempotent submit).
    * Attachment size cap (read from the enforcing constant, not remembered).
    * PIN header is required on every field endpoint (magic-link alone is not enough).
    * Wrong PIN returns 401.
    * Mocked SMS provider records the payload for assertion.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from typing import AsyncIterator

os.environ["EXPOSE_DEV_AUTH_SECRETS"] = "true"  # so request-magic-link returns dev_token/dev_pin

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker  # noqa: E402

from app.dependencies import get_session  # noqa: E402
from app.modules.field_diary import models as fd_models  # noqa: E402,F401
from app.modules.field_diary.models import DiaryEntry, FieldModuleGrant  # noqa: E402
from app.modules.field_diary.router import router as fd_router  # noqa: E402
from app.modules.field_diary.service import (  # noqa: E402
    FieldDiaryService,
    clear_sms_log,
    get_sms_log,
    now_utc,
)
from app.modules.projects.models import Project  # noqa: E402
from app.modules.users.models import User  # noqa: E402
from tests._pg import isolated_engine  # noqa: E402

# ── Fixtures ──────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def engine_and_session():
    # PostgreSQL isolation: a throwaway database cloned from the full-schema
    # template. The app opens its OWN independent sessions per request from this
    # engine and relies on data committed in the test's seeding sessions being
    # visible across those separate connections, so a real engine (not a
    # rolled-back transactional session) is required here.
    async with isolated_engine() as engine:
        SessionFactory = async_sessionmaker(engine, expire_on_commit=False)
        yield engine, SessionFactory


@pytest_asyncio.fixture
async def app_and_client(engine_and_session) -> AsyncIterator[tuple]:
    _engine, SessionFactory = engine_and_session

    app = FastAPI()
    app.include_router(fd_router, prefix="/v1/field-diary")

    async def _session_override():
        async with SessionFactory() as s:
            try:
                yield s
                await s.commit()
            except Exception:
                await s.rollback()
                raise

    app.dependency_overrides[get_session] = _session_override

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield app, client, SessionFactory


async def _seed_user_and_project(SessionFactory) -> tuple[uuid.UUID, uuid.UUID]:  # noqa: N803
    async with SessionFactory() as s:
        owner = User(
            email=f"owner-{uuid.uuid4().hex[:6]}@example.com",
            hashed_password="x",
            role="admin",
        )
        s.add(owner)
        await s.flush()
        proj = Project(
            name=f"P-{uuid.uuid4().hex[:6]}",
            owner_id=owner.id,
        )
        s.add(proj)
        await s.flush()
        owner_id = owner.id
        proj_id = proj.id
        await s.commit()
    return owner_id, proj_id


async def _request_link_and_grant(
    client,
    SessionFactory,  # noqa: N803 — sqlalchemy convention is PascalCase here
    *,
    project_id: uuid.UUID,
    phone: str = "+491701234567",
) -> tuple[str, str, uuid.UUID]:
    """Drive the auth flow + admin grant to a usable ``(token, pin, user_id)``."""
    clear_sms_log()

    # 1) Request magic link (no auth required) — provisions a field user.
    r = await client.post(
        "/v1/field-diary/auth/request-magic-link/",
        json={
            "phone": phone,
            "project_id": str(project_id),
            "module_key": "field_diary",
        },
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["accepted"] is True
    assert body["dev_token"] is not None  # EXPOSE_DEV_AUTH_SECRETS=true
    assert body["dev_pin"] is not None
    assert len(body["dev_pin"]) == 6

    # Confirm SMS sink captured the payload.
    sms = get_sms_log()
    assert len(sms) == 1
    assert sms[0]["phone"] == phone
    assert "PIN" in sms[0]["body"]
    assert body["dev_pin"] in sms[0]["body"]

    # Resolve the provisioned user_id.
    from sqlalchemy import select

    synth = f"field+{phone.lstrip('+')}@field.local"
    async with SessionFactory() as s:
        row = (await s.execute(select(User).where(User.email == synth))).scalar_one()
        user_id = row.id

    # 2) Operator grants the module (raw service call — admin RBAC path
    #    isn't wired in this isolated FastAPI test app).
    async with SessionFactory() as s:
        svc = FieldDiaryService(s)
        from app.modules.field_diary.schemas import FieldModuleGrantCreate

        await svc.create_grant(
            FieldModuleGrantCreate(
                user_id=user_id,
                project_id=project_id,
                module_key="field_diary",
            ),
            granted_by=user_id,
        )
        await s.commit()

    return body["dev_token"], body["dev_pin"], user_id


async def _open_session(client, token: str, pin: str) -> str:
    r = await client.post(
        "/v1/field-diary/auth/consume/",
        json={"token": token, "pin": pin},
    )
    assert r.status_code == 200, r.text
    return r.json()["session_token"]


def _link_token(invite: dict) -> str:
    return invite["link_url"].rsplit("/field/", 1)[1].split("?")[0]


# ── Tests ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_request_magic_link_logs_sms(app_and_client) -> None:
    """The mocked SMS sender records the dispatched payload."""
    _app, client, SessionFactory = app_and_client
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    clear_sms_log()

    r = await client.post(
        "/v1/field-diary/auth/request-magic-link/",
        json={
            "phone": "+491701234567",
            "project_id": str(project_id),
            "module_key": "field_diary",
        },
    )
    assert r.status_code == 202
    body = r.json()
    # EXPOSE_DEV_AUTH_SECRETS=true → plaintext exposed in body for test convenience.
    assert body["dev_token"]
    assert body["dev_pin"]

    sms = get_sms_log()
    assert len(sms) == 1
    assert sms[0]["phone"] == "+491701234567"
    assert body["dev_pin"] in sms[0]["body"]
    assert body["dev_token"] in sms[0]["body"]


@pytest.mark.asyncio
async def test_pin_required_on_field_endpoints(app_and_client) -> None:
    """Bearer session-token alone is not enough — X-Field-PIN must be present."""
    _app, client, SessionFactory = app_and_client
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _user_id = await _request_link_and_grant(
        client,
        SessionFactory,
        project_id=project_id,
    )
    session_token = await _open_session(client, token, pin)

    # Hitting an endpoint WITHOUT the PIN header → 401.
    r = await client.get(
        "/v1/field-diary/entries/",
        headers={"Authorization": f"Bearer {session_token}"},
    )
    assert r.status_code == 401
    assert "PIN" in r.json()["detail"]

    # With the PIN header → 200 (empty list).
    r = await client.get(
        "/v1/field-diary/entries/",
        headers={
            "Authorization": f"Bearer {session_token}",
            "X-Field-PIN": pin,
        },
    )
    assert r.status_code == 200
    assert r.json() == []


@pytest.mark.asyncio
async def test_pin_wrong_returns_401(app_and_client) -> None:
    """A correct token paired with a wrong PIN is 401."""
    _app, client, SessionFactory = app_and_client
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _user_id = await _request_link_and_grant(
        client,
        SessionFactory,
        project_id=project_id,
    )
    session_token = await _open_session(client, token, pin)

    bad_pin = "000000" if pin != "000000" else "999999"
    r = await client.get(
        "/v1/field-diary/entries/",
        headers={
            "Authorization": f"Bearer {session_token}",
            "X-Field-PIN": bad_pin,
        },
    )
    assert r.status_code == 401


@pytest.mark.asyncio
async def test_diary_entry_lifecycle(app_and_client) -> None:
    """draft → submit; submit is idempotent; can't edit after submit."""
    _app, client, SessionFactory = app_and_client
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _user_id = await _request_link_and_grant(
        client,
        SessionFactory,
        project_id=project_id,
    )
    session_token = await _open_session(client, token, pin)
    headers = {
        "Authorization": f"Bearer {session_token}",
        "X-Field-PIN": pin,
    }

    # Create draft.
    r = await client.post(
        "/v1/field-diary/entries/",
        headers=headers,
        json={
            "project_id": str(project_id),
            "entry_date": "2026-05-25",
            "weather": "Sunny",
            "headcount": 5,
            "notes_md": "Poured slab in zone A.",
        },
    )
    assert r.status_code == 201, r.text
    entry = r.json()
    entry_id = entry["id"]
    assert entry["status"] == "draft"

    # PATCH draft — succeeds.
    r = await client.patch(
        f"/v1/field-diary/entries/{entry_id}/",
        headers=headers,
        json={"headcount": 7},
    )
    assert r.status_code == 200
    assert r.json()["headcount"] == 7

    # Submit.
    r = await client.post(
        f"/v1/field-diary/entries/{entry_id}/submit/",
        headers=headers,
    )
    assert r.status_code == 200
    assert r.json()["status"] == "submitted"

    # Submit again — idempotent (still 200, still submitted).
    r = await client.post(
        f"/v1/field-diary/entries/{entry_id}/submit/",
        headers=headers,
    )
    assert r.status_code == 200
    assert r.json()["status"] == "submitted"

    # PATCH after submit — rejected (409).
    r = await client.patch(
        f"/v1/field-diary/entries/{entry_id}/",
        headers=headers,
        json={"headcount": 99},
    )
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_diary_attachment_upload_size_limit(app_and_client, monkeypatch) -> None:
    """An attachment over the cap is rejected with 413, whatever the cap is."""
    _app, client, SessionFactory = app_and_client
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _user_id = await _request_link_and_grant(
        client,
        SessionFactory,
        project_id=project_id,
    )
    session_token = await _open_session(client, token, pin)
    headers = {
        "Authorization": f"Bearer {session_token}",
        "X-Field-PIN": pin,
    }

    # Create a draft to attach to.
    r = await client.post(
        "/v1/field-diary/entries/",
        headers=headers,
        json={
            "project_id": str(project_id),
            "entry_date": "2026-05-25",
            "notes_md": "Initial.",
        },
    )
    assert r.status_code == 201
    entry_id = r.json()["id"]

    # Read the cap rather than remembering it. This test asserted a hard 26 MB
    # against a remembered 25 MB limit, and the enforced constant had been
    # raised to 200 MB without it: the upload was accepted, and the failure said
    # the cap was broken when what had actually broken was the test's memory of
    # it. A number worth enforcing is worth reading from the thing enforcing it.
    from app.modules.field_diary import router as diary_router

    cap = diary_router.MAX_ATTACHMENT_BYTES
    monkeypatch.setattr(diary_router, "MAX_ATTACHMENT_BYTES", 1024 * 1024)

    oversized = b"\x00" * (1024 * 1024 + 1)
    files = {"file": ("big.mp4", oversized, "video/mp4")}
    r = await client.post(
        f"/v1/field-diary/entries/{entry_id}/attachments/",
        headers=headers,
        files=files,
    )
    assert r.status_code == 413
    # The refusal has to quote the cap it is actually enforcing. A message
    # naming a different number sends somebody to shrink a file that would
    # have been accepted, or to give up on one that would not.
    assert "1 MB" in r.json()["detail"]["message"]

    # And the real cap is a sane one. A phone on site uploads photos and short
    # video over a connection that may be a bar of signal, so this is a number
    # somebody chose, not a default to drift.
    assert cap == 100 * 1024 * 1024


@pytest.mark.asyncio
async def test_a_diary_takes_site_files_only_and_gives_them_back_until_submitted(
    app_and_client, tmp_path, monkeypatch
) -> None:
    from dataclasses import replace

    from app.modules.field_diary import router as diary_router

    monkeypatch.setattr(diary_router, "ATTACHMENTS_DIR", tmp_path)
    _app, client, SessionFactory = app_and_client  # noqa: N806
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    headers, _ = await _worker_headers(client, SessionFactory, project_id, "+491701234511")
    theirs, _ = await _worker_headers(client, SessionFactory, project_id, "+491701234512")
    created = await client.post(
        "/v1/field-diary/entries/", headers=headers, json={"project_id": str(project_id), "entry_date": "2026-05-25"}
    )
    base = f"/v1/field-diary/entries/{created.json()['id']}/"

    async def send(name: str, content: bytes):
        return await client.post(base + "attachments/", headers=headers, files={"file": (name, content, "image/png")})

    for name, content in (
        ("tool.exe", b"MZ" + b"\x00" * 60),
        ("page.html", b"<html><script>1</script></html>"),
        ("renamed.pdf", b"MZ" + b"\x00" * 60),
        ("renamed.jpg", b"<html></html>"),
    ):
        refused = await send(name, content)
        assert refused.status_code == 415, name
        assert "PDF" in refused.json()["detail"]["message"]
    assert not list(tmp_path.iterdir())

    kept = await send("note.pdf", b"%PDF-1.7\n1")
    taken_back = await send("clip.mp4", b"\x00\x00\x00\x18ftypisom" + b"\x00" * 20)
    assert (kept.status_code, taken_back.status_code) == (201, 201)
    assert "storage_key" not in kept.json()

    monkeypatch.setattr(diary_router, "ATTACHMENT_POLICY", replace(diary_router.ATTACHMENT_POLICY, max_files=2))
    full = await send("more.pdf", b"%PDF-1.7\n2")
    assert (full.status_code, full.json()["detail"]["code"]) == (409, "too_many_files")

    video, note = (f"{base}attachments/{r.json()['id']}/" for r in (taken_back, kept))
    assert (await client.delete(video, headers=theirs)).status_code == 404
    assert (await client.delete(video, headers=headers)).status_code == 204
    assert [p.suffix for p in tmp_path.iterdir()] == [".pdf"]
    assert (await client.post(base + "submit/", headers=headers)).status_code == 200
    late = await client.delete(note, headers=headers)
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "file_locked")
    assert len(list(tmp_path.iterdir())) == 1


@pytest.mark.asyncio
async def test_diary_photo_attachment_is_stored_without_gps(app_and_client, tmp_path, monkeypatch) -> None:
    """A phone photo attached to a diary entry follows the GPS privacy default."""
    from io import BytesIO

    from PIL import Image

    from app.modules.field_diary import router as diary_router
    from app.modules.field_diary.models import DiaryAttachment

    monkeypatch.delenv("OE_PHOTO_KEEP_EXIF_GPS", raising=False)
    monkeypatch.setattr(diary_router, "ATTACHMENTS_DIR", tmp_path)
    _app, client, SessionFactory = app_and_client
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _user_id = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    session_token = await _open_session(client, token, pin)
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": pin}
    r = await client.post(
        "/v1/field-diary/entries/",
        headers=headers,
        json={"project_id": str(project_id), "entry_date": "2026-05-25", "notes_md": "Pour."},
    )
    assert r.status_code == 201
    entry_id = r.json()["id"]

    img = Image.new("RGB", (32, 24), (120, 140, 160))
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (52.0, 31.0, 12.0), 3: "E", 4: (13.0, 24.0, 18.0)}
    buf = BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes(), quality=90)
    r = await client.post(
        f"/v1/field-diary/entries/{entry_id}/attachments/",
        headers=headers,
        files={"file": ("site.jpg", buf.getvalue(), "text/html")},
    )
    assert r.status_code == 201, r.text

    stored = list(tmp_path.iterdir())
    assert len(stored) == 1
    with Image.open(BytesIO(stored[0].read_bytes())) as saved:
        assert 0x8825 not in saved.getexif()
    async with SessionFactory() as s:
        row = await s.get(DiaryAttachment, uuid.UUID(r.json()["id"]))
        assert row.mime_type == "image/jpeg"


@pytest.mark.asyncio
async def test_diary_endpoint_blocked_without_grant(app_and_client) -> None:
    """A valid session for a project the user has NO grant on returns 403."""
    _app, client, SessionFactory = app_and_client
    _owner, project_id = await _seed_user_and_project(SessionFactory)

    # Run the auth flow but DO NOT grant the module.
    from sqlalchemy import select

    clear_sms_log()
    phone = "+491709999000"
    r = await client.post(
        "/v1/field-diary/auth/request-magic-link/",
        json={
            "phone": phone,
            "project_id": str(project_id),
            "module_key": "field_diary",
        },
    )
    assert r.status_code == 202
    body = r.json()

    session_token = await _open_session(client, body["dev_token"], body["dev_pin"])

    r = await client.get(
        "/v1/field-diary/entries/",
        headers={
            "Authorization": f"Bearer {session_token}",
            "X-Field-PIN": body["dev_pin"],
        },
    )
    assert r.status_code == 403
    assert "grant" in r.json()["detail"].lower()

    # Sanity check: the user was provisioned, just without a grant.
    synth = f"field+{phone.lstrip('+')}@field.local"
    async with SessionFactory() as s:
        u = (await s.execute(select(User).where(User.email == synth))).scalar_one_or_none()
        assert u is not None


@pytest.mark.asyncio
async def test_diary_entry_unique_per_author_date(app_and_client) -> None:
    """Same author can't create two entries on the same date."""
    _app, client, SessionFactory = app_and_client
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _user_id = await _request_link_and_grant(
        client,
        SessionFactory,
        project_id=project_id,
    )
    session_token = await _open_session(client, token, pin)
    headers = {
        "Authorization": f"Bearer {session_token}",
        "X-Field-PIN": pin,
    }

    payload = {
        "project_id": str(project_id),
        "entry_date": "2026-05-25",
        "notes_md": "first",
    }
    r = await client.post(
        "/v1/field-diary/entries/",
        headers=headers,
        json=payload,
    )
    assert r.status_code == 201

    # Same author + date → 409.
    r = await client.post(
        "/v1/field-diary/entries/",
        headers=headers,
        json=payload,
    )
    assert r.status_code == 409


@pytest.mark.asyncio
async def test_offline_activity_replay_is_idempotent(app_and_client) -> None:
    """A queued activity replayed twice (same client_op_id) creates ONE row.

    This is the durable-sync-ledger guarantee for TOP-30 #14: the offline field
    shell drains at-least-once (a reconnect that fires twice, or a write whose
    response was lost), re-sending the same op. Without the server-side ledger
    the by-date activity append inserted a duplicate row each time - duplicate
    logged hours feeding duplicate payroll labour. The ledger keyed on
    client_op_id must collapse the replay to a single activity.
    """
    from sqlalchemy import func, select

    from app.modules.field_diary.models import DiaryActivity, FieldSyncLedger

    _app, client, SessionFactory = app_and_client
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _user_id = await _request_link_and_grant(
        client,
        SessionFactory,
        project_id=project_id,
    )
    session_token = await _open_session(client, token, pin)
    headers = {
        "Authorization": f"Bearer {session_token}",
        "X-Field-PIN": pin,
    }

    date = "2026-05-25"
    op_id = "11111111-2222-3333-4444-555555555555"
    body = {
        "activity_type": "work",
        "description": "Poured slab zone A",
        "hours": "8",
        "started_at": f"{date}T07:00:00",
        "ended_at": f"{date}T15:00:00",
        "metadata": {"task": "concrete"},
        "client_op_id": op_id,
    }

    # First replay: applies, returns 201 with the new activity id.
    r1 = await client.post(
        f"/v1/field-diary/entries/by-date/{date}/activities/",
        headers=headers,
        json=body,
    )
    assert r1.status_code == 201, r1.text
    first_id = r1.json()["id"]

    # Second replay of the SAME op_id (the "reconnect fired twice" case).
    r2 = await client.post(
        f"/v1/field-diary/entries/by-date/{date}/activities/",
        headers=headers,
        json=body,
    )
    assert r2.status_code == 201, r2.text
    # The server returned the ORIGINAL row, not a fresh one.
    assert r2.json()["id"] == first_id

    # Exactly one activity row and one ledger row exist.
    async with SessionFactory() as s:
        act_count = (await s.execute(select(func.count()).select_from(DiaryActivity))).scalar_one()
        assert act_count == 1
        ledger = (
            await s.execute(
                select(FieldSyncLedger).where(FieldSyncLedger.client_op_id == op_id),
            )
        ).scalar_one()
        assert str(ledger.result_id) == str(first_id)
        assert ledger.op_kind == "field.diary.activity"


@pytest.mark.asyncio
async def test_online_activity_without_op_id_not_deduplicated(app_and_client) -> None:
    """Two direct (online) appends with no client_op_id are two distinct rows.

    Dedup is opt-in on the device-supplied key; an online caller that omits it
    gets normal append-only behaviour (no accidental collapse of two real
    distinct activities).
    """
    from sqlalchemy import func, select

    from app.modules.field_diary.models import DiaryActivity

    _app, client, SessionFactory = app_and_client
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _user_id = await _request_link_and_grant(
        client,
        SessionFactory,
        project_id=project_id,
    )
    session_token = await _open_session(client, token, pin)
    headers = {
        "Authorization": f"Bearer {session_token}",
        "X-Field-PIN": pin,
    }

    date = "2026-05-26"
    body = {"activity_type": "work", "description": "shift", "hours": "4"}

    for _ in range(2):
        r = await client.post(
            f"/v1/field-diary/entries/by-date/{date}/activities/",
            headers=headers,
            json=body,
        )
        assert r.status_code == 201, r.text

    async with SessionFactory() as s:
        act_count = (await s.execute(select(func.count()).select_from(DiaryActivity))).scalar_one()
        assert act_count == 2


# ── Approval is what costs the hours ──────────────────────────────────────


async def _submitted_entry_with_hours(client, SessionFactory, headers, date: str) -> uuid.UUID:  # noqa: N803
    """An entry carrying four payable hours, submitted and awaiting approval."""
    r = await client.post(
        f"/v1/field-diary/entries/by-date/{date}/activities/",
        headers=headers,
        json={"activity_type": "work", "description": "shift", "hours": "4"},
    )
    assert r.status_code == 201, r.text

    async with SessionFactory() as s:
        entry_id = (await s.execute(select(DiaryEntry.id).where(DiaryEntry.entry_date == date))).scalar_one()

    r = await client.post(f"/v1/field-diary/entries/{entry_id}/submit/", headers=headers)
    assert r.status_code == 200, r.text
    return entry_id


@pytest.mark.asyncio
async def test_submitting_no_longer_costs_the_hours(app_and_client, monkeypatch) -> None:
    """Submitting says the worker finished writing, not that anyone checked it.

    These hours land on a budget line's actuals, and the person submitting is
    the person the hours pay. The desktop timesheet has always needed a
    manager; the same hours captured on site now need one too.
    """
    _app, client, SessionFactory = app_and_client
    _owner_id, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _uid = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    session_token = await _open_session(client, token, pin)
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": pin}

    published: list[dict] = []
    monkeypatch.setattr(
        "app.modules.field_diary.events.publish_diary_labour",
        lambda **kwargs: published.append(kwargs),
    )

    await _submitted_entry_with_hours(client, SessionFactory, headers, "2026-06-01")

    assert published == [], "submitting must not reach the cost model"

    async with SessionFactory() as s:
        stamped = (
            await s.execute(select(DiaryEntry.labour_published_at).where(DiaryEntry.entry_date == "2026-06-01"))
        ).scalar_one()
    assert stamped is None


@pytest.mark.asyncio
async def test_approving_costs_the_hours_exactly_once(app_and_client, monkeypatch) -> None:
    _app, client, SessionFactory = app_and_client
    _owner_id, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _uid = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    session_token = await _open_session(client, token, pin)
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": pin}

    published: list[dict] = []
    monkeypatch.setattr(
        "app.modules.field_diary.events.publish_diary_labour",
        lambda **kwargs: published.append(kwargs),
    )

    entry_id = await _submitted_entry_with_hours(client, SessionFactory, headers, "2026-06-02")

    from app.modules.field_diary.service import FieldDiaryService as _Svc

    async with SessionFactory() as s:
        service = _Svc(s)
        await service.approve_diary_entry(entry_id, approver_id=_owner_id)
        await s.commit()

    assert len(published) == 1, "approval is what costs the hours"
    assert published[0]["entry_id"] == str(entry_id)

    # Approving again must not cost them a second time. The FSM returns early
    # on an already-approved entry, and the mark backs that up independently.
    async with SessionFactory() as s:
        service = _Svc(s)
        await service.approve_diary_entry(entry_id, approver_id=_owner_id)
        await s.commit()

    assert len(published) == 1


@pytest.mark.asyncio
async def test_an_entry_already_costed_on_submit_is_not_costed_again(app_and_client, monkeypatch) -> None:
    """The upgrade case, which is the one that would break a live project.

    Every entry submitted before this change had its hours costed on submit.
    The migration marks them, and approving one of them afterwards must not
    post the same hours a second time.
    """
    _app, client, SessionFactory = app_and_client
    _owner_id, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _uid = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    session_token = await _open_session(client, token, pin)
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": pin}

    published: list[dict] = []
    monkeypatch.setattr(
        "app.modules.field_diary.events.publish_diary_labour",
        lambda **kwargs: published.append(kwargs),
    )

    entry_id = await _submitted_entry_with_hours(client, SessionFactory, headers, "2026-06-03")

    # Stand in for what the migration writes on an install that was running
    # the old behaviour.
    from datetime import UTC, datetime

    from sqlalchemy import update as sa_update

    async with SessionFactory() as s:
        await s.execute(
            sa_update(DiaryEntry).where(DiaryEntry.id == entry_id).values(labour_published_at=datetime.now(UTC))
        )
        await s.commit()

    from app.modules.field_diary.service import FieldDiaryService as _Svc

    async with SessionFactory() as s:
        service = _Svc(s)
        entry = await service.approve_diary_entry(entry_id, approver_id=_owner_id)
        await s.commit()
        assert entry.status == "approved", "the approval itself still goes through"

    assert published == []


@pytest.mark.asyncio
async def test_a_field_worker_cannot_approve_their_own_entry(app_and_client) -> None:
    """The approve route is on standard RBAC, not the field grant.

    Every other route in this module authenticates the worker through the PIN
    and magic link. That is right for capture and wrong for sign-off: the
    session belongs to the person the hours pay.
    """
    _app, client, SessionFactory = app_and_client
    _owner_id, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _uid = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    session_token = await _open_session(client, token, pin)
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": pin}

    entry_id = await _submitted_entry_with_hours(client, SessionFactory, headers, "2026-06-04")

    r = await client.post(f"/v1/field-diary/entries/{entry_id}/approve/", headers=headers)
    assert r.status_code in (401, 403), r.text

    async with SessionFactory() as s:
        status_now = (await s.execute(select(DiaryEntry.status).where(DiaryEntry.id == entry_id))).scalar_one()
    assert status_now == "submitted"


# ── Project roster ────────────────────────────────────────────────────────


async def _add_resource(
    SessionFactory,  # noqa: N803
    *,
    name: str,
    home_project_id: uuid.UUID | None = None,
    resource_type: str = "person",
    status: str = "active",
) -> uuid.UUID:
    from app.modules.resources.models import Resource

    async with SessionFactory() as s:
        row = Resource(
            code=f"R-{uuid.uuid4().hex[:8]}",
            name=name,
            resource_type=resource_type,
            status=status,
            home_project_id=home_project_id,
        )
        s.add(row)
        await s.flush()
        rid = row.id
        await s.commit()
    return rid


async def _assign(SessionFactory, resource_id: uuid.UUID, project_id: uuid.UUID) -> None:  # noqa: N803
    import datetime as _dt

    from app.modules.resources.models import Assignment

    async with SessionFactory() as s:
        s.add(
            Assignment(
                resource_id=resource_id,
                project_id=project_id,
                start_at=_dt.datetime(2026, 6, 1, tzinfo=_dt.UTC),
                end_at=_dt.datetime(2026, 6, 30, tzinfo=_dt.UTC),
            )
        )
        await s.commit()


@pytest.mark.asyncio
async def test_roster_offers_the_people_who_work_this_project(app_and_client) -> None:
    """Both ways a project staffs itself, and no third project's people.

    A resource homed on the project is site labour. A resource from the shared
    pool with an assignment here is somebody lent for the month. A foreman on
    site sees no difference between the two and would not accept "not on the
    list" for either.
    """
    _app, client, SessionFactory = app_and_client
    _owner_id, project_id = await _seed_user_and_project(SessionFactory)
    _other_owner, other_project = await _seed_user_and_project(SessionFactory)

    await _add_resource(SessionFactory, name="Homed Here", home_project_id=project_id)
    lent = await _add_resource(SessionFactory, name="Lent From Pool")
    await _assign(SessionFactory, lent, project_id)
    await _add_resource(SessionFactory, name="Somebody Else", home_project_id=other_project)
    await _add_resource(SessionFactory, name="Unassigned Pool Person")

    token, pin, _uid = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    session_token = await _open_session(client, token, pin)
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": pin}

    r = await client.get("/v1/field-diary/roster/", headers=headers)
    assert r.status_code == 200, r.text
    names = {row["name"] for row in r.json()}
    assert "Homed Here" in names
    assert "Lent From Pool" in names
    assert "Somebody Else" not in names
    assert "Unassigned Pool Person" not in names


@pytest.mark.asyncio
async def test_roster_carries_the_id_the_timesheet_matches_on(app_and_client) -> None:
    """The whole point of the list: the row has the resource id on it.

    A name is not a key. Hours captured against a typed name cannot be
    reconciled with the desktop timesheet, so the same person is counted from
    both sides and neither screen says so.
    """
    _app, client, SessionFactory = app_and_client
    _owner_id, project_id = await _seed_user_and_project(SessionFactory)
    rid = await _add_resource(SessionFactory, name="Marta Nowak", home_project_id=project_id)

    token, pin, _uid = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    session_token = await _open_session(client, token, pin)
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": pin}

    r = await client.get("/v1/field-diary/roster/", headers=headers)
    assert r.status_code == 200, r.text
    row = next(item for item in r.json() if item["name"] == "Marta Nowak")
    assert row["id"] == str(rid)
    assert row["code"]
    assert row["resource_type"] == "person"
    # A phone is not a payroll screen. It gets who somebody is, not what they cost.
    assert "default_cost_rate" not in row
    assert "currency" not in row


@pytest.mark.asyncio
async def test_roster_leaves_out_what_a_punch_clock_is_not_for(app_and_client) -> None:
    """An excavator does not punch in, and a leaver is not on site."""
    _app, client, SessionFactory = app_and_client
    _owner_id, project_id = await _seed_user_and_project(SessionFactory)

    await _add_resource(SessionFactory, name="Gang One", home_project_id=project_id, resource_type="crew")
    await _add_resource(SessionFactory, name="CAT 320", home_project_id=project_id, resource_type="equipment")
    await _add_resource(
        SessionFactory,
        name="Left In March",
        home_project_id=project_id,
        status="inactive",
    )

    token, pin, _uid = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    session_token = await _open_session(client, token, pin)
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": pin}

    r = await client.get("/v1/field-diary/roster/", headers=headers)
    assert r.status_code == 200, r.text
    names = {row["name"] for row in r.json()}
    assert "Gang One" in names
    assert "CAT 320" not in names
    assert "Left In March" not in names


@pytest.mark.asyncio
async def test_roster_needs_a_field_session(app_and_client) -> None:
    """A workforce list is not public. Same gate as every other field route."""
    _app, client, SessionFactory = app_and_client
    _owner_id, project_id = await _seed_user_and_project(SessionFactory)
    await _add_resource(SessionFactory, name="Homed Here", home_project_id=project_id)

    r = await client.get("/v1/field-diary/roster/")
    assert r.status_code in (401, 403), r.text

    token, pin, _uid = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    session_token = await _open_session(client, token, pin)
    # Session token without the PIN header is not a session.
    r = await client.get("/v1/field-diary/roster/", headers={"Authorization": f"Bearer {session_token}"})
    assert r.status_code in (401, 403), r.text


async def _worker_headers(client, SessionFactory, project_id, phone):  # noqa: N803
    token, pin, user_id = await _request_link_and_grant(client, SessionFactory, project_id=project_id, phone=phone)
    session_token = await _open_session(client, token, pin)
    return {"Authorization": f"Bearer {session_token}", "X-Field-PIN": pin}, user_id


@pytest.mark.asyncio
@pytest.mark.parametrize("phone", ["+491701234567", "+14155550134"], ids=["DE", "US"])
async def test_a_worker_cannot_change_a_colleagues_entry(app_and_client, phone) -> None:
    """Entries belong to their author: another worker on the same project gets a 404, not a write."""
    _app, client, SessionFactory = app_and_client  # noqa: N806
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    mine, _ = await _worker_headers(client, SessionFactory, project_id, phone)
    other_phone = "+4915112345678" if phone.startswith("+1") and not phone.startswith("+49") else "+14155550199"
    theirs, _ = await _worker_headers(client, SessionFactory, project_id, other_phone)

    created = await client.post(
        "/v1/field-diary/entries/",
        headers=mine,
        json={"project_id": str(project_id), "entry_date": "2026-05-26", "notes_md": "mine"},
    )
    assert created.status_code == 201, created.text
    eid = created.json()["id"]
    base = f"/v1/field-diary/entries/{eid}/"

    assert (await client.patch(base, headers=theirs, json={"notes_md": "overwritten"})).status_code == 404
    assert (await client.post(base + "submit/", headers=theirs)).status_code == 404
    act = {"activity_type": "work", "description": "x", "hours": 1}
    assert (await client.post(base + "activities/", headers=theirs, json=act)).status_code == 404
    files = {"file": ("a.txt", b"hello", "text/plain")}
    assert (await client.post(base + "attachments/", headers=theirs, files=files)).status_code == 404

    assert (await client.get(base, headers=mine)).json()["notes_md"] == "mine"
    assert (await client.patch(base, headers=mine, json={"notes_md": "edited"})).json()["notes_md"] == "edited"


@pytest.mark.asyncio
async def test_a_date_must_be_a_real_calendar_day(app_and_client) -> None:
    _app, client, SessionFactory = app_and_client  # noqa: N806
    _owner, project_id = await _seed_user_and_project(SessionFactory)
    headers, _ = await _worker_headers(client, SessionFactory, project_id, "+491701234567")

    for bad in ("2026-13-45", "2026-02-30", "2026-00-10"):
        r = await client.post(
            "/v1/field-diary/entries/",
            headers=headers,
            json={"project_id": str(project_id), "entry_date": bad},
        )
        assert r.status_code == 422, bad
        act = {"activity_type": "work", "description": "x", "hours": 1}
        r = await client.post(f"/v1/field-diary/entries/by-date/{bad}/activities/", headers=headers, json=act)
        assert r.status_code == 400, bad
        r = await client.get("/v1/field-diary/entries/", headers=headers, params={"date_from": bad})
        assert r.status_code in (400, 422), bad
    ok = await client.get(
        "/v1/field-diary/entries/", headers=headers, params={"date_from": "2026-02-28", "date_to": "2026-03-01"}
    )
    assert ok.status_code == 200


def _act_as(app, user_id: uuid.UUID, role: str) -> None:
    from app.dependencies import get_current_user_id, get_current_user_payload

    async def _uid() -> str:
        return str(user_id)

    async def _payload() -> dict:
        return {"sub": str(user_id), "role": role, "permissions": []}

    app.dependency_overrides[get_current_user_id] = _uid
    app.dependency_overrides[get_current_user_payload] = _payload


@pytest.mark.asyncio
@pytest.mark.parametrize("phone", ["+491701234567", "+14155550134"], ids=["DE", "US"])
async def test_a_manager_invites_a_worker_and_the_link_signs_them_in(app_and_client, phone) -> None:
    app, client, SessionFactory = app_and_client  # noqa: N806
    owner_id, project_id = await _seed_user_and_project(SessionFactory)
    _act_as(app, owner_id, "admin")
    body = {"phone": phone, "project_id": str(project_id)}

    r = await client.post("/v1/field-diary/invitations/", json=body)
    assert r.status_code == 201, r.text
    invite = r.json()
    assert invite["link_url"].startswith("http") and "/field/" in invite["link_url"]

    session_token = await _open_session(client, _link_token(invite), "482913")
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": "482913"}
    assert (await client.get("/v1/field-diary/entries/", headers=headers)).status_code == 200

    # inviting again re-uses the grant, mints a fresh link and ends the old session
    again = await client.post("/v1/field-diary/invitations/", json=body)
    assert again.status_code == 201 and again.json()["grant_id"] == invite["grant_id"]
    assert again.json()["link_url"] != invite["link_url"]

    page = (await client.get("/v1/field-diary/grants/", params={"project_id": str(project_id)})).json()
    grants = page["items"]
    assert page["total"] == 1 and [g["phone"] for g in grants] == [phone] and grants[0]["revoked_at"] is None

    assert (await client.get("/v1/field-diary/entries/", headers=headers)).status_code == 401
    session_token = await _open_session(client, _link_token(again.json()), "135790")
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": "135790"}
    assert (await client.get("/v1/field-diary/entries/", headers=headers)).status_code == 200
    assert (await client.delete(f"/v1/field-diary/grants/{invite['grant_id']}/")).status_code == 204
    assert (await client.get("/v1/field-diary/entries/", headers=headers)).status_code == 403


@pytest.mark.asyncio
async def test_invitations_are_for_managers_of_the_project(app_and_client) -> None:
    app, client, SessionFactory = app_and_client  # noqa: N806
    owner_id, project_id = await _seed_user_and_project(SessionFactory)
    async with SessionFactory() as s:
        stranger = User(email=f"mgr-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="manager")
        s.add(stranger)
        await s.flush()
        stranger_id = stranger.id
        await s.commit()
    body = {"phone": "+491701234567", "project_id": str(project_id)}

    _act_as(app, owner_id, "viewer")
    assert (await client.post("/v1/field-diary/invitations/", json=body)).status_code == 403
    assert (await client.get("/v1/field-diary/grants/", params={"project_id": str(project_id)})).status_code == 403

    _act_as(app, stranger_id, "manager")
    assert (await client.post("/v1/field-diary/invitations/", json=body)).status_code == 404
    assert (await client.get("/v1/field-diary/grants/", params={"project_id": str(project_id)})).status_code == 404

    _act_as(app, owner_id, "admin")
    assert (await client.post("/v1/field-diary/invitations/", json={**body, "phone": "0170 123"})).status_code == 422


async def _seed_managed_project(SessionFactory) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:  # noqa: N803
    """A project owned by a manager (no admin bypass), plus a manager without access to it."""
    async with SessionFactory() as s:
        users = [
            User(email=f"{n}-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="manager")
            for n in ("mine", "stranger")
        ]
        s.add_all(users)
        await s.flush()
        project = Project(name="Managed", owner_id=users[0].id)
        s.add(project)
        await s.flush()
        ids = users[0].id, users[1].id, project.id
        await s.commit()
    return ids


async def _expire_grant(SessionFactory, grant_id: str) -> None:  # noqa: N803
    from datetime import UTC, datetime, timedelta

    async with SessionFactory() as s:
        grant = await s.get(fd_models.FieldModuleGrant, uuid.UUID(grant_id))
        grant.expires_at = datetime.now(UTC) - timedelta(days=1)
        await s.commit()


@pytest.mark.asyncio
async def test_a_projects_manager_revokes_a_grant_and_other_managers_cannot(app_and_client) -> None:
    app, client, SessionFactory = app_and_client  # noqa: N806
    manager_id, stranger_id, project_id = await _seed_managed_project(SessionFactory)
    _act_as(app, manager_id, "manager")
    body = {"phone": "+491701234567", "project_id": str(project_id)}
    grant_id = (await client.post("/v1/field-diary/invitations/", json=body)).json()["grant_id"]
    url = f"/v1/field-diary/grants/{grant_id}/"

    _act_as(app, stranger_id, "manager")
    foreign = await client.delete(url)
    missing = await client.delete(f"/v1/field-diary/grants/{uuid.uuid4()}/")
    assert foreign.status_code == missing.status_code == 404 and foreign.json() == missing.json()
    _act_as(app, manager_id, "editor")
    assert (await client.delete(url)).status_code == 403

    _act_as(app, manager_id, "manager")
    listed = await client.get("/v1/field-diary/grants/", params={"project_id": str(project_id)})
    assert [g["id"] for g in listed.json()["items"]] == [grant_id]
    assert (await client.delete(url)).status_code == 204
    assert (await client.delete(url)).status_code == 404


@pytest.mark.asyncio
async def test_inviting_again_after_expiry_gives_a_link_that_works(app_and_client) -> None:
    app, client, SessionFactory = app_and_client  # noqa: N806
    manager_id, stranger_id, project_id = await _seed_managed_project(SessionFactory)
    _act_as(app, manager_id, "manager")
    body = {"phone": "+14155550134", "project_id": str(project_id)}
    first = (await client.post("/v1/field-diary/invitations/", json=body)).json()
    await _expire_grant(SessionFactory, first["grant_id"])

    _act_as(app, stranger_id, "manager")
    assert (await client.post("/v1/field-diary/invitations/", json=body)).status_code == 404

    _act_as(app, manager_id, "manager")
    again = await client.post("/v1/field-diary/invitations/", json=body)
    assert again.status_code == 201, again.text
    invite = again.json()
    session_token = await _open_session(client, _link_token(invite), "482913")
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": "482913"}
    assert (await client.get("/v1/field-diary/entries/", headers=headers)).status_code == 200

    assert invite["grant_id"] != first["grant_id"]
    async with SessionFactory() as s:
        old = await s.get(fd_models.FieldModuleGrant, uuid.UUID(first["grant_id"]))
        assert old.revoked_at is not None
    listed = await client.get("/v1/field-diary/grants/", params={"project_id": str(project_id)})
    assert [g["id"] for g in listed.json()["items"]] == [invite["grant_id"]]


@pytest.mark.asyncio
async def test_grants_are_paged_newest_first(app_and_client) -> None:
    from datetime import UTC, datetime, timedelta

    app, client, SessionFactory = app_and_client  # noqa: N806
    manager_id, _stranger, project_id = await _seed_managed_project(SessionFactory)
    _act_as(app, manager_id, "manager")
    now = datetime.now(UTC)
    # Inserted out of order, so insertion order cannot pass for a sort.
    ages = {"+491701234501": 2, "+491701234502": 0, "+491701234503": 3, "+491701234504": 1}
    for phone, age in ages.items():
        body = {"phone": phone, "project_id": str(project_id)}
        grant_id = (await client.post("/v1/field-diary/invitations/", json=body)).json()["grant_id"]
        async with SessionFactory() as s:
            (await s.get(fd_models.FieldModuleGrant, uuid.UUID(grant_id))).granted_at = now - timedelta(days=age)
            await s.commit()
    seen = []
    for offset in (0, 2):
        params = {"project_id": str(project_id), "limit": 2, "offset": offset}
        page = (await client.get("/v1/field-diary/grants/", params=params)).json()
        assert page["total"] == 4 and len(page["items"]) == 2
        seen += [g["phone"] for g in page["items"]]
    assert seen == sorted(ages, key=ages.__getitem__)


@pytest.mark.asyncio
async def test_an_invitation_is_for_the_field_diary_only(app_and_client) -> None:
    app, client, SessionFactory = app_and_client  # noqa: N806
    manager_id, _stranger, project_id = await _seed_managed_project(SessionFactory)
    _act_as(app, manager_id, "manager")
    body = {"phone": "+491701234567", "project_id": str(project_id)}
    assert (await client.post("/v1/field-diary/invitations/", json={**body, "module_key": "other"})).status_code == 422
    ok = await client.post("/v1/field-diary/invitations/", json={**body, "module_key": "field_diary"})
    assert ok.status_code == 201


@pytest.mark.asyncio
async def test_the_worker_chooses_the_pin_and_the_inviter_never_sees_one(app_and_client) -> None:
    app, client, SessionFactory = app_and_client  # noqa: N806
    manager_id, _stranger, project_id = await _seed_managed_project(SessionFactory)
    _act_as(app, manager_id, "manager")
    clear_sms_log()
    body = {"phone": "+491701234567", "project_id": str(project_id)}
    invite = (await client.post("/v1/field-diary/invitations/", json=body)).json()
    assert "pin" not in invite
    assert all("PIN: " not in sms["body"] for sms in get_sms_log())

    consume = "/v1/field-diary/auth/consume/"
    token = _link_token(invite)
    assert (await client.post(consume, json={"token": token, "pin": "12ab56"})).status_code == 422
    session_token = await _open_session(client, token, "482913")
    bearer = {"Authorization": f"Bearer {session_token}"}
    entries = "/v1/field-diary/entries/"
    assert (await client.get(entries, headers={**bearer, "X-Field-PIN": "482913"})).status_code == 200
    assert (await client.get(entries, headers={**bearer, "X-Field-PIN": "482914"})).status_code == 401
    # The link set the PIN once; whoever holds it now cannot set another.
    for pin in ("482913", "111222"):
        assert (await client.post(consume, json={"token": token, "pin": pin})).status_code == 400


@pytest.mark.asyncio
async def test_an_unused_invitation_expires(app_and_client) -> None:
    from datetime import UTC, datetime, timedelta

    app, client, SessionFactory = app_and_client  # noqa: N806
    manager_id, _stranger, project_id = await _seed_managed_project(SessionFactory)
    _act_as(app, manager_id, "manager")
    body = {"phone": "+491701234567", "project_id": str(project_id)}
    token = _link_token((await client.post("/v1/field-diary/invitations/", json=body)).json())
    async with SessionFactory() as s:
        link = (await s.execute(select(fd_models.FieldMagicLink))).scalars().one()
        link.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        await s.commit()
    r = await client.post("/v1/field-diary/auth/consume/", json={"token": token, "pin": "482913"})
    assert r.status_code == 400 and "expired" in r.json()["detail"]


@pytest.mark.asyncio
async def test_a_new_link_retires_the_old_pin_sessions_and_links_of_that_worker_only(app_and_client) -> None:
    app, client, SessionFactory = app_and_client  # noqa: N806
    manager_id, stranger_id, project_id = await _seed_managed_project(SessionFactory)
    _act_as(app, manager_id, "manager")
    entries, consume = "/v1/field-diary/entries/", "/v1/field-diary/auth/consume/"

    async def invite(phone: str) -> dict:
        r = await client.post("/v1/field-diary/invitations/", json={"phone": phone, "project_id": str(project_id)})
        assert r.status_code == 201, r.text
        return r.json()

    async def sign_in(link: dict, pin: str) -> dict:
        return {"Authorization": f"Bearer {await _open_session(client, _link_token(link), pin)}", "X-Field-PIN": pin}

    worker = await sign_in(await invite("+491701234501"), "482913")
    colleague = await sign_in(await invite("+491701234502"), "135790")

    # A manager without the project cannot reset anybody.
    _act_as(app, stranger_id, "manager")
    foreign = {"phone": "+491701234501", "project_id": str(project_id)}
    assert (await client.post("/v1/field-diary/invitations/", json=foreign)).status_code == 404
    assert (await client.get(entries, headers=worker)).status_code == 200

    _act_as(app, manager_id, "manager")
    unused = await invite("+491701234501")
    assert (await client.get(entries, headers=worker)).status_code == 401
    latest = await invite("+491701234501")
    late = await client.post(consume, json={"token": _link_token(unused), "pin": "482913"})
    assert late.status_code == 400
    assert (await client.get(entries, headers=await sign_in(latest, "246802"))).status_code == 200
    assert (await client.get(entries, headers=colleague)).status_code == 200


@pytest.mark.asyncio
async def test_a_link_that_came_with_a_pin_still_needs_that_pin(app_and_client) -> None:
    _app, client, SessionFactory = app_and_client  # noqa: N806
    _owner_id, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _user_id = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    consume = "/v1/field-diary/auth/consume/"
    wrong = "000000" if pin != "000000" else "111111"
    assert (await client.post(consume, json={"token": token, "pin": wrong})).status_code == 401
    session_token = await _open_session(client, token, pin)
    headers = {"Authorization": f"Bearer {session_token}", "X-Field-PIN": pin}
    assert (await client.get("/v1/field-diary/entries/", headers=headers)).status_code == 200


@pytest.mark.asyncio
async def test_five_wrong_pins_burn_the_link(app_and_client) -> None:
    _app, client, SessionFactory = app_and_client  # noqa: N806
    _owner_id, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, _user_id = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    consume = "/v1/field-diary/auth/consume/"
    wrong = "000000" if pin != "000000" else "111111"
    for _ in range(5):
        assert (await client.post(consume, json={"token": token, "pin": wrong})).status_code == 401
    assert (await client.post(consume, json={"token": token, "pin": pin})).status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("known_worker", [True, False])
async def test_simultaneous_invitations_leave_one_grant_and_one_link(app_and_client, known_worker) -> None:
    app, client, SessionFactory = app_and_client  # noqa: N806
    manager_id, _, project_id = await _seed_managed_project(SessionFactory)
    _act_as(app, manager_id, "manager")
    phone = "+491701234509"
    if known_worker:
        async with SessionFactory() as s:
            s.add(User(email="field+491701234509@field.local", hashed_password="x", role="viewer"))
            await s.commit()

    async def slow_commit():
        async with SessionFactory() as s:
            try:
                yield s
                await asyncio.sleep(0.5)  # keeps the two requests overlapping
                await s.commit()
            except Exception:
                await s.rollback()
                raise

    normal = app.dependency_overrides[get_session]
    app.dependency_overrides[get_session] = slow_commit
    body = {"phone": phone, "project_id": str(project_id)}
    answers = await asyncio.gather(*(client.post("/v1/field-diary/invitations/", json=body) for _ in range(2)))
    app.dependency_overrides[get_session] = normal
    assert [r.status_code for r in answers] == [201, 201], [r.text for r in answers]

    async with SessionFactory() as s:
        live = (
            await s.execute(
                select(FieldModuleGrant).where(
                    FieldModuleGrant.project_id == project_id, FieldModuleGrant.revoked_at.is_(None)
                )
            )
        ).scalars()
        assert len(live.all()) == 1

    signed_in = []
    for r in answers:
        login = {"token": _link_token(r.json()), "pin": "482913"}
        signed_in.append(await client.post("/v1/field-diary/auth/consume/", json=login))
    assert sorted(r.status_code for r in signed_in) == [200, 400]
    (session,) = [r.json()["session_token"] for r in signed_in if r.status_code == 200]
    headers = {"Authorization": f"Bearer {session}", "X-Field-PIN": "482913"}
    assert (await client.get("/v1/field-diary/entries/", headers=headers)).status_code == 200


@pytest.mark.asyncio
async def test_leftover_duplicate_grants_neither_break_access_nor_survive_a_revoke(app_and_client) -> None:
    """A database whose table predates the unique index may already hold two live rows."""
    _app, client, SessionFactory = app_and_client  # noqa: N806
    owner_id, project_id = await _seed_user_and_project(SessionFactory)
    token, pin, worker_id = await _request_link_and_grant(client, SessionFactory, project_id=project_id)
    async with SessionFactory() as s:
        await s.execute(text("DROP INDEX IF EXISTS uq_oe_field_module_grant_live"))
        s.add(FieldModuleGrant(user_id=worker_id, project_id=project_id, granted_by=owner_id, granted_at=now_utc()))
        await s.commit()

    headers = {"Authorization": f"Bearer {await _open_session(client, token, pin)}", "X-Field-PIN": pin}
    assert (await client.get("/v1/field-diary/entries/", headers=headers)).status_code == 200
    async with SessionFactory() as s:
        svc = FieldDiaryService(s)
        grant = await svc.get_live_grant(worker_id, project_id)
        await svc.revoke_grant(grant.id)
        await s.commit()
    assert (await client.get("/v1/field-diary/entries/", headers=headers)).status_code == 403
