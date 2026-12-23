# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""Levelling on real rows: preview writes nothing, apply and undo, stale refusal, permissions."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.projects.models import Project
from app.modules.resources.levelling_service import LevellingError, LevellingParams, LevellingService
from app.modules.resources.models import Assignment, Resource
from app.modules.resources.router import router as resources_router
from app.modules.schedule.models import Activity, Schedule, ScheduleRelationship
from app.modules.users.models import User
from tests._pg import transactional_session

PARAMS = LevellingParams(date(2027, 1, 4), date(2027, 2, 1))


def _dt(day: int) -> datetime:
    return datetime(2027, 1, day, tzinfo=UTC)


@pytest_asyncio.fixture
async def session() -> AsyncIterator[AsyncSession]:
    async with transactional_session() as s:
        yield s


async def _world(session: AsyncSession) -> dict:
    """R (100%, Mon-Fri) is needed full time by A1 (priority 1) and A2 (priority 3) on 4-8 Jan 2027.

    A3 follows A2 finish-to-start and has no bookings.
    """
    owner = User(email=f"lv{uuid.uuid4().hex[:8]}@test.com", hashed_password="x")
    session.add(owner)
    await session.flush()
    project = Project(name="Levelling", owner_id=owner.id)
    session.add(project)
    await session.flush()
    sched = Schedule(project_id=project.id, name="Main")
    session.add(sched)
    await session.flush()
    acts = {}
    for key, s, e in (("A1", 4, 8), ("A2", 4, 8), ("A3", 11, 12)):
        a = Activity(schedule_id=sched.id, name=key, start_date=f"2027-01-{s:02d}", end_date=f"2027-01-{e:02d}")
        session.add(a)
        acts[key] = a
    await session.flush()
    session.add(ScheduleRelationship(schedule_id=sched.id, predecessor_id=acts["A2"].id, successor_id=acts["A3"].id))
    res = Resource(code=f"R-{uuid.uuid4().hex[:6]}", name="Estimator", resource_type="person", capacity_percent=100)
    session.add(res)
    await session.flush()
    asg = {}
    for key, prio in (("A1", 1), ("A2", 3)):
        a = Assignment(
            resource_id=res.id,
            project_id=project.id,
            activity_id=acts[key].id,
            start_at=_dt(4),
            end_at=_dt(9),
            allocation_percent=100,
            status="confirmed",
            priority=prio,
        )
        session.add(a)
        asg[key] = a
    await session.flush()
    return {"owner": owner, "project": project, "acts": acts, "asg": asg, "res": res}


@pytest.mark.asyncio
async def test_preview_levels_the_plan_and_writes_nothing(session: AsyncSession) -> None:
    w = await _world(session)
    data = await LevellingService(session).preview(PARAMS)
    moves = {m["label"]: m for m in data["moves"]}
    assert (moves["A2"]["new_start"], moves["A2"]["new_end"], moves["A2"]["delay_days"]) == (
        "2027-01-11",
        "2027-01-15",
        7,
    )
    assert moves["A2"]["reason"] == "capacity"
    # A2 now ends Friday 15, so A3 starts Monday 18 and keeps its two working days.
    assert (moves["A3"]["new_start"], moves["A3"]["new_end"], moves["A3"]["reason"]) == (
        "2027-01-18",
        "2027-01-19",
        "predecessor",
    )
    assert "A1" not in moves
    row = data["resources"][0]
    assert (row["overload_days_before"], row["overload_days_after"]) == (5, 0)
    assert data["affected_project_ids"] == [str(w["project"].id)]
    assert w["acts"]["A2"].start_date == "2027-01-04"


@pytest.mark.asyncio
async def test_apply_writes_dates_and_undo_restores_them(session: AsyncSession) -> None:
    w = await _world(session)
    svc = LevellingService(session)
    sc = await svc.create_scenario(PARAMS, "Week shift", str(w["owner"].id))
    applied = await svc.apply(sc.id, str(w["owner"].id))
    assert applied.status == "applied" and applied.applied_by == str(w["owner"].id) and applied.applied_at
    assert (w["acts"]["A2"].start_date, w["acts"]["A2"].end_date) == ("2027-01-11", "2027-01-15")
    assert (w["acts"]["A3"].start_date, w["acts"]["A3"].end_date) == ("2027-01-18", "2027-01-19")
    assert (w["asg"]["A2"].start_at, w["asg"]["A2"].end_at) == (_dt(11), _dt(16))
    assert w["asg"]["A1"].start_at == _dt(4)
    assert len(applied.changes["activities"]) == 2 and len(applied.changes["assignments"]) == 1

    with pytest.raises(LevellingError) as again:
        await svc.apply(sc.id, None)
    assert again.value.code == "applied"

    undone = await svc.undo(sc.id, str(w["owner"].id))
    assert undone.status == "undone" and undone.undone_at
    assert (w["acts"]["A2"].start_date, w["acts"]["A3"].start_date) == ("2027-01-04", "2027-01-11")
    assert (w["asg"]["A2"].start_at, w["asg"]["A2"].end_at) == (_dt(4), _dt(9))


