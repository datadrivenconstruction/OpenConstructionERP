# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Estimate-this-revision edge cases: bad packages, units, re-runs, re-matches, gate, background job.

Run:
    cd backend
    python -m pytest tests/modules/match_elements/test_design_estimate_flow.py -q
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException

import app.core.job_run  # noqa: F401 - the job table joins the test schema
from app.modules.match_elements.sources.design_adapter import build_source_elements, group_key
from tests.modules.match_elements.test_design_adapter import REV, _layered_rows
from tests.modules.match_elements.test_design_source import (  # noqa: F401 - module fixture
    _create_schema,
    _estimate,
    _fake_match,
    _item,
    _positions,
    _revision,
)

WALL_S = group_key("wall/ext/brick-365", "structure")
SLAB = group_key("slab/rc-200", None)


async def _project(monkeypatch, unit: str = "m2"):
    from app.modules.match_elements import service as svc_mod
    from tests.modules.match_elements.test_custom_position import _seed_project_with_bim

    project_id, _model = await _seed_project_with_bim()
    item_id = await _item(unit)
    monkeypatch.setattr(svc_mod.MatchElementsService, "run_match", _fake_match(item_id))
    return project_id


async def _prepare_error(project_id, rid) -> HTTPException:
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate

    async with async_session_factory() as s:
        with pytest.raises(HTTPException) as exc:
            await design_estimate.prepare(s, project_id, rid, None)
    return exc.value


# ── Package shape (no database) ──


def test_unknown_quantity_keys_are_ignored_not_fatal():
    groups = {
        "schema": "ddc-groups/1",
        "groups": [
            {"type_key": "misc/x", "count": 3, "quantities": {"furlongs": 7, "area_m2": "n/a"}},
            {"label": "no type_key, skipped"},
        ],
    }
    els = build_source_elements(groups, [], REV)
    from app.modules.match_elements.service import _group_quantity_in

    assert len(els) == 1
    assert "area_m2" not in els[0].quantities  # not a number: dropped
    # An unknown quantity key never prices a known unit.
    assert _group_quantity_in(els[0].quantities, "m2") is None


def test_groups_json_with_other_schema_falls_back_to_rows():
    els = build_source_elements({"schema": "something/9", "groups": []}, _layered_rows(), REV)
    assert {e.attributes["type_key"] for e in els} == {"wall/ext/brick-365", "slab/rc-200"}


# ── Package errors: clear 422, never a 500 ──


@pytest.mark.asyncio
async def test_empty_and_malformed_packages_are_a_clear_422(monkeypatch):
    from app.core.storage import get_storage_backend
    from app.database import async_session_factory
    from app.modules.design.models import DesignRevision
    from app.modules.design.revisions import file_key

    project_id = await _project(monkeypatch)

    # Rows without any type_key: nothing to estimate.
    rid = await _revision(project_id, 1, [{"element_key": "a", "id": "a", "area_m2": 1.0}])
    err = await _prepare_error(project_id, rid)
    assert err.status_code == 422 and "design_package_unreadable" in err.detail

    # Garbage instead of parquet, and garbage groups.json.
    rid = await _revision(project_id, 2, _layered_rows())
    async with async_session_factory() as s:
        prefix = (await s.get(DesignRevision, rid)).storage_prefix
    await get_storage_backend().put(file_key(prefix, "elements.parquet"), b"not a parquet file")
    await get_storage_backend().put(file_key(prefix, "groups.json"), b"{broken json")
    err = await _prepare_error(project_id, rid)
    assert err.status_code == 422 and "unreadable" in err.detail

    # No package files at all.
    async with async_session_factory() as s:
        rev = await s.get(DesignRevision, rid)
        rev.storage_prefix = f"{prefix}-gone"
        await s.commit()
    err = await _prepare_error(project_id, rid)
    assert err.status_code == 422


# ── Runs over the same and the next revision ──


@pytest.mark.asyncio
async def test_rerun_on_same_revision_is_idempotent(monkeypatch):
    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    sid, _s, out = await _estimate(project_id, rid)
    first = await _positions(out.boq_id)
    sid2, stats, out2 = await _estimate(project_id, rid)
    again = await _positions(out.boq_id)
    assert sid2 == sid
    assert out2.boq_id == out.boq_id
    assert {k: p.id for k, p in again.items()} == {k: p.id for k, p in first.items()}
    assert {k: p.quantity for k, p in again.items()} == {k: p.quantity for k, p in first.items()}
    assert stats["kept_override"] == 0 and stats["missing"] == 0
    assert all("design_flags" not in p.metadata_ or not p.metadata_["design_flags"] for p in again.values())


