# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Resource-based estimate from matched groups.

Covers apply_to_boq writing real ``metadata.resources`` the BOQ reads, the
quantity following the matched item's unit, the dimension-mismatch path, the
provenance block, and the one-shot auto-estimate job.

Run:
    cd backend
    python -m pytest tests/modules/match_elements/test_auto_estimate.py -q
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
import pytest_asyncio

import app.modules.bim_hub.models  # noqa: F401
import app.modules.boq.models  # noqa: F401
import app.modules.costs.models  # noqa: F401
import app.modules.match_elements.models  # noqa: F401
import app.modules.projects.models  # noqa: F401
import app.modules.rfq_bidding.models  # noqa: F401
import app.modules.users.models  # noqa: F401
from app.modules.match_elements import schemas
from app.modules.match_elements.service import get_service
from tests.modules.match_elements.test_custom_position import (
    _new_session_with_groups,
    _seed_project_with_bim,
    _wall_group_key,
)


@pytest_asyncio.fixture(scope="module", autouse=True)
async def _create_schema():
    from app.config import get_settings

    get_settings.cache_clear()
    from app.database import Base, engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    await engine.dispose()


_COMPONENTS = [
    {"name": "Mason", "code": "L-1", "type": "labor", "unit": "h", "quantity": 50.0, "unit_rate": 40.0, "cost": 2000.0},
    {
        "name": "Brick",
        "code": "M-1",
        "type": "material",
        "unit": "pcs",
        "quantity": 5000.0,
        "unit_rate": 1.5,
        "cost": 7500.0,
    },
    {
        "name": "Mixer",
        "code": "E-1",
        "type": "machinery",
        "unit": "h",
        "quantity": 5.0,
        "unit_rate": 100.0,
        "cost": 500.0,
    },
]


async def _seed_item(unit: str, rate: str, components: list | None = None) -> uuid.UUID:
    from app.database import async_session_factory
    from app.modules.costs.models import CostItem

    item_id = uuid.uuid4()
    async with async_session_factory() as s:
        s.add(
            CostItem(
                id=item_id,
                code=f"T-{item_id.hex[:8]}",
                description="Brick wall",
                unit=unit,
                rate=rate,
                currency="EUR",
                region="DE",
                components=components if components is not None else _COMPONENTS,
            )
        )
        await s.commit()
    return item_id


async def _confirm(session_id, key, item_id):
    from app.database import async_session_factory

    async with async_session_factory() as s:
        await get_service().confirm(
            s,
            session_id,
            schemas.ConfirmMatchRequest(group_key=key, candidate_id=item_id, method="vector", confidence=0.9),
            confirmed_by=None,
        )
        await s.commit()


async def _setup(unit: str, rate: str):
    from app.database import async_session_factory

    project_id, model_id = await _seed_project_with_bim()
    session_id = await _new_session_with_groups(project_id, model_id)
    async with async_session_factory() as s:
        key = _wall_group_key(await get_service().list_groups(s, session_id))
    item_id = await _seed_item(unit, rate)
    return session_id, key, item_id


async def _apply(session_id, dry_run=False):
    from app.database import async_session_factory

    async with async_session_factory() as s:
        out = await get_service().apply_to_boq(
            s, session_id, schemas.ApplyToBoqRequest(dry_run=dry_run), applied_by=None
        )
        await s.commit()
    return out


async def _positions(boq_id):
    from sqlalchemy import select

    from app.database import async_session_factory
    from app.modules.boq.models import Position

    async with async_session_factory() as s:
        return (await s.execute(select(Position).where(Position.boq_id == boq_id))).scalars().all()


@pytest.mark.asyncio
async def test_apply_writes_resources_the_boq_reads():
    from app.modules.boq.service import _derived_unit_rate_str, _stamp_resource_breakdown

    # Catalogue row priced per 100 m3: norms are per 100 m3 too.
    session_id, key, item_id = await _setup("100 m3", "10000")
    await _confirm(session_id, key, item_id)
    out = await _apply(session_id)
    assert out.positions_created == 1
    (pos,) = await _positions(out.boq_id)

    res = pos.metadata_["resources"]
    by_code = {r["code"]: r for r in res}
    assert {r["type"] for r in res} == {"labor", "material", "machinery"}
    # Norms are per position unit (m3): 50 h / 100 m3 = 0.5 h per m3.
    assert by_code["L-1"]["quantity"] == pytest.approx(0.5)
    assert by_code["M-1"]["quantity"] == pytest.approx(50.0)
    assert all(r["currency"] == "EUR" for r in res)
    # BOQ derives the same unit rate from these rows as the stored one.
    assert Decimal(_derived_unit_rate_str(res, pos.metadata_, pos.quantity, {}, "EUR")) == Decimal(pos.unit_rate)
    assert Decimal(pos.unit_rate) == Decimal("100.0000")
    meta = dict(pos.metadata_)
    _stamp_resource_breakdown(meta)
    assert meta["resource_breakdown"] == pos.metadata_["resource_breakdown"]
    assert pos.metadata_["resource_breakdown"]["labor"]["total"] == pytest.approx(20.0)
    assert pos.metadata_["cost_item_code"].startswith("T-")


