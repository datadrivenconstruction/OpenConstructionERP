# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project locations and progress by zone against a real PostgreSQL database.

Covers the location tree and its imports (model storeys, takt zones), element mapping, zone progress
aggregation and rollup, element status and writeback, the zone rules and the permission wiring.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from tests._pg import isolated_engine

from app.modules.bim_hub.models import BIMElement, BIMModel, BOQElementLink
from app.modules.boq.models import BOQ, Position
from app.modules.inspections.models import QualityInspection
from app.modules.locations.models import ProjectLocation
from app.modules.locations.presets import level_code, load_presets
from app.modules.locations.schemas import (
    ImportStoreysRequest,
    ImportTaktRequest,
    LocationCreate,
    LocationSettingsUpdate,
    LocationUpdate,
)
from app.modules.locations.service import LocationService, resolve_location
from app.modules.ncr.models import NCR
from app.modules.progress.models import ProgressEntry
from app.modules.progress.repository import ProgressRepository
from app.modules.progress.schemas import ZoneProgressMark
from app.modules.progress.service import ProgressService
from app.modules.progress.zones import ZoneProgressService, status_for
from app.modules.projects.models import Project
from app.modules.schedule_advanced.models import Location as TaktLocation
from app.modules.schedule_advanced.models import MasterSchedule, TaktSchedule
from app.modules.users.models import User


@pytest_asyncio.fixture(scope="module")
async def engine():
    # One database for the module: a fresh schema per test is far too slow on a busy machine.
    async with isolated_engine() as eng:
        yield eng


@pytest_asyncio.fixture
async def ctx(engine):
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        owner = User(email=f"l-{uuid.uuid4().hex[:6]}@example.com", hashed_password="x", role="admin")
        session.add(owner)
        await session.flush()
        project = Project(name="Tower", owner_id=owner.id, currency="EUR", region="DACH")
        other = Project(name="Elsewhere", owner_id=owner.id, currency="EUR", region="DACH")
        session.add_all([project, other])
        await session.flush()
        yield session, project, other
        await session.rollback()


async def _tree(session: AsyncSession, project_id: uuid.UUID) -> dict[str, ProjectLocation]:
    svc = LocationService(session)
    site = await svc.create(LocationCreate(project_id=project_id, kind="site", code="S", name="Site"))
    bld = await svc.create(
        LocationCreate(project_id=project_id, parent_id=site.id, kind="building", code="B1", name="B")
    )
    lvl = await svc.create(
        LocationCreate(
            project_id=project_id, parent_id=bld.id, kind="level", code="L01", name="L1", bim_storey="Level 1"
        )
    )
    za = await svc.create(
        LocationCreate(
            project_id=project_id,
            parent_id=lvl.id,
            kind="zone",
            code="ZA",
            name="Zone A",
            polygon=[[0.1, 0.1], [0.5, 0.1], [0.5, 0.5]],
        )
    )
    zb = await svc.create(
        LocationCreate(project_id=project_id, parent_id=lvl.id, kind="zone", code="ZB", name="Zone B")
    )
    return {"site": site, "bld": bld, "lvl": lvl, "za": za, "zb": zb}


async def _model(session: AsyncSession, project_id: uuid.UUID) -> tuple[BIMModel, list[BIMElement]]:
    model = BIMModel(project_id=project_id, name="Arch")
    session.add(model)
    await session.flush()
    els = [
        BIMElement(model_id=model.id, stable_id=f"E{i}", storey="Level 1" if i < 4 else "Level 2", element_type="Wall")
        for i in range(6)
    ]
    session.add_all(els)
    await session.flush()
    return model, els


async def _position(session: AsyncSession, project_id: uuid.UUID, qty: str = "10") -> Position:
    boq = BOQ(project_id=project_id, name="Main")
    session.add(boq)
    await session.flush()
    pos = Position(
        boq_id=boq.id, ordinal="01.001", description="Walls", unit="m2", quantity=qty, unit_rate="1", total=qty
    )
    session.add(pos)
    await session.flush()
    return pos


