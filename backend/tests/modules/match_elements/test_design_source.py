# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Design source adapter: revision package -> match groups -> BOQ, and revision updates.

Run:
    cd backend
    python -m pytest tests/modules/match_elements/test_design_source.py -q
"""

from __future__ import annotations

import io
import json
import uuid
from decimal import Decimal

import pytest
import pytest_asyncio

import app.modules.bim_hub.models  # noqa: F401
import app.modules.boq.models  # noqa: F401
import app.modules.costs.models  # noqa: F401
import app.modules.design.models  # noqa: F401
import app.modules.match_elements.models  # noqa: F401
import app.modules.projects.models  # noqa: F401
import app.modules.rfq_bidding.models  # noqa: F401
import app.modules.users.models  # noqa: F401
from app.modules.match_elements import schemas
from app.modules.match_elements.service import get_service
from app.modules.match_elements.sources.design_adapter import group_key
from tests.modules.match_elements.test_design_adapter import LAYERS, _layered_rows  # noqa: E402

# ── DB path: revision package in storage -> session -> BOQ -> next revision ──


@pytest_asyncio.fixture(scope="module", autouse=True)
async def _create_schema():
    from app.config import get_settings

    get_settings.cache_clear()
    from app.database import Base, engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    await engine.dispose()


def _parquet(rows: list[dict]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    buf = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(rows), buf)
    return buf.getvalue()


async def _revision(project_id, number: int, rows: list[dict], groups: dict | None = None) -> uuid.UUID:
    from app.core.storage import get_storage_backend
    from app.database import async_session_factory
    from app.modules.design.models import DesignRevision
    from app.modules.design.revisions import file_key, storage_prefix

    rid = uuid.uuid4()
    prefix = storage_prefix(project_id, rid)
    backend = get_storage_backend()
    await backend.put(file_key(prefix, "elements.parquet"), _parquet(rows))
    if groups is not None:
        await backend.put(file_key(prefix, "groups.json"), json.dumps(groups).encode())
    async with async_session_factory() as s:
        s.add(
            DesignRevision(
                id=rid,
                project_id=project_id,
                number=number,
                status="published" if number == 1 else "shared",
                source_kind="edited",
                depth_level="D3",
                manifest={"schema": "ddc-revision/1"},
                storage_prefix=prefix,
                package_sha256="0" * 64,
                package_bytes=1,
                author_user_id=uuid.uuid4(),
            )
        )
        await s.commit()
    return rid


async def _item(unit: str) -> uuid.UUID:
    from app.database import async_session_factory
    from app.modules.costs.models import CostItem

    item_id = uuid.uuid4()
    async with async_session_factory() as s:
        s.add(
            CostItem(
                id=item_id, code=f"D-{item_id.hex[:8]}", description="Design work", unit=unit, rate="10",
                currency="EUR", region="DE", components=[],
            )
        )  # fmt: skip
        await s.commit()
    return item_id


def _fake_match(item_id):
    from sqlalchemy import select

    from app.modules.match_elements.models import MatchGroup

    async def fake_run_match(self, db, sid, spec, user_id=None):
        rows = (
            (await db.execute(select(MatchGroup).where(MatchGroup.session_id == sid, MatchGroup.group_key.in_(spec.group_keys))))
            .scalars()
            .all()
        )  # fmt: skip
        for r in rows:
            r.status = "suggested"
            r.confidence = "0.9"
            r.methods = {"vector": [{"id": str(item_id), "code": "X", "unit": "m2", "score": 0.9}]}
        await db.flush()
        return []

    return fake_run_match


async def _estimate(project_id, rid):
    from app.database import async_session_factory
    from app.modules.match_elements import design_estimate

    async with async_session_factory() as s:
        sess, stats = await design_estimate.prepare(s, project_id, rid, None)
        await s.commit()
        out = await get_service().auto_estimate(s, sess.id, schemas.AutoEstimateRequest(threshold=0.7), None)
        await s.commit()
    return sess.id, stats, out


async def _positions(boq_id):
    from sqlalchemy import select

    from app.database import async_session_factory
    from app.modules.boq.models import Position

    async with async_session_factory() as s:
        rows = (await s.execute(select(Position).where(Position.boq_id == boq_id))).scalars().all()
    return {p.metadata_["provenance"]["group_key"]: p for p in rows}


@pytest.mark.asyncio
async def test_revision_estimate_and_update_keeps_overrides(monkeypatch):
    from app.database import async_session_factory
    from app.modules.boq.models import Position
    from app.modules.match_elements import service as svc_mod
    from tests.modules.match_elements.test_custom_position import _seed_project_with_bim

    project_id, _model = await _seed_project_with_bim()
    item_id = await _item("m2")
    monkeypatch.setattr(svc_mod.MatchElementsService, "run_match", _fake_match(item_id))

    rows = _layered_rows()
    rows[1]["layers"] = json.dumps([{**LAYERS[0]}, {**LAYERS[1], "function_source": "guessed"}])
    rid1 = await _revision(project_id, 1, rows)
    sid, _stats, out = await _estimate(project_id, rid1)
    pos = await _positions(out.boq_id)
    ks, ki, kslab = (
        group_key("wall/ext/brick-365", "structure"),
        group_key("wall/ext/brick-365", "insulation"),
        group_key("slab/rc-200", None),
    )
    # The guessed insulation layer stays in review; the others are priced.
    assert set(pos) == {ks, kslab}
    prov = pos[ks].metadata_["provenance"]
    assert prov["source"] == "design"
    assert prov["type_key"] == "wall/ext/brick-365"
    assert prov["layer_function"] == "structure"
    assert prov["element_ids"] == ["w1", "w2"]
    assert prov["design_revision_number"] == 1
    assert Decimal(pos[ks].quantity) == Decimal("20.0000")

    # A person changes the slab quantity.
    async with async_session_factory() as s:
        p = await s.get(Position, pos[kslab].id)
        p.quantity = "77.0000"
        await s.commit()

    # Revision 2 from groups.json: walls double, the slab grows, a new type appears.
    groups = {
        "schema": "ddc-groups/1",
        "groups": [
            {"type_key": "wall/ext/brick-365", "label": "External wall", "ifc_class": "IfcWall", "count": 2,
             "quantities": {"area_m2": 40.0}, "layers": [{**x, "area_m2": 40.0} for x in LAYERS],
             "element_keys": ["w1", "w2"]},
            {"type_key": "slab/rc-200", "ifc_class": "IfcSlab", "count": 1, "quantities": {"area_m2": 60.0},
             "element_keys": ["s1"]},
        ],
    }  # fmt: skip
    rid2 = await _revision(project_id, 2, _layered_rows(2.0), groups)
    sid2, stats, _out2 = await _estimate(project_id, rid2)
    assert sid2 == sid  # one design session follows the chain
    assert stats["kept_override"] == 1
    pos2 = await _positions(out.boq_id)
    assert pos2[ks].id == pos[ks].id  # identity per type_key + layer
    assert Decimal(pos2[ks].quantity) == Decimal("40.0000")
    assert Decimal(pos2[kslab].quantity) == Decimal("77.0000")
    assert "quantity_override" in pos2[kslab].metadata_["design_flags"]
    assert pos2[kslab].metadata_["model_quantity"] == "60.0000"
    assert pos2[ks].metadata_["provenance"]["design_revision_number"] == 2


@pytest.mark.asyncio
async def test_missing_type_drops_to_zero_and_import_revision_is_refused(monkeypatch):
    from fastapi import HTTPException

    from app.database import async_session_factory
    from app.modules.design.models import DesignRevision
    from app.modules.match_elements import design_estimate
    from app.modules.match_elements import service as svc_mod
    from tests.modules.match_elements.test_custom_position import _seed_project_with_bim

    project_id, _model = await _seed_project_with_bim()
    item_id = await _item("m2")
    monkeypatch.setattr(svc_mod.MatchElementsService, "run_match", _fake_match(item_id))
    rid1 = await _revision(project_id, 1, _layered_rows())
    _sid, _s, out = await _estimate(project_id, rid1)
    rid2 = await _revision(project_id, 2, [_layered_rows()[2]])
    _sid, stats, _o = await _estimate(project_id, rid2)
    assert stats["missing"] == 2
    pos = await _positions(out.boq_id)
    ks = group_key("wall/ext/brick-365", "structure")
    assert Decimal(pos[ks].quantity) == 0
    assert "missing_in_revision" in pos[ks].metadata_["design_flags"]

    async with async_session_factory() as s:
        rev = await s.get(DesignRevision, rid2)
        rev.manifest = {"schema": "ddc-import/1"}
        await s.commit()
        with pytest.raises(HTTPException) as exc:
            await design_estimate.prepare(s, project_id, rid2, None)
        assert exc.value.status_code == 422
        with pytest.raises(HTTPException) as exc:
            await design_estimate.prepare(s, uuid.uuid4(), rid1, None)
        assert exc.value.status_code == 404
