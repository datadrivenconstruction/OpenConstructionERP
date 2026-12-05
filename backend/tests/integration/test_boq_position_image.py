"""Position image (issue #601): upload/select/replace/remove, validation, isolation, public read."""

from __future__ import annotations

import io

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import app.modules.boq.models  # noqa: F401
from tests.integration.test_boq_cross_tenant_authz import (
    _add_position,
    _create_boq,
    _create_project,
    _register_login,
)

pytestmark = pytest.mark.tenant_isolation


def _img(fmt: str = "PNG", size: tuple[int, int] = (40, 30)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(buf, format=fmt)
    return buf.getvalue()


@pytest_asyncio.fixture(scope="module")
async def app_instance():
    from app.config import get_settings

    get_settings.cache_clear()
    from app.main import create_app

    fastapi_app = create_app()
    async with fastapi_app.router.lifespan_context(fastapi_app):
        from app.database import Base, engine

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield fastapi_app


@pytest_asyncio.fixture(scope="module")
async def client(app_instance):
    async with AsyncClient(transport=ASGITransport(app=app_instance), base_url="http://test") as ac:
        yield ac


@pytest_asyncio.fixture(scope="module")
async def owner(client):
    uid, _, headers = await _register_login(client, tenant="img-owner", role="admin")
    return {"id": uid, "headers": headers}


@pytest_asyncio.fixture(scope="module")
async def outsider(client):
    uid, _, headers = await _register_login(client, tenant="img-out", role=None)
    return {"id": uid, "headers": headers}


@pytest_asyncio.fixture
async def bill(client, owner):
    pid = await _create_project(client, owner["headers"])
    boq = await _create_boq(client, owner["headers"], pid)
    pos = await _add_position(client, owner["headers"], boq)
    return {"project": pid, "boq": boq, "pos": pos}


def _file(data: bytes, name: str = "a.png"):
    return {"file": (name, data, "application/octet-stream")}


async def _upload(client, headers, pos, data, name="a.png"):
    return await client.post(f"/api/v1/boq/positions/{pos}/image/", files=_file(data, name), headers=headers)


@pytest.mark.asyncio
@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
async def test_upload_formats_and_serve(client, owner, bill, fmt):
    r = await _upload(client, owner["headers"], bill["pos"], _img(fmt))
    assert r.status_code == 200, r.text
    assert r.json()["image_document_id"]
    t = await client.get(f"/api/v1/boq/positions/{bill['pos']}/image/", headers=owner["headers"])
    assert t.status_code == 200 and t.headers["content-type"] == "image/jpeg"
    o = await client.get(f"/api/v1/boq/positions/{bill['pos']}/image/?size=original", headers=owner["headers"])
    assert o.status_code == 200 and o.content == _img(fmt)
    got = await client.get(f"/api/v1/boq/positions/{bill['pos']}", headers=owner["headers"])
    assert got.json()["image_document_id"] == r.json()["image_document_id"]


@pytest.mark.asyncio
async def test_content_validated_not_extension(client, owner, bill):
    r = await _upload(client, owner["headers"], bill["pos"], b"<html>not an image</html>", "x.png")
    assert r.status_code == 422
    r = await _upload(client, owner["headers"], bill["pos"], b"GIF89a" + b"\0" * 50, "x.jpg")
    assert r.status_code == 422
    r = await _upload(client, owner["headers"], bill["pos"], _img("PNG", (8001, 2)), "wide.png")
    assert r.status_code == 422
    r = await _upload(client, owner["headers"], bill["pos"], b"\x89PNG" + b"0" * (5 * 1024 * 1024), "big.png")
    assert r.status_code == 413


@pytest.mark.asyncio
async def test_replace_keeps_old_document_and_remove(client, owner, bill):
    first = (await _upload(client, owner["headers"], bill["pos"], _img("PNG"))).json()["image_document_id"]
    second = (await _upload(client, owner["headers"], bill["pos"], _img("JPEG"))).json()["image_document_id"]
    assert first != second
    old = await client.get(f"/api/v1/boq/images/{first}/?size=original", headers=owner["headers"])
    assert old.status_code == 200
    r = await client.delete(f"/api/v1/boq/positions/{bill['pos']}/image/", headers=owner["headers"])
    assert r.status_code == 200 and r.json()["image_document_id"] is None
    gone = await client.get(f"/api/v1/boq/positions/{bill['pos']}/image/", headers=owner["headers"])
    assert gone.status_code == 404


@pytest.mark.asyncio
async def test_api_reference_omit_keeps_null_removes_and_cross_project_rejected(client, owner, bill):
    h = owner["headers"]
    up = await client.post(f"/api/v1/boq/boqs/{bill['boq']}/images/", files=_file(_img()), headers=h)
    assert up.status_code == 201
    ref = up.json()["image_document_id"]
    created = await client.post(
        f"/api/v1/boq/boqs/{bill['boq']}/positions/",
        json={
            "boq_id": bill["boq"],
            "ordinal": "0020",
            "description": "Bespoke cabinet",
            "unit": "pcs",
            "quantity": 1,
            "unit_rate": 5,
            "image_document_id": ref,
        },
        headers=h,
    )
    assert created.status_code == 201 and created.json()["image_document_id"] == ref
    pid = created.json()["id"]
    r = await client.patch(f"/api/v1/boq/positions/{pid}", json={"description": "Renamed"}, headers=h)
    assert r.json()["image_document_id"] == ref
    r = await client.patch(f"/api/v1/boq/positions/{pid}", json={"image_document_id": None}, headers=h)
    assert r.json()["image_document_id"] is None
    # reference from another project
    other_p = await _create_project(client, h)
    other_b = await _create_boq(client, h, other_p)
    foreign = (await client.post(f"/api/v1/boq/boqs/{other_b}/images/", files=_file(_img()), headers=h)).json()
    r = await client.patch(
        f"/api/v1/boq/positions/{pid}", json={"image_document_id": foreign["image_document_id"]}, headers=h
    )
    assert r.status_code == 422
    r = await client.put(
        f"/api/v1/boq/positions/{pid}/image/", json={"image_document_id": foreign["image_document_id"]}, headers=h
    )
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_outsider_blocked(client, owner, outsider, bill):
    ref = (await _upload(client, owner["headers"], bill["pos"], _img())).json()["image_document_id"]
    oh = outsider["headers"]
    assert (await _upload(client, oh, bill["pos"], _img())).status_code in (403, 404)
    assert (await client.delete(f"/api/v1/boq/positions/{bill['pos']}/image/", headers=oh)).status_code in (403, 404)
    assert (await client.get(f"/api/v1/boq/positions/{bill['pos']}/image/", headers=oh)).status_code in (403, 404)
    assert (await client.get(f"/api/v1/boq/images/{ref}/", headers=oh)).status_code in (403, 404)
    r = await client.post(f"/api/v1/boq/boqs/{bill['boq']}/images/", files=_file(_img()), headers=oh)
    assert r.status_code in (403, 404)


@pytest.mark.asyncio
async def test_sections_carry_images_and_locked_bill_refuses(client, owner, bill):
    h = owner["headers"]
    sec = await client.post(
        f"/api/v1/boq/boqs/{bill['boq']}/positions/",
        json={
            "boq_id": bill["boq"],
            "ordinal": "01",
            "description": "Section",
            "unit": "section",
            "quantity": 0,
            "unit_rate": 0,
        },
        headers=h,
    )
    assert sec.status_code == 201, sec.text
    assert (await _upload(client, h, sec.json()["id"], _img())).status_code == 200
    lock = await client.post(f"/api/v1/boq/boqs/{bill['boq']}/lock/", headers=h)
    assert lock.status_code == 200, lock.text
    assert (await _upload(client, h, bill["pos"], _img())).status_code == 409
    assert (await client.delete(f"/api/v1/boq/positions/{bill['pos']}/image/", headers=h)).status_code == 409


@pytest.mark.asyncio
async def test_duplicate_keeps_image_and_public_read_has_no_money(client, owner, outsider, bill):
    h = owner["headers"]
    ref = (await _upload(client, h, bill["pos"], _img())).json()["image_document_id"]
    dup = await client.post(f"/api/v1/boq/positions/{bill['pos']}/duplicate/", headers=h)
    assert dup.status_code in (200, 201) and dup.json()["image_document_id"] == ref
    plain = await _add_position(client, h, bill["boq"], description="No image", ordinal="0099")

    import uuid

    from app.database import async_session_factory
    from app.modules.boq import public

    payload = {"role": "admin", "permissions": []}
    async with async_session_factory() as s:
        views = await public.list_commercial_positions(s, uuid.UUID(bill["boq"]), owner["id"], payload)
        by_id = {str(v.id): v for v in views}
        assert str(by_id[bill["pos"]].image_document_id) == ref
        assert by_id[plain].image_document_id is None
        assert not {"unit_rate", "total", "net_cost_rate"} & set(public.PositionView.__dataclass_fields__)
        batch = await public.resolve_positions(
            s, uuid.UUID(bill["boq"]), [uuid.UUID(plain), uuid.uuid4()], owner["id"], payload
        )
        assert [str(v.id) for v in batch] == [plain]
        blob = await public.position_image(s, uuid.UUID(bill["boq"]), uuid.UUID(bill["pos"]), owner["id"], payload)
        assert blob is not None and blob.mime == "image/jpeg"
        assert await public.position_image(s, uuid.UUID(bill["boq"]), uuid.UUID(plain), owner["id"], payload) is None
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            await public.list_commercial_positions(
                s, uuid.UUID(bill["boq"]), outsider["id"], {"role": "viewer", "permissions": ["boq.read"]}
            )
        assert exc.value.status_code in (403, 404)


@pytest.mark.asyncio
async def test_bulk_snapshot_and_revision_keep_image(client, owner, bill):
    h = owner["headers"]
    ref = (await client.post(f"/api/v1/boq/boqs/{bill['boq']}/images/", files=_file(_img()), headers=h)).json()[
        "image_document_id"
    ]
    r = await client.post(
        f"/api/v1/boq/boqs/{bill['boq']}/positions/bulk/",
        json={
            "items": [
                {
                    "ordinal": "0500",
                    "description": "Bulk",
                    "unit": "pcs",
                    "quantity": 1,
                    "unit_rate": 1,
                    "image_document_id": ref,
                }
            ]
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    assert r.json()[0]["image_document_id"] == ref
    new_id = r.json()[0]["id"]
    snap = await client.post(f"/api/v1/boq/boqs/{bill['boq']}/snapshots/", json={"name": "s1"}, headers=h)
    assert snap.status_code in (200, 201), snap.text
    await client.delete(f"/api/v1/boq/positions/{new_id}/image/", headers=h)
    restored = await client.post(f"/api/v1/boq/boqs/{bill['boq']}/restore/{snap.json()['id']}", headers=h)
    assert restored.status_code == 200, restored.text
    got = await client.get(f"/api/v1/boq/positions/{new_id}", headers=h)
    assert got.status_code == 200 and got.json()["image_document_id"] == ref
    dup = await client.post(f"/api/v1/boq/boqs/{bill['boq']}/duplicate/", headers=h)
    assert dup.status_code in (200, 201), dup.text
    detail = await client.get(f"/api/v1/boq/boqs/{dup.json()['id']}", headers=h)
    assert ref in {p.get("image_document_id") for p in detail.json()["positions"]}


@pytest.mark.asyncio
async def test_select_existing_project_photo(client, owner, bill):
    import uuid
    from pathlib import Path

    from app.database import async_session_factory
    from app.modules.documents.models import Document
    from app.modules.documents.service import UPLOAD_BASE

    folder = Path(UPLOAD_BASE) / bill["project"]
    folder.mkdir(parents=True, exist_ok=True)
    data = _img("JPEG", (800, 200))
    path = folder / f"{uuid.uuid4().hex}_site.jpg"
    path.write_bytes(data)
    async with async_session_factory() as s:
        doc = Document(
            project_id=uuid.UUID(bill["project"]),
            name="site.jpg",
            category="photo",
            file_size=len(data),
            mime_type="image/jpeg",
            file_path=str(path),
            uploaded_by=owner["id"],
        )
        s.add(doc)
        await s.commit()
        doc_id = str(doc.id)
    h = owner["headers"]
    r = await client.put(f"/api/v1/boq/positions/{bill['pos']}/image/", json={"image_document_id": doc_id}, headers=h)
    assert r.status_code == 200, r.text
    t = await client.get(f"/api/v1/boq/positions/{bill['pos']}/image/", headers=h)
    assert t.status_code == 200 and t.headers["content-type"] == "image/jpeg"
    from PIL import Image

    assert Image.open(io.BytesIO(t.content)).size == (320, 80)


@pytest.mark.asyncio
async def test_create_and_bulk_create_accept_image_on_section(client, owner, bill):
    h = owner["headers"]
    ref = (await client.post(f"/api/v1/boq/boqs/{bill['boq']}/images/", files=_file(_img()), headers=h)).json()[
        "image_document_id"
    ]
    section = {"ordinal": "S1", "description": "Section", "unit": "section", "quantity": 0, "unit_rate": 0}
    r = await client.post(
        f"/api/v1/boq/boqs/{bill['boq']}/positions/",
        json={"boq_id": bill["boq"], **section, "image_document_id": ref},
        headers=h,
    )
    assert r.status_code == 201, r.text
    assert r.json()["image_document_id"] == ref
    r = await client.post(
        f"/api/v1/boq/boqs/{bill['boq']}/positions/bulk/",
        json={"items": [{**section, "ordinal": "S2", "image_document_id": ref}]},
        headers=h,
    )
    assert r.status_code in (200, 201), r.text


@pytest.mark.asyncio
async def test_project_backup_restore_carries_position_and_section_images(client, owner, bill):
    h = owner["headers"]
    png, jpg = _img("PNG"), _img("JPEG", (50, 20))
    assert (await _upload(client, h, bill["pos"], png)).status_code == 200
    section = {"ordinal": "S1", "description": "Section", "unit": "section", "quantity": 0, "unit_rate": 0}
    ref = (await client.post(f"/api/v1/boq/boqs/{bill['boq']}/images/", files=_file(jpg, "s.jpg"), headers=h)).json()[
        "image_document_id"
    ]
    r = await client.post(
        f"/api/v1/boq/boqs/{bill['boq']}/positions/",
        json={"boq_id": bill["boq"], **section, "image_document_id": ref},
        headers=h,
    )
    assert r.status_code == 201, r.text

    b = await client.post(f"/api/v1/projects/{bill['project']}/backup/", headers=h)
    assert b.status_code == 200, b.text
    backup = b.json()["backup"]
    assert len(backup["position_images"]) == 2

    rr = await client.post(
        f"/api/v1/projects/{bill['project']}/backup/restore/", json={"backup": backup}, headers=h
    )
    assert rr.status_code == 201, rr.text
    new_project = rr.json()["project_id"]
    boqs = (await client.get(f"/api/v1/boq/boqs/?project_id={new_project}", headers=h)).json()
    new_boq = (boqs["items"] if isinstance(boqs, dict) else boqs)[0]["id"]
    structured = (await client.get(f"/api/v1/boq/boqs/{new_boq}", headers=h)).json()
    flat = structured.get("positions") or []
    stack, found = list(flat), []
    while stack:
        p = stack.pop()
        stack.extend(p.get("children") or [])
        if p.get("image_document_id"):
            found.append(p)
    assert len(found) == 2
    for p in found:
        assert p["image_document_id"] not in (ref,)
        o = await client.get(f"/api/v1/boq/positions/{p['id']}/image/?size=original", headers=h)
        assert o.status_code == 200 and o.content in (png, jpg)
