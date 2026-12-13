"""Direct tests for the shared relationship writer (cycle, update vs create, lock, restore)."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select

from app.modules.schedule.models import Activity, Schedule, ScheduleRelationship
from app.modules.schedule.relationship_write import remove_relationship, upsert_relationship, would_cycle
from tests._pg import transactional_session


class _Repo:
    def __init__(self):
        self.updates = []

    async def update_fields(self, succ, **kw):
        self.updates.append((succ, kw))


class _Service:
    def __init__(self):
        self.activity_repo = _Repo()

    async def _derive_dependencies_json(self, succ):
        return [{"activity_id": "x"}]


class _Spy:
    """Session proxy recording every executed statement."""

    def __init__(self, s):
        self._s = s
        self.sql: list[str] = []

    async def execute(self, stmt, *a, **kw):
        self.sql.append(str(stmt))
        return await self._s.execute(stmt, *a, **kw)

    def __getattr__(self, name):
        return getattr(self._s, name)


@pytest_asyncio.fixture
async def env():
    async with transactional_session(disable_fks=True) as s:
        sid = uuid.uuid4()
        s.add(Schedule(id=sid, project_id=uuid.uuid4(), name="w", start_date="2027-01-01"))
        ids = [uuid.uuid4() for _ in range(3)]
        for i, aid in enumerate(ids):
            s.add(Activity(id=aid, schedule_id=sid, name=f"a{i}", start_date="2027-01-01", end_date="2027-01-02"))
        await s.commit()
        yield s, sid, ids


@pytest.mark.asyncio
async def test_create_then_update_keeps_one_edge_and_reports_previous(env):
    s, sid, (a, b, _c) = env
    svc = _Service()
    r1 = await upsert_relationship(s, svc, sid, a, b, "SS", 2)
    assert r1.previous is None and r1.snapshot["relationship_type"] == "SS" and r1.snapshot["lag_days"] == 2
    r2 = await upsert_relationship(s, svc, sid, a, b, "FF", -3)
    assert r2.previous == ("SS", 2)
    rows = (await s.execute(select(ScheduleRelationship))).scalars().all()
    assert len(rows) == 1 and (rows[0].relationship_type, rows[0].lag_days) == ("FF", -3)
    assert [u[0] for u in svc.activity_repo.updates] == [b, b]


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "lag"), [("FF", 0), ("SF", 4), ("FS", -2)])
async def test_restore_of_previous_type_and_lag_round_trips(env, kind, lag):
    s, sid, (a, b, _c) = env
    svc = _Service()
    await upsert_relationship(s, svc, sid, a, b, kind, lag)
    await upsert_relationship(s, svc, sid, a, b, "FS", 0)
    prev = (await upsert_relationship(s, svc, sid, a, b, kind, lag)).previous
    assert prev == ("FS", 0)
    row = (await s.execute(select(ScheduleRelationship))).scalar_one()
    assert (row.relationship_type, row.lag_days) == (kind, lag)


@pytest.mark.asyncio
async def test_rejects_self_cycle_and_foreign_activity(env):
    s, sid, (a, b, c) = env
    svc = _Service()
    await upsert_relationship(s, svc, sid, a, b, "FS", 0)
    await upsert_relationship(s, svc, sid, b, c, "FS", 0)
    assert await would_cycle(s, sid, c, a)
    for pred, succ, status, code in [
        (a, a, 400, "schedule_dependency_self"),
        (c, a, 400, "schedule_dependency_cycle"),
        (a, uuid.uuid4(), 404, "schedule_activity_not_in_schedule"),
    ]:
        with pytest.raises(HTTPException) as e:
            await upsert_relationship(s, svc, sid, pred, succ, "FS", 0)
        assert e.value.status_code == status and e.value.detail["error"] == code


@pytest.mark.asyncio
async def test_write_locks_the_schedule_row_before_checking_for_a_cycle(env):
    s, sid, (a, b, _c) = env
    spy = _Spy(s)
    await upsert_relationship(spy, _Service(), sid, a, b, "FS", 0)
    lock = next(i for i, q in enumerate(spy.sql) if "FOR UPDATE" in q)
    cycle_read = next(i for i, q in enumerate(spy.sql) if "schedule_relationship" in q.lower() and "SELECT" in q)
    assert lock < cycle_read


@pytest.mark.asyncio
async def test_remove_reports_whether_an_edge_existed(env):
    s, sid, (a, b, _c) = env
    svc = _Service()
    assert await remove_relationship(s, svc, sid, a, b) is False
    await upsert_relationship(s, svc, sid, a, b, "FS", 0)
    assert await remove_relationship(s, svc, sid, a, b) is True
