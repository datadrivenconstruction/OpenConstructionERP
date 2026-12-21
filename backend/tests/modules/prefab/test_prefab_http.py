"""Prefab HTTP contract: every endpoint, the QA gate on create, 404 for foreign projects, two country packs."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio

from app.modules.prefab.permissions import register_prefab_permissions
from app.modules.prefab.router import router
from tests._pg import transactional_session
from tests.modules._lane_http import PACKS, http, make_app, make_project, make_user

pytestmark = pytest.mark.asyncio

B = "/v1/prefab"


@pytest_asyncio.fixture
async def db() -> AsyncIterator:
    register_prefab_permissions()
    async with transactional_session() as s:
        yield s


async def _unit(c, project_id, ref="PNL-1", **extra) -> dict:
    r = await c.post(f"{B}/units/", json={"project_id": str(project_id), "ref": ref, **extra})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.parametrize("pack", PACKS, ids=["DE", "US", "JP"])
async def test_unit_lifecycle_for_a_country_pack(db, pack):
    owner = await make_user(db, "admin")
    project = await make_project(db, owner, pack)
    pid = {"project_id": str(project.id)}
    async with http(make_app(router, B, db, owner.id)) as c:
        stages = (await c.get(f"{B}/stages/")).json()
        assert stages["stages"][0]["stage"] == "design" and "module" in stages["unit_types"]
        assert (await c.get(f"{B}/stages")).status_code == 200

        u = await _unit(c, project.id, unit_type="panel", notes="n")
        assert u["status"] == "design" and u["ref"] == "PNL-1" and u["qr_token"]
        dup = await c.post(f"{B}/units/", json={**pid, "ref": "PNL-1"})
        assert dup.status_code == 409

        assert (await c.get(f"{B}/units/{u['id']}")).json()["id"] == u["id"]
        r = await c.patch(f"{B}/units/{u['id']}", json={"ref": "PNL-1A", "drawing_ref": "D-1"})
        assert r.json()["ref"] == "PNL-1A" and r.json()["drawing_ref"] == "D-1"
        other = await _unit(c, project.id, ref="PNL-2")
        assert (await c.patch(f"{B}/units/{other['id']}", json={"ref": "PNL-1A"})).status_code == 409

        listed = (await c.get(f"{B}/units/", params={**pid, "type": "panel"})).json()
        assert [x["id"] for x in listed] == [u["id"]]
        assert len((await c.get(f"{B}/units/", params=pid)).json()) == 2
        assert (await c.get(f"{B}/units/", params={**pid, "limit": 1})).json().__len__() == 1

        # the QA gate: dispatch before QA is refused, then the ordered walk works
        assert (await c.post(f"{B}/units/{u['id']}/advance/", json={"target_status": "dispatched"})).status_code == 400
        for expected in ("approved_for_production", "in_production", "qa"):
            r = await c.post(f"{B}/units/{u['id']}/advance/", json={})
            assert r.json()["status"] == expected
        assert (await c.post(f"{B}/units/{u['id']}/advance/", json={"target_status": "design"})).status_code == 400
        r = await c.post(f"{B}/units/{u['id']}/advance/", json={"target_status": "dispatched", "note": "truck 4"})
        assert r.json()["status"] == "dispatched"

        # receiving books it in by its QR token
        bad = await c.post(f"{B}/units/receive/", json={"qr_token": "no-such-token-xx", "delivery_note_ref": "DN"})
        assert bad.status_code == 404
        got = await c.post(f"{B}/units/receive/", json={"qr_token": u["qr_token"], "delivery_note_ref": "DN-9"})
        assert got.json()["status"] == "delivered"
        again = await c.post(f"{B}/units/receive/", json={"qr_token": u["qr_token"], "delivery_note_ref": "DN-9"})
        assert again.status_code == 400
        assert (await c.post(f"{B}/units/{u['id']}/advance/", json={})).json()["status"] == "installed"
        assert (await c.post(f"{B}/units/{u['id']}/advance/", json={})).status_code == 400

        events = (await c.get(f"{B}/units/{u['id']}/events/")).json()
        assert [e["stage"] for e in events][0] == "design" and events[-1]["stage"] == "installed"

        stats = (await c.get(f"{B}/stats/", params=pid)).json()
        assert stats["total"] == 2 and stats["by_status"]["installed"] == 1
        board = (await c.get(f"{B}/board/", params=pid)).json()
        assert board["total"] == 2 and board["columns"]

        link = await c.patch(f"{B}/units/{u['id']}/link", json={"boq_position_id": str(uuid.uuid4())})
        assert link.status_code in (400, 404)
        assert (await c.patch(f"{B}/units/{u['id']}/link", json={"boq_position_id": None})).status_code == 200

        assert (await c.delete(f"{B}/units/{other['id']}")).status_code == 204
        assert (await c.get(f"{B}/units/{other['id']}")).status_code == 404


async def test_a_unit_cannot_be_registered_past_the_qa_gate(db):
    owner = await make_user(db, "admin")
    project = await make_project(db, owner, PACKS[0])
    async with http(make_app(router, B, db, owner.id)) as c:
        for stage in ("dispatched", "delivered", "installed"):
            r = await c.post(f"{B}/units/", json={"project_id": str(project.id), "ref": f"X-{stage}", "status": stage})
            assert r.status_code == 400, stage
        ok = await c.post(f"{B}/units/", json={"project_id": str(project.id), "ref": "ok-qa", "status": "qa"})
        assert ok.status_code == 201
        assert (await c.get(f"{B}/units/", params={"project_id": str(project.id)})).json().__len__() == 1


async def test_null_for_a_required_column_is_a_422(db):
    owner = await make_user(db, "admin")
    project = await make_project(db, owner, PACKS[1])
    async with http(make_app(router, B, db, owner.id)) as c:
        u = await _unit(c, project.id)
        assert (await c.patch(f"{B}/units/{u['id']}", json={"ref": None})).status_code == 422
        assert (await c.patch(f"{B}/units/{u['id']}", json={"unit_type": None})).status_code == 422
        assert (await c.patch(f"{B}/units/{u['id']}", json={"unit_type": "castle"})).status_code == 422
        assert (await c.patch(f"{B}/units/{u['id']}", json={"drawing_ref": None})).status_code == 200


async def test_a_foreign_project_is_a_404_on_every_route(db):
    owner = await make_user(db, "editor")
    stranger = await make_user(db, "editor")
    project = await make_project(db, owner, PACKS[0])
    async with http(make_app(router, B, db, owner.id, role="editor")) as mine:
        u = await _unit(mine, project.id)
    pid = {"project_id": str(project.id)}
    async with http(make_app(router, B, db, stranger.id, role="editor")) as c:
        for url in (f"{B}/stats/", f"{B}/board/", f"{B}/units/"):
            assert (await c.get(url, params=pid)).status_code == 404, url
        for url in (f"{B}/units/{u['id']}", f"{B}/units/{u['id']}/events/"):
            assert (await c.get(url)).status_code == 404, url
        assert (await c.post(f"{B}/units/", json={**pid, "ref": "Z"})).status_code == 404
        assert (await c.patch(f"{B}/units/{u['id']}", json={"notes": "x"})).status_code == 404
        assert (await c.patch(f"{B}/units/{u['id']}/link", json={})).status_code == 404
        assert (await c.post(f"{B}/units/{u['id']}/advance/", json={})).status_code == 404
        assert (await c.delete(f"{B}/units/{u['id']}")).status_code == 404
        # a scanned QR of a foreign unit must not reveal that it exists
        r = await c.post(f"{B}/units/receive/", json={"qr_token": u["qr_token"], "delivery_note_ref": "DN"})
        assert r.status_code == 404
    async with http(make_app(router, B, db, owner.id, role="editor")) as c:
        assert (await c.get(f"{B}/units/{u['id']}")).json()["status"] == "design"


async def test_a_viewer_reads_but_cannot_write_or_advance(db):
    owner = await make_user(db, "admin")
    viewer = await make_user(db, "viewer")
    project = await make_project(db, owner, PACKS[1])
    async with http(make_app(router, B, db, owner.id)) as c:
        u = await _unit(c, project.id)
    async with http(make_app(router, B, db, viewer.id, role="viewer")) as c:
        assert (await c.post(f"{B}/units/", json={"project_id": str(project.id), "ref": "Q"})).status_code == 403
        assert (await c.post(f"{B}/units/{u['id']}/advance/", json={})).status_code == 403
        assert (await c.delete(f"{B}/units/{u['id']}")).status_code == 403
