"""External time entries arrive through the signed incoming webhook as draft field timesheets.

* The per-source JSON field map coerces payload values (types, scale, enum map, defaults).
* HMAC over the raw body is required; a bad signature writes nothing.
* One entry = one draft timesheet with one line; redelivery of the same external id is a no-op.
* A source bound to a project cannot be steered to another project by the payload.
* Failed payloads are not remembered, so a corrected retry is accepted.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.dependencies import get_session
from app.modules.field_time.models import FieldTimesheet, FieldTimesheetLine
from app.modules.projects.models import Project
from app.modules.resources.models import Resource
from app.modules.users.models import User
from app.modules.webhook_leads.router import router
from app.modules.webhook_leads.schemas import TimeEntryMapPut, WebhookSourceCreate
from app.modules.webhook_leads.service import WebhookLeadsService, source_rate_limiter
from app.modules.webhook_leads.time_entry_map import map_payload_to_time_entry, validate_field_map
from tests._pg import transactional_session

FIELD_MAP = {
    "external_id": "entry.id",
    "fields": {
        "date": {"path": "entry.day", "type": "date"},
        "hours": {"path": "entry.minutes", "type": "decimal", "divide": 60},
        "resource_id": {"path": "entry.worker", "type": "resource_ref"},
        "cost_code": "entry.task",
        "note": "entry.text",
        "hour_type": {"path": "entry.kind", "map": {"ot": "overtime"}, "default": "regular"},
    },
}


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    source_rate_limiter.reset()
    yield
    source_rate_limiter.reset()


@pytest_asyncio.fixture
async def session():
    async with transactional_session() as s:
        yield s


async def _project(session) -> uuid.UUID:
    owner = User(email=f"o-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin")
    session.add(owner)
    await session.flush()
    proj = Project(name=f"P-{uuid.uuid4().hex[:6]}", owner_id=owner.id)
    session.add(proj)
    await session.flush()
    return proj.id


async def _worker(session, ref: str) -> uuid.UUID:
    res = Resource(code=f"R-{uuid.uuid4().hex[:6]}", name="Worker", resource_type="person", payroll_ref=ref)
    session.add(res)
    await session.flush()
    return res.id


async def _source(session, project_id, *, with_map=True):
    svc = WebhookLeadsService(session)
    src, _ = await svc.create_source(
        WebhookSourceCreate(
            name="Time tool",
            slug=f"tw-{uuid.uuid4().hex[:8]}",
            auth_method="hmac",
            project_id=str(project_id) if project_id else None,
        )
    )
    if with_map:
        await svc.put_time_map(src.id, TimeEntryMapPut(field_map=FIELD_MAP).field_map)
    return svc, src


def _payload(ext="e-1", **over):
    entry = {"id": ext, "day": "2026-12-01", "minutes": 450, "worker": "EMP-7", "task": "03.100", "kind": "ot"}
    entry.update(over)
    return {"entry": entry}


async def _post(client, slug, secret, payload, *, sig=None):
    body = json.dumps(payload).encode()
    sig = sig or hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return await client.post(
        f"/api/v1/webhook-leads/incoming/{slug}/",
        content=body,
        headers={"x-webhook-signature": f"sha256={sig}", "content-type": "application/json"},
    )


@pytest_asyncio.fixture
async def client(session, monkeypatch):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/webhook-leads")

    async def _override():
        yield session

    app.dependency_overrides[get_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def _secret(monkeypatch, slug) -> str:
    secret = "s3cret-" + slug
    monkeypatch.setenv("WEBHOOK_LEADS_SECRET__" + re.sub(r"[^A-Z0-9]", "_", slug.upper()), secret)
    return secret


async def _count(session, project_id) -> int:
    stmt = select(func.count()).select_from(FieldTimesheet).where(FieldTimesheet.project_id == project_id)
    return (await session.execute(stmt)).scalar_one()


# ── pure mapper ───────────────────────────────────────────────────────────


def test_mapper_coerces_types_scale_enum_and_default():
    ext, values, errors = map_payload_to_time_entry(_payload(), FIELD_MAP)
    assert errors == []
    assert ext == "e-1"
    assert str(values["date"]) == "2026-12-01"
    assert values["hours"] == Decimal("7.5000")
    assert values["resource_id"] == "EMP-7"
    assert values["hour_type"] == "overtime"
    _, values, _ = map_payload_to_time_entry(_payload(kind=None), FIELD_MAP)
    assert values["hour_type"] == "regular"


def test_mapper_reports_bad_values_and_missing_external_id():
    _, _, errors = map_payload_to_time_entry(_payload(minutes="abc"), FIELD_MAP)
    assert any(e.startswith("hours:") for e in errors)
    ext, _, errors = map_payload_to_time_entry({"entry": {}}, FIELD_MAP)
    assert ext is None and any("external_id" in e for e in errors)


def test_validate_field_map_rejects_unknown_target_type_and_missing_id():
    assert validate_field_map(FIELD_MAP) == []
    bad = {"fields": {"salary": "a", "hours": {"path": "x", "type": "money"}, "date": {"path": "d", "const": 1}}}
    errors = validate_field_map(bad)
    assert len(errors) == 4  # no external_id, unknown target, unknown type, path+const together


# ── receiver ──────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_signed_entry_creates_one_draft_timesheet_line(session, client, monkeypatch):
    pid = await _project(session)
    rid = await _worker(session, "EMP-7")
    _, src = await _source(session, pid)
    secret = _secret(monkeypatch, src.slug)

    r = await _post(client, src.slug, secret, _payload())
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["duplicate"] is False and body["lead_id"] is None

    sheet = await session.get(FieldTimesheet, uuid.UUID(body["timesheet_id"]))
    assert sheet.status == "draft" and sheet.project_id == pid and str(sheet.date) == "2026-12-01"
    line = (
        await session.execute(select(FieldTimesheetLine).where(FieldTimesheetLine.timesheet_id == sheet.id))
    ).scalar_one()
    assert line.resource_id == rid and line.hours == Decimal("7.5") and line.cost_code == "03.100"
    assert line.hour_type == "overtime"


@pytest.mark.asyncio
async def test_redelivery_of_same_external_id_writes_nothing(session, client, monkeypatch):
    pid = await _project(session)
    await _worker(session, "EMP-7")
    _, src = await _source(session, pid)
    secret = _secret(monkeypatch, src.slug)

    first = await _post(client, src.slug, secret, _payload())
    again = await _post(client, src.slug, secret, _payload(minutes=60))  # edited upstream: still the same entry
    assert first.status_code == 201 and again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["timesheet_id"] == first.json()["timesheet_id"]
    assert await _count(session, pid) == 1

    imports = await WebhookLeadsService(session).list_time_imports(src.id)
    assert [i.external_id for i in imports] == ["e-1"]


@pytest.mark.asyncio
async def test_bad_signature_is_rejected_and_writes_nothing(session, client, monkeypatch):
    pid = await _project(session)
    await _worker(session, "EMP-7")
    _, src = await _source(session, pid)
    _secret(monkeypatch, src.slug)

    r = await _post(client, src.slug, "x", _payload(), sig="0" * 64)
    assert r.status_code == 401
    assert await _count(session, pid) == 0


@pytest.mark.asyncio
async def test_project_bound_source_refuses_another_project(session, client, monkeypatch):
    pid = await _project(session)
    other = await _project(session)
    await _worker(session, "EMP-7")
    svc, src = await _source(session, pid)
    fmap = json.loads(json.dumps(FIELD_MAP))
    fmap["fields"]["project_id"] = {"path": "entry.project", "type": "uuid"}
    await svc.put_time_map(src.id, fmap)
    secret = _secret(monkeypatch, src.slug)

    r = await _post(client, src.slug, secret, _payload(project=str(other)))
    assert r.status_code == 422 and "project" in r.text
    assert await _count(session, other) == 0
    assert (await _post(client, src.slug, secret, _payload(project=str(pid)))).status_code == 201


@pytest.mark.asyncio
async def test_unknown_worker_is_422_and_a_corrected_retry_is_accepted(session, client, monkeypatch):
    pid = await _project(session)
    _, src = await _source(session, pid)
    secret = _secret(monkeypatch, src.slug)

    r = await _post(client, src.slug, secret, _payload())
    assert r.status_code == 422 and "EMP-7" in r.text
    await _worker(session, "EMP-7")  # the worker is registered afterwards
    assert (await _post(client, src.slug, secret, _payload())).status_code == 201
    assert await _count(session, pid) == 1


@pytest.mark.asyncio
async def test_source_without_map_keeps_creating_leads(session, client, monkeypatch):
    pid = await _project(session)
    _, src = await _source(session, pid, with_map=False)
    secret = _secret(monkeypatch, src.slug)
    r = await _post(client, src.slug, secret, {"data": {"name": "Jane"}})
    assert r.status_code == 201 and r.json()["timesheet_id"] is None and r.json()["lead_id"]
    assert await _count(session, pid) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("pinned", [False, True])
async def test_a_source_writes_only_where_its_creator_can(session, client, monkeypatch, pinned):
    project_id = await _project(session)
    await _worker(session, "EMP-7")
    creator = User(email=f"c-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="editor")
    session.add(creator)
    await session.flush()
    svc, src = await _source(session, project_id if pinned else None)
    field_map = FIELD_MAP if pinned else {**FIELD_MAP, "fields": {**FIELD_MAP["fields"], "project_id": "entry.project"}}
    await svc.put_time_map(src.id, TimeEntryMapPut(field_map=field_map).field_map)
    src.created_by = creator.id
    await session.flush()
    secret = _secret(monkeypatch, src.slug)
    refused = await _post(client, src.slug, secret, _payload(project=str(project_id)))
    assert refused.status_code == 422 and "project_id" in refused.text
    assert await _count(session, project_id) == 0
    (await session.get(Project, project_id)).owner_id = creator.id
    await session.flush()
    accepted = await _post(client, src.slug, secret, _payload(project=str(project_id)))
    assert accepted.status_code < 300, accepted.text


@pytest.mark.asyncio
async def test_a_source_cannot_be_pinned_to_a_foreign_project(session):
    project_id = await _project(session)
    stranger = User(email=f"s-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="editor")
    session.add(stranger)
    await session.flush()
    data = WebhookSourceCreate(
        name="T", slug=f"t-{uuid.uuid4().hex[:6]}", auth_method="hmac", project_id=str(project_id)
    )
    with pytest.raises(HTTPException) as err:
        await WebhookLeadsService(session).create_source(data, user_id=str(stranger.id))
    assert err.value.status_code == 404
