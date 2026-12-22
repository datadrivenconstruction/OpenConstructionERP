"""Dispatch: a project's column belongs to that project (404 for others); null patches; plans per market."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from app.core.active_markets import resolve_active_markets
from app.modules.dispatch.permissions import register_dispatch_permissions
from app.modules.dispatch.router import router
from app.modules.dispatch.validators import register_dispatch_validation_rules
from app.modules.resources.models import Resource
from tests._pg import transactional_session
from tests.modules._lane_http import PACKS, http, make_app, make_project, make_user

pytestmark = pytest.mark.asyncio

B = "/v1/dispatch"


def _today():
    return datetime.now(UTC).date()


@pytest_asyncio.fixture
async def db() -> AsyncIterator:
    register_dispatch_permissions()
    register_dispatch_validation_rules()
    async with transactional_session() as s:
        yield s


async def _worker(db) -> Resource:
    w = Resource(code=f"W-{uuid.uuid4().hex[:6]}", name="Anna Mason", resource_type="person")
    db.add(w)
    await db.flush()
    return w


async def test_a_foreign_project_column_is_a_404_for_every_write(db):
    owner = await make_user(db, "manager")
    stranger = await make_user(db, "manager")
    project = await make_project(db, owner, PACKS[0])
    w = await _worker(db)
    day = _today().isoformat()
    card = {"card_kind": "worker", "card_ref": str(w.id)}
    async with http(make_app(router, B, db, owner.id, role="manager")) as mine:
        col = (
            await mine.post(f"{B}/locations", json={"name": "Site", "kind": "project", "project_id": str(project.id)})
        ).json()
        yard = (await mine.post(f"{B}/locations", json={"name": "Yard", "kind": "yard"})).json()
        pl = await mine.post(f"{B}/placements", json={"day": day, "location_id": col["id"], "cards": [card]})
        assert pl.status_code == 201, pl.text
        placement = pl.json()["ids"][0]
        move = (
            await mine.post(
                f"{B}/moves",
                json={"card_kind": "worker", "card_ref": str(w.id), "to_location_id": col["id"], "effective_date": day},
            )
        ).json()
    async with http(make_app(router, B, db, stranger.id, role="manager")) as c:
        assert (await c.patch(f"{B}/locations/{col['id']}", json={"name": "Mine now"})).status_code == 404
        assert (
            await c.post(f"{B}/placements", json={"day": day, "location_id": col["id"], "cards": [card]})
        ).status_code == 404
        assert (await c.patch(f"{B}/placements/{placement}", json={"notes": "x"})).status_code == 404
        assert (await c.post(f"{B}/placements/remove", json={"placement_ids": [placement]})).status_code == 404
        assert (
            await c.post(f"{B}/placements/move", json={"placement_ids": [placement], "to_location_id": yard["id"]})
        ).status_code == 404
        assert (
            await c.post(
                f"{B}/moves",
                json={"card_kind": "worker", "card_ref": str(w.id), "to_location_id": col["id"], "effective_date": day},
            )
        ).status_code == 404
        assert (await c.post(f"{B}/moves/{move['id']}/cancel")).status_code == 404
        # company-wide columns stay open to every dispatcher
        ok = await c.post(f"{B}/placements", json={"day": day, "location_id": yard["id"], "cards": [card]})
        assert ok.status_code == 201
    async with http(make_app(router, B, db, owner.id, role="manager")) as mine:
        assert (await mine.patch(f"{B}/placements/{placement}", json={"notes": "ok"})).json()["notes"] == "ok"
        assert (await mine.post(f"{B}/placements/remove", json={"placement_ids": [placement]})).json()["removed"] == 1


async def test_null_for_a_required_column_leaves_it_alone(db):
    owner = await make_user(db, "admin")
    async with http(make_app(router, B, db, owner.id)) as c:
        loc = (await c.post(f"{B}/locations", json={"name": "Yard", "kind": "yard"})).json()
        r = await c.patch(f"{B}/locations/{loc['id']}", json={"name": None, "is_active": None})
        assert r.status_code == 200 and r.json()["name"] == "Yard" and r.json()["is_active"] is True
        crew = (await c.post(f"{B}/crews", json={"name": "G1", "min_size": 2})).json()
        r = await c.patch(f"{B}/crews/{crew['id']}", json={"name": None, "member_ids": None, "min_size": None})
        assert r.status_code == 200 and r.json()["name"] == "G1" and r.json()["min_size"] == 2


@pytest.mark.parametrize("pack", PACKS[:2], ids=["DE", "US"])
async def test_plan_pdf_for_the_active_market(db, pack):
    owner = await make_user(db, "admin")
    project = await make_project(db, owner, pack)
    w = await _worker(db)
    day = (_today() + timedelta(days=1)).isoformat()
    app = make_app(router, B, db, owner.id)

    async def _markets() -> list[str]:
        return [pack["country_code"]]

    app.dependency_overrides[resolve_active_markets] = _markets
    async with http(app) as c:
        col = (
            await c.post(f"{B}/locations", json={"name": "S", "kind": "project", "project_id": str(project.id)})
        ).json()
        await c.post(
            f"{B}/placements",
            json={"day": day, "location_id": col["id"], "cards": [{"card_kind": "worker", "card_ref": str(w.id)}]},
        )
        for url in (f"{B}/plan/pdf", f"{B}/plan/week/pdf"):
            r = await c.get(url, params={"day": day})
            assert r.status_code == 200 and r.content[:4] == b"%PDF", url
        plan = (await c.get(f"{B}/plan", params={"day": day})).json()
        assert plan["day"] == day


async def test_reads_leave_out_the_columns_of_projects_the_caller_cannot_open(db):
    owner = await make_user(db, "manager")
    stranger = await make_user(db, "manager")
    project = await make_project(db, owner, PACKS[1])
    w = await _worker(db)
    day = _today().isoformat()
    card = {"card_kind": "worker", "card_ref": str(w.id)}
    async with http(make_app(router, B, db, owner.id, role="manager")) as mine:
        col = (
            await mine.post(f"{B}/locations", json={"name": "Site", "kind": "project", "project_id": str(project.id)})
        ).json()
        yard = (await mine.post(f"{B}/locations", json={"name": "Yard", "kind": "yard"})).json()
        await mine.post(f"{B}/placements", json={"day": day, "location_id": col["id"], "cards": [card]})
        board = (await mine.get(f"{B}/board", params={"day": day})).json()
        assert {x["id"] for x in board["locations"]} >= {col["id"], yard["id"]} and len(board["placements"]) == 1
        assert col["id"] in {x["id"] for x in (await mine.get(f"{B}/locations")).json()["items"]}
    async with http(make_app(router, B, db, stranger.id, role="manager")) as c:
        board = (await c.get(f"{B}/board", params={"day": day})).json()
        assert col["id"] not in {x["id"] for x in board["locations"]} and yard["id"] in {
            x["id"] for x in board["locations"]
        }
        assert board["placements"] == []
        week = (await c.get(f"{B}/week")).json()
        assert col["id"] not in {x["id"] for x in week["locations"]}
        assert all(d["placements"] == [] for d in week["days"])
        assert (await c.get(f"{B}/plan", params={"day": day})).json()["plans"] == []
        listed = (await c.get(f"{B}/locations")).json()
        assert col["id"] not in {x["id"] for x in listed["items"]}
