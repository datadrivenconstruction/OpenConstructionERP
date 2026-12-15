"""Rule-based 4D auto-link: preview counts, apply, idempotence, isolation (through the API)."""

from __future__ import annotations

import uuid
from typing import AsyncGenerator

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.schedule.autolink import _El, match_activity
from tests._pg import isolated_engine
from tests.integration.test_4d_api import PROJECT_ID, TEST_USER_ID, TEST_USER_PAYLOAD, _seed_project


@pytest_asyncio.fixture
async def env() -> AsyncGenerator[dict, None]:
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        from app.modules.bim_hub.models import BIMElement, BIMModel
        from app.modules.schedule.models import Activity, Schedule

        async with factory() as s:
            await _seed_project(s, PROJECT_ID)
            sched = Schedule(project_id=PROJECT_ID, name="S")
            model = BIMModel(project_id=PROJECT_ID, name="M")
            s.add_all([sched, model])
            await s.flush()
            elems = {}
            for key, typ, storey in [
                ("w1", "IfcWall", "Level 1"),
                ("w2", "IfcWall", "Level 2"),
                ("w3", "IfcWall", "Level 2"),
                ("sl", "IfcSlab", "Level 1"),
                ("dr", "IfcDoor", "Level 1"),
            ]:
                e = BIMElement(model_id=model.id, stable_id=key, element_type=typ, storey=storey, properties={})
                s.add(e)
                await s.flush()
                elems[key] = str(e.id)
            acts = {}
            for i, name in enumerate(["Walls L2", "Slab Level 1", "Excavation", "Doors Level 9"]):
                a = Activity(
                    schedule_id=sched.id,
                    name=name,
                    wbs_code=str(i),
                    start_date="2026-01-01",
                    end_date="2026-02-01",
                    duration_days=31,
                    progress_pct="0",
                )
                s.add(a)
                await s.flush()
                acts[name] = str(a.id)
            await s.commit()
            ids = {"schedule": str(sched.id), "model": str(model.id), "acts": acts, "elems": elems}

        app = FastAPI()
        from app.modules.schedule.autolink import autolink_router

        app.include_router(autolink_router, prefix="/api/v2")

        async def _sess():
            async with factory() as session:
                yield session
                await session.commit()

        app.dependency_overrides[get_session] = _sess
        app.dependency_overrides[get_current_user_id] = lambda: TEST_USER_ID
        app.dependency_overrides[get_current_user_payload] = lambda: dict(TEST_USER_PAYLOAD)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield {"client": client, "factory": factory, **ids}


def _by_name(body: dict) -> dict:
    return {a["activity_name"]: a for a in body["activities"]}


@pytest.mark.asyncio
async def test_preview_counts_per_activity_without_writing(env):
    url = f"/api/v2/schedules/{env['schedule']}/autolink/preview"
    r = await env["client"].post(url, json={"model_version_id": env["model"]})
    assert r.status_code == 200, r.text
    body = r.json()
    a = _by_name(body)
    assert (a["Walls L2"]["status"], a["Walls L2"]["matched_count"]) == ("matched", 2)
    assert (a["Slab Level 1"]["status"], a["Slab Level 1"]["matched_count"]) == ("matched", 1)
    assert a["Excavation"]["status"] == "no_rule"
    assert a["Doors Level 9"]["status"] == "no_elements"
    assert body["totals"] == {
        "activities": 4,
        "will_link": 2,
        "already_linked": 0,
        "no_rule": 1,
        "no_elements": 1,
        "elements": 3,
    }
    from sqlalchemy import select

    from app.modules.schedule.models import Activity, EacScheduleLink

    async with env["factory"]() as s:
        assert not (await s.execute(select(EacScheduleLink))).scalars().all()
        assert all(not x.bim_element_ids for x in (await s.execute(select(Activity))).scalars().all())


@pytest.mark.asyncio
async def test_apply_pins_elements_creates_links_and_is_idempotent(env):
    url = f"/api/v2/schedules/{env['schedule']}/autolink"
    r = await env["client"].post(url, json={"model_version_id": env["model"]})
    assert r.status_code == 200, r.text
    assert r.json()["applied"] is True and r.json()["totals"]["will_link"] == 2

    from sqlalchemy import select

    from app.modules.schedule.models import Activity, EacScheduleLink

    async with env["factory"]() as s:
        act = (await s.execute(select(Activity).where(Activity.name == "Walls L2"))).scalar_one()
        assert sorted(act.bim_element_ids) == sorted([env["elems"]["w2"], env["elems"]["w3"]])
        links = (await s.execute(select(EacScheduleLink))).scalars().all()
        assert len(links) == 2
        wall = next(x for x in links if x.task_id == act.id)
        assert wall.predicate_json["selector"]["children"][1] == {"kind": "level", "values": ["Level 2"]}

    again = await env["client"].post(url, json={"model_version_id": env["model"]})
    t = again.json()["totals"]
    assert (t["will_link"], t["already_linked"]) == (0, 2)
    async with env["factory"]() as s:
        assert len((await s.execute(select(EacScheduleLink))).scalars().all()) == 2


@pytest.mark.asyncio
async def test_apply_respects_activity_subset(env):
    url = f"/api/v2/schedules/{env['schedule']}/autolink"
    r = await env["client"].post(
        url, json={"model_version_id": env["model"], "activity_ids": [env["acts"]["Slab Level 1"]]}
    )
    assert [a["activity_name"] for a in r.json()["activities"]] == ["Slab Level 1"]
    from sqlalchemy import select

    from app.modules.schedule.models import Activity

    async with env["factory"]() as s:
        walls = (await s.execute(select(Activity).where(Activity.name == "Walls L2"))).scalar_one()
        assert not walls.bim_element_ids


@pytest.mark.asyncio
async def test_foreign_model_is_404(env):
    from app.modules.bim_hub.models import BIMModel
    from app.modules.projects.models import Project

    async with env["factory"]() as s:
        other = Project(id=uuid.uuid4(), name="other", owner_id=uuid.UUID(TEST_USER_ID))
        s.add(other)
        await s.flush()
        m = BIMModel(project_id=other.id, name="X")
        s.add(m)
        await s.commit()
        foreign = str(m.id)
    r = await env["client"].post(
        f"/api/v2/schedules/{env['schedule']}/autolink/preview", json={"model_version_id": foreign}
    )
    assert r.status_code == 404


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Стены 2 этаж", ("matched", 1)),
        ("Level 1 slabs and walls", ("matched", 2)),
        ("Mobilisation", ("no_rule", 0)),
    ],
)
def test_match_activity_rules(name, expected):
    els = [_El("1", "IfcWall", "Этаж 2"), _El("2", "IfcSlab", "Level 1"), _El("3", "IfcWall", "Level 1")]
    m = match_activity(name, False, els)
    assert (m.status, len(m.element_ids)) == expected


def test_match_activity_scales_to_large_models():
    import time

    from app.modules.schedule.autolink import _Index

    els = [_El(str(i), "IfcWall" if i % 2 else "IfcSlab", f"Level {i % 20}") for i in range(100_000)]
    idx = _Index(els)
    t = time.perf_counter()
    for i in range(2000):
        match_activity(f"Walls level {i % 20}", False, idx)
    assert time.perf_counter() - t < 5