@pytest.mark.asyncio
async def test_manual_rematch_and_rate_survive_the_next_revision(monkeypatch):
    from app.database import async_session_factory
    from app.modules.boq.models import Position
    from app.modules.match_elements.models import MatchGroup

    project_id = await _project(monkeypatch)
    rid1 = await _revision(project_id, 1, _layered_rows())
    sid, _s, out = await _estimate(project_id, rid1)
    pos = await _positions(out.boq_id)

    # A person re-matches the wall structure: other work item, other rate.
    async with async_session_factory() as s:
        p = await s.get(Position, pos[WALL_S].id)
        p.description = "Manual: clinker masonry"
        p.unit_rate = "42.00"
        meta = dict(p.metadata_)
        meta["provenance"] = {**meta["provenance"], "cost_item_code": "MANUAL-1", "confirmed_by": "person"}
        p.metadata_ = meta
        await s.commit()

    rid2 = await _revision(project_id, 2, _layered_rows(3.0))
    await _estimate(project_id, rid2)
    pos2 = await _positions(out.boq_id)
    p2 = pos2[WALL_S]
    assert p2.id == pos[WALL_S].id
    assert p2.description == "Manual: clinker masonry"
    assert Decimal(p2.unit_rate) == Decimal("42.00")
    assert Decimal(p2.quantity) == Decimal("60.0000")  # the quantity follows the model
    assert Decimal(p2.total) == Decimal("2520.00")
    assert p2.metadata_["provenance"]["cost_item_code"] == "MANUAL-1"
    assert p2.metadata_["provenance"]["confirmed_by"] == "person"
    assert len([k for k in pos2 if k == WALL_S]) == 1  # no duplicate line

    async with async_session_factory() as s:
        from sqlalchemy import select

        g = (
            await s.execute(select(MatchGroup).where(MatchGroup.session_id == sid, MatchGroup.group_key == WALL_S))
        ).scalar_one()
        assert g.status == "applied"
        assert g.boq_position_id == pos[WALL_S].id


@pytest.mark.asyncio
async def test_unit_the_model_cannot_measure_is_flagged_and_kept(monkeypatch):
    from app.database import async_session_factory
    from app.modules.boq.models import Position

    project_id = await _project(monkeypatch)
    rid1 = await _revision(project_id, 1, _layered_rows())
    _sid, _s, out = await _estimate(project_id, rid1)
    pos = await _positions(out.boq_id)
    async with async_session_factory() as s:
        p = await s.get(Position, pos[SLAB].id)
        p.unit = "furlong"
        await s.commit()
    rid2 = await _revision(project_id, 2, _layered_rows(2.0))
    _sid, stats, _o = await _estimate(project_id, rid2)
    assert stats["unmeasurable"] == 1
    p2 = (await _positions(out.boq_id))[SLAB]
    assert "unit_unmeasurable" in p2.metadata_["design_flags"]
    assert Decimal(p2.quantity) == 0


@pytest.mark.asyncio
async def test_type_back_in_a_later_revision_clears_the_missing_flag(monkeypatch):
    project_id = await _project(monkeypatch)
    rid1 = await _revision(project_id, 1, _layered_rows())
    _sid, _s, out = await _estimate(project_id, rid1)
    await _estimate(project_id, await _revision(project_id, 2, [_layered_rows()[2]]))
    assert "missing_in_revision" in (await _positions(out.boq_id))[WALL_S].metadata_["design_flags"]
    await _estimate(project_id, await _revision(project_id, 3, _layered_rows()))
    back = (await _positions(out.boq_id))[WALL_S]
    assert "missing_in_revision" not in back.metadata_["design_flags"]
    assert Decimal(back.quantity) == Decimal("20.0000")


# ── Gate and background job ──


def _estimate_route():
    from app.modules.match_elements.router import router

    for r in router.routes:
        if getattr(r, "path", "").endswith("/design/revisions/{revision_id}/estimate"):
            return r
    return None


