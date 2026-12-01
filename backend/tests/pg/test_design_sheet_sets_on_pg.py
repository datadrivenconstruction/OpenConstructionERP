# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Expected sheet sets on PostgreSQL: matching against the CDE, event recompute, the issue gate and import."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.design_management import completeness as cp
from app.modules.design_management import service as service_module
from app.modules.design_management.errors import DesignError
from app.modules.design_management.models import DesignDeliverable, DesignDrawing
from app.modules.design_management.service import DesignService
from app.modules.design_management.sheets import EVENT_CHANGED, SheetSetService
from tests._pg import isolated_engine
from tests.pg.design_fixtures import DesignWorld, approved_release, build_design_world, drawing_with_revision


@pytest_asyncio.fixture
async def world():
    from app.modules.design_management import on_startup

    await on_startup()
    async with isolated_engine() as engine:
        yield await build_design_world(async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False))


@pytest.fixture
def published(monkeypatch) -> list[tuple[str, dict]]:
    """Every event the design service publishes, by name and payload."""
    seen: list[tuple[str, dict]] = []
    monkeypatch.setattr(service_module, "publish_after_commit", lambda _s, name, data, **_kw: seen.append((name, data)))
    return seen


async def _package(w: DesignWorld, code: str = "DL-1", **data: object) -> uuid.UUID:
    async with w.factory() as s:
        svc = DesignService(s)
        phase = (await svc.phases(w.project_id))[0]["code"]
        row = await svc.create_deliverable(
            w.project_id,
            {"code": code, "phase_code": phase, "target_suitability": "S2", **data},
            actor_id=w.editor,
        )
        await s.commit()
        return row.id


async def _sequence(w: DesignWorld, drawing_id: uuid.UUID) -> str:
    from app.modules.cde.models import DocumentContainer

    async with w.factory() as s:
        d = await s.get(DesignDrawing, drawing_id)
        return (await s.get(DocumentContainer, d.container_id)).sequence_number


async def _set_gate(w: DesignWorld, mode: str) -> None:
    async with w.factory() as s:
        await DesignService(s).update_setup(w.project_id, {"completeness_gate": mode}, actor_id=w.manager)
        await s.commit()


async def _verdict(w: DesignWorld, did: uuid.UUID) -> cp.Verdict:
    async with w.factory() as s:
        _row, verdict = await SheetSetService(s).package(w.project_id, did)
        await s.commit()
        return verdict


async def test_the_grid_names_missing_wrong_status_and_extra_sheets(world: DesignWorld) -> None:
    did = await _package(world)
    drawings = [
        await drawing_with_revision(world, "ARCH", suit, deliverable_id=str(did)) for suit in ("S2", "S0", "S2")
    ]
    seqs = [cp.seq_key(await _sequence(world, d)) for d, _r in drawings]
    assert seqs == ["1", "2", "3"], seqs
    async with world.factory() as s:
        sheets = SheetSetService(s)
        counts = await sheets.generate(world.project_id, did, {"start": 1, "end": 2}, actor_id=world.editor)
        await sheets.add_sheet(world.project_id, did, {"code": "004", "title": "Roof"}, actor_id=world.editor)
        await s.commit()
    assert counts == {"created": 2, "updated": 0, "removed": 0}
    v = await _verdict(world, did)
    assert (v.state, v.expected, v.present, v.ok) == ("incomplete", 3, 2, 1)
    assert (v.missing, v.wrong_status) == (["004"], ["002"])
    assert len(v.extras) == 1
    assert cp.headline(v.summary()) == "2 of 3, missing 004"
    async with world.factory() as s:
        row = await s.get(DesignDeliverable, did)
        assert (row.completeness_state, row.completeness["missing"]) == ("incomplete", ["004"])
        with pytest.raises(DesignError) as taken:
            await SheetSetService(s).add_sheet(world.project_id, did, {"code": "0004"}, actor_id=world.editor)
    assert taken.value.code == "sheet_code_taken"


async def test_planned_count_gives_a_derived_verdict_and_can_seed_the_list(world: DesignWorld) -> None:
    did = await _package(world, planned_count=3)
    await drawing_with_revision(world, "ARCH", deliverable_id=str(did))
    v = await _verdict(world, did)
    assert (v.state, v.derived, v.expected, v.present) == ("incomplete", True, 3, 1)
    async with world.factory() as s:
        counts = await SheetSetService(s).generate(
            world.project_id, did, {"from_planned_count": True}, actor_id=world.editor
        )
        await s.commit()
    assert counts["created"] == 3
    v = await _verdict(world, did)
    assert (v.derived, v.missing) == (False, ["002", "003"])