@pytest.mark.asyncio
async def test_scenario_list_leaves_the_saved_previews_in_the_database(session: AsyncSession) -> None:
    await _world(session)
    svc = LevellingService(session)
    sc = await svc.create_scenario(PARAMS, "Listed", None)
    session.expunge_all()
    rows, total = await svc.list_scenarios()
    assert total >= 1
    row = next(r for r in rows if r.id == sc.id)
    assert {"result", "changes"} <= sa_inspect(row).unloaded


@pytest.mark.asyncio
async def test_saved_scenario_is_refused_when_the_plan_changed(session: AsyncSession) -> None:
    w = await _world(session)
    svc = LevellingService(session)
    sc = await svc.create_scenario(PARAMS, "What if", None)
    assert await svc.is_stale(sc) is False
    w["asg"]["A1"].allocation_percent = 60
    await session.flush()
    assert await svc.is_stale(sc) is True
    with pytest.raises(LevellingError) as exc:
        await svc.apply(sc.id, None)
    assert exc.value.code == "stale"
    assert w["acts"]["A2"].start_date == "2027-01-04"


@pytest.mark.asyncio
async def test_undo_refuses_to_overwrite_a_later_edit(session: AsyncSession) -> None:
    w = await _world(session)
    svc = LevellingService(session)
    sc = await svc.create_scenario(PARAMS, "x", None)
    await svc.apply(sc.id, None)
    w["acts"]["A3"].start_date = "2027-01-25"
    await session.flush()
    with pytest.raises(LevellingError) as exc:
        await svc.undo(sc.id, None)
    assert exc.value.code == "changed_since_apply"
    assert w["acts"]["A2"].start_date == "2027-01-11"


def _app(session: AsyncSession, user_id: uuid.UUID, role: str, perms: list[str]) -> FastAPI:
    app = FastAPI()
    app.include_router(resources_router, prefix="/v1/resources")

    async def _sess() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_session] = _sess
    app.dependency_overrides[get_current_user_id] = lambda: str(user_id)
    app.dependency_overrides[get_current_user_payload] = lambda: {
        "sub": str(user_id),
        "role": role,
        "permissions": perms,
    }
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t")


BODY = {"start": "2027-01-04", "end": "2027-02-01", "max_delay_days": 90}
EDITOR = ["resources.read", "resources.update", "schedule.update"]


@pytest.mark.asyncio
async def test_api_viewer_previews_but_cannot_apply(session: AsyncSession) -> None:
    w = await _world(session)
    owner = w["owner"].id
    async with _client(_app(session, owner, "editor", EDITOR)) as c:
        r = await c.post("/v1/resources/portfolio/leveling/scenarios", json={**BODY, "name": "Plan B"})
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        assert r.json()["can_apply"] is True
    async with _client(_app(session, owner, "viewer", ["resources.read"])) as c:
        r = await c.post("/v1/resources/portfolio/leveling/preview", json=BODY)
        assert r.status_code == 200, r.text
        assert r.json()["can_apply"] is False
        assert r.json()["summary"]["moved_tasks"] == 2
        assert (await c.post(f"/v1/resources/portfolio/leveling/scenarios/{sid}/apply")).status_code == 403
        assert (
            await c.post("/v1/resources/portfolio/leveling/scenarios", json={**BODY, "name": "x"})
        ).status_code == 403


@pytest.mark.asyncio
async def test_api_editor_outside_the_project_is_refused_and_owner_applies(session: AsyncSession) -> None:
    w = await _world(session)
    stranger = User(email=f"st{uuid.uuid4().hex[:8]}@test.com", hashed_password="x")
    session.add(stranger)
    await session.flush()
    async with _client(_app(session, w["owner"].id, "editor", EDITOR)) as c:
        sid = (await c.post("/v1/resources/portfolio/leveling/scenarios", json={**BODY, "name": "Plan"})).json()["id"]
    async with _client(_app(session, stranger.id, "editor", EDITOR)) as c:
        r = await c.post(f"/v1/resources/portfolio/leveling/scenarios/{sid}/apply")
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "forbidden"
    async with _client(_app(session, w["owner"].id, "editor", EDITOR)) as c:
        r = await c.post(f"/v1/resources/portfolio/leveling/scenarios/{sid}/apply")
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "applied" and r.json()["changed_rows"] == 3
        r = await c.post(f"/v1/resources/portfolio/leveling/scenarios/{sid}/apply")
        assert r.status_code == 409
        r = await c.post(f"/v1/resources/portfolio/leveling/scenarios/{sid}/undo")
        assert r.status_code == 200 and r.json()["status"] == "undone"
        listed = await c.get("/v1/resources/portfolio/leveling/scenarios")
        assert [s["name"] for s in listed.json()["items"]] == ["Plan"]
        assert listed.json()["total"] == 1


