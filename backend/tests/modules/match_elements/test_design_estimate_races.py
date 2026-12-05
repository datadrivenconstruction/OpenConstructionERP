# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Design estimate concurrency: one session per project, no rebuild under a running job, job id lifecycle."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

import app.core.job_run  # noqa: F401 - the job table joins the test schema
from tests.modules.match_elements.test_design_adapter import _layered_rows
from tests.modules.match_elements.test_design_estimate_flow import SLAB, _project
from tests.modules.match_elements.test_design_source import (  # noqa: F401 - module fixture
    _create_schema,
    _estimate,
    _positions,
    _revision,
)


async def _prepare(project_id, rid):
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate

    async with async_session_factory() as s:
        sess, _stats = await design_estimate.prepare(s, project_id, rid, None)
        await s.commit()
        return sess.id


async def _design_sessions(project_id) -> int:
    from app.database import async_session_factory
    from app.modules.match_elements.models import MatchSession

    async with async_session_factory() as s:
        q = select(func.count(MatchSession.id)).where(
            MatchSession.project_id == project_id, MatchSession.source == "design"
        )
        return (await s.execute(q)).scalar_one()


async def _set_job(sid, status: str) -> str:
    from app.core.job_run import JobRun
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate
    from app.modules.match_elements.models import MatchSession

    async with async_session_factory() as s:
        job = JobRun(kind=design_estimate.JOB_KIND, status=status, payload_jsonb={"session_id": str(sid)})
        s.add(job)
        await s.flush()
        m = await s.get(MatchSession, sid)
        m.metadata_ = {**(m.metadata_ or {}), "auto_estimate_job_id": str(job.id)}
        await s.commit()
        return str(job.id)


async def _job_id(sid):
    from app.database import async_session_factory
    from app.modules.match_elements.models import MatchSession

    async with async_session_factory() as s:
        return ((await s.get(MatchSession, sid)).metadata_ or {}).get("auto_estimate_job_id")


@pytest.mark.asyncio
async def test_concurrent_estimates_share_one_design_session(monkeypatch):
    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    a, b = await asyncio.gather(_prepare(project_id, rid), _prepare(project_id, rid))
    assert a == b
    assert await _design_sessions(project_id) == 1


@pytest.mark.asyncio
async def test_a_lost_create_race_follows_the_existing_session(monkeypatch):
    from app.modules.match_elements import design_estimate

    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    first = await _prepare(project_id, rid)
    real = design_estimate.design_session
    calls = {"n": 0}

    async def _blind_once(db, pid):
        calls["n"] += 1
        return None if calls["n"] == 1 else await real(db, pid)

    # The other request committed between our lookup and our insert.
    monkeypatch.setattr(design_estimate, "design_session", _blind_once)
    assert await _prepare(project_id, rid) == first
    assert calls["n"] == 2
    assert await _design_sessions(project_id) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["pending", "started"])
async def test_estimate_while_the_job_runs_is_a_conflict(monkeypatch, status):
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate

    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    sid = await _prepare(project_id, rid)
    await _set_job(sid, status)
    async with async_session_factory() as s:
        with pytest.raises(HTTPException) as exc:
            await design_estimate.prepare(s, project_id, rid, None)
    assert exc.value.status_code == 409
    assert exc.value.detail == "design_estimate_running"


@pytest.mark.asyncio
async def test_finished_job_id_is_cleared_by_the_job_and_by_a_sync_run(monkeypatch):
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate, schemas
    from app.modules.match_elements import router as router_mod

    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    sid = await _prepare(project_id, rid)
    job_id = await _set_job(sid, "started")
    await design_estimate.run_job(sid, None, {"threshold": 0.7}, job_id)
    assert await _job_id(sid) is None

    await _set_job(sid, "success")

    async def _allow(*_a, **_k):
        return None

    monkeypatch.setattr(router_mod, "verify_project_access", _allow)
    spec = schemas.DesignEstimateRequest(project_id=project_id, background=False)
    async with async_session_factory() as s:
        out = await router_mod.estimate_design_revision(rid, spec, s, str(uuid.uuid4()))
        await s.commit()
    assert out.result is not None
    assert await _job_id(sid) is None


@pytest.mark.asyncio
async def test_unmeasurable_unit_drops_to_zero_but_an_override_stays(monkeypatch):
    from app.database import async_session_factory
    from app.modules.boq.models import Position

    project_id = await _project(monkeypatch)
    _sid, _s, out = await _estimate(project_id, await _revision(project_id, 1, _layered_rows()))
    pos = (await _positions(out.boq_id))[SLAB]
    async with async_session_factory() as s:
        p = await s.get(Position, pos.id)
        p.unit = "furlong"
        await s.commit()
    _sid, stats, _o = await _estimate(project_id, await _revision(project_id, 2, _layered_rows(2.0)))
    assert stats["unmeasurable"] == 1
    p2 = (await _positions(out.boq_id))[SLAB]
    assert Decimal(p2.quantity) == 0
    assert "unit_unmeasurable" in p2.metadata_["design_flags"]

    async with async_session_factory() as s:
        p = await s.get(Position, pos.id)
        p.quantity = "7.0000"
        await s.commit()
    _sid, _st, _o = await _estimate(project_id, await _revision(project_id, 3, _layered_rows(3.0)))
    p3 = (await _positions(out.boq_id))[SLAB]
    assert Decimal(p3.quantity) == Decimal("7")
    assert {"unit_unmeasurable", "quantity_override"} <= set(p3.metadata_["design_flags"])