# ── Hierarchy, rules, presets ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_tree_paths_and_resolution(ctx):
    session, project, other = ctx
    t = await _tree(session, project.id)
    _locs, paths = await LocationService(session).list_locations(project.id)
    assert paths[t["za"].id] == "S / B1 / L01 / ZA"
    assert (await resolve_location(session, project.id, code="ZB")).id == t["zb"].id
    assert (await resolve_location(session, project.id, text="zone a")).id == t["za"].id
    assert (await resolve_location(session, project.id, storey="level 1")).id == t["lvl"].id
    assert await resolve_location(session, other.id, location_id=t["za"].id) is None


@pytest.mark.asyncio
async def test_hierarchy_order_polygon_and_unique_code_are_enforced(ctx):
    session, project, _other = ctx
    t = await _tree(session, project.id)
    svc = LocationService(session)
    with pytest.raises(HTTPException) as exc:
        await svc.create(
            LocationCreate(project_id=project.id, parent_id=t["za"].id, kind="building", code="BX", name="x")
        )
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException):
        await svc.create(LocationCreate(project_id=project.id, kind="zone", code="ZA", name="dup"))
    with pytest.raises(HTTPException):
        await svc.update(t["zb"].id, LocationUpdate(polygon=[[0.1, 0.1], [2.0, 0.1], [0.5, 0.5]]))
    with pytest.raises(HTTPException) as cyc:
        await svc.update(t["site"].id, LocationUpdate(parent_id=t["za"].id))
    assert cyc.value.status_code == 422


@pytest.mark.asyncio
async def test_delete_is_refused_while_records_point_into_the_subtree(ctx):
    session, project, _other = ctx
    t = await _tree(session, project.id)
    session.add(
        NCR(
            project_id=project.id,
            ncr_number="NCR-1",
            title="Crack",
            description="d",
            ncr_type="workmanship",
            severity="minor",
            location_id=t["za"].id,
        )
    )
    await session.flush()
    with pytest.raises(HTTPException) as exc:
        await LocationService(session).delete(t["lvl"].id)
    assert exc.value.status_code == 409
    assert exc.value.detail["params"] == {"ncr": 1}
    await LocationService(session).delete(t["zb"].id)


def test_presets_cover_the_required_markets_and_code_storeys():
    presets = load_presets()
    assert {"iso19650", "GB", "DE", "FR", "US", "RU", "KZ", "AE", "custom"} <= set(presets)
    assert level_code("Level 3", "iso19650") == "03"
    assert level_code("Basement 2", "GB") == "B2"
    assert level_code("Erdgeschoss", "DE") == "EG"
    assert level_code("1. Obergeschoss", "DE") == "OG1"
    assert level_code("Ground floor", "US") == "L1"
    assert level_code("Atrium deck", "custom") == "ATRIUM-DECK"


# ── Imports and mapping ─────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_import_storeys_creates_levels_once(ctx):
    session, project, _other = ctx
    model, _els = await _model(session, project.id)
    svc = LocationService(session)
    created, existing = await svc.import_bim_storeys(ImportStoreysRequest(project_id=project.id, model_id=model.id))
    assert sorted(c.bim_storey for c in created) == ["Level 1", "Level 2"]
    assert {c.code for c in created} == {"01", "02"}
    again, existing = await svc.import_bim_storeys(ImportStoreysRequest(project_id=project.id, model_id=model.id))
    assert again == [] and existing == 2