async def test_import_applies_a_whole_file_or_nothing(world: DesignWorld) -> None:
    did = await _package(world)
    good = "Sheet;Title;Status;Due\n001;Plan;S2;2027-01-15\n002;Section;;\n003;Detail;;\n"
    async with world.factory() as s:
        sheets = SheetSetService(s)
        first = await sheets.import_table(
            world.project_id, did, cp.read_upload("plan.csv", good.encode()), replace=False, actor_id=world.editor
        )
        await s.commit()
    assert first == {"created": 3, "updated": 0, "removed": 0}
    bad = "code,status\n004,S9\n"
    async with world.factory() as s:
        with pytest.raises(DesignError) as refused:
            await SheetSetService(s).import_table(
                world.project_id, did, cp.read_upload("plan.csv", bad.encode()), replace=True, actor_id=world.editor
            )
    assert refused.value.code == "import_suitability_invalid"
    async with world.factory() as s:
        replaced = await SheetSetService(s).import_table(
            world.project_id,
            did,
            cp.read_upload("plan.csv", b"code,title\n001,Plan rev\n005,New\n"),
            replace=True,
            actor_id=world.editor,
        )
        await s.commit()
        assert replaced == {"created": 1, "updated": 1, "removed": 2}
        rows = await SheetSetService(s).sheets(world.project_id, did)
    assert [(r.code, r.title) for r in rows] == [("001", "Plan rev"), ("005", "New")]


async def test_a_cde_change_outside_design_recomputes_and_announces_the_verdict(
    world: DesignWorld, published: list
) -> None:
    from app.modules.cde.models import DocumentContainer
    from app.modules.design_management.events import COMPLETENESS_TRIGGERS, handle_sheet_change

    assert {"cde.revision.published", "cde.container.promoted"} <= set(COMPLETENESS_TRIGGERS)
    did = await _package(world)
    drawing, _rev = await drawing_with_revision(world, "ARCH", "S0", deliverable_id=str(did))
    async with world.factory() as s:
        await SheetSetService(s).add_sheet(world.project_id, did, {"code": "001"}, actor_id=world.editor)
        await s.commit()
    assert (await _verdict(world, did)).wrong_status == ["001"]
    published.clear()
    # CDE promotes the container on its own; design only hears the event.
    async with world.factory() as s:
        container = await s.get(DocumentContainer, (await s.get(DesignDrawing, drawing)).container_id)
        container.suitability_code, container.cde_state = "S2", "shared"
        await s.commit()
    assert await handle_sheet_change({"project_id": str(world.project_id)}, session_factory=world.factory)
    async with world.factory() as s:
        assert (await s.get(DesignDeliverable, did)).completeness_state == "complete"
    changed = [data for name, data in published if name == EVENT_CHANGED]
    assert len(changed) == 1
    assert (changed[0]["previous_state"], changed[0]["state"]) == ("incomplete", "complete")
    published.clear()
    assert await handle_sheet_change({"project_id": str(world.project_id)}, session_factory=world.factory)
    assert not [n for n, _d in published if n == EVENT_CHANGED], "an unchanged verdict is not announced again"
    assert not await handle_sheet_change({"project_id": str(uuid.uuid4())}, session_factory=world.factory)


async def test_the_release_gate_blocks_or_warns_with_the_missing_sheets(world: DesignWorld, published: list) -> None:
    from tests.pg.test_design_release_on_pg import _rule

    did = await _package(world)
    _d, rev = await drawing_with_revision(world, "ARCH", deliverable_id=str(did))
    async with world.factory() as s:
        await SheetSetService(s).generate(world.project_id, did, {"start": 1, "end": 2}, actor_id=world.editor)
        await s.commit()
    await _set_gate(world, "block")
    async with world.factory() as s:
        svc = DesignService(s)
        rel = await svc.create_release(world.project_id, {"revision_ids": [str(rev)]}, actor_id=world.editor)
        with pytest.raises(DesignError) as blocked:
            await svc.release_transition(world.project_id, rel.id, "ready", actor_id=world.editor)
        gate = await SheetSetService(s).gate(world.project_id, [rev])
    assert (blocked.value.code, blocked.value.status_code) == ("package_incomplete", 422)
    assert blocked.value.violations[0]["missing"] == ["002"]
    assert [p["code"] for p in gate["incomplete"]] == ["DL-1"]

    await _set_gate(world, "warn")
    rel_id = await approved_release(world, [rev])
    await _rule(world, "STRU")
    async with world.factory() as s:
        issued = await DesignService(s).issue_release(world.project_id, rel_id, actor_id=world.manager)
        await s.commit()
    assert issued.status == "issued"
    payload = next(data for name, data in published if name == "design_management.release.issued")
    assert payload["incomplete_packages"] == ["DL-1"]

    await _set_gate(world, "off")
    async with world.factory() as s:
        assert (await SheetSetService(s).gate(world.project_id, [rev]))["incomplete"] == []


