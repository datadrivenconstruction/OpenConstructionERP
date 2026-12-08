# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Agent model pricing over MCP: preview, proposal, human apply, provenance on every line, stale input refused."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select

from app.modules.bim_hub.models import BIMElement, BIMModel
from app.modules.boq.models import BOQ, Position
from app.modules.costs.models import CostItem
from app.modules.design import model_pricing as mp
from app.modules.erp_chat.actions.base import ActionConflictError
from app.modules.erp_chat.actions.service import ChatActionService
from app.modules.erp_chat.models import ChatAction
from tests.modules.mcp.conftest import (
    API_PREFIX,
    auth,
    build_app,
    enable_mcp,
    http_client,
    issue_token,
    make_project,
    make_user,
    rpc,
)

URL = f"{API_PREFIX}/?stages=all"


async def _call(client, token: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    resp = await client.post(URL, json=rpc("tools/call", {"name": name, "arguments": arguments}), headers=auth(token))
    body = resp.json()
    return body.get("result", body)


async def _world(session):
    user = await make_user(session)
    await enable_mcp(session, user.id)
    token, _ = await issue_token(session, user.id)
    project = await make_project(session, user.id)
    model = BIMModel(project_id=project.id, name="A", model_format="ifc", status="ready", element_count=4)
    session.add(model)
    await session.flush()
    for sid, cls, qty in (
        ("2O2Fr$t4X7Zf8NOew3FLOH", "IfcWall", {"area_m2": 12.5, "volume_m3": 3}),
        ("2O2Fr$t4X7Zf8NOew3FLOI", "IfcWall", {"area_m2": 7.5, "volume_m3": 2}),
        ("1hOSvn6df7F8_7GcBWlS0b", "IfcSlab", {"area_m2": 100, "volume_m3": 20}),
        ("0Um_J2ClX1FB4PUSKV7ZGr", "IfcColumn", {"volume_m3": 0.5}),
    ):
        session.add(
            BIMElement(
                model_id=model.id,
                stable_id=sid,
                mesh_ref=sid,
                element_type=cls,
                name=sid,
                storey="L1",
                properties={"category": cls},
                quantities=qty,
            )
        )
    wall = CostItem(code="W-01", description="Wall", unit="m2", rate="45.5", currency="EUR", source="custom")
    conc = CostItem(code="C-01", description="Concrete", unit="m3", rate="180", currency="EUR", source="custom")
    session.add_all([wall, conc])
    boq = BOQ(project_id=project.id, name="Model bill")
    session.add(boq)
    await session.flush()
    return user, token, project, model, boq, wall, conc


def _mappings(wall, conc) -> list[dict[str, Any]]:
    return [
        {"code": "walls", "select": {"ifc_class": ["IfcWall"]}, "unit": "m2", "cost_item_id": str(wall.id)},
        {"code": "slabs", "select": {"ifc_class": ["IfcSlab"]}, "unit": "m3", "cost_item_id": str(conc.id)},
    ]


def _args(project, model, boq, wall, conc, **over) -> dict[str, Any]:
    args = {
        "project_id": str(project.id),
        "model_id": str(model.id),
        "boq_id": str(boq.id),
        "mappings": _mappings(wall, conc),
        "confidence": 0.8,
        "rationale": "Walls and slabs by IFC class",
        "evidence": [{"kind": "cost_item", "id": str(wall.id)}, {"kind": "cost_item", "id": str(conc.id)}],
    }
    args.update(over)
    return args


async def test_preview_prices_from_model_and_names_unmapped_classes(session) -> None:
    user, token, project, model, _boq, wall, conc = await _world(session)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        res = await _call(
            client,
            token,
            "preview_boq_from_model",
            {"project_id": str(project.id), "model_id": str(model.id), "mappings": _mappings(wall, conc)},
        )
        again = await _call(
            client,
            token,
            "preview_boq_from_model",
            {"project_id": str(project.id), "model_id": str(model.id), "mappings": _mappings(wall, conc)[::-1]},
        )
    assert res["isError"] is False, res
    data = res["structuredContent"]
    assert data["totals"]["total"] == "4510.0000"  # 20 m2 x 45.5 + 20 m3 x 180
    assert data["unclaimed_by_class"] == {"IfcColumn": 1}
    assert data["coverage"] == {"elements": 4, "claimed": 3, "priced": 3, "claimed_twice": 0, "share_priced": "0.7500"}
    assert again["structuredContent"]["output_hash"] == data["output_hash"]


async def test_a_mapping_carrying_its_own_quantity_is_refused(session) -> None:
    user, token, project, model, boq, wall, conc = await _world(session)
    bad = _mappings(wall, conc)
    bad[0]["quantity"] = 999
    async with http_client(build_app(session, caller_id=user.id)) as client:
        res = await _call(client, token, "propose_boq_from_model", _args(project, model, boq, wall, conc, mappings=bad))
    assert res["isError"] is True
    assert "not accepted" in str(res["structuredContent"])
    assert (await session.execute(select(func.count(ChatAction.id)))).scalar_one() == 0


async def test_proposal_applies_lines_with_full_provenance(session) -> None:
    user, token, project, model, boq, wall, conc = await _world(session)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        res = await _call(client, token, "propose_boq_from_model", _args(project, model, boq, wall, conc))
    assert res["isError"] is False, res
    action_id = uuid.UUID(res["structuredContent"]["action_id"])
    assert (await session.execute(select(func.count(Position.id)).where(Position.boq_id == boq.id))).scalar_one() == 0

    service = ChatActionService(session)
    applied = await service.apply(action_id, await service.viewer(user.id))
    assert applied.status == "applied", applied
    rows = (await session.execute(select(Position).where(Position.boq_id == boq.id))).scalars().all()
    assert len(rows) == 2
    by = {r.description: r for r in rows}
    walls = by["walls"]
    assert Decimal(walls.quantity) == Decimal("20") and Decimal(walls.unit_rate) == Decimal("45.5")
    assert Decimal(walls.total) == Decimal("910")
    assert walls.cad_model_id == str(model.id)
    assert sorted(walls.cad_element_ids) == ["2O2Fr$t4X7Zf8NOew3FLOH", "2O2Fr$t4X7Zf8NOew3FLOI"]
    for r in rows:
        line = {"metadata": r.metadata_, "status": "priced"}
        assert mp.provenance_complete(line), r.metadata_
        assert r.metadata_["provenance"]["ai_action_id"] == str(action_id)
    assert by["slabs"].metadata_["provenance"]["cost_row"]["code"] == "C-01"


async def test_a_model_change_after_the_proposal_makes_it_stale(session) -> None:
    user, token, project, model, boq, wall, conc = await _world(session)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        res = await _call(client, token, "propose_boq_from_model", _args(project, model, boq, wall, conc))
    action_id = uuid.UUID(res["structuredContent"]["action_id"])
    el = (
        await session.execute(
            select(BIMElement).where(BIMElement.model_id == model.id, BIMElement.element_type == "IfcSlab")
        )
    ).scalar_one()
    el.quantities = {"area_m2": 100, "volume_m3": 25}
    await session.flush()
    service = ChatActionService(session)
    with pytest.raises(ActionConflictError, match="changed since"):
        await service.apply(action_id, await service.viewer(user.id))
    assert (await session.execute(select(func.count(Position.id)).where(Position.boq_id == boq.id))).scalar_one() == 0
