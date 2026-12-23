"""Dispatch: every output and every booked move follows the caller's project access."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio

from app.modules.dispatch import pdf
from app.modules.dispatch.models import DispatchLocation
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


async def _person(db, name: str) -> str:
    w = Resource(code=f"W-{uuid.uuid4().hex[:6]}", name=name, resource_type="person")
    db.add(w)
    await db.flush()
    return str(w.id)


def _as(db, user, role: str = "manager"):
    return http(make_app(router, B, db, user.id, role=role))


async def _site(c, project, name: str = "Site") -> str:
    r = await c.post(f"{B}/locations", json={"name": name, "kind": "project", "project_id": str(project.id)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _yard(c) -> str:
    return (await c.post(f"{B}/locations", json={"name": "Yard", "kind": "yard"})).json()["id"]


async def _place(c, day: str, loc: str, kind: str, ref: str) -> None:
    r = await c.post(
        f"{B}/placements", json={"day": day, "location_id": loc, "cards": [{"card_kind": kind, "card_ref": ref}]}
    )
    assert r.status_code == 201, r.text


async def _columns_of(c, day: str) -> set[str]:
    board = (await c.get(f"{B}/board", params={"day": day})).json()
    return {p["location_id"] for p in board["placements"]}


async def _book(c, ref: str, to: str, day: str):
    return await c.post(
        f"{B}/moves",
        json={"card_kind": "worker", "card_ref": ref, "to_location_id": to, "effective_date": day},
    )


async def test_plan_pdfs_share_validation_and_week_counts_follow_project_access(db, monkeypatch):
    owner, stranger = await make_user(db, "manager"), await make_user(db, "manager")
    project = await make_project(db, owner, PACKS[0])
    worker, foreman = await _person(db, "Anna Mason"), await _person(db, "Fritz Foreman")
    today = _today()
    day = today.isoformat()
    monday = today - timedelta(days=today.weekday())
    seen: dict[str, list] = {}

    def _daily(_day, plans, _country=None):
        seen["daily"] = plans
        return b"%PDF"

    def _weekly(days, _country=None):
        seen["weekly"] = [p for _d, plans in days for p in plans]
        return b"%PDF"

    monkeypatch.setattr(pdf, "render_daily_plan", _daily)
    monkeypatch.setattr(pdf, "render_weekly_plan", _weekly)

    async with _as(db, owner) as c:
        crew = (await c.post(f"{B}/crews", json={"name": "G1", "foreman_resource_id": foreman})).json()["id"]
        sites = [await _site(c, project, "Site A"), await _site(c, project, "Site B")]
        yard = await _yard(c)
        await _place(c, day, sites[0], "crew", crew)
        for loc in (*sites, yard):
            await _place(c, day, loc, "worker", worker)

    async def read(user, role):
        async with _as(db, user, role) as c:
            for url in ("plan/pdf", "plan/week/pdf"):
                assert (await c.get(f"{B}/{url}", params={"day": day})).status_code == 200
            week = (await c.get(f"{B}/week", params={"start": monday.isoformat()})).json()
            checked = (await c.get(f"{B}/validate", params={"day": day})).json()
            board = (await c.get(f"{B}/board", params={"day": day})).json()
        lines = {k: {ln["location"] for p in v for ln in p["lines"]} for k, v in seen.items()}
        count = next(d["conflict_count"] for d in week["days"] if d["day"] == day)
        return lines, count, checked, board

    for role in ("viewer", "manager"):
        lines, count, checked, board = await read(stranger, role)
        assert lines == {"daily": {"Yard"}, "weekly": {"Yard"}}
        assert "Fritz" not in str(seen)
        assert count == 0 and board["conflicts"] == []
        assert checked["status"] == "passed" and checked["results"] == []
        # The visible card still says it is booked twice, without saying where.
        assert [p["conflict_kinds"] for p in board["placements"]] == [["double_booked"]]

    lines, count, checked, board = await read(owner, "viewer")
    assert lines == {k: {"Site A", "Site B", "Yard"} for k in ("daily", "weekly")}
    assert count == len(board["conflicts"]) >= 1 and checked["status"] == "errors"

    async with _as(db, stranger, "editor") as c:
        shared = (await c.post(f"{B}/plan/share", params={"day": day})).json()
        assert shared["without_user"] == [] and shared["notified"] == 0
    async with _as(db, owner, "editor") as c:
        shared = (await c.post(f"{B}/plan/share", params={"day": day})).json()
        assert shared["without_user"] == ["Fritz Foreman"]


async def test_a_move_cannot_be_booked_for_a_card_on_a_foreign_column(db):
    owner, stranger = await make_user(db, "manager"), await make_user(db, "manager")
    project = await make_project(db, owner, PACKS[0])
    worker, day = await _person(db, "Anna Mason"), _today().isoformat()
    async with _as(db, owner) as c:
        site, yard = await _site(c, project), await _yard(c)
        await _place(c, day, site, "worker", worker)
    async with _as(db, stranger, "editor") as c:
        assert (await _book(c, worker, yard, day)).status_code == 404
        assert (await c.post(f"{B}/moves/apply")).status_code == 200
    async with _as(db, owner, "editor") as c:
        assert await _columns_of(c, day) == {site}
        assert (await _book(c, worker, yard, day)).status_code == 201
        assert await _columns_of(c, day) == {yard}


async def test_a_due_move_only_clears_columns_its_booker_can_open(db):
    """The card reaches the project after the booking; whoever opens the board first applies the move."""
    owner, stranger = await make_user(db, "manager"), await make_user(db, "manager")
    project = await make_project(db, owner, PACKS[1])
    worker, day = await _person(db, "Anna Mason"), _today().isoformat()
    async with _as(db, owner) as c:
        site, yard = await _site(c, project), await _yard(c)
    async with _as(db, stranger, "editor") as c:
        assert (await _book(c, worker, yard, day)).status_code == 201
    async with _as(db, owner) as c:
        await _place(c, day, site, "worker", worker)
        assert await _columns_of(c, day) == {site, yard}
        # The project's own dispatcher can still move the card off it.
        assert (await _book(c, worker, yard, day)).status_code == 201
        assert await _columns_of(c, day) == {yard}


async def test_columns_past_the_five_hundredth_follow_project_access_too(db):
    owner, stranger = await make_user(db, "manager"), await make_user(db, "manager")
    project = await make_project(db, owner, PACKS[0])
    worker, today = await _person(db, "Anna Mason"), _today()
    day, later = today.isoformat(), (today + timedelta(days=2)).isoformat()
    async with _as(db, owner) as c:
        before = (await c.get(f"{B}/locations")).json()["total"]
        db.add_all([DispatchLocation(name=f"D{i:03}", kind="yard", sort_order=0, is_active=True) for i in range(500)])
        last = DispatchLocation(name="Site", kind="project", project_id=project.id, sort_order=9999, is_active=True)
        db.add(last)
        await db.flush()
        site = str(last.id)
        await _place(c, day, site, "worker", worker)
        await _place(c, later, site, "worker", worker)
        assert (await c.get(f"{B}/locations")).json()["total"] == before + 501
    async with _as(db, stranger) as c:
        assert (await c.get(f"{B}/plan", params={"day": day})).json()["plans"] == []
        assert (await c.get(f"{B}/locations")).json()["total"] == before + 500
        copied = await c.post(f"{B}/copy-day", json={"from_day": day, "to_day": later, "replace": True})
        assert copied.json()["copied"] == 0
    async with _as(db, owner) as c:
        assert await _columns_of(c, later) == {site}
        copied = await c.post(f"{B}/copy-day", json={"from_day": day, "to_day": later, "replace": True})
        assert copied.json()["copied"] == 1
        assert site in {x["id"] for x in (await c.get(f"{B}/board", params={"day": day})).json()["locations"]}


async def test_pages_stay_full_when_some_rows_are_left_out(db):
    owner, stranger = await make_user(db, "manager"), await make_user(db, "manager")
    project = await make_project(db, owner, PACKS[0])
    worker, later = await _person(db, "Anna Mason"), (_today() + timedelta(days=3)).isoformat()
    async with _as(db, owner) as c:
        site, yard = await _site(c, project, "A first"), await _yard(c)
        for loc in (site, yard):
            assert (await _book(c, worker, loc, later)).status_code == 201
    async with _as(db, stranger) as c:
        moves = (await c.get(f"{B}/moves", params={"limit": 1})).json()
        assert moves["total"] == 1 and [m["to_location_id"] for m in moves["items"]] == [yard]
        cols = (await c.get(f"{B}/locations", params={"limit": 1})).json()
        assert cols["total"] == 1 and [x["id"] for x in cols["items"]] == [yard]
    async with _as(db, owner) as c:
        assert (await c.get(f"{B}/moves")).json()["total"] == 2