async def test_a_transmittal_outside_a_release_meets_the_same_gate(world: DesignWorld) -> None:
    from app.modules.transmittals.service import TransmittalService

    did = await _package(world)
    _d, rev = await drawing_with_revision(world, "ARCH", deliverable_id=str(did))
    async with world.factory() as s:
        await SheetSetService(s).add_sheet(world.project_id, did, {"code": "009"}, actor_id=world.editor)
        await s.commit()

    def transmittal(**meta: object) -> SimpleNamespace:
        return SimpleNamespace(project_id=world.project_id, items=[SimpleNamespace(revision_id=rev)], metadata_=meta)

    await _set_gate(world, "warn")
    async with world.factory() as s:
        warned = await TransmittalService(s)._issue_checks(transmittal())
    assert [(f["code"], f["severity"]) for f in warned] == [("package_incomplete", "warning")]
    await _set_gate(world, "block")
    async with world.factory() as s:
        with pytest.raises(HTTPException) as refused:
            await TransmittalService(s)._issue_checks(transmittal())
        assert await TransmittalService(s)._issue_checks(transmittal(design_release_id="x")) == []
    assert refused.value.status_code == 422 and refused.value.detail["code"] == "package_incomplete"


async def test_the_kpis_count_complete_packages_and_missing_sheets(world: DesignWorld) -> None:
    from app.modules.bi_dashboards import kpis

    async with world.factory() as s:
        empty = await kpis.KPI_FORMULAS["design_packages_complete_pct"](s, project_id=world.project_id)
    assert empty.unavailable_reason == "no_expected_sheet_lists"
    full, short = await _package(world, "DL-1"), await _package(world, "DL-2")
    await drawing_with_revision(world, "ARCH", deliverable_id=str(full))
    async with world.factory() as s:
        sheets = SheetSetService(s)
        await sheets.add_sheet(world.project_id, full, {"code": "001"}, actor_id=world.editor)
        await sheets.generate(world.project_id, short, {"start": 1, "end": 3}, actor_id=world.editor)
        await s.commit()
    async with world.factory() as s:
        pct = await kpis.KPI_FORMULAS["design_packages_complete_pct"](s, project_id=world.project_id)
        missing = await kpis.KPI_FORMULAS["design_missing_sheets"](s, project_id=world.project_id)
        nobody = await kpis.KPI_FORMULAS["design_missing_sheets"](s, allowed_project_ids=set())
    assert (pct.value, pct.breakdown) == (50, {"packages": 2, "complete": 1})
    assert missing.value == 3
    assert nobody.value == 0


async def test_the_daily_sweep_marks_sheets_late_once_their_date_passes(world: DesignWorld) -> None:
    from datetime import UTC, datetime, timedelta

    from app.modules.deadlines import sweeper
    from app.modules.design_management import events

    assert "design_management.late_sheets" in sweeper._SWEEP_HOOKS
    did = await _package(world, "DL-1")
    async with world.factory() as s:
        await SheetSetService(s).add_sheet(
            world.project_id, did, {"code": "001", "due_date": "2099-01-10"}, actor_id=world.editor
        )
        await s.commit()
    async with world.factory() as s:
        assert (await s.get(DesignDeliverable, did)).completeness["late"] == []
    events._LATE_SWEPT_ON.clear()
    later = datetime(2099, 1, 11, 6, tzinfo=UTC)
    async with world.factory() as s:
        await events.refresh_late_sheets(s, later)
        await s.commit()
    async with world.factory() as s:
        assert (await s.get(DesignDeliverable, did)).completeness["late"] == ["001"]
    # Same day again: nothing re-evaluated.
    assert events._LATE_SWEPT_ON["day"] == later.date()
    async with world.factory() as s:
        await events.refresh_late_sheets(s, later + timedelta(hours=1))
