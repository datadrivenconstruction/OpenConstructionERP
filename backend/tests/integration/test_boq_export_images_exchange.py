"""Position images (issue #601) in the exchange exports: GAEB inline graphics, BC3 package, CSV reference."""

from __future__ import annotations

import base64
import csv
import io
import zipfile
from pathlib import Path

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


def _png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (24, 16), (10, 120, 200)).save(buf, format="PNG")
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
async def headers(client):
    _uid, _, h = await _register_login(client, tenant="img-exch", role="admin")
    return h


@pytest_asyncio.fixture
async def bill(client, headers):
    pid = await _create_project(client, headers)
    boq = await _create_boq(client, headers, pid)
    pos = await _add_position(client, headers, boq)
    plain = await _add_position(client, headers, boq, description="Plain line", ordinal="0020")
    return {"boq": boq, "pos": pos, "plain": plain}


async def _attach(client, headers, pos) -> str:
    r = await client.post(
        f"/api/v1/boq/positions/{pos}/image/",
        files={"file": ("a.png", _png(), "application/octet-stream")},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()["image_document_id"]


def _assert_profile_valid(content: bytes) -> None:
    from lxml import etree

    xsd = Path(__file__).resolve().parents[2] / "app/modules/boq/gaeb_profile/oce-gaeb-3.3-x83.xsd"
    schema = etree.XMLSchema(etree.parse(str(xsd)))
    assert schema.validate(etree.fromstring(content)), schema.error_log


async def _get(client, headers, boq, path):
    r = await client.get(f"/api/v1/boq/boqs/{boq}/export/{path}", headers=headers)
    assert r.status_code == 200, r.text
    return r


async def _image_items(client, headers, boq, resp) -> list[dict]:
    rid = resp.headers["X-Exchange-Report-Id"]
    r = await client.get(f"/api/v1/boq/boqs/{boq}/exchange-reports/{rid}/", headers=headers)
    assert r.status_code == 200, r.text
    return [i for i in r.json()["items"] if i["kind"] == "attachment_skipped" and i["field"] == "image"]


@pytest.mark.asyncio
async def test_gaeb_x83_inline_graphic_and_opt_out(client, headers, bill):
    doc = await _attach(client, headers, bill["pos"])
    r = await _get(client, headers, bill["boq"], "gaeb/?format=x83")
    assert f'<image Name="{doc}" Type="PNG">{base64.b64encode(_png()).decode()}</image>' in r.text
    assert r.text.count("<image ") == 1
    _assert_profile_valid(r.content)
    assert await _image_items(client, headers, bill["boq"], r) == []

    off = await _get(client, headers, bill["boq"], "gaeb/?format=x83&include_images=false")
    assert "<image" not in off.text
    items = await _image_items(client, headers, bill["boq"], off)
    assert [(i["position_id"], i["params"]["reason"]) for i in items] == [(bill["pos"], "not_requested")]


@pytest.mark.asyncio
async def test_gaeb_x83_with_image_roundtrips_clean(client, headers, bill):
    await _attach(client, headers, bill["pos"])
    r = await client.post(
        f"/api/v1/boq/boqs/{bill['boq']}/exchange-reports/check/",
        json={"format_id": "gaeb_xml", "variant": "x83", "roundtrip": True},
        headers=headers,
    )
    assert r.status_code in (200, 201), r.text
    kinds = {i["kind"] for i in r.json()["items"]}
    assert "roundtrip_mismatch" not in kinds, r.json()["items"]


@pytest.mark.asyncio
async def test_gaeb_x84_adds_no_long_text_and_reports_omission(client, headers, bill):
    before = await _get(client, headers, bill["boq"], "gaeb/?format=x84")
    await _attach(client, headers, bill["pos"])
    r = await _get(client, headers, bill["boq"], "gaeb/?format=x84")
    assert "<image" not in r.text and "<Text>" not in r.text
    strip = [ln for ln in r.text.splitlines() if "<Date>" not in ln]
    assert strip == [ln for ln in before.text.splitlines() if "<Date>" not in ln]
    items = await _image_items(client, headers, bill["boq"], r)
    assert len(items) == 1
    assert items[0]["position_id"] == bill["pos"] and items[0]["params"]["reason"] == "phase_not_allowed"


@pytest.mark.asyncio
async def test_gaeb_missing_blob_is_skipped_and_reported(client, headers, bill):
    import uuid

    from app.database import async_session_factory
    from app.modules.documents.models import Document

    doc_id = await _attach(client, headers, bill["pos"])
    async with async_session_factory() as s:
        doc = await s.get(Document, uuid.UUID(doc_id))
        for p in (doc.file_path, (doc.metadata_ or {}).get("boq_image", {}).get("thumb_path")):
            if p:
                Path(p).unlink(missing_ok=True)
    r = await _get(client, headers, bill["boq"], "gaeb/?format=x83")
    assert "<image" not in r.text
    items = await _image_items(client, headers, bill["boq"], r)
    assert [(i["severity"], i["params"]["reason"]) for i in items] == [("warning", "missing")]


@pytest.mark.asyncio
async def test_bc3_package_carries_graphic_and_plain_unchanged(client, headers, bill):
    before = (await _get(client, headers, bill["boq"], "bc3/")).content
    await _attach(client, headers, bill["pos"])
    after = await _get(client, headers, bill["boq"], "bc3/")
    assert after.content == before
    assert b"~G|" not in after.content

    pkg = await _get(client, headers, bill["boq"], "bc3/package/")
    assert pkg.headers["content-type"] == "application/zip"
    zf = zipfile.ZipFile(io.BytesIO(pkg.content))
    bc3_name = next(n for n in zf.namelist() if n.endswith(".bc3"))
    bc3 = zf.read(bc3_name).decode("cp1252")
    graphics = [ln for ln in bc3.splitlines() if ln.startswith("~G|")]
    assert len(graphics) == 1
    code = graphics[0].split("|")[1]
    assert graphics == [f"~G|{code}|{code}.png\\||"]
    assert f"~C|{code}|m3|RC wall" in bc3
    assert zf.read(f"{code}.png") == _png()
    assert sorted(zf.namelist()) == sorted([bc3_name, f"{code}.png"])


@pytest.mark.asyncio
async def test_csv_default_unchanged_and_reference_column(client, headers, bill):
    before = (await _get(client, headers, bill["boq"], "csv/")).content
    doc = await _attach(client, headers, bill["pos"])
    assert (await _get(client, headers, bill["boq"], "csv/")).content == before

    r = await _get(client, headers, bill["boq"], "csv/?include_image_reference=true")
    rows = list(csv.reader(io.StringIO(r.text)))
    base = list(csv.reader(io.StringIO(before.decode("utf-8"))))
    assert rows[0] == [*base[0], "Image Reference"]
    assert all(len(row) == len(base[0]) + 1 for row in rows if row)
    by_ord = {row[0]: row[-1] for row in rows[1:] if row}
    assert by_ord["0010"] == doc and by_ord["0020"] == ""
    assert [row[:-1] for row in rows] == base