@pytest.mark.asyncio
async def test_api_stale_scenario_answers_409(session: AsyncSession) -> None:
    w = await _world(session)
    async with _client(_app(session, w["owner"].id, "editor", EDITOR)) as c:
        sid = (await c.post("/v1/resources/portfolio/leveling/scenarios", json={**BODY, "name": "Old"})).json()["id"]
        w["asg"]["A1"].priority = 5
        await session.flush()
        got = await c.get(f"/v1/resources/portfolio/leveling/scenarios/{sid}")
        assert got.json()["stale"] is True and got.json()["can_apply"] is False
        r = await c.post(f"/v1/resources/portfolio/leveling/scenarios/{sid}/apply")
        assert r.status_code == 409 and r.json()["detail"]["code"] == "stale"


async def _two_sites(session: AsyncSession) -> dict:
    """One tower crane (100%, Mon-Fri) wanted full time on 4-8 Jan 2027 by a lift on each of two sites."""
    owner = User(email=f"lp{uuid.uuid4().hex[:8]}@test.com", hashed_password="x")
    session.add(owner)
    await session.flush()
    crane = Resource(
        code=f"TC-{uuid.uuid4().hex[:6]}", name="Tower crane", resource_type="equipment", capacity_percent=100
    )
    session.add(crane)
    await session.flush()
    out: dict = {"owner": owner}
    for name in ("Harbour Offices", "School Annex"):
        project = Project(name=name, owner_id=owner.id)
        session.add(project)
        await session.flush()
        sched = Schedule(project_id=project.id, name="Main")
        session.add(sched)
        await session.flush()
        act = Activity(schedule_id=sched.id, name=f"Lift {name}", start_date="2027-01-04", end_date="2027-01-08")
        session.add(act)
        await session.flush()
        session.add(
            Assignment(
                resource_id=crane.id,
                project_id=project.id,
                activity_id=act.id,
                start_at=_dt(4),
                end_at=_dt(9),
                allocation_percent=100,
                status="confirmed",
                priority=3,
            )
        )
        out[name] = (project, act)
    await session.flush()
    return out


@pytest.mark.asyncio
async def test_project_priority_decides_who_keeps_the_crane(session: AsyncSession) -> None:
    w = await _two_sites(session)
    harbour, school = w["Harbour Offices"][0], w["School Annex"][0]
    svc = LevellingService(session)
    for first, second in ((harbour, school), (school, harbour)):
        params = LevellingParams(PARAMS.start, PARAMS.end, project_priority=(first.id, second.id))
        data = await svc.preview(params)
        assert [(p["name"], p["rank"]) for p in data["projects"]] == [(first.name, 0), (second.name, 1)]
        assert [(m["project_name"], m["new_start"], m["delay_days"]) for m in data["moves"]] == [
            (second.name, "2027-01-11", 7)
        ]
        assert data["params"]["project_priority"] == [str(first.id), str(second.id)]

    unranked = await svc.preview(PARAMS)
    assert "project_priority" not in unranked["params"]
    assert {p["rank"] for p in unranked["projects"]} == {None}
    assert unranked["summary"]["moved_tasks"] == 1


@pytest.mark.asyncio
async def test_saved_scenario_keeps_the_project_order_through_apply(session: AsyncSession) -> None:
    w = await _two_sites(session)
    (harbour, harbour_act), (school, school_act) = w["Harbour Offices"], w["School Annex"]
    owner = w["owner"].id
    async with _client(_app(session, owner, "editor", EDITOR)) as c:
        body = {**BODY, "name": "School first", "project_priority": [str(school.id), str(harbour.id)]}
        r = await c.post("/v1/resources/portfolio/leveling/scenarios", json=body)
        assert r.status_code == 201, r.text
        assert r.json()["stale"] is False
        r = await c.post(f"/v1/resources/portfolio/leveling/scenarios/{r.json()['id']}/apply")
        assert r.status_code == 200, r.text
        dup = {**BODY, "project_priority": [str(school.id), str(school.id)]}
        assert (await c.post("/v1/resources/portfolio/leveling/preview", json=dup)).status_code == 422
    assert (school_act.start_date, school_act.end_date) == ("2027-01-04", "2027-01-08")
    assert (harbour_act.start_date, harbour_act.end_date) == ("2027-01-11", "2027-01-15")