@pytest.mark.asyncio
async def test_apply_stamps_provenance():
    session_id, key, item_id = await _setup("m3", "100")
    await _confirm(session_id, key, item_id)
    out = await _apply(session_id)
    (pos,) = await _positions(out.boq_id)
    prov = pos.metadata_["provenance"]
    assert prov["source"] == "bim"
    assert prov["session_id"] == str(session_id)
    assert prov["group_key"] == key
    assert len(prov["element_ids"]) == 3
    assert prov["cost_item_code"].startswith("T-")
    assert prov["confidence"] == "0.9000"
    assert prov["confirmed_by"] == "auto"
    assert "type_key" in prov and "layer_function" in prov


@pytest.mark.asyncio
async def test_quantity_follows_matched_item_unit():
    # Group auto-picks m3 (walls carry volume), the item is priced per m2.
    session_id, key, item_id = await _setup("m2", "30")
    await _confirm(session_id, key, item_id)
    out = await _apply(session_id)
    (pos,) = await _positions(out.boq_id)
    assert pos.unit == "m2"
    assert Decimal(pos.quantity) == Decimal("120.0000")  # 3 walls x 40 m2
    assert Decimal(pos.unit_rate) > 0


@pytest.mark.asyncio
async def test_dimension_mismatch_skips_instead_of_zero_rate():
    from app.database import async_session_factory

    # Item in tonnes, walls carry no mass: no honest quantity exists.
    session_id, key, item_id = await _setup("t", "900")
    await _confirm(session_id, key, item_id)
    preview = await _apply(session_id, dry_run=True)
    assert preview.positions == []
    assert [s.group_key for s in preview.skipped] == [key]
    out = await _apply(session_id)
    assert out.positions_created == 0
    async with async_session_factory() as s:
        detail = await get_service().get_group_detail(s, session_id, key)
    assert detail.status == "suggested"


@pytest.mark.asyncio
async def test_bulk_confirm_prefers_candidate_the_group_can_quantify(monkeypatch):
    from app.database import async_session_factory
    from app.modules.match_elements import service as svc_mod
    from app.modules.match_elements.models import MatchGroup

    session_id, key, good_id = await _setup("m2", "30")
    bad_id = await _seed_item("t", "900")
    async with async_session_factory() as s:
        from sqlalchemy import select

        g = (
            await s.execute(select(MatchGroup).where(MatchGroup.session_id == session_id, MatchGroup.group_key == key))
        ).scalar_one()
        g.status = "suggested"
        g.confidence = "0.9"
        g.methods = {
            "vector": [
                {"id": str(bad_id), "code": "B", "unit": "t", "score": 0.95},
                {"id": str(good_id), "code": "G", "unit": "m2", "score": 0.90},
            ]
        }
        await s.commit()
    monkeypatch.setattr(svc_mod, "_BULK_BATCH_LIMIT", 1)
    async with async_session_factory() as s:
        n = await get_service().bulk_confirm(s, session_id, schemas.BulkConfirmRequest(threshold=0.5), None)
        await s.commit()
    assert n == 1
    async with async_session_factory() as s:
        detail = await get_service().get_group_detail(s, session_id, key)
    assert detail.chosen_candidate_id == good_id


@pytest.mark.asyncio
async def test_auto_estimate_runs_end_to_end(monkeypatch):
    from sqlalchemy import select

    from app.database import async_session_factory
    from app.modules.match_elements import service as svc_mod
    from app.modules.match_elements.models import MatchGroup

    project_id, model_id = await _seed_project_with_bim()
    session_id = await _new_session_with_groups(project_id, model_id)
    item_id = await _seed_item("m3", "100")

    async def fake_run_match(self, db, sid, spec, user_id=None):
        rows = (
            (
                await db.execute(
                    select(MatchGroup).where(MatchGroup.session_id == sid, MatchGroup.group_key.in_(spec.group_keys))
                )
            )
            .scalars()
            .all()
        )
        for r in rows:
            r.status = "suggested"
            r.confidence = "0.9" if "IfcWall" in r.group_key else "0.3"
            r.methods = {"vector": [{"id": str(item_id), "code": "X", "unit": "m3", "score": 0.9}]}
        await db.flush()
        return []

    monkeypatch.setattr(svc_mod.MatchElementsService, "run_match", fake_run_match)
    monkeypatch.setattr(svc_mod, "_BULK_BATCH_LIMIT", 1)
    monkeypatch.setattr(svc_mod, "_APPLY_BATCH_LIMIT", 1)

    async with async_session_factory() as s:
        out = await get_service().auto_estimate(s, session_id, schemas.AutoEstimateRequest(threshold=0.7), user_id=None)
        await s.commit()
    assert out.groups_total >= 1
    assert out.groups_applied == 1
    assert out.positions_created == 1
    assert out.groups_needing_review == out.groups_total - 1
    assert 0 < out.coverage_pct <= 100
    assert out.resource_totals["labor"] > 0
    async with async_session_factory() as s:
        prog = await get_service().get_auto_estimate_progress(session_id)
    assert prog["status"] == "done"
