"""4D links survive: model re-upload re-matches by stable id, schedule import offers autolink (through the API)."""

from __future__ import annotations

import uuid
from typing import AsyncGenerator

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from tests._pg import isolated_engine
from tests.integration.test_4d_api import PROJECT_ID, TEST_USER_ID, TEST_USER_PAYLOAD, _seed_project


def _el(stable_id: str, typ: str = "IfcWall", storey: str = "Level 1") -> dict:
    return {"stable_id": stable_id, "element_type": typ, "name": stable_id, "storey": storey, "properties": {}}


@pytest_asyncio.fixture
async def env() -> AsyncGenerator[dict, None]:
    async with isolated_engine() as engine:
        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        from app.modules.bim_hub.models import BIMModel
        from app.modules.bim_hub.router import router as bim_router
        from app.modules.schedule.autolink import autolink_router
        from app.modules.schedule.models import Activity, Schedule

        async with factory() as s:
            await _seed_project(s, PROJECT_ID)
            sched = Schedule(project_id=PROJECT_ID, name="S")
            model = BIMModel(project_id=PROJECT_ID, name="M")
            s.add_all([sched, model])
            await s.flush()
            await s.commit()
            ids = {"schedule": str(sched.id), "model": str(model.id)}

        app = FastAPI()
        app.include_router(bim_router, prefix="/api/v1/bim_hub")
        app.include_router(autolink_router, prefix="/api/v2")

        async def _sess():
            async with factory() as session:
                yield session
                await session.commit()

        app.dependency_overrides[get_session] = _sess
        app.dependency_overrides[get_current_user_id] = lambda: TEST_USER_ID
        app.dependency_overrides[get_current_user_payload] = lambda: {
            **TEST_USER_PAYLOAD,
            "permissions": [*TEST_USER_PAYLOAD["permissions"], "bim.read", "bim.create", "bim.update"],
        }
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield {"client": client, "factory": factory, "Activity": Activity, **ids}


async def _import(env: dict, stable_ids: list[str]) -> dict[str, str]:
    r = await env["client"].post(
        f"/api/v1/bim_hub/models/{env['model']}/elements/",
        json={"elements": [_el(x) for x in stable_ids]},
    )
    assert r.status_code == 201, r.text
    return {it["stable_id"]: it["id"] for it in r.json()["items"]}


@pytest.mark.asyncio
async def test_reupload_rematches_links_by_stable_id_and_reports_lost(env):
    first = await _import(env, ["g-1", "g-2", "g-3"])
    async with env["factory"]() as s:
        act = env["Activity"](
            schedule_id=uuid.UUID(env["schedule"]),
            name="Walls",
            wbs_code="1",
            start_date="2026-01-01",
            end_date="2026-02-01",
            duration_days=31,
            progress_pct="0",
            bim_element_ids=[first["g-1"], first["g-2"], first["g-3"]],
        )
        s.add(act)
        await s.commit()
        act_id = act.id

    second = await _import(env, ["g-3", "g-1", "g-new"])  # g-2 vanished in the new version

    async with env["factory"]() as s:
        act = (await s.execute(select(env["Activity"]).where(env["Activity"].id == act_id))).scalar_one()
        assert sorted(act.bim_element_ids) == sorted([second["g-1"], second["g-3"]])
        assert first["g-1"] not in act.bim_element_ids
    model = (await env["client"].get(f"/api/v1/bim_hub/{env['model']}")).json()
    assert model["metadata"]["link_relink"] == {
        "rematched": 2,
        "lost": 1,
        "lost_activity_ids": [str(act_id)],
        "lost_activity_count": 1,
    }


@pytest.mark.asyncio
async def test_revision_accept_moves_links_to_the_next_model_by_element_key(env):
    from app.modules.bim_hub.models import BIMElement, BIMModel
    from app.modules.bim_hub.service import rematch_links_between_models

    first = await _import(env, ["k-1", "k-2"])
    async with env["factory"]() as s:
        nxt = BIMModel(project_id=PROJECT_ID, name="rev2")
        s.add(nxt)
        await s.flush()
        new_ids = {}
        for k in ("k-2", "k-3"):
            e = BIMElement(model_id=nxt.id, stable_id=k, element_type="IfcWall", properties={})
            s.add(e)
            await s.flush()
            new_ids[k] = str(e.id)
        act = env["Activity"](
            schedule_id=uuid.UUID(env["schedule"]),
            name="W",
            wbs_code="1",
            start_date="2026-01-01",
            end_date="2026-02-01",
            duration_days=31,
            progress_pct="0",
            bim_element_ids=[first["k-1"], first["k-2"]],
        )
        s.add(act)
        await s.flush()
        stats = await rematch_links_between_models(s, uuid.UUID(env["model"]), nxt.id, PROJECT_ID)
        await s.commit()
        assert (stats["rematched"], stats["lost"]) == (1, 1)
        assert stats["lost_activity_ids"] == [str(act.id)]
        nxt_model = await s.get(BIMModel, nxt.id)
        assert nxt_model.metadata_["link_relink"]["lost_activity_ids"] == [str(act.id)]
        assert act.bim_element_ids == [new_ids["k-2"]]
