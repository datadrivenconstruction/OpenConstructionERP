"""Plan vs actual per activity over HTTP (``GET /api/v2/schedules/{id}/plan-actual``)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import AsyncGenerator

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.schedule.plan_actual import actual_pct, classify, planned_pct
from app.modules.schedule.service_4d import DefaultEacResolver
from tests._pg import isolated_engine
from tests.integration.test_4d_api import PROJECT_ID, TEST_USER_ID, TEST_USER_PAYLOAD, _seed_project


_REAL_RESOLVE = DefaultEacResolver.resolve


@pytest_asyncio.fixture
async def factory():
    async with isolated_engine() as engine:
        yield async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


@pytest_asyncio.fixture
async def client(factory) -> AsyncGenerator[AsyncClient, None]:
    from app.modules.schedule.plan_actual import plan_actual_router

    app = FastAPI()
    app.include_router(plan_actual_router, prefix="/api/v2")

    async def _session() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as session:
            yield session
            await session.commit()

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = lambda: TEST_USER_ID
    app.dependency_overrides[get_current_user_payload] = lambda: dict(TEST_USER_PAYLOAD)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


@pytest.fixture(autouse=True)
def _stub_resolver(monkeypatch: pytest.MonkeyPatch):
    async def _resolve(self, *, rule_id, predicate_json, model_version_id):
        return [f"E-{predicate_json['selector']}"] if predicate_json else []

    from app.modules.schedule.service_4d import DefaultEacResolver

    monkeypatch.setattr(DefaultEacResolver, "resolve", _resolve)


async def _seed(factory) -> uuid.UUID:
    from app.modules.schedule.models import Activity, EacScheduleLink, Schedule, ScheduleProgressEntry

    async with factory() as session:
        await _seed_project(session, PROJECT_ID)
        sched = Schedule(project_id=PROJECT_ID, name="PA")
        session.add(sched)
        await session.flush()

        def act(wbs: str, start: str, end: str, pct: str, **kw) -> Activity:
            return Activity(
                schedule_id=sched.id,
                name=f"A{wbs}",
                wbs_code=wbs,
                start_date=start,
                end_date=end,
                duration_days=10,
                progress_pct=pct,
                **kw,
            )

        late = act("1", "2026-01-01", "2026-01-10", "20", is_critical=True, total_float=0)
        ahead = act("2", "2026-01-01", "2026-01-10", "90", total_float=4)
        future = act("3", "2026-02-01", "2026-02-10", "0", total_float=9)
        session.add_all([late, ahead, future])
        await session.flush()
        session.add_all(
            [
                EacScheduleLink(task_id=late.id, predicate_json={"selector": "late"}, mode="partial_match"),
                EacScheduleLink(task_id=ahead.id, predicate_json={"selector": "ahead"}, mode="partial_match"),
                EacScheduleLink(task_id=late.id, predicate_json={"selector": "x"}, mode="excluded"),
                # History: 20% on Jan 3, 90% on Jan 6 - the later reading must not leak into earlier dates.
                ScheduleProgressEntry(
                    task_id=late.id, recorded_at=datetime(2026, 1, 3, 9, tzinfo=UTC), progress_percent=20
                ),
                ScheduleProgressEntry(
                    task_id=ahead.id, recorded_at=datetime(2026, 1, 3, 9, tzinfo=UTC), progress_percent=50
                ),
                ScheduleProgressEntry(
                    task_id=ahead.id, recorded_at=datetime(2026, 1, 6, 9, tzinfo=UTC), progress_percent=90
                ),
            ]
        )
        await session.commit()
        return sched.id


def _by_wbs(body: dict) -> dict[str, dict]:
    return {a["wbs_code"]: a for a in body["activities"]}


@pytest.mark.asyncio
async def test_plan_actual_reports_variance_critical_and_elements(client: AsyncClient, factory):
    sid = await _seed(factory)
    resp = await client.get(f"/api/v2/schedules/{sid}/plan-actual", params={"as_of_date": "2026-01-06"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["as_of_date"] == "2026-01-06"
    assert body["has_cpm"] is True
    rows = _by_wbs(body)
    # 6 of 10 planned days elapsed.
    assert rows["1"]["planned_pct"] == 60.0
    assert rows["1"]["actual_pct"] == 20.0
    assert rows["1"]["state"] == "late"
    assert rows["1"]["critical"] is True
    assert rows["1"]["element_ids"] == ["E-late"]  # the excluded link is skipped
    assert rows["2"]["actual_pct"] == 90.0
    assert rows["2"]["state"] == "ahead"
    assert rows["2"]["critical"] is False
    assert rows["3"]["state"] == "not_started"
    assert rows["3"]["element_ids"] == []


@pytest.mark.asyncio
async def test_plan_actual_actual_follows_recorded_history(client: AsyncClient, factory):
    sid = await _seed(factory)
    resp = await client.get(f"/api/v2/schedules/{sid}/plan-actual", params={"as_of_date": "2026-01-04"})
    assert _by_wbs(resp.json())["2"]["actual_pct"] == 50.0
    resp = await client.get(f"/api/v2/schedules/{sid}/plan-actual", params={"as_of_date": "2026-01-02"})
    assert _by_wbs(resp.json())["2"]["actual_pct"] == 0.0


@pytest.mark.asyncio
async def test_plan_actual_without_cpm_flags_it(client: AsyncClient, factory):
    from app.modules.schedule.models import Activity, Schedule

    async with factory() as session:
        await _seed_project(session, PROJECT_ID)
        sched = Schedule(project_id=PROJECT_ID, name="NoCPM")
        session.add(sched)
        await session.flush()
        session.add(
            Activity(
                schedule_id=sched.id,
                name="x",
                wbs_code="1",
                start_date="2026-01-01",
                end_date="2026-01-05",
                duration_days=5,
            )
        )
        await session.commit()
        sid = sched.id
    body = (await client.get(f"/api/v2/schedules/{sid}/plan-actual", params={"as_of_date": "2026-01-03"})).json()
    assert body["has_cpm"] is False
    assert body["activities"][0]["critical"] is False


@pytest.mark.asyncio
async def test_plan_actual_hides_foreign_schedule_and_rejects_bad_date(client: AsyncClient, factory):
    assert (await client.get(f"/api/v2/schedules/{uuid.uuid4()}/plan-actual")).status_code == 404
    sid = await _seed(factory)
    assert (await client.get(f"/api/v2/schedules/{sid}/plan-actual", params={"as_of_date": "nope"})).status_code == 422


def test_planned_pct_is_linear_and_clamped():
    s, e = date(2026, 1, 1), date(2026, 1, 10)
    assert planned_pct(s, e, date(2025, 12, 31)) == 0.0
    assert planned_pct(s, e, date(2026, 1, 5)) == 50.0
    assert planned_pct(s, e, date(2026, 1, 10)) == 100.0
    assert planned_pct(None, None, date(2026, 1, 5)) == 0.0


def test_actual_pct_without_entries_respects_actual_dates():
    d = date
    assert actual_pct(100.0, d(2026, 1, 2), d(2026, 1, 8), [], d(2026, 1, 5)) == 0.0
    assert actual_pct(100.0, d(2026, 1, 2), d(2026, 1, 8), [], d(2026, 1, 9)) == 100.0
    assert actual_pct(40.0, None, None, [], d(2026, 1, 5)) == 40.0


def test_classify_tolerance_band():
    assert classify(0, 0) == "not_started"
    assert classify(50, 46) == "on_track"
    assert classify(50, 44) == "late"
    assert classify(50, 55) == "ahead"


@pytest.mark.asyncio
async def test_plan_actual_loads_model_elements_once(client: AsyncClient, factory, monkeypatch: pytest.MonkeyPatch):
    from app.modules.schedule import service_4d

    calls = []

    async def _loader(session, *, model_version_id):
        calls.append(model_version_id)
        return [{"id": "x", "type": "wall"}]

    monkeypatch.setattr(DefaultEacResolver, "resolve", _REAL_RESOLVE)
    monkeypatch.setattr(service_4d, "_default_element_loader", _loader)
    sid = await _seed(factory)
    resp = await client.get(f"/api/v2/schedules/{sid}/plan-actual", params={"as_of_date": "2026-01-06"})
    assert resp.status_code == 200, resp.text
    assert len(calls) <= 1