def test_estimate_route_needs_update_permission():
    route = _estimate_route()
    assert route is not None
    perms = {getattr(getattr(d, "dependency", None), "permission", None) for d in route.dependencies}
    assert "match_elements.update" in perms


@pytest.mark.asyncio
async def test_viewer_cannot_start_an_estimate_editor_can():
    from app.core.permissions import Role, permission_registry
    from app.dependencies import RequirePermission
    from app.modules.match_elements.permissions import register_match_elements_permissions

    register_match_elements_permissions()
    assert not permission_registry.role_has_permission(Role.VIEWER, "match_elements.update")
    gate = RequirePermission("match_elements.update")
    with pytest.raises(HTTPException) as refused:
        await gate({"sub": "viewer-1", "role": "viewer", "permissions": ["match_elements.read"]})
    assert refused.value.status_code == 403
    await gate({"sub": "editor-1", "role": "editor", "permissions": ["match_elements.update"]})


@pytest.mark.asyncio
async def test_background_job_runs_to_done_and_progress_reports_it(monkeypatch):
    from app.core import job_runner
    from app.core.job_run import JobRun
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate
    from app.modules.match_elements import router as router_mod
    from app.modules.match_elements.models import MatchSession
    from app.modules.match_elements.service import get_service

    def _no_broker(_id):
        raise job_runner.BrokerUnavailableError("test: no broker")

    # No broker: the runner drives the job in-process, as on a no-Docker install.
    monkeypatch.setattr(job_runner, "_dispatch_to_celery", _no_broker)
    design_estimate.register_handler()
    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    async with async_session_factory() as s:
        sess, _stats = await design_estimate.prepare(s, project_id, rid, None)
        await s.commit()
        job_id = await design_estimate.submit(sess, rid, None, {"threshold": 0.7})
        m = await s.get(MatchSession, sess.id)
        m.metadata_ = {**(m.metadata_ or {}), "auto_estimate_job_id": job_id}
        await s.commit()
        sid = sess.id

    status = None
    for _ in range(120):
        async with async_session_factory() as s:
            status = (await s.get(JobRun, uuid.UUID(job_id))).status
        if status in ("success", "failed"):
            break
        await asyncio.sleep(0.25)
    assert status == "success"
    assert (await get_service().get_auto_estimate_progress(sid))["status"] == "done"

    async with async_session_factory() as s:
        assert "auto_estimate_job_id" not in ((await s.get(MatchSession, sid)).metadata_ or {})

    # Another worker process: in-memory progress is idle, a running job row answers.
    async with async_session_factory() as s:
        running = JobRun(kind=design_estimate.JOB_KIND, status="started", payload_jsonb={})
        s.add(running)
        await s.flush()
        m = await s.get(MatchSession, sid)
        m.metadata_ = {**(m.metadata_ or {}), "auto_estimate_job_id": str(running.id)}
        await s.commit()
        running_id = str(running.id)
    monkeypatch.setattr(get_service(), "_progress", {})
    monkeypatch.setattr(router_mod, "_assert_session_access", _allow)
    async with async_session_factory() as s:
        progress = await router_mod.auto_estimate_progress(sid, s, str(uuid.uuid4()))
    assert progress["status"] == "running" and progress["job_id"] == running_id


async def _allow(*_a, **_k):
    return None


# ── Review fixes: project isolation, stale progress ──


@pytest.mark.asyncio
async def test_a_session_cannot_read_another_projects_revision(monkeypatch):
    from app.database import async_session_factory
    from app.modules.match_elements import schemas
    from app.modules.match_elements.models import MatchSession
    from app.modules.match_elements.service import get_service
    from app.modules.match_elements.sources.design_adapter import DesignPackageMissing, DesignSourceAdapter

    mine = await _project(monkeypatch)
    other = await _project(monkeypatch)
    foreign = await _revision(other, 1, _layered_rows())
    async with async_session_factory() as s:
        with pytest.raises(HTTPException) as refused:
            await get_service().create_session(
                s, schemas.SessionCreate(project_id=mine, source="design", design_revision_id=foreign)
            )
        assert refused.value.status_code == 404
        sess = MatchSession(project_id=mine, source="design", metadata_={"design_revision_id": str(foreign)})
        with pytest.raises(DesignPackageMissing):
            await DesignSourceAdapter(s, sess).iter_elements(project_id=mine)


