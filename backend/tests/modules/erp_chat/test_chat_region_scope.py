# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""With a region active no tool may bring back, count or price an element outside it.

Every chat tool is listed once: either it handles drawing or model elements and has a case here,
or it handles other records. A new tool fails the first test until it is put on one of the lists.
"""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

import app.modules.erp_chat.models  # noqa: F401
from app.database import Base
from app.database import engine as app_engine
from app.modules.bim_hub.models import BIMElement, BIMModel
from app.modules.boq.models import BOQ
from app.modules.dwg_takeoff.models import DwgDrawing, DwgDrawingVersion
from app.modules.erp_chat.actions import registry
from app.modules.erp_chat.actions.base import ActionContext
from app.modules.erp_chat.tools import TOOL_HANDLER_MAP
from app.modules.projects.models import Project
from app.modules.users.models import User

#: Tools that return, highlight, count, draw from or price elements. Each has a case below.
ELEMENT_TOOLS = {
    "search_bim_elements",
    "search_anything",
    "highlight_entities",
    "read_region",
    "propose_bim_sum_quantity",
    "propose_dwg_count_blocks",
    "propose_draw_area",
    "propose_draw_polyline",
    "propose_place_counts",
    "propose_takeoff_shapes",
    "propose_boq_from_model",
}
#: Tools about records that are not elements of a drawing or model: a region cannot narrow them.
RECORD_TOOLS = {
    "get_all_projects",
    "get_project_summary",
    "get_boq_items",
    "get_schedule",
    "get_validation_results",
    "get_risk_register",
    "search_cwicr_database",
    "get_cost_model",
    "compare_projects",
    "run_validation",
    "search_boq_positions",
    "search_documents",
    "search_tasks",
    "search_risks",
    "search_rfis",
    "search_submittals",
    "search_correspondence",
    "propose_ui_action",
    "ask_documents",
    "bid_find_gaps",
    "takeoff_explain_quantity",
}

PROJECT, USER = uuid.uuid4(), uuid.uuid4()


def _insert(eid: str, x: float) -> dict:
    return {"id": eid, "type": "INSERT", "layer": "A-DOOR", "block_name": "DOOR", "insert": {"x": x, "y": 0.0}}


def _slab(eid: str, x: float) -> dict:
    pts = [{"x": x, "y": 0.0}, {"x": x + 2, "y": 0.0}, {"x": x + 2, "y": 2.0}, {"x": x, "y": 2.0}]
    return {"id": eid, "type": "LWPOLYLINE", "layer": "A-AREA", "vertices": pts, "closed": True}


#: 600 doors inside the region (more than the 500 ids a region lists) and 40 outside, one room each side.
INSIDE = [_insert(f"in-{i}", i * 0.1) for i in range(600)] + [_slab("in-room", 10)]
OUTSIDE = [_insert(f"out-{i}", 1000 + i) for i in range(40)] + [_slab("out-room", 2000)]


@pytest.fixture
async def env(monkeypatch):
    engine = create_async_engine(app_engine.url)
    # Whole modules: loading a project or a bill pulls in its related tables.
    modules = (
        "oe_users_",
        "oe_projects_",
        "oe_teams_",
        "oe_bim_",
        "oe_dwg_",
        "oe_boq_",
        "oe_costs_",
        "oe_erp_chat_",
        "oe_takeoff_",
    )
    tables = [t for n, t in Base.metadata.tables.items() if n.startswith(modules)]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=tables, checkfirst=True))
    async with AsyncSession(engine, expire_on_commit=False) as s:
        s.add(User(id=USER, email=f"{USER.hex}@scope.test", hashed_password="x", role="admin"))
        await s.flush()
        s.add(Project(id=PROJECT, name="Scope Tower", owner_id=USER))
        await s.flush()
        model = BIMModel(project_id=PROJECT, name="Tower")
        drawing = DwgDrawing(
            project_id=PROJECT,
            name="A-101",
            filename="a.dwg",
            file_format="dwg",
            file_path="a.dwg",
            created_by=str(USER),
        )
        bill = BOQ(project_id=PROJECT, name="Structure")
        s.add_all([model, drawing, bill])
        await s.flush()
        s.add(DwgDrawingVersion(drawing_id=drawing.id, version_number=1, units="m"))
        walls = [
            BIMElement(
                model_id=model.id,
                stable_id=f"w{i}",
                name=f"Wall {'inside' if i < 2 else 'outside'} {i}",
                element_type="IfcWall",
                storey="Level 1",
                quantities={"volume": 2.0 if i < 2 else 100.0},
                properties={"ifc_class": "IfcWall"},
            )
            for i in range(5)
        ]
        s.add_all(walls)
        await s.commit()

        async def entities(*_a, **_kw):
            return [dict(e) for e in INSIDE + OUTSIDE]

        async def indexed(**_kw):
            hits = [
                SimpleNamespace(
                    id=str(w.id),
                    title=w.name,
                    snippet="",
                    score=0.9,
                    module="bim_elements",
                    collection="oe_bim_elements",
                    project_id=str(PROJECT),
                    payload={},
                )
                for w in walls
            ]
            return SimpleNamespace(hits=hits, total=len(hits), facets={"oe_bim_elements": len(hits)})

        monkeypatch.setattr("app.modules.dwg_takeoff.service.DwgTakeoffService.get_entities", entities)
        monkeypatch.setattr("app.modules.search.service.unified_search_service", indexed)
        ids = (model.id, drawing.id, bill.id)
        try:
            yield SimpleNamespace(s=s, model=model, drawing=drawing, bill=bill, walls=walls)
        finally:
            await s.rollback()
            await s.execute(delete(BIMElement).where(BIMElement.model_id == ids[0]))
            await s.execute(delete(BIMModel).where(BIMModel.id == ids[0]))
            await s.execute(delete(DwgDrawingVersion).where(DwgDrawingVersion.drawing_id == ids[1]))
            await s.execute(delete(DwgDrawing).where(DwgDrawing.id == ids[1]))
            await s.execute(delete(BOQ).where(BOQ.id == ids[2]))
            await s.execute(delete(Project).where(Project.id == PROJECT))
            await s.execute(delete(User).where(User.id == USER))
            await s.commit()
    await engine.dispose()


def _bim(env) -> dict:
    ids = [str(w.id) for w in env.walls[:2]]
    return {"kind": "bim", "doc_id": str(env.model.id), "space": "css_px", "bbox": [0, 0, 9, 9], "element_ids": ids}


def _dwg(env) -> dict:
    return {"kind": "dwg", "doc_id": str(env.drawing.id), "space": "dwg_world", "bbox": [-1, -1, 100, 100]}


async def _read(env, tool: str, args: dict) -> dict:
    out = await TOOL_HANDLER_MAP[tool](env.s, args, str(USER))
    assert out["renderer"] != "error", out
    return out["data"]


async def _build(env, tool: str, args: dict):
    spec = registry.get_spec_for_tool(tool)
    ctx = ActionContext(session=env.s, user_id=USER, project_id=PROJECT)
    return spec, ctx, await spec.build(ctx, {"project_id": str(PROJECT), **args})


def test_every_tool_is_known_to_use_the_region_or_not_to_need_it() -> None:
    names = set(TOOL_HANDLER_MAP)
    assert not ELEMENT_TOOLS & RECORD_TOOLS
    assert names <= ELEMENT_TOOLS | RECORD_TOOLS, (
        f"say how these treat a region: {names - ELEMENT_TOOLS - RECORD_TOOLS}"
    )
    proposals = {spec.tool_name for spec in registry.all_specs()}
    takes_elements = {
        spec.tool_name
        for spec in registry.all_specs()
        if {"model_id", "drawing_id"} & set(spec.input_properties) or "feature_ids" in spec.input_properties
    }
    assert takes_elements <= ELEMENT_TOOLS, f"say how these treat a region: {takes_elements - ELEMENT_TOOLS}"
    assert {t for t in ELEMENT_TOOLS if t.startswith("propose_")} <= proposals


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["search_bim_elements", "search_anything"])
async def test_a_search_brings_back_only_elements_of_the_region(env, tool) -> None:
    data = await _read(env, tool, {"query": "wall", "_region": _bim(env)})
    assert {h["id"] for h in data["hits"]} == {str(w.id) for w in env.walls[:2]} and data["total"] == 2
    none = await _read(env, tool, {"query": "outside", "_region": _bim(env)})
    assert none["hits"] == [] and none["total"] == 0
    everything = await _read(env, tool, {"query": "wall"})
    assert len(everything["hits"]) == 5


@pytest.mark.asyncio
async def test_a_search_in_a_region_of_a_model_the_person_cannot_open_finds_nothing(env) -> None:
    out = await TOOL_HANDLER_MAP["search_bim_elements"](
        env.s, {"query": "wall", "_region": _bim(env)}, str(uuid.uuid4())
    )
    assert out["renderer"] == "error" and str(env.walls[0].id) not in json.dumps(out)


@pytest.mark.asyncio
async def test_highlight_and_read_stay_inside_the_region(env) -> None:
    lit = await _read(
        env, "highlight_entities", {"drawing_id": str(env.drawing.id), "block": "DOOR", "_region": _dwg(env)}
    )
    assert lit["count"] == 600 and all(i.startswith("in-") for i in lit["entity_ids"])
    read = await _read(env, "read_region", {"drawing_id": str(env.drawing.id), "_region": _dwg(env)})
    assert read["facts"]["entities"] == 601 and "out-" not in json.dumps(read)
    assert next(f for f in read["features"] if f["kind"] == "symbols")["count"] == 600
    model = await _read(env, "read_region", {"_region": _bim(env)})
    assert model["kind"] == "bim" and model["facts"]["elements"] == 2


@pytest.mark.asyncio
async def test_a_model_sum_and_a_model_price_use_the_region(env) -> None:
    args = {"model_id": str(env.model.id), "quantity_kind": "volume", "boq_id": str(env.bill.id), "_region": _bim(env)}
    _, _, draft = await _build(env, "propose_bim_sum_quantity", args)
    assert float(draft.payload["quantity"]) == 4.0  # 2 walls x 2 m3, not 304 m3

    mapping = {
        "select": {"ifc_class": ["IfcWall"]},
        "unit": "m3",
        "code": "walls",
        "description": "Walls",
        "cost_item_id": str(uuid.uuid4()),
    }
    args = {"model_id": str(env.model.id), "boq_id": str(env.bill.id), "mappings": [mapping]}
    spec, ctx, scoped = await _build(env, "propose_boq_from_model", {**args, "_region": _bim(env)})
    assert next(f for f in scoped.fields if f["key"] == "coverage")["value"].endswith("/2")
    # Accepting rebuilds from the stored payload: the same two walls, not the whole model.
    again = await spec.build(ctx, scoped.payload)
    assert again.payload["input_hash"] == scoped.payload["input_hash"]


@pytest.mark.asyncio
async def test_a_block_count_covers_the_whole_region_and_nothing_else(env) -> None:
    args = {"drawing_id": str(env.drawing.id), "boq_id": str(env.bill.id), "_region": _dwg(env)}
    spec, ctx, draft = await _build(env, "propose_dwg_count_blocks", args)
    assert [ln["count"] for ln in draft.payload["lines"]] == [600]
    again = await spec.build(ctx, draft.payload)
    assert [ln["count"] for ln in again.payload["lines"]] == [600]


@pytest.mark.asyncio
async def test_drawing_proposals_take_geometry_from_the_region_only(env) -> None:
    base = {"document_id": str(env.drawing.id), "_region": _dwg(env)}
    _, _, counts = await _build(env, "propose_place_counts", {**base, "feature_ids": ["C1"]})
    assert sum(len(sh["points"]) for sh in counts.payload["shapes"]) == 600
    for tool in ("propose_draw_area", "propose_draw_polyline"):
        _, _, inside = await _build(env, tool, {**base, "feature_ids": ["L1"]})
        assert max(p["x"] for p in inside.payload["shapes"][0]["points"]) <= 12
        with pytest.raises(Exception) as exc:
            await _build(env, tool, {**base, "feature_ids": ["L2"]})
        assert getattr(exc.value, "code", None) == "unknown_feature"