def test_params_without_project_priority_keep_their_old_json() -> None:
    old = {"start": "2027-01-04", "end": "2027-02-01", "project_id": None, "max_delay_days": 90}
    params = LevellingParams.from_json(old)
    assert params.project_priority == () and params.project_rank() is None
    assert params.as_json() == old


@pytest.mark.asyncio
async def test_api_stranger_sees_no_rows_of_a_project_outside_their_reach(session: AsyncSession) -> None:
    w = await _world(session)
    stranger = User(email=f"st{uuid.uuid4().hex[:8]}@test.com", hashed_password="x")
    session.add(stranger)
    await session.flush()
    pinned = {**BODY, "project_id": str(w["project"].id)}
    async with _client(_app(session, w["owner"].id, "editor", EDITOR)) as c:
        wide = (await c.post("/v1/resources/portfolio/leveling/scenarios", json={**BODY, "name": "Wide"})).json()["id"]
        own = (await c.post("/v1/resources/portfolio/leveling/scenarios", json={**pinned, "name": "Own"})).json()["id"]
    async with _client(_app(session, stranger.id, "editor", EDITOR)) as c:
        preview = await c.post("/v1/resources/portfolio/leveling/preview", json=BODY)
        assert preview.status_code == 200, preview.text
        assert preview.json()["moves"] == [] and preview.json()["affected_project_ids"] == []
        assert preview.json().get("projects", []) == []
        assert (await c.post("/v1/resources/portfolio/leveling/preview", json=pinned)).status_code == 404
        listed = (await c.get("/v1/resources/portfolio/leveling/scenarios")).json()
        assert [s["name"] for s in listed["items"]] == ["Wide"] and listed["total"] == 1
        assert (await c.get(f"/v1/resources/portfolio/leveling/scenarios/{own}")).status_code == 404
        detail = await c.get(f"/v1/resources/portfolio/leveling/scenarios/{wide}")
        assert detail.status_code == 200 and detail.json()["preview"]["moves"] == []
        assert (await c.delete(f"/v1/resources/portfolio/leveling/scenarios/{own}")).status_code == 404
        assert (await c.delete(f"/v1/resources/portfolio/leveling/scenarios/{wide}")).status_code == 403
    async with _client(_app(session, w["owner"].id, "editor", EDITOR)) as c:
        detail = await c.get(f"/v1/resources/portfolio/leveling/scenarios/{wide}")
        assert {m["label"] for m in detail.json()["preview"]["moves"]} == {"A2", "A3"}
        assert (await c.delete(f"/v1/resources/portfolio/leveling/scenarios/{own}")).status_code == 204


@pytest.mark.asyncio
async def test_on_hold_project_is_not_moved(session: AsyncSession) -> None:
    w = await _two_sites(session)
    (harbour, _), (school, _) = w["Harbour Offices"], w["School Annex"]
    school.status = "on_hold"
    await session.flush()
    # Ranked first, the live site would push the other one back if it could move.
    params = LevellingParams(PARAMS.start, PARAMS.end, project_priority=(harbour.id, school.id))
    data = await LevellingService(session).preview(params)
    assert [(m["project_name"], m["delay_days"]) for m in data["moves"]] == [(harbour.name, 7)]
    assert [p["name"] for p in data["projects"]] == [harbour.name]


@pytest.mark.asyncio
async def test_api_capacity_masks_projects_out_of_reach(session: AsyncSession) -> None:
    w = await _two_sites(session)
    stranger = User(email=f"st{uuid.uuid4().hex[:8]}@test.com", hashed_password="x")
    session.add(stranger)
    await session.flush()
    harbour = w["Harbour Offices"][0]
    harbour.owner_id = stranger.id
    await session.flush()
    query = "?start=2027-01-04T00:00:00Z&end=2027-01-11T00:00:00Z"
    async with _client(_app(session, stranger.id, "editor", EDITOR)) as c:
        grid = await c.get(f"/v1/resources/portfolio/capacity{query}")
        csv_body = await c.get(f"/v1/resources/portfolio/capacity/export{query}")
        leveling = await c.get(f"/v1/resources/portfolio/leveling{query}")
    assert grid.status_code == csv_body.status_code == leveling.status_code == 200
    (cell,) = grid.json()["resources"][0]["cells"]
    assert cell["allocation_percent"] == 200
    assert sorted((p["project_name"] or "", p["masked"], p["project_id"] or "") for p in cell["projects"]) == [
        ("", True, ""),
        (harbour.name, False, str(harbour.id)),
    ]
    for response in (grid, csv_body, leveling):
        assert "School Annex" not in response.text and str(w["School Annex"][0].id) not in response.text
    assert "Restricted project 100%" in csv_body.text