@pytest.mark.asyncio
async def test_import_takt_links_back_and_leaves_takt_rows_alone(ctx):
    session, project, other = ctx
    master = MasterSchedule(project_id=project.id, name="Master")
    session.add(master)
    await session.flush()
    takt = TaktSchedule(master_schedule_id=master.id, name="Fit-out")
    session.add(takt)
    await session.flush()
    tls = [TaktLocation(takt_schedule_id=takt.id, sequence_order=i, name=f"Zone {i}") for i in (1, 2)]
    session.add_all(tls)
    await session.flush()
    svc = LocationService(session)
    created, _ = await svc.import_takt(ImportTaktRequest(project_id=project.id, takt_schedule_id=takt.id))
    assert {c.takt_location_id for c in created} == {tl.id for tl in tls}
    assert [c.code for c in sorted(created, key=lambda c: c.code)] == ["Z01", "Z02"]
    again, existing = await svc.import_takt(ImportTaktRequest(project_id=project.id, takt_schedule_id=takt.id))
    assert again == [] and existing == 2
    assert (await session.get(TaktLocation, tls[0].id)).name == "Zone 1"
    with pytest.raises(HTTPException):
        await svc.import_takt(ImportTaktRequest(project_id=other.id, takt_schedule_id=takt.id))


@pytest.mark.asyncio
async def test_element_mapping_prefers_the_deepest_location(ctx):
    session, project, _other = ctx
    t = await _tree(session, project.id)
    _model_row, els = await _model(session, project.id)
    await LocationService(session).update(t["za"].id, LocationUpdate(bim_element_ids=[str(els[0].id)]))
    emap = await LocationService(session).element_location_map(project.id)
    assert emap[str(els[0].id)][0] == t["za"].id
    assert emap[str(els[1].id)] == [t["lvl"].id]
    assert str(els[5].id) not in emap


# ── Zone progress ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_zone_marks_roll_up_to_the_position_and_stay_out_of_project_readers(ctx):
    session, project, _other = ctx
    t = await _tree(session, project.id)
    pos = await _position(session, project.id)
    zones = ZoneProgressService(session)
    await zones.mark(
        ZoneProgressMark(
            project_id=project.id,
            period_label="2026-W40",
            percent_complete=100,
            boq_position_id=pos.id,
            location_ids=[t["za"].id],
            notes="poured",
        ),
        user_id=None,
    )
    await zones.mark(
        ZoneProgressMark(
            project_id=project.id,
            period_label="2026-W40",
            percent_complete=0,
            boq_position_id=pos.id,
            location_ids=[t["zb"].id],
        ),
        user_id=None,
    )
    # Zone-level reading with no position must never become the project's headline.
    await zones.mark(
        ZoneProgressMark(
            project_id=project.id, period_label="2026-W40", percent_complete=80, location_ids=[t["za"].id]
        ),
        user_id=None,
    )
    repo = ProgressRepository(session)
    latest = await repo.get_latest_for_position(project.id, pos.id)
    assert latest.location_id is None and latest.metadata_.get("zone_rollup")
    assert float(latest.percent_complete) == 50.0
    assert await repo.get_latest_project_entry(project.id) is None

    summary = await zones.summary(project.id)
    rows = {r["code"]: r for r in summary["zones"]}
    assert rows["ZB"]["actual_pct"] == 0.0
    assert rows["ZA"]["status"] in {"in_progress", "done"}
    assert rows["L01"]["actual_pct"] is not None  # rolled up from its zones
    assert rows["S"]["has_data"]


@pytest.mark.asyncio
async def test_quantity_rollup_and_plan_vs_actual(ctx):
    session, project, _other = ctx
    t = await _tree(session, project.id)
    pos = await _position(session, project.id, qty="20")
    zones = ZoneProgressService(session)
    for loc, qty in ((t["za"], "10"), (t["zb"], "5")):
        await zones.mark(
            ZoneProgressMark(
                project_id=project.id,
                period_label="2026-05",
                percent_complete=50,
                quantity_done=qty,
                boq_position_id=pos.id,
                location_ids=[loc.id],
            ),
            user_id=None,
        )
    latest = await ProgressRepository(session).get_latest_for_position(project.id, pos.id)
    assert float(latest.percent_complete) == 75.0
    await zones.upsert_plan(project.id, t["za"].id, "2026-04", 30)
    await zones.upsert_plan(project.id, t["za"].id, "2026-05", 90)
    rows = {r["code"]: r for r in (await zones.summary(project.id, period="2026-05"))["zones"]}
    assert rows["ZA"]["planned_pct"] == 90.0 and rows["ZA"]["behind_plan"]
    early = {r["code"]: r for r in (await zones.summary(project.id, period="2026-04"))["zones"]}
    assert early["ZA"]["planned_pct"] == 30.0 and not early["ZA"]["behind_plan"]
    # Zone plan points never enter the project-level S-curve plan.
    assert await ProgressService(session).list_plan(project.id) == []


