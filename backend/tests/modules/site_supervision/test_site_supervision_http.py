"""Site-supervision HTTP contract: every endpoint, state-machine guards, 404 for foreign projects, two country packs."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from app.modules.site_supervision.permissions import register_site_supervision_permissions
from app.modules.site_supervision.router import router
from tests._pg import transactional_session
from tests.modules._lane_http import PACKS, http, make_app, make_project, make_user

pytestmark = pytest.mark.asyncio

B = "/v1/site-supervision"


@pytest_asyncio.fixture
async def db() -> AsyncIterator:
    register_site_supervision_permissions()
    async with transactional_session() as s:
        yield s


async def _visit(c, project_id, **extra) -> dict:
    r = await c.post(f"{B}/visits/", json={"project_id": str(project_id), "visitor": "Eng", **extra})
    assert r.status_code == 201, r.text
    return r.json()


async def _entry(c, visit_id, **extra) -> dict:
    r = await c.post(f"{B}/entries/", json={"visit_id": visit_id, "observation": "Rebar spacing", **extra})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.parametrize("pack", PACKS[:2], ids=["DE", "US"])
async def test_every_endpoint_for_a_country_pack(db, pack):
    owner = await make_user(db, "admin")
    project = await make_project(db, owner, pack)
    yesterday = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    async with http(make_app(router, "/v1/site-supervision", db, owner.id)) as c:
        meta = (await c.get(f"{B}/meta")).json()
        assert {x["code"] for x in meta["disciplines"]} >= {"structure", "mep"}

        v = await _visit(c, project.id, planned_date=yesterday, discipline="structure")
        assert v["status"] == "planned" and v["project_id"] == str(project.id)
        listed = (await c.get(f"{B}/visits/", params={"project_id": str(project.id), "status": "planned"})).json()
        assert [x["id"] for x in listed] == [v["id"]]
        assert (await c.get(f"{B}/visits/", params={"project_id": str(project.id), "discipline": "mep"})).json() == []
        assert (await c.get(f"{B}/visits/{v['id']}/")).json()["id"] == v["id"]

        r = await c.patch(f"{B}/visits/{v['id']}/", json={"summary": "Slab pour", "metadata": {"a": 1}})
        assert r.json()["summary"] == "Slab pour"
        r = await c.patch(f"{B}/visits/{v['id']}/", json={"metadata": {"b": 2}})
        assert r.json()["metadata"] == {"a": 1, "b": 2}

        pvf = (await c.get(f"{B}/plan-vs-fact", params={"project_id": str(project.id)})).json()
        assert pvf["overdue_count"] == 1 and pvf["planned_count"] == 1

        hidden = await _entry(c, v["id"], category="hidden_works", ordinal="1")
        change = await _entry(c, v["id"], category="instruction", links_to_change_ref="MOC-7", ordinal="2")
        dev = await _entry(c, v["id"], category="deviation", ordinal="3")
        assert (await c.get(f"{B}/entries/{hidden['id']}/")).json()["category"] == "hidden_works"
        assert len((await c.get(f"{B}/visits/{v['id']}/entries/")).json()) == 3
        assert len((await c.get(f"{B}/hidden-works", params={"project_id": str(project.id)})).json()) == 1
        links = (await c.get(f"{B}/change-links", params={"project_id": str(project.id)})).json()
        assert [x["links_to_change_ref"] for x in links] == ["MOC-7"]
        cov = await c.get(f"{B}/plan-coverage", params={"project_id": str(project.id)})
        assert cov.status_code == 200

        # report before conduct is refused; conduct stamps the date; report closes the visit
        assert (await c.post(f"{B}/visits/{v['id']}/report")).status_code == 400
        done = (await c.post(f"{B}/visits/{v['id']}/conduct")).json()
        assert done["status"] == "conducted" and done["actual_date"]
        assert (await c.post(f"{B}/visits/{v['id']}/conduct")).json()["status"] == "conducted"
        assert (await c.post(f"{B}/visits/{v['id']}/report")).json()["status"] == "reported"
        assert (await c.post(f"{B}/visits/{v['id']}/conduct")).status_code == 400

        refused = await c.post(f"{B}/entries/{dev['id']}/refuse", json={"reason": "Not per drawing"})
        assert refused.json()["status"] == "refused_motivated" and refused.json()["resolved_at"]
        assert (await c.post(f"{B}/entries/{dev['id']}/refuse", json={"reason": "   "})).status_code in (400, 422)
        upd = await c.patch(f"{B}/entries/{change['id']}/", json={"status": "addressed"})
        assert upd.json()["resolved_at"]
        assert (await c.patch(f"{B}/entries/{change['id']}/", json={"status": "open"})).json()["resolved_at"] is None

        exp = (await c.get(f"{B}/visits/{v['id']}/export")).json()
        assert exp and "entries" in exp

        assert (await c.delete(f"{B}/entries/{hidden['id']}/")).status_code == 204
        assert (await c.get(f"{B}/entries/{hidden['id']}/")).status_code == 404
        assert (await c.delete(f"{B}/visits/{v['id']}/")).status_code == 204
        assert (await c.get(f"{B}/visits/{v['id']}/")).status_code == 404


async def test_status_moves_only_through_the_actions(db):
    owner = await make_user(db, "admin")
    project = await make_project(db, owner, PACKS[0])
    async with http(make_app(router, "/v1/site-supervision", db, owner.id)) as c:
        v = await _visit(c, project.id)
        r = await c.patch(f"{B}/visits/{v['id']}/", json={"status": "reported"})
        assert r.status_code == 400
        assert (await c.get(f"{B}/visits/{v['id']}/")).json()["status"] == "planned"
        # the unchanged status is a harmless no-op
        assert (await c.patch(f"{B}/visits/{v['id']}/", json={"status": "planned"})).status_code == 200

        e = await _entry(c, v["id"])
        r = await c.patch(f"{B}/entries/{e['id']}/", json={"status": "refused_motivated"})
        assert r.status_code == 400
        assert (await c.get(f"{B}/entries/{e['id']}/")).json()["status"] == "open"


async def test_null_for_a_required_column_is_a_422_not_a_500(db):
    owner = await make_user(db, "admin")
    project = await make_project(db, owner, PACKS[1])
    async with http(make_app(router, "/v1/site-supervision", db, owner.id)) as c:
        v = await _visit(c, project.id)
        e = await _entry(c, v["id"])
        assert (await c.patch(f"{B}/visits/{v['id']}/", json={"visitor": None})).status_code == 422
        assert (await c.patch(f"{B}/visits/{v['id']}/", json={"discipline": None})).status_code == 422
        assert (await c.patch(f"{B}/entries/{e['id']}/", json={"observation": None})).status_code == 422
        # a nullable column may still be cleared
        r = await c.patch(f"{B}/entries/{e['id']}/", json={"links_to_change_ref": None})
        assert r.status_code == 200


async def test_vocabulary_is_validated(db):
    owner = await make_user(db, "admin")
    project = await make_project(db, owner, PACKS[0])
    async with http(make_app(router, "/v1/site-supervision", db, owner.id)) as c:
        bad = await c.post(f"{B}/visits/", json={"project_id": str(project.id), "discipline": "wizardry"})
        assert bad.status_code == 422
        v = await _visit(c, project.id)
        bad = await c.post(f"{B}/entries/", json={"visit_id": v["id"], "category": "gossip"})
        assert bad.status_code == 422
        assert (await c.get(f"{B}/visits/", params={"project_id": "not-a-uuid"})).status_code == 422


@pytest.mark.parametrize("lang", ["de", "ru", "fr"])
async def test_meta_labels_follow_the_requested_language(db, lang):
    owner = await make_user(db, "admin")
    async with http(make_app(router, "/v1/site-supervision", db, owner.id)) as c:
        en = (await c.get(f"{B}/meta", headers={"Accept-Language": "en"})).json()
        loc = (await c.get(f"{B}/meta", headers={"Accept-Language": lang})).json()
        assert [x["code"] for x in loc["disciplines"]] == [x["code"] for x in en["disciplines"]]
        assert all(x["label"] for x in loc["entry_statuses"])


async def test_a_foreign_project_is_a_404_on_every_route(db):
    owner = await make_user(db, "editor")
    stranger = await make_user(db, "manager")
    project = await make_project(db, owner, PACKS[0])
    async with http(make_app(router, "/v1/site-supervision", db, owner.id, role="editor")) as mine:
        v = await _visit(mine, project.id)
        e = await _entry(mine, v["id"])
    pid = {"project_id": str(project.id)}
    async with http(make_app(router, "/v1/site-supervision", db, stranger.id, role="manager")) as c:
        for url in (
            f"{B}/visits/",
            f"{B}/plan-vs-fact",
            f"{B}/hidden-works",
            f"{B}/change-links",
            f"{B}/plan-coverage",
        ):
            assert (await c.get(url, params=pid)).status_code == 404, url
        for url in (
            f"{B}/visits/{v['id']}/",
            f"{B}/visits/{v['id']}/entries/",
            f"{B}/visits/{v['id']}/export",
            f"{B}/entries/{e['id']}/",
        ):
            assert (await c.get(url)).status_code == 404, url
        assert (await c.post(f"{B}/visits/", json=pid)).status_code == 404
        assert (await c.post(f"{B}/entries/", json={"visit_id": v["id"]})).status_code == 404
        assert (await c.patch(f"{B}/visits/{v['id']}/", json={"summary": "x"})).status_code == 404
        assert (await c.patch(f"{B}/entries/{e['id']}/", json={"observation": "x"})).status_code == 404
        assert (await c.post(f"{B}/visits/{v['id']}/conduct")).status_code == 404
        assert (await c.post(f"{B}/visits/{v['id']}/report")).status_code == 404
        assert (await c.post(f"{B}/entries/{e['id']}/refuse", json={"reason": "x"})).status_code == 404
        assert (await c.delete(f"{B}/entries/{e['id']}/")).status_code == 404
        assert (await c.delete(f"{B}/visits/{v['id']}/")).status_code == 404
    # unknown ids are the same 404
    async with http(make_app(router, "/v1/site-supervision", db, owner.id, role="editor")) as c:
        assert (await c.get(f"{B}/visits/{uuid.uuid4()}/")).status_code == 404
        assert (await c.get(f"{B}/entries/{uuid.uuid4()}/")).status_code == 404
        assert (await c.get(f"{B}/visits/", params={"project_id": str(uuid.uuid4())})).status_code == 404


async def test_a_viewer_reads_but_cannot_write(db):
    owner = await make_user(db, "admin")
    viewer = await make_user(db, "viewer")
    project = await make_project(db, owner, PACKS[1])
    async with http(make_app(router, "/v1/site-supervision", db, owner.id)) as c:
        v = await _visit(c, project.id)
    async with http(make_app(router, "/v1/site-supervision", db, viewer.id, role="viewer")) as c:
        assert (await c.post(f"{B}/visits/", json={"project_id": str(project.id)})).status_code == 403
        assert (await c.delete(f"{B}/visits/{v['id']}/")).status_code == 403
