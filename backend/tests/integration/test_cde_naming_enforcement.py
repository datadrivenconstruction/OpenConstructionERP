# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The document naming mask is enforced at every door a file name comes through.

Block mode refuses with 422, each failing field and a suggested name; warn mode
lets the file in and records a ``FileNamingViolation``; a folder may carry its own
mask. Doors: upload, photo upload, sheet split, revision, rename, resumable
session, container create, filing into a folder. The project scans (ISO 19650 and
the mask) keep working side by side.
"""

from __future__ import annotations

import io
import uuid
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.main import create_app

PDF = b"%PDF-1.4\n%test\n%%EOF"
GOOD = "PRJ1-ABC-ZZ-01-DR-A-0001.pdf"
BAD = "prj1-abc-zz-01-dr-a-1.pdf"


@pytest_asyncio.fixture
async def client():
    app = create_app()

    @asynccontextmanager
    async def lifespan_ctx():
        async with app.router.lifespan_context(app):
            yield

    async with lifespan_ctx():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac


async def _admin(client: AsyncClient) -> dict[str, str]:
    from sqlalchemy import update as sa_update

    from app.database import async_session_factory
    from app.modules.users.models import User

    unique = uuid.uuid4().hex[:8]
    email, password = f"naming-{unique}@example.com", f"NamingTest{unique}9!"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": "Naming"}
    )
    assert reg.status_code == 201, reg.text
    async with async_session_factory() as session:
        await session.execute(sa_update(User).where(User.email == email.lower()).values(role="admin", is_active=True))
        await session.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def _project(client: AsyncClient, headers: dict[str, str]) -> str:
    resp = await client.post(
        "/api/v1/projects/",
        json={"name": "Naming", "region": "DACH", "classification_standard": "din276", "currency": "EUR"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return str(resp.json()["id"])


async def _mask(client: AsyncClient, headers: dict[str, str], pid: str, mode: str, **body: object) -> dict:
    resp = await client.put(
        f"/api/v1/cde/naming/?project_id={pid}", json={"mode": mode, "preset_id": "iso19650", **body}, headers=headers
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _upload(client: AsyncClient, headers: dict[str, str], pid: str, name: str, extra: str = ""):
    return await client.post(
        f"/api/v1/documents/upload/?project_id={pid}&category=drawing{extra}",
        files={"file": (name, io.BytesIO(PDF), "application/pdf")},
        headers=headers,
    )


async def _violations(pid: str) -> list:
    from app.database import async_session_factory
    from app.modules.file_references.models import FileNamingViolation

    async with async_session_factory() as session:
        stmt = select(FileNamingViolation).where(FileNamingViolation.project_id == uuid.UUID(pid))
        return list((await session.execute(stmt)).scalars().all())


async def _folder(pid: str, code: str) -> str:
    from app.database import async_session_factory
    from app.modules.documents.models import DocumentFolder

    async with async_session_factory() as session:
        folder = DocumentFolder(project_id=uuid.UUID(pid), code=code, name=code)
        session.add(folder)
        await session.commit()
        return str(folder.id)


@pytest.mark.asyncio
async def test_mask_off_by_default_changes_nothing(client: AsyncClient) -> None:
    h = await _admin(client)
    pid = await _project(client, h)
    assert (await _upload(client, h, pid, "anything goes.pdf")).status_code == 201
    settings = (await client.get(f"/api/v1/cde/naming/?project_id={pid}", headers=h)).json()
    assert settings["mode"] == "off" and settings["configured"] is False
    assert settings["suggested_preset_id"]


@pytest.mark.asyncio
async def test_block_refuses_each_door_with_fields_and_a_suggestion(client: AsyncClient) -> None:
    h = await _admin(client)
    pid = await _project(client, h)
    # Two documents stored before the mask: one to revise, one to rename.
    legacy = (await _upload(client, h, pid, "old drawing.pdf")).json()["id"]
    await _mask(client, h, pid, "block")

    # upload
    resp = await _upload(client, h, pid, BAD)
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "naming_mask_invalid"
    assert detail["suggestion"] == GOOD
    assert {"project", "originator", "number"} <= {v["field"] for v in detail["violations"] if v["field"]}
    assert (await _upload(client, h, pid, GOOD)).status_code == 201

    # revision: the stored (legacy) name is what the mask checks
    rev = await client.post(
        f"/api/v1/documents/{legacy}/revisions/",
        files={"file": (GOOD, io.BytesIO(PDF), "application/pdf")},
        headers=h,
    )
    assert rev.status_code == 422, rev.text

    # rename
    bad_rename = await client.patch(f"/api/v1/documents/{legacy}", json={"name": BAD}, headers=h)
    assert bad_rename.status_code == 422
    good_rename = await client.patch(
        f"/api/v1/documents/{legacy}", json={"name": "PRJ1-ABC-ZZ-01-DR-A-0002.pdf"}, headers=h
    )
    assert good_rename.status_code == 200, good_rename.text
    # a non-rename PATCH never trips over the mask
    assert (await client.patch(f"/api/v1/documents/{legacy}", json={"tags": ["x"]}, headers=h)).status_code == 200

    # sheet split
    split = await client.post(
        f"/api/v1/documents/sheets/split-pdf/?project_id={pid}",
        files={"file": (BAD, io.BytesIO(PDF), "application/pdf")},
        headers=h,
    )
    assert split.status_code == 422, split.text

    # resumable session
    res = await client.post(
        "/api/v1/resumable-uploads/sessions/",
        json={"project_id": pid, "filename": BAD, "total_size": 10, "category": "drawing"},
        headers=h,
    )
    assert res.status_code == 422, res.text
    assert res.json()["detail"]["suggestion"] == GOOD

    # container create, through the existing container-code hook
    bad_code = await client.post(
        "/api/v1/cde/containers/",
        json={"project_id": pid, "container_code": "prj1-abc-zz-01-dr-a-7", "title": "Plan"},
        headers=h,
    )
    assert bad_code.status_code == 422, bad_code.text
    assert bad_code.json()["detail"]["suggestion"] == "PRJ1-ABC-ZZ-01-DR-A-0007"
    good_code = await client.post(
        "/api/v1/cde/containers/",
        json={"project_id": pid, "container_code": "PRJ1-ABC-ZZ-01-DR-A-0007", "title": "Plan"},
        headers=h,
    )
    assert good_code.status_code == 201, good_code.text


@pytest.mark.asyncio
async def test_photos_are_checked_only_when_the_mask_lists_them(client: AsyncClient) -> None:
    h = await _admin(client)
    pid = await _project(client, h)
    from app.modules.cde.naming import preset_scheme

    scheme = preset_scheme("iso19650").model_dump(mode="json")
    scheme["applies_to"] = ["document", "photo"]
    await _mask(client, h, pid, "block", scheme=scheme)
    resp = await client.post(
        f"/api/v1/documents/photos/upload/?project_id={pid}",
        files={"file": ("IMG_1234.jpg", io.BytesIO(b"\xff\xd8\xff\xe0"), "image/jpeg")},
        headers=h,
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "naming_mask_invalid"


@pytest.mark.asyncio
async def test_warn_lets_the_file_in_and_records_a_violation_that_clears_on_rename(client: AsyncClient) -> None:
    h = await _admin(client)
    pid = await _project(client, h)
    await _mask(client, h, pid, "warn")
    resp = await _upload(client, h, pid, BAD)
    assert resp.status_code == 201, resp.text
    doc_id = resp.json()["id"]
    rows = await _violations(pid)
    assert len(rows) == 1 and rows[0].rule_set == "naming_mask" and rows[0].file_id == doc_id
    assert rows[0].summary == GOOD

    renamed = await client.patch(f"/api/v1/documents/{doc_id}", json={"name": GOOD}, headers=h)
    assert renamed.status_code == 200
    assert await _violations(pid) == []


@pytest.mark.asyncio
async def test_a_folder_requires_its_own_mask(client: AsyncClient) -> None:
    h = await _admin(client)
    pid = await _project(client, h)
    await _mask(client, h, pid, "block")
    folder = await _folder(pid, "SUB")
    resp = await client.put(
        f"/api/v1/cde/naming/folders/{folder}?project_id={pid}", json={"preset_id": "custom"}, headers=h
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["source"] == "folder"

    custom_name = "PRJ1-A-0001.pdf"
    assert (await _upload(client, h, pid, custom_name)).status_code == 422
    ok = await _upload(client, h, pid, custom_name, extra=f"&folder_id={folder}")
    assert ok.status_code == 201, ok.text
    assert (await _upload(client, h, pid, GOOD, extra=f"&folder_id={folder}")).status_code == 422

    listing = (await client.get(f"/api/v1/cde/naming/folders/?project_id={pid}", headers=h)).json()["items"]
    row = next(r for r in listing if r["folder_id"] == folder)
    assert row["override"]["has_scheme"] and row["effective"]["source"] == "folder"

    # dropping the override makes the folder inherit the project mask again
    assert (await client.delete(f"/api/v1/cde/naming/folders/{folder}?project_id={pid}", headers=h)).status_code == 204
    effective = (
        await client.get(f"/api/v1/cde/naming/effective/?project_id={pid}&folder_id={folder}", headers=h)
    ).json()
    assert effective["source"] == "project"


@pytest.mark.asyncio
async def test_live_test_scans_validation_and_kpi(client: AsyncClient) -> None:
    h = await _admin(client)
    pid = await _project(client, h)
    await _upload(client, h, pid, BAD)
    await _upload(client, h, pid, GOOD)

    # Before a mask: not measured, the configured rule warns.
    from app.database import async_session_factory
    from app.modules.bi_dashboards import kpis

    async with async_session_factory() as session:
        before = await kpis.compute("naming_compliance", session, project_id=uuid.UUID(pid))
    assert before.unavailable_reason == "no_naming_mask"

    await _mask(client, h, pid, "warn")
    live = (await client.post(f"/api/v1/cde/naming/test/?project_id={pid}", json={"name": BAD}, headers=h)).json()
    assert live["valid"] is False and live["suggestion"] == GOOD
    assert [p["code"] for p in live["parts"]][:2] == ["project", "originator"]

    scan = await client.post(f"/api/v1/file-references/scan-project/?project_id={pid}&rule_set=naming_mask", headers=h)
    assert scan.status_code == 200, scan.text
    assert scan.json()["violations_added"] == 1
    # The ISO 19650 scan takes the same file's row over instead of colliding on the unique key.
    iso = await client.post(f"/api/v1/file-references/scan-project/?project_id={pid}&rule_set=iso19650", headers=h)
    assert iso.status_code == 200, iso.text

    validation = (await client.get(f"/api/v1/cde/naming/validation/?project_id={pid}", headers=h)).json()
    failing = [r for r in validation["items"] if not r["passed"]]
    assert any(r["rule_id"] == "cde_naming.name_matches_mask" for r in failing)

    compliance = (await client.get(f"/api/v1/cde/naming/compliance/?project_id={pid}", headers=h)).json()
    assert compliance["checked"] == 2 and compliance["valid"] == 1

    async with async_session_factory() as session:
        result = await kpis.compute("naming_compliance", session, project_id=uuid.UUID(pid))
    assert result.value == 50
