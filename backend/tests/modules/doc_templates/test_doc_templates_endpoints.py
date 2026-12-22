"""Documents & templates API: manager gate on every write, draft/publish edge cases, Word template, locales."""

from __future__ import annotations

import io
import uuid

import pytest
import pytest_asyncio

from tests._pg import transactional_session
from tests.modules.doc_templates.test_doc_templates_api import AWARD, _app, _http, _publish, _user


@pytest_asyncio.fixture
async def db_session():
    async with transactional_session() as s:
        yield s


def _docx_bytes(text: str) -> bytes:
    from docx import Document

    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_every_write_needs_the_document_manager_role(db_session) -> None:
    viewer = await _user(db_session, role="viewer")
    await db_session.commit()
    version = str(uuid.uuid4())
    writes = [
        ("put", f"/dt/{AWARD}/draft", {"json": {"blocks": {"body": "x"}}}),
        ("delete", f"/dt/{AWARD}/draft", {}),
        ("post", f"/dt/{AWARD}/publish", {"json": {"note": ""}}),
        ("post", f"/dt/{AWARD}/versions/{version}/restore", {}),
        ("post", f"/dt/{AWARD}/reset", {}),
        ("put", f"/dt/{AWARD}/docx-template", {"files": {"file": ("t.docx", _docx_bytes("x"))}}),
        ("delete", f"/dt/{AWARD}/docx-template", {}),
        ("post", f"/dt/{AWARD}/test-send", {"json": {"blocks": {}}}),
    ]
    async with _http(_app(db_session, str(viewer.id), role="viewer")) as c:
        for method, url, kw in writes:
            r = await getattr(c, method)(url, **kw)
            assert r.status_code == 403, (method, url, r.status_code)
        # Reading stays open, the admin-only user list does not.
        assert (await c.get(f"/dt/{AWARD}")).status_code == 200
        assert (await c.get("/dt/")).json()["can_edit"] is False
        assert (await c.get("/dt/managers")).status_code == 403


@pytest.mark.asyncio
async def test_draft_publish_discard_and_unknown_kind(db_session) -> None:
    admin = await _user(db_session)
    await db_session.commit()
    async with _http(_app(db_session, str(admin.id))) as c:
        assert (await c.get("/dt/nope.nothing")).status_code == 404
        assert (await c.put("/dt/nope.nothing/draft", json={"blocks": {}})).status_code == 404

        r = await c.post(f"/dt/{AWARD}/publish", params={"locale": "en"}, json={"note": ""})
        assert r.status_code == 409  # nothing to publish

        await c.put(f"/dt/{AWARD}/draft", params={"locale": "en"}, json={"blocks": {"body": "Draft {{package.name}}"}})
        r = await c.delete(f"/dt/{AWARD}/draft", params={"locale": "en"})
        assert r.status_code == 200
        assert (await c.post(f"/dt/{AWARD}/publish", params={"locale": "en"}, json={"note": ""})).status_code == 409

        # An unknown version id never restores, whatever the kind.
        r = await c.post(f"/dt/{AWARD}/versions/{uuid.uuid4()}/restore", params={"locale": "en"})
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_languages_publish_independently_and_reset_prints_built_in_wording(db_session) -> None:
    admin = await _user(db_session)
    await db_session.commit()
    async with _http(_app(db_session, str(admin.id))) as c:
        de = await _publish(c, AWARD, "de", {"body": "Deutsch {{package.name}}"})
        ja = await _publish(c, AWARD, "ja", {"body": "日本語 {{package.name}}"})
        assert de["published_text"]["body"].startswith("Deutsch")
        assert ja["published_text"]["body"].startswith("日本語")
        # The first language's version list is untouched by the second.
        assert [v["number"] for v in (await c.get(f"/dt/{AWARD}", params={"locale": "de"})).json()["versions"]] == [1]
        r = await c.post(f"/dt/{AWARD}/reset", params={"locale": "de"})
        assert r.status_code == 200
        assert r.json()["versions"][0]["number"] == 2
        assert (
            (await c.get(f"/dt/{AWARD}", params={"locale": "ja"})).json()["published_text"]["body"].startswith("日本語")
        )


@pytest.mark.asyncio
async def test_word_template_upload_info_and_delete(db_session) -> None:
    admin = await _user(db_session)
    await db_session.commit()
    async with _http(_app(db_session, str(admin.id))) as c:
        assert (await c.get(f"/dt/{AWARD}/docx-template")).json() == {"template": None}
        bad = await c.put(f"/dt/{AWARD}/docx-template", files={"file": ("t.docx", b"not a zip")})
        assert bad.status_code == 422
        ok = await c.put(
            f"/dt/{AWARD}/docx-template",
            files={"file": ("firm.docx", _docx_bytes("Dear {{package.name}}"))},
        )
        assert ok.status_code == 200, ok.text
        info = ok.json()["template"]
        assert info["filename"] == "firm.docx"
        assert (await c.get(f"/dt/{AWARD}/docx-template")).json()["template"]["filename"] == "firm.docx"
        assert (await c.delete(f"/dt/{AWARD}/docx-template")).json() == {"template": None}
        assert (await c.get(f"/dt/{AWARD}/docx-template")).json() == {"template": None}


@pytest.mark.asyncio
async def test_a_record_of_a_foreign_project_is_not_issued(db_session) -> None:
    from app.modules.projects.models import Project
    from app.modules.tendering.models import TenderBid, TenderPackage

    owner = await _user(db_session)
    outsider = await _user(db_session, role="editor")
    project = Project(name="Haus B", owner_id=owner.id, locale="de", country_code="DE")
    db_session.add(project)
    await db_session.flush()
    package = TenderPackage(project_id=project.id, name="Rohbau")
    db_session.add(package)
    await db_session.flush()
    bid = TenderBid(package_id=package.id, company_name="Bau AG", total_amount="100.00", currency="EUR")
    db_session.add(bid)
    await db_session.commit()

    async with _http(_app(db_session, str(outsider.id), role="editor")) as c:
        assert (await c.get(f"/dt/{AWARD}/records")).json()["items"] == []
        for fmt in ("pdf", "docx"):
            r = await c.get(f"/dt/{AWARD}/records/{bid.id}/{fmt}")
            assert r.status_code == 404, (fmt, r.status_code)
        r = await c.post(f"/dt/{AWARD}/preview", json={"blocks": {}, "record_id": str(bid.id)})
        assert r.status_code == 404, r.status_code


@pytest.mark.asyncio
async def test_granting_the_manager_role_to_an_unknown_user_is_404_not_a_sign_out(db_session) -> None:
    admin = await _user(db_session)
    other = await _user(db_session, role="editor")
    await db_session.commit()
    async with _http(_app(db_session, str(admin.id))) as c:
        r = await c.put(f"/dt/managers/{uuid.uuid4()}", json={"is_manager": True})
        assert r.status_code == 404
        r = await c.put(f"/dt/managers/{other.id}", json={"is_manager": True})
        assert r.status_code == 200 and r.json()["is_manager"] is True