@pytest.mark.asyncio
async def test_zone_rules_warn_on_regression_and_require_evidence_when_set(ctx):
    session, project, _other = ctx
    t = await _tree(session, project.id)
    zones = ZoneProgressService(session)
    mark = {"project_id": project.id, "period_label": "W1", "location_ids": [t["za"].id], "notes": "ok"}
    await zones.mark(ZoneProgressMark(percent_complete=60, **mark), user_id=None)
    res = await zones.mark(ZoneProgressMark(percent_complete=40, **mark), user_id=None)
    assert any(w.get("rule_id") == "progress.zone_not_backwards" for w in res["validation_warnings"])

    await LocationService(session).update_settings(project.id, LocationSettingsUpdate(require_progress_evidence=True))
    with pytest.raises(HTTPException) as exc:
        await zones.mark(
            ZoneProgressMark(project_id=project.id, period_label="W2", percent_complete=70, location_ids=[t["zb"].id]),
            user_id=None,
        )
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_marking_elements_targets_their_zones_and_linked_positions(ctx):
    session, project, other = ctx
    t = await _tree(session, project.id)
    pos = await _position(session, project.id)
    _m, els = await _model(session, project.id)
    await LocationService(session).update(t["za"].id, LocationUpdate(bim_element_ids=[str(els[0].id)]))
    session.add(BOQElementLink(boq_position_id=pos.id, bim_element_id=els[0].id))
    await session.flush()
    res = await ZoneProgressService(session).mark(
        ZoneProgressMark(
            project_id=project.id,
            period_label="W1",
            percent_complete=40,
            element_ids=[str(els[0].id), str(els[5].id)],
        ),
        user_id=None,
    )
    assert res["unmapped_elements"] == 1
    assert [(e.location_id, e.boq_position_id) for e in res["entries"]] == [(t["za"].id, pos.id)]
    # A location of another project is refused.
    foreign = await LocationService(session).create(
        LocationCreate(project_id=other.id, kind="zone", code="F", name="Foreign")
    )
    with pytest.raises(HTTPException):
        await ZoneProgressService(session).mark(
            ZoneProgressMark(project_id=project.id, period_label="W1", percent_complete=1, location_ids=[foreign.id]),
            user_id=None,
        )


# ── Element status, timeline, writeback ─────────────────────────────────────


