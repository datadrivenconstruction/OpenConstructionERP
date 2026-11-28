# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
"""A document name from an imported bundle cannot reach files outside its project.

Import built each document's stored path from the bundle's ``name``, so a
name such as ``x/../../../bim/<project>/<model>/elements.parquet`` stored a
path into another project's BIM folder. Download refused only paths outside
every platform root, and the data root is one of them, so the file was served.
Any signed-in user could run the import: ``new_project`` checked no role.

A owns the victim project and its files; B is an editor with a project of its
own; V is a viewer. The controls are A downloading its own file and B
downloading a well-formed imported document.
"""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

pytestmark = pytest.mark.tenant_isolation

SECRET = b"VICTIM-MODEL-BYTES-7f3a"
CANARY = b"CANARY-DATA-ROOT-51c2"
PLAIN = b"plain imported document"


@pytest_asyncio.fixture(scope="module")
async def app_instance():
    from app.config import get_settings

    get_settings.cache_clear()

    from app.main import create_app

    app = create_app()

    async with app.router.lifespan_context(app):
        from app.database import Base, engine
        from app.modules.documents import models as _documents_models  # noqa: F401

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        yield app


@pytest_asyncio.fixture(scope="module")
async def http_client(app_instance):
    transport = ASGITransport(app=app_instance)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def _user(client: AsyncClient, *, tag: str, role: str) -> dict[str, str]:
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.users.models import User

    email = f"{tag}-{uuid.uuid4().hex[:8]}@bundle-path.io"
    password = f"BundlePath{uuid.uuid4().hex[:6]}9"
    reg = await client.post(
        "/api/v1/users/auth/register", json={"email": email, "password": password, "full_name": f"User {tag}"}
    )
    assert reg.status_code in (200, 201), reg.text
    async with async_session_factory() as s:
        await s.execute(update(User).where(User.email == email.lower()).values(is_active=True, role=role))
        await s.commit()
    login = await client.post("/api/v1/users/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


async def _project(client: AsyncClient, headers: dict[str, str], label: str) -> str:
    resp = await client.post(
        "/api/v1/projects/",
        json={"name": f"Bundle-{label} {uuid.uuid4().hex[:6]}", "currency": "EUR"},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _bundle(source_project_id: str, documents: list[dict], attachments: dict[str, bytes] | None = None) -> bytes:
    manifest = {
        "format": "ocep",
        "format_version": "1.0.0",
        "compat_min_app_version": "0.0.1",
        "exported_at": datetime.now(UTC).isoformat(),
        "project_id": source_project_id,
        "project_name": "crafted",
        "tables": ["documents"],
        "record_counts": {"documents": len(documents)},
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("tables/documents.json", json.dumps(documents))
        for arc, data in (attachments or {}).items():
            zf.writestr(arc, data)
    return buf.getvalue()


def _doc_row(name: str, project_id: str, doc_id: str | None = None) -> dict:
    return {
        "id": doc_id or str(uuid.uuid4()),
        "project_id": project_id,
        "name": name,
        "category": "other",
        "file_path": "/srv/source/whatever",
        "mime_type": "application/octet-stream",
    }


@pytest_asyncio.fixture(scope="module")
async def world(http_client):
    from app.modules.documents.service import UPLOAD_BASE

    a = await _user(http_client, tag="a", role="admin")
    b = await _user(http_client, tag="b", role="editor")
    v = await _user(http_client, tag="v", role="viewer")
    pa = await _project(http_client, a, "A")
    pb = await _project(http_client, b, "B")

    # Victim files sit next to the upload root, where a traversing name lands.
    data_root = Path(UPLOAD_BASE).resolve().parent
    model = str(uuid.uuid4())
    secret = data_root / "bim" / pa / model / "elements.parquet"
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_bytes(SECRET)
    canary = data_root / f"canary-{uuid.uuid4().hex[:8]}.txt"
    canary.write_bytes(CANARY)
    own = Path(UPLOAD_BASE) / pa / f"{uuid.uuid4().hex[:8]}_own.txt"
    own.parent.mkdir(parents=True, exist_ok=True)
    own.write_bytes(b"A's own file")

    yield {"a": a, "b": b, "v": v, "pa": pa, "pb": pb, "model": model, "secret": secret, "canary": canary, "own": own}

    for path in (secret, canary, own):
        path.unlink(missing_ok=True)


async def _import(client, headers, raw: bytes, mode: str, target: str | None = None):
    data = {"mode": mode}
    if target:
        data["target_project_id"] = target
    return await client.post(
        "/api/v1/projects/import/",
        files={"file": ("crafted.ocep", raw, "application/zip")},
        data=data,
        headers=headers,
    )


async def _documents(client, headers, project_id: str) -> list[dict]:
    resp = await client.get("/api/v1/documents/", params={"project_id": project_id, "limit": 200}, headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    return body["items"] if isinstance(body, dict) else body


async def _add_document(project_id: str, file_path: str) -> str:
    from app.database import async_session_factory
    from app.modules.documents.models import Document

    doc = Document(project_id=uuid.UUID(project_id), name="row.bin", file_path=file_path)
    async with async_session_factory() as s:
        s.add(doc)
        await s.commit()
        return str(doc.id)


@pytest.mark.asyncio
async def test_a_viewer_cannot_import_a_bundle(http_client, world):
    resp = await _import(http_client, world["v"], _bundle(str(uuid.uuid4()), []), "new_project")
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    [
        "x/../../../bim/{pa}/{model}/elements.parquet",
        "x\\..\\..\\..\\bim\\{pa}\\{model}\\elements.parquet",
        "/{secret}",
        "C:\\{secret}",
        "..",
        "x/../../../{canary}",
        "%2e%2e/%2e%2e/%2e%2e/{canary}",
        "ok\x00/../../../{canary}",
    ],
)
async def test_a_crafted_name_cannot_read_another_projects_file(http_client, world, name):
    w = world
    crafted = name.format(pa=w["pa"], model=w["model"], secret=w["secret"], canary=w["canary"].name)
    row = _doc_row(crafted, w["pb"])
    resp = await _import(http_client, w["b"], _bundle(w["pb"], [row]), "merge_into_existing", w["pb"])
    assert resp.status_code == 200, resp.text

    from app.modules.documents.service import UPLOAD_BASE

    docs = {d["id"]: d for d in await _documents(http_client, w["b"], w["pb"])}
    assert row["id"] in docs
    dl = await http_client.get(f"/api/v1/documents/{row['id']}/download", headers=w["b"])
    assert dl.status_code == 404, dl.text
    assert SECRET not in dl.content and CANARY not in dl.content

    from app.database import async_session_factory
    from app.modules.documents.models import Document

    async with async_session_factory() as s:
        stored = (await s.get(Document, uuid.UUID(row["id"]))).file_path
    assert Path(stored).resolve().parent == (Path(UPLOAD_BASE) / w["pb"]).resolve()


@pytest.mark.asyncio
async def test_an_imported_row_cannot_land_in_another_project(http_client, world):
    w = world
    row = _doc_row("planted.txt", w["pa"])
    resp = await _import(http_client, w["b"], _bundle(w["pb"], [row]), "merge_into_existing", w["pb"])
    assert resp.status_code == 200, resp.text
    assert row["id"] not in {d["id"] for d in await _documents(http_client, w["a"], w["pa"])}
    assert row["id"] in {d["id"] for d in await _documents(http_client, w["b"], w["pb"])}


@pytest.mark.asyncio
async def test_a_stored_path_into_another_project_is_not_served(http_client, world):
    """Download checks the document's own project, whatever wrote the row."""
    w = world
    for target in (w["secret"], w["canary"], w["own"]):
        doc_id = await _add_document(w["pb"], str(target))
        dl = await http_client.get(f"/api/v1/documents/{doc_id}/download", headers=w["b"])
        assert dl.status_code == 404, (target, dl.text)


@pytest.mark.asyncio
async def test_owners_still_download_their_own_files(http_client, world):
    w = world
    own_id = await _add_document(w["pa"], str(w["own"]))
    dl = await http_client.get(f"/api/v1/documents/{own_id}/download", headers=w["a"])
    assert dl.status_code == 200, dl.text
    assert dl.content == b"A's own file"

    doc_id = str(uuid.uuid4())
    row = _doc_row("plain.txt", w["pb"], doc_id)
    raw = _bundle(w["pb"], [row], {f"attachments/documents/{doc_id}/plain.txt": PLAIN})
    resp = await _import(http_client, w["b"], raw, "merge_into_existing", w["pb"])
    assert resp.status_code == 200, resp.text
    dl = await http_client.get(f"/api/v1/documents/{doc_id}/download", headers=w["b"])
    assert dl.status_code == 200, dl.text
    assert dl.content == PLAIN