@pytest.mark.asyncio
async def test_second_request_right_after_the_background_commit_is_a_conflict(monkeypatch):
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate, schemas
    from app.modules.match_elements import router as router_mod

    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    seen: dict = {}

    async def _submit(sess, revision_id, user_id, request):
        # Runs after the first request committed its groups, before the job id is written.
        seen["second"] = await _prepare_status(project_id, rid)
        return str(uuid.uuid4())

    async def _allow(*_a, **_k):
        return None

    monkeypatch.setattr(design_estimate, "submit", _submit)
    monkeypatch.setattr(router_mod, "verify_project_access", _allow)
    spec = schemas.DesignEstimateRequest(project_id=project_id, background=True)
    async with async_session_factory() as s:
        out = await router_mod.estimate_design_revision(rid, spec, s, str(uuid.uuid4()))
    assert seen["second"] == (409, "design_estimate_running")
    assert await _job_id(out.session_id) == out.job_id


@pytest.mark.asyncio
async def test_a_failed_submit_leaves_no_placeholder(monkeypatch):
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate, schemas
    from app.modules.match_elements import router as router_mod

    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())

    async def _boom(*_a, **_k):
        raise RuntimeError("queue down")

    async def _allow(*_a, **_k):
        return None

    monkeypatch.setattr(design_estimate, "submit", _boom)
    monkeypatch.setattr(router_mod, "verify_project_access", _allow)
    spec = schemas.DesignEstimateRequest(project_id=project_id, background=True)
    async with async_session_factory() as s:
        with pytest.raises(RuntimeError):
            await router_mod.estimate_design_revision(rid, spec, s, str(uuid.uuid4()))
    sid = await _prepare(project_id, rid)
    assert await _job_id(sid) is None


async def _prepare_status(project_id, rid):
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate

    async with async_session_factory() as s:
        try:
            await design_estimate.prepare(s, project_id, rid, None)
        except HTTPException as exc:
            return exc.status_code, exc.detail
        return 200, None


@pytest.mark.asyncio
async def test_a_dead_job_is_not_estimating_forever(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.core.job_run import JobRun
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate
    from app.modules.match_elements import router as me_router
    from app.modules.match_elements.service import get_service

    async def _allowed(*a, **k):
        return None

    monkeypatch.setattr(me_router, "_assert_session_access", _allowed)
    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    sid = await _prepare(project_id, rid)
    job_id = await _set_job(sid, "started")
    async with async_session_factory() as s:
        live = await me_router.auto_estimate_progress(sid, s, str(uuid.uuid4()))
        assert live["status"] == "running"
        job = await s.get(JobRun, uuid.UUID(job_id))
        job.updated_at = datetime.now(UTC) - design_estimate.JOB_STALE_AFTER - timedelta(minutes=1)
        await s.commit()
    async with async_session_factory() as s:
        dead = await me_router.auto_estimate_progress(sid, s, str(uuid.uuid4()))
        assert dead["status"] == "error" and dead["stage"] == "stale"
        # and a new estimate may start
        await design_estimate.prepare(s, project_id, rid, None)

    # In-process: a run that vanished without writing its outcome.
    svc = get_service()
    svc._write_auto_progress(sid, status="running", stage="match")
    assert (await svc.get_auto_estimate_progress(sid))["status"] == "error"


@pytest.mark.asyncio
async def test_an_estimate_does_not_lock_the_project_for_writes(monkeypatch):
    from sqlalchemy import text, update

    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate
    from app.modules.projects.models import Project

    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    async with async_session_factory() as running:
        await design_estimate.prepare(running, project_id, rid, None)  # transaction still open
        async with async_session_factory() as other:
            if (await other.connection()).dialect.name == "postgresql":
                await other.execute(text("SET LOCAL lock_timeout = '3s'"))
            await other.execute(update(Project).where(Project.id == project_id).values(description="edited"))
            await other.commit()
        await running.commit()


@pytest.mark.asyncio
async def test_a_running_estimate_heartbeats_its_job_row(monkeypatch):
    import asyncio
    from datetime import UTC, datetime, timedelta

    from app.core.job_run import JobRun
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate
    from app.modules.match_elements.service import get_service

    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    sid = await _prepare(project_id, rid)
    job_id = await _set_job(sid, "started")
    old = datetime.now(UTC) - design_estimate.JOB_STALE_AFTER - timedelta(minutes=5)
    async with async_session_factory() as s:
        (await s.get(JobRun, uuid.UUID(job_id))).updated_at = old
        await s.commit()

    async def _slow(*a, **k):
        await asyncio.sleep(0.3)
        raise RuntimeError("stop")

    monkeypatch.setattr(design_estimate, "JOB_HEARTBEAT_EVERY", 0.05)
    monkeypatch.setattr(get_service(), "auto_estimate", _slow)
    with pytest.raises(RuntimeError):
        await design_estimate.run_job(sid, None, {}, job_id)
    async with async_session_factory() as s:
        job = await s.get(JobRun, uuid.UUID(job_id))
        assert not design_estimate.job_is_stale(job)