@pytest.mark.asyncio
async def test_element_status_timeline_and_writeback(ctx):
    session, project, _other = ctx
    t = await _tree(session, project.id)
    model, els = await _model(session, project.id)
    await LocationService(session).update(t["za"].id, LocationUpdate(bim_element_ids=[str(els[0].id)]))
    zones = ZoneProgressService(session)
    mark = {"project_id": project.id, "period_label": "W1", "notes": "n"}
    await zones.mark(ZoneProgressMark(percent_complete=100, location_ids=[t["za"].id], **mark), user_id=None)
    await zones.mark(ZoneProgressMark(percent_complete=30, location_ids=[t["lvl"].id], **mark), user_id=None)
    session.add(
        QualityInspection(
            project_id=project.id,
            inspection_number="I-1",
            inspection_type="structural",
            title="Slab",
            status="completed",
            result="pass",
            location_id=t["za"].id,
        )
    )
    await session.flush()

    statuses = await zones.element_status(project.id, model.id)
    assert statuses[str(els[0].id)]["status"] == "inspected"
    assert statuses[str(els[1].id)]["status"] == "in_progress"
    assert str(els[5].id) not in statuses
    before = await zones.element_status(project.id, model.id, datetime.now(UTC) - timedelta(days=1))
    assert before[str(els[0].id)]["percent"] is None

    session.add(
        NCR(
            project_id=project.id,
            ncr_number="N-2",
            title="Honeycombing",
            description="d",
            ncr_type="workmanship",
            severity="major",
            location_id=t["lvl"].id,
        )
    )
    await session.flush()
    assert (await zones.element_status(project.id, model.id))[str(els[1].id)]["status"] == "issues"

    result = await zones.writeback(project.id, model.id)
    assert result["written"] == 4
    row = (await session.execute(select(BIMElement).where(BIMElement.id == els[0].id))).scalar_one()
    await session.refresh(row)
    # The open NCR on the level covers every zone on it.
    assert row.metadata_["progress"]["status"] == "issues"
    assert row.metadata_["progress"]["location"] == "ZA"
    assert row.properties == {}

    from app.modules.bim_hub.exporters.elements import build_elements_export

    data, _media = build_elements_export([row], "csv")
    assert b"prop:OE_Progress.Status" in data and b"issues" in data


def test_status_buckets():
    assert status_for(None, issues=False, inspected=False) is None
    assert status_for(0, issues=False, inspected=False) == "not_started"
    assert status_for(50, issues=False, inspected=False) == "in_progress"
    assert status_for(100, issues=False, inspected=False) == "done"
    assert status_for(100, issues=False, inspected=True) == "inspected"
    assert status_for(100, issues=True, inspected=True) == "issues"


@pytest.mark.asyncio
async def test_legacy_located_reading_goes_through_the_zone_path(ctx):
    session, project, _other = ctx
    t = await _tree(session, project.id)
    from app.modules.progress.schemas import ProgressEntryCreate

    entry = await ProgressService(session).record_entry(
        ProgressEntryCreate(project_id=project.id, period_label="W1", percent_complete=20, location_id=t["za"].id)
    )
    assert entry.location_id == t["za"].id
    count = len((await session.execute(select(ProgressEntry))).scalars().all())
    assert count == 1


# ── Permissions ─────────────────────────────────────────────────────────────


def _route_permissions(router) -> dict[tuple[str, str], set[str]]:
    from app.dependencies import RequirePermission

    out: dict[tuple[str, str], set[str]] = {}
    for route in router.routes:
        perms = {
            d.call.permission
            for d in route.dependant.dependencies
            if isinstance(d.call, RequirePermission) and hasattr(d.call, "permission")
        }
        for method in route.methods:
            out[(method, route.path)] = perms
    return out


def test_every_location_and_zone_route_is_permission_gated():
    from app.core.permissions import Role, permission_registry
    from app.modules.locations.permissions import register_locations_permissions
    from app.modules.locations.router import router as loc_router
    from app.modules.progress.permissions import register_progress_permissions
    from app.modules.progress.router import router as progress_router

    register_locations_permissions()
    register_progress_permissions()
    loc = _route_permissions(loc_router)
    assert all(loc.values()), [k for k, v in loc.items() if not v]
    assert loc[("DELETE", "/{location_id}")] == {"locations.delete"}
    assert loc[("PUT", "/settings")] == {"locations.settings"}
    prog = _route_permissions(progress_router)
    assert prog[("POST", "/zones/mark")] == {"progress.zone_mark"}
    assert prog[("POST", "/zones/writeback")] == {"progress.writeback"}
    assert prog[("POST", "/zones/plan")] == {"progress.plan_edit"}
    assert prog[("GET", "/zones/summary")] == {"progress.read"}
    assert permission_registry.get_min_role("locations.read") == Role.VIEWER
    assert permission_registry.get_min_role("locations.create") == Role.EDITOR
    assert permission_registry.get_min_role("progress.zone_mark") == Role.EDITOR
    assert permission_registry.get_min_role("progress.writeback") == Role.MANAGER
