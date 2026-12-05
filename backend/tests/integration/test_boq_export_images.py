"""Position pictures in the BOQ PDF / XLSX exports and the customer offer PDF (issue #601)."""

from __future__ import annotations

import io
import re
import uuid
import zipfile

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

import app.modules.boq.models  # noqa: F401
import app.modules.offers.models  # noqa: F401
from tests.integration.test_boq_cross_tenant_authz import (
    _add_position,
    _create_boq,
    _create_project,
    _register_login,
)

pytestmark = pytest.mark.tenant_isolation

B = "/api/v1/boq"


def _png(color=(200, 30, 30), size=(60, 30)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _has_image(pdf: bytes) -> bool:
    return b"/Subtype /Image" in pdf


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
    _, _, h = await _register_login(client, tenant="exp-img", role="admin")
    return h


async def _bill(client, headers, with_image: bool):
    pid = await _create_project(client, headers)
    boq = await _create_boq(client, headers, pid)
    pos = await _add_position(client, headers, boq)
    if with_image:
        r = await client.post(
            f"{B}/positions/{pos}/image/", files={"file": ("a.png", _png(), "image/png")}, headers=headers
        )
        assert r.status_code == 200, r.text
    return pid, boq, pos


@pytest.mark.asyncio
async def test_pdf_embeds_image_by_default_and_not_when_off(client, headers):
    _, boq, _ = await _bill(client, headers, True)
    on = await client.get(f"{B}/boqs/{boq}/export/pdf/", headers=headers)
    off = await client.get(f"{B}/boqs/{boq}/export/pdf/?include_images=false", headers=headers)
    assert on.status_code == off.status_code == 200
    assert _has_image(on.content) and not _has_image(off.content)
    assert len(on.content) > len(off.content)


@pytest.mark.asyncio
async def test_pdf_without_image_is_unaffected(client, headers):
    _, boq, _ = await _bill(client, headers, False)
    on = await client.get(f"{B}/boqs/{boq}/export/pdf/", headers=headers)
    off = await client.get(f"{B}/boqs/{boq}/export/pdf/?include_images=false", headers=headers)
    assert on.status_code == off.status_code == 200
    assert not _has_image(on.content) and not _has_image(off.content)
    assert abs(len(on.content) - len(off.content)) < 2048


@pytest.mark.asyncio
async def test_pdf_skips_removed_image(client, headers):
    _, boq, pos = await _bill(client, headers, True)
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.documents.models import Document

    async with async_session_factory() as s:
        await s.execute(update(Document).values(file_path="gone", metadata_={}))
        await s.commit()
    r = await client.get(f"{B}/boqs/{boq}/export/pdf/", headers=headers)
    assert r.status_code == 200 and not _has_image(r.content)


def _xlsx_media(data: bytes) -> list[str]:
    return [n for n in zipfile.ZipFile(io.BytesIO(data)).namelist() if n.startswith("xl/media/")]


@pytest.mark.asyncio
async def test_xlsx_image_column_only_when_needed(client, headers):
    _, boq, _ = await _bill(client, headers, True)
    on = await client.get(f"{B}/boqs/{boq}/export/excel/", headers=headers)
    off = await client.get(f"{B}/boqs/{boq}/export/excel/?include_images=false", headers=headers)
    assert on.status_code == off.status_code == 200
    assert _xlsx_media(on.content) and not _xlsx_media(off.content)
    from openpyxl import load_workbook

    def headers_of(data: bytes) -> list[str]:
        ws = load_workbook(io.BytesIO(data)).worksheets[0]
        return (
            [c.value for c in next(r for r in ws.iter_rows() if r[0].value == "Pos")]
            if False
            else [str(c.value) for row in ws.iter_rows() for c in row if c.value == "Image"]
        )

    assert headers_of(on.content) == ["Image"] and headers_of(off.content) == []

    _, boq2, _ = await _bill(client, headers, False)
    none = await client.get(f"{B}/boqs/{boq2}/export/excel/", headers=headers)
    assert none.status_code == 200 and not _xlsx_media(none.content)
    assert headers_of(none.content) == []


@pytest.mark.asyncio
async def test_offer_pdf_option_and_frozen_image(client, headers):
    pid, boq, pos = await _bill(client, headers, True)
    r = await client.post("/api/v1/offers/", json={"project_id": pid, "boq_id": boq}, headers=headers)
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    on = await client.get(f"/api/v1/offers/{oid}/pdf", headers=headers)
    off = await client.get(f"/api/v1/offers/{oid}/pdf?include_images=false", headers=headers)
    assert on.status_code == off.status_code == 200
    assert _has_image(on.content) and not _has_image(off.content)

    from sqlalchemy import select, update

    from app.database import async_session_factory
    from app.modules.offers.models import Offer

    async with async_session_factory() as s:
        await s.execute(update(Offer).where(Offer.id == uuid.UUID(oid)).values(status="sent"))
        await s.commit()
        lines = (await s.execute(select(Offer.lines).where(Offer.id == uuid.UUID(oid)))).scalar_one()
    frozen = next(ln["image_document_id"] for ln in lines if ln.get("kind") == "item")
    assert frozen
    up = await client.post(
        f"{B}/positions/{pos}/image/", files={"file": ("b.png", _png((0, 0, 255)), "image/png")}, headers=headers
    )
    assert up.json()["image_document_id"] != frozen
    after = await client.get(f"/api/v1/offers/{oid}/pdf", headers=headers)
    assert after.status_code == 200 and _has_image(after.content)
    async with async_session_factory() as s:
        lines = (await s.execute(select(Offer.lines).where(Offer.id == uuid.UUID(oid)))).scalar_one()
    assert next(ln["image_document_id"] for ln in lines if ln.get("kind") == "item") == frozen


async def _group_bill(client, headers):
    """A section with an image holding one line without and one line with its own image."""
    pid = await _create_project(client, headers)
    boq = await _create_boq(client, headers, pid)
    sec = await client.post(
        f"{B}/boqs/{boq}/positions/",
        json={"boq_id": boq, "ordinal": "01", "description": "Walls", "unit": "section", "quantity": 0, "unit_rate": 0},
        headers=headers,
    )
    assert sec.status_code == 201, sec.text
    sid = sec.json()["id"]
    r = await client.post(
        f"{B}/positions/{sid}/image/", files={"file": ("g.png", _png((0, 90, 200)), "image/png")}, headers=headers
    )
    assert r.status_code == 200, r.text
    group_ref = r.json()["image_document_id"]
    lines = []
    for ordinal in ("01.0010", "01.0020"):
        p = await client.post(
            f"{B}/boqs/{boq}/positions/",
            json={
                "boq_id": boq,
                "parent_id": sid,
                "ordinal": ordinal,
                "description": "Wall",
                "unit": "m2",
                "quantity": 5,
                "unit_rate": 10,
            },
            headers=headers,
        )
        assert p.status_code == 201, p.text
        lines.append(p.json()["id"])
    own = await client.post(
        f"{B}/positions/{lines[1]}/image/", files={"file": ("o.png", _png((10, 200, 10)), "image/png")}, headers=headers
    )
    assert own.status_code == 200, own.text
    return boq, group_ref, own.json()["image_document_id"], lines


@pytest.mark.asyncio
async def test_csv_reference_inherits_group_image_unless_disabled(client, headers):
    boq, group_ref, own_ref, _ = await _group_bill(client, headers)
    on = (await client.get(f"{B}/boqs/{boq}/export/csv/?include_image_reference=true", headers=headers)).text
    off = (
        await client.get(
            f"{B}/boqs/{boq}/export/csv/?include_image_reference=true&use_group_image=false", headers=headers
        )
    ).text
    assert on.count(group_ref) == 1 and own_ref in on
    assert group_ref not in off and own_ref in off


@pytest.mark.asyncio
async def test_xlsx_and_pdf_use_group_image_by_default(client, headers):
    boq, *_ = await _group_bill(client, headers)
    on = await client.get(f"{B}/boqs/{boq}/export/excel/", headers=headers)
    off = await client.get(f"{B}/boqs/{boq}/export/excel/?use_group_image=false", headers=headers)
    assert on.status_code == 200 and off.status_code == 200
    on_sheet = zipfile.ZipFile(io.BytesIO(on.content))
    off_sheet = zipfile.ZipFile(io.BytesIO(off.content))
    drawing = [n for n in on_sheet.namelist() if n.startswith("xl/drawings/") and n.endswith(".xml")]
    assert drawing

    def pics(z):
        return sum(
            len(re.findall(rb"<(?:xdr:)?pic>", z.read(n)))
            for n in z.namelist()
            if n.startswith("xl/drawings/") and n.endswith(".xml")
        )

    assert pics(on_sheet) == 2 and pics(off_sheet) == 1
    pdf_on = await client.get(f"{B}/boqs/{boq}/export/pdf/", headers=headers)
    pdf_off = await client.get(f"{B}/boqs/{boq}/export/pdf/?use_group_image=false", headers=headers)
    assert pdf_on.status_code == 200 and _has_image(pdf_on.content)
    assert len(pdf_on.content) > len(pdf_off.content)


@pytest.mark.asyncio
async def test_large_bill_summary_pdf_prints_section_picture(client, headers, monkeypatch):
    import app.modules.boq.pdf_export as pdf_export

    boq, *_ = await _group_bill(client, headers)
    monkeypatch.setattr(pdf_export, "LARGE_BOQ_THRESHOLD", 1)
    on = await client.get(f"{B}/boqs/{boq}/export/pdf/", headers=headers)
    off = await client.get(f"{B}/boqs/{boq}/export/pdf/?include_images=false", headers=headers)
    assert on.status_code == 200 and off.status_code == 200
    assert _has_image(on.content) and not _has_image(off.content)