@pytest.mark.asyncio
async def test_progress_of_a_crashed_submit_is_not_running_forever(monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate
    from app.modules.match_elements import router as router_mod
    from app.modules.match_elements.models import MatchSession
    from app.modules.match_elements.service import get_service

    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    async with async_session_factory() as s:
        sess, _ = await design_estimate.prepare(s, project_id, rid, None)
        design_estimate.mark_pending(sess)
        await s.commit()
        sid = sess.id
    monkeypatch.setattr(get_service(), "_progress", {})
    monkeypatch.setattr(router_mod, "_assert_session_access", _allow)

    async def _status() -> str:
        async with async_session_factory() as s:
            return (await router_mod.auto_estimate_progress(sid, s, str(uuid.uuid4())))["status"]

    assert await _status() == "running"
    async with async_session_factory() as s:
        m = await s.get(MatchSession, sid)
        stale = (datetime.now(UTC) - design_estimate.PENDING_TTL - timedelta(minutes=1)).isoformat()
        m.metadata_ = {**m.metadata_, "auto_estimate_pending_at": stale}
        await s.commit()
    assert await _status() == "idle"


@pytest.mark.asyncio
async def test_a_cancelled_auto_estimate_does_not_stay_running(monkeypatch):
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate, schemas
    from app.modules.match_elements.service import MatchElementsService, get_service

    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    started = asyncio.Event()

    async def _hang(self, *_a, **_k):
        started.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(MatchElementsService, "_run_auto_estimate", _hang)
    async with async_session_factory() as s:
        sess, _ = await design_estimate.prepare(s, project_id, rid, None)
        await s.commit()
        task = asyncio.create_task(get_service().auto_estimate(s, sess.id, schemas.AutoEstimateRequest(), None))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        progress = await get_service().get_auto_estimate_progress(sess.id)
    assert progress["status"] == "error"
    assert str(sess.id) not in get_service()._auto_running


@pytest.mark.asyncio
async def test_second_design_session_in_a_project_is_409(monkeypatch):
    from app.database import async_session_factory
    from app.modules.match_elements import router as router_mod
    from app.modules.match_elements import schemas

    project_id = await _project(monkeypatch)
    monkeypatch.setattr(router_mod, "verify_project_access", _allow)
    spec = schemas.SessionCreate(project_id=project_id, source="design")
    async with async_session_factory() as s:
        await router_mod.create_session(spec, s, str(uuid.uuid4()))
        await s.commit()
    async with async_session_factory() as s:
        with pytest.raises(HTTPException) as exc:
            await router_mod.create_session(spec, s, str(uuid.uuid4()))
    assert exc.value.status_code == 409 and exc.value.detail == "design_session_exists"


async def _session_with_job_id(monkeypatch, job_id):
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate
    from app.modules.match_elements.models import MatchSession

    project_id = await _project(monkeypatch)
    rid = await _revision(project_id, 1, _layered_rows())
    async with async_session_factory() as s:
        sess, _ = await design_estimate.prepare(s, project_id, rid, None)
        await s.commit()
        sid = sess.id
    async with async_session_factory() as s:
        m = await s.get(MatchSession, sid)
        m.metadata_ = {**(m.metadata_ or {}), "auto_estimate_job_id": job_id}
        await s.commit()
    return project_id, rid, sid


@pytest.mark.asyncio
async def test_malformed_job_id_does_not_break_estimate_start(monkeypatch):
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate

    project_id, rid, _sid = await _session_with_job_id(monkeypatch, "not-a-uuid")
    async with async_session_factory() as s:
        sess, _ = await design_estimate.prepare(s, project_id, rid, None)
        assert await design_estimate.running_job_id(s, sess) is None


@pytest.mark.asyncio
async def test_progress_with_malformed_job_id_is_idle_not_500(monkeypatch):
    from app.database import async_session_factory
    from app.modules.match_elements import router as router_mod
    from app.modules.match_elements.service import get_service

    _p, _r, sid = await _session_with_job_id(monkeypatch, "not-a-uuid")
    monkeypatch.setattr(get_service(), "_progress", {})
    monkeypatch.setattr(router_mod, "_assert_session_access", _allow)
    async with async_session_factory() as s:
        progress = await router_mod.auto_estimate_progress(sid, s, str(uuid.uuid4()))
    assert progress["status"] == "idle"
