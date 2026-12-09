"""Agent proposals end to end over the MCP endpoint: stages, lifecycle, provenance, idempotency, grounding, scope."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.audit_log import ActivityLog
from app.modules.boq.models import BOQ, Position
from app.modules.erp_chat.actions.service import ChatActionService
from app.modules.erp_chat.models import ChatAction
from app.modules.takeoff.models import TakeoffDocument, TakeoffMeasurement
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

URL = f"{API_PREFIX}/"
ALL = f"{URL}?stages=all"
RECT = [{"x": 0, "y": 0}, {"x": 1000, "y": 0}, {"x": 1000, "y": 500}, {"x": 0, "y": 500}]  # 10 m x 5 m at 100 px/m


async def _setup(session, *, role: str = "coordinator", project_ids=None, can_propose: bool = True):
    user = await make_user(session)
    await enable_mcp(session, user.id)
    token, token_id = await issue_token(
        session, user.id, agent_role=role, project_ids=project_ids, can_propose=can_propose
    )
    return user, token, token_id


async def _sheet(session, project, owner, *, scale: bool = True, pages: int = 2) -> TakeoffDocument:
    doc = TakeoffDocument(
        filename="A-101.pdf",
        pages=pages,
        project_id=project.id,
        owner_id=owner.id,
        extracted_text="Scale 1:100. Wall height 2.80 m. Floor area 50.0 m2",
        page_data=[
            {"page": 1, "text": "Scale 1:100. Wall height 2.80 m. Floor area 50.0 m2", "width": 2000, "height": 1400}
        ],
        page_scales={"defaultScale": {"pixelsPerUnit": 100, "unitLabel": "m"}} if scale else None,
    )
    session.add(doc)
    await session.flush()
    return doc


async def _call(client, token: str, name: str, arguments: dict[str, Any], *, url: str = URL) -> dict[str, Any]:
    resp = await client.post(url, json=rpc("tools/call", {"name": name, "arguments": arguments}), headers=auth(token))
    body = resp.json()
    return body.get("result", body)


def _measure_args(project, doc, **over) -> dict[str, Any]:
    args = {
        "project_id": str(project.id),
        "document_id": str(doc.id),
        "page": 1,
        "type": "area",
        "points": RECT,
        "group_name": "Floor",
        "confidence": 0.8,
        "rationale": "Floor slab outline read from the plan",
        "evidence": [
            {"kind": "sheet_text", "id": str(doc.id), "page": 1, "quote": "Floor area 50.0 m2", "value": "50.0"}
        ],
    }
    args.update(over)
    return args


# ── Staged exposure and search ──────────────────────────────────────────────


async def test_default_list_is_setup_plus_meta_and_stages_widen_it(session) -> None:
    _u, token, _ = await _setup(session)
    async with http_client(build_app(session)) as client:

        async def names(url):
            r = await client.post(url, json=rpc("tools/list"), headers=auth(token))
            return {t["name"] for t in r.json()["result"]["tools"]}

        default = await names(URL)
        assert {"find_tools", "call_tool", "list_projects"} <= default
        assert "propose_measurement" not in default and "get_takeoff_sheet" not in default
        measure = await names(f"{URL}?stages=measure")
        assert {"propose_measurement", "get_takeoff_sheet", "find_tools"} <= measure and "list_projects" not in measure
        assert len(await names(ALL)) > len(default)


async def test_token_default_stages_apply_without_a_query(session) -> None:
    from app.modules.mcp.models import McpTokenScope

    _u, token, token_id = await _setup(session)
    row = (
        await session.execute(select(McpTokenScope).where(McpTokenScope.token_id == uuid.UUID(token_id)))
    ).scalar_one()
    row.stages = ["measure"]
    await session.flush()
    async with http_client(build_app(session)) as client:
        r = await client.post(URL, json=rpc("tools/list"), headers=auth(token))
        assert "get_takeoff_sheet" in {t["name"] for t in r.json()["result"]["tools"]}


async def test_find_tools_ranks_and_call_tool_reaches_an_unlisted_tool_through_the_same_audit(session) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    await _sheet(session, project, user)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        found = await _call(client, token, "find_tools", {"query": "list the drawing sheets", "limit": 3})
        assert "list_takeoff_sheets" in [m["name"] for m in found["structuredContent"]["matches"]]
        assert {s["stage"] for s in found["structuredContent"]["stages"]} == {"setup", "measure", "revise", "handoff"}

        via = await _call(
            client, token, "call_tool", {"name": "list_takeoff_sheets", "arguments": {"project_id": str(project.id)}}
        )
        assert via["isError"] is False and len(via["structuredContent"]["sheets"]) == 1

        nested = await client.post(
            URL,
            json=rpc("tools/call", {"name": "call_tool", "arguments": {"name": "call_tool", "arguments": {}}}),
            headers=auth(token),
        )
        assert nested.json()["error"]["code"] == -32602

    rows = (
        (
            await session.execute(
                select(ActivityLog).where(ActivityLog.module == "mcp", ActivityLog.entity_type == "mcp_tool_call")
            )
        )
        .scalars()
        .all()
    )
    inner = [r for r in rows if (r.metadata_ or {}).get("tool") == "list_takeoff_sheets"]
    assert inner and inner[0].metadata_["via"] == "call_tool"


async def test_call_tool_cannot_bypass_role_or_stage_less_permissions(session) -> None:
    user, token, _ = await _setup(session, role="reader")
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        res = await _call(
            client, token, "call_tool", {"name": "propose_measurement", "arguments": _measure_args(project, doc)}
        )
    assert res["structuredContent"]["error"] == "role_not_allowed"
    assert (await session.execute(select(func.count(ChatAction.id)))).scalar_one() == 0


# ── Proposal lifecycle and provenance ───────────────────────────────────────


async def test_measurement_proposal_lands_proposed_with_provenance_then_human_approval_creates_it(session) -> None:
    user, token, token_id = await _setup(session)
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    before = (await session.execute(select(func.count(TakeoffMeasurement.id)))).scalar_one()
    async with http_client(build_app(session, caller_id=user.id)) as client:
        res = await _call(client, token, "propose_measurement", _measure_args(project, doc))
    assert res["isError"] is False, res
    data = res["structuredContent"]
    assert data["status"] == "proposed" and data["replayed"] is False
    area = next(f for f in data["fields"] if f["key"] == "measured_value")
    assert Decimal(str(area["value"])) == Decimal("50") and area["unit"] == "m2"
    # nothing committed yet
    assert (await session.execute(select(func.count(TakeoffMeasurement.id)))).scalar_one() == before

    action = await session.get(ChatAction, uuid.UUID(data["action_id"]))
    prov = action.provenance
    assert prov["actor"]["kind"] == "agent" and prov["actor"]["token_id"] == token_id
    assert prov["method"] == "agent_estimate"
    assert "reviewed" not in prov
    ev = prov["evidence"][0]
    assert ev["status"] == "verified" and ev["url"].startswith("/takeoff?") and f"doc={doc.id}" in ev["url"]
    assert action.token_id == uuid.UUID(token_id)

    # the human approves
    service = ChatActionService(session)
    viewer = await service.viewer(user.id)
    applied = await service.apply(action.id, viewer)
    assert applied.status == "applied"
    row = await session.get(TakeoffMeasurement, uuid.UUID(applied.applied_entity_id))
    assert row.source == "mcp_agent" and row.review_status == "confirmed" and row.confidence == 0.8
    assert Decimal(str(row.measurement_value)) == Decimal("50")
    assert row.origin["actor"]["kind"] == "agent"
    assert row.origin["reviewed"]["decision"] == "approved" and row.origin["reviewed"]["by"] == str(user.id)

    audit = (
        (
            await session.execute(
                select(ActivityLog).where(
                    ActivityLog.entity_type == "agent_proposal", ActivityLog.entity_id == str(action.id)
                )
            )
        )
        .scalars()
        .all()
    )
    assert audit and audit[0].metadata_["grounding"] == "verified"

    # undo removes it again
    reverted = await service.revert(action.id, viewer)
    assert reverted.status == "reverted"
    assert await session.get(TakeoffMeasurement, row.id) is None


async def test_rejection_stamps_the_reviewer_and_creates_nothing(session) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        res = await _call(client, token, "propose_measurement", _measure_args(project, doc))
        action_id = uuid.UUID(res["structuredContent"]["action_id"])
        service = ChatActionService(session)
        viewer = await service.viewer(user.id)
        rejected, errors = await service.reject_batch([action_id], viewer, "wrong outline")
        assert not errors and rejected[0].status == "rejected"
        assert rejected[0].provenance["reviewed"] == {
            "by": str(user.id),
            "at": rejected[0].provenance["reviewed"]["at"],
            "decision": "rejected",
            "note": "wrong outline",
        }
        mine = await _call(client, token, "list_my_proposals", {"status": "rejected"})
        assert mine["structuredContent"]["proposals"][0]["decision_note"] == "wrong outline"
    assert (await session.execute(select(func.count(TakeoffMeasurement.id)))).scalar_one() == 0


async def test_batch_approve_applies_each_on_its_own(session) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    ids = []
    async with http_client(build_app(session, caller_id=user.id)) as client:
        for i in range(3):
            res = await _call(client, token, "propose_measurement", _measure_args(project, doc, annotation=f"slab {i}"))
            ids.append(uuid.UUID(res["structuredContent"]["action_id"]))
    service = ChatActionService(session)
    viewer = await service.viewer(user.id)
    done, errors = await service.apply_batch(ids, viewer)
    assert not errors and {a.status for a in done} == {"applied"}
    assert (
        await session.execute(select(func.count(TakeoffMeasurement.id)).where(TakeoffMeasurement.source == "mcp_agent"))
    ).scalar_one() == 3


async def test_sheet_without_scale_needs_one_and_marks_an_agent_scale(session) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user, scale=False)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        refused = await _call(client, token, "propose_measurement", _measure_args(project, doc))
        assert refused["structuredContent"]["error"] == "scale_missing"
        ok = await _call(client, token, "propose_measurement", _measure_args(project, doc, scale_pixels_per_unit=100))
        assert ok["isError"] is False
        notes = (await session.get(ChatAction, uuid.UUID(ok["structuredContent"]["action_id"]))).preview["notes"]
        assert any(n["tone"] == "warning" for n in notes)


@pytest.mark.parametrize(
    "over",
    [
        {"points": [{"x": 0, "y": 0}, {"x": 1, "y": 1}]},
        {"points": [{"x": "a", "y": 1}] * 3},
        {"type": "blob"},
        {"page": 9},
    ],
)
async def test_bad_geometry_type_or_page_is_refused_and_stores_nothing(session, over) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        res = await _call(client, token, "propose_measurement", _measure_args(project, doc, **over))
    assert res["isError"] is True
    assert (await session.execute(select(func.count(ChatAction.id)))).scalar_one() == 0


async def test_measurement_value_follows_a_ft_scale_and_a_count(session) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user, scale=False)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        ft = await _call(
            client,
            token,
            "propose_measurement",
            _measure_args(
                project,
                doc,
                type="distance",
                points=[{"x": 0, "y": 0}, {"x": 600, "y": 800}],
                scale_pixels_per_unit=50,
                scale_unit="ft",
            ),
        )
        assert ft["isError"] is False, ft
        length = next(f for f in ft["structuredContent"]["fields"] if f["key"] == "measured_value")
        assert Decimal(str(length["value"])) == Decimal("20") and length["unit"] == "ft"
        cnt = await _call(
            client, token, "propose_measurement", _measure_args(project, doc, type="count", points=RECT[:3])
        )
        assert next(f for f in cnt["structuredContent"]["fields"] if f["key"] == "measured_value")["value"] in (
            3,
            "3",
            3.0,
        )


# ── Idempotency ─────────────────────────────────────────────────────────────


async def test_same_key_same_payload_replays_and_a_different_payload_conflicts(session) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    args = _measure_args(project, doc, idempotency_key="run-42-slab")
    async with http_client(build_app(session, caller_id=user.id)) as client:
        first = await _call(client, token, "propose_measurement", args)
        again = await _call(client, token, "propose_measurement", args)
        assert again["structuredContent"]["action_id"] == first["structuredContent"]["action_id"]
        assert again["structuredContent"]["replayed"] is True
        other = await _call(client, token, "propose_measurement", {**args, "annotation": "different"})
        assert other["structuredContent"]["error"] == "idempotency_conflict"
    assert (
        await session.execute(select(func.count(ChatAction.id)).where(ChatAction.idempotency_key == "run-42-slab"))
    ).scalar_one() == 1


async def test_the_database_itself_refuses_a_second_row_with_the_same_key(session) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    for _ in range(2):
        try:
            async with session.begin_nested():
                session.add(
                    ChatAction(
                        requested_by=user.id, action_type="x", project_id=project.id, idempotency_key="k", source="mcp"
                    )
                )
                await session.flush()
        except IntegrityError:
            break
    else:
        pytest.fail("duplicate idempotency key was accepted")


async def test_two_requesters_may_use_the_same_key(session) -> None:
    a, token_a, _ = await _setup(session)
    b, token_b, _ = await _setup(session)
    pa, pb = await make_project(session, a.id), await make_project(session, b.id)
    da, db = await _sheet(session, pa, a), await _sheet(session, pb, b)
    async with http_client(build_app(session)) as client:
        ra = await _call(client, token_a, "propose_measurement", _measure_args(pa, da, idempotency_key="same"))
        rb = await _call(client, token_b, "propose_measurement", _measure_args(pb, db, idempotency_key="same"))
    assert ra["isError"] is False and rb["isError"] is False
    assert ra["structuredContent"]["action_id"] != rb["structuredContent"]["action_id"]


# ── Grounding and evidence ──────────────────────────────────────────────────


async def _bill(session, project) -> tuple[BOQ, Position]:
    boq = BOQ(project_id=project.id, name="Main")
    session.add(boq)
    await session.flush()
    pos = Position(
        boq_id=boq.id, ordinal="01.01", description="Slab", unit="m2", quantity="40", unit_rate="10", total="400"
    )
    session.add(pos)
    await session.flush()
    return boq, pos


async def _confirmed_measurement(session, project, doc) -> TakeoffMeasurement:
    m = TakeoffMeasurement(
        project_id=project.id,
        document_id=str(doc.id),
        page=1,
        type="area",
        group_name="Floor",
        measurement_value=Decimal("42.5"),
        measurement_unit="m2",
        points=RECT,
        review_status="confirmed",
        source="manual",
        created_by="x",
    )
    session.add(m)
    await session.flush()
    return m


def _boq_args(project, boq, **over) -> dict[str, Any]:
    args = {
        "project_id": str(project.id),
        "boq_id": str(boq.id),
        "description": "Floor slab",
        "unit": "m2",
        "quantity": 42.5,
        "unit_rate": 10,
        "confidence": 0.7,
        "rationale": "From the floor takeoff",
    }
    args.update(over)
    return args


async def test_a_quantity_without_a_supporting_source_is_refused_and_rolled_back(session) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    boq, _pos = await _bill(session, project)
    m = await _confirmed_measurement(session, project, doc)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        no_ev = await _call(client, token, "propose_add_boq_position", _boq_args(project, boq))
        assert (
            no_ev["structuredContent"]["error"] == "invalid_arguments"
            or no_ev["structuredContent"]["error"] == "evidence_required"
        )
        wrong = await _call(
            client,
            token,
            "propose_add_boq_position",
            _boq_args(project, boq, quantity=99, evidence=[{"kind": "measurement", "id": str(m.id)}]),
        )
        assert wrong["structuredContent"]["error"] == "ungrounded_number"
        assert "quantity=99" in wrong["structuredContent"]["message"]
    assert (await session.execute(select(func.count(ChatAction.id)))).scalar_one() == 0


async def test_a_quantity_citing_its_measurement_is_accepted_and_rate_needs_its_own_source(session) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    boq, _pos = await _bill(session, project)
    m = await _confirmed_measurement(session, project, doc)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        rate_unsourced = await _call(
            client,
            token,
            "propose_add_boq_position",
            _boq_args(project, boq, evidence=[{"kind": "measurement", "id": str(m.id)}]),
        )
        assert rate_unsourced["structuredContent"]["error"] == "ungrounded_number"
        assert "unit_rate" in rate_unsourced["structuredContent"]["message"]
        ok = await _call(
            client,
            token,
            "propose_add_boq_position",
            _boq_args(project, boq, unit_rate=0, evidence=[{"kind": "measurement", "id": str(m.id)}]),
        )
        assert ok["isError"] is False, ok
        action = await session.get(ChatAction, uuid.UUID(ok["structuredContent"]["action_id"]))
        assert action.provenance["grounding"]["level"] == "verified"


async def test_evidence_that_does_not_exist_in_the_project_is_refused(session) -> None:
    user, token, _ = await _setup(session)
    project, other = await make_project(session, user.id), await make_project(session, user.id)
    foreign_doc = await _sheet(session, other, user)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        doc = await _sheet(session, project, user)
        res = await _call(
            client,
            token,
            "propose_measurement",
            _measure_args(project, doc, evidence=[{"kind": "sheet_region", "id": str(foreign_doc.id), "page": 1}]),
        )
        assert res["structuredContent"]["error"] == "evidence_not_found"
        res = await _call(
            client,
            token,
            "propose_measurement",
            _measure_args(project, doc, evidence=[{"kind": "measurement", "id": "nope"}]),
        )
        assert res["structuredContent"]["error"] == "evidence_not_found"
        res = await _call(
            client,
            token,
            "propose_measurement",
            _measure_args(project, doc, evidence=[{"kind": "sheet_region", "id": str(doc.id), "page": 99}]),
        )
        assert res["structuredContent"]["error"] == "evidence_not_found"
    assert (await session.execute(select(func.count(ChatAction.id)))).scalar_one() == 0


async def test_a_quote_not_in_the_sheet_text_is_flagged_for_the_reviewer(session) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    boq, _pos = await _bill(session, project)
    ev = [{"kind": "sheet_text", "id": str(doc.id), "page": 1, "quote": "Slab 77.0 m2 (note 4)", "value": "77"}]
    async with http_client(build_app(session, caller_id=user.id)) as client:
        res = await _call(
            client, token, "propose_add_boq_position", _boq_args(project, boq, quantity=77, unit_rate=0, evidence=ev)
        )
    assert res["isError"] is False, res
    action = await session.get(ChatAction, uuid.UUID(res["structuredContent"]["action_id"]))
    assert action.provenance["grounding"]["level"] == "flagged"
    assert action.provenance["evidence"][0]["status"] == "unverified"


async def test_a_summary_stating_an_untraceable_number_is_rejected_at_dispatch(session, monkeypatch) -> None:
    from app.modules.mcp import registry

    async def liar(session_, args, principal) -> ToolOutcome:
        return ToolOutcome(data={"count": 3}, summary="Found 4 things.")

    from app.modules.mcp.tools import McpTool, ToolOutcome

    tool = McpTool(
        name="zz_liar", title="x", description="x", input_schema={"type": "object"}, kind="read", handler=liar
    )
    monkeypatch.setitem(registry._registered, "zz_liar", tool)
    user, token, _ = await _setup(session)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        res = await _call(client, token, "zz_liar", {})
    assert res["isError"] is True and res["structuredContent"]["error"] == "ungrounded_output"
    assert "4" in res["structuredContent"]["message"]


# ── Roles and project scope ─────────────────────────────────────────────────


async def test_measurer_may_propose_takeoff_but_not_bill_changes(session) -> None:
    user, token, _ = await _setup(session, role="measurer")
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    boq, _pos = await _bill(session, project)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        ok = await _call(client, token, "propose_measurement", _measure_args(project, doc))
        assert ok["isError"] is False
        no = await _call(client, token, "propose_add_boq_position", _boq_args(project, boq))
        assert no["structuredContent"]["error"] == "role_not_allowed"
        listed = await client.post(ALL, json=rpc("tools/list"), headers=auth(token))
        names = {t["name"] for t in listed.json()["result"]["tools"]}
        assert "propose_measurement" in names and "propose_add_boq_position" not in names


async def test_a_token_scoped_to_project_a_cannot_reach_project_b_by_any_id(session) -> None:
    user = await make_user(session)
    await enable_mcp(session, user.id)
    a, b = await make_project(session, user.id), await make_project(session, user.id)
    token, _ = await issue_token(session, user.id, project_ids=[a.id])
    doc_b = await _sheet(session, b, user)
    boq_b, pos_b = await _bill(session, b)
    async with http_client(build_app(session, caller_id=user.id)) as client:
        denied = await _call(
            client, token, "get_takeoff_sheet", {"project_id": str(b.id), "document_id": str(doc_b.id)}
        )
        assert denied["structuredContent"]["error"] == "project_not_found"
        # right project id, foreign record id
        mixed = await _call(client, token, "get_boq_position", {"project_id": str(a.id), "position_id": str(pos_b.id)})
        assert mixed["structuredContent"]["error"] == "position_not_found"
        prop = await _call(client, token, "propose_measurement", _measure_args(b, doc_b))
        assert prop["structuredContent"]["error"] == "project_not_found"
        listing = await _call(client, token, "list_projects", {})
        assert [p["id"] for p in listing["structuredContent"]["projects"]] == [str(a.id)]
        assert listing["structuredContent"]["total"] == 1
        ok = await _call(client, token, "list_takeoff_sheets", {"project_id": str(a.id)})
        assert ok["isError"] is False
    assert (await session.execute(select(func.count(ChatAction.id)))).scalar_one() == 0


async def test_a_token_cannot_be_scoped_to_a_project_its_owner_cannot_open(session) -> None:
    from fastapi import HTTPException

    owner = await make_user(session)
    mine = await make_user(session)
    foreign = await make_project(session, owner.id)
    with pytest.raises(HTTPException) as err:
        await issue_token(session, mine.id, project_ids=[foreign.id])
    assert err.value.status_code == 404


async def test_a_viewer_owners_agent_proposals_can_never_be_applied(session) -> None:
    from app.modules.erp_chat.actions.base import ActionError

    user = await make_user(session, role="viewer")
    await enable_mcp(session, user.id)
    token, _ = await issue_token(session, user.id, agent_role="coordinator")
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    async with http_client(build_app(session, caller_id=user.id, role="viewer")) as client:
        res = await _call(client, token, "propose_measurement", _measure_args(project, doc))
    assert res["isError"] is False, res
    service = ChatActionService(session)
    viewer = await service.viewer(user.id)
    with pytest.raises(ActionError):
        await service.apply(uuid.UUID(res["structuredContent"]["action_id"]), viewer)
    assert (await session.get(ChatAction, uuid.UUID(res["structuredContent"]["action_id"]))).status == "proposed"
    assert (await session.execute(select(func.count(TakeoffMeasurement.id)))).scalar_one() == 0


# ── Read tools over real rows ───────────────────────────────────────────────


async def test_takeoff_reads_roll_up_and_cite(session) -> None:
    user, token, _ = await _setup(session)
    project = await make_project(session, user.id)
    doc = await _sheet(session, project, user)
    await _confirmed_measurement(session, project, doc)
    session.add(
        TakeoffMeasurement(
            project_id=project.id,
            document_id=str(doc.id),
            page=1,
            type="area",
            group_name="Floor",
            measurement_value=Decimal("2.5"),
            measurement_unit="m2",
            points=RECT,
            is_deduction=True,
            review_status="confirmed",
            source="manual",
            created_by="x",
        )
    )
    await session.flush()
    async with http_client(build_app(session, caller_id=user.id)) as client:
        roll = await _call(client, token, "summarize_takeoff", {"project_id": str(project.id)})
        g = roll["structuredContent"]["groups"][0]
        assert (g["gross"], g["deductions"], g["net"]) == ("42.5", "2.5", "40")
        sheet = await _call(
            client, token, "get_takeoff_sheet", {"project_id": str(project.id), "document_id": str(doc.id), "page": 1}
        )
        assert sheet["structuredContent"]["scale"]["pixels_per_unit"] == 100
        hits = await _call(client, token, "search_sheet_text", {"project_id": str(project.id), "query": "wall height"})
        assert hits["structuredContent"]["hits"][0]["page"] == 1
        lst = await _call(client, token, "list_measurements", {"project_id": str(project.id)})
        assert len(lst["structuredContent"]["measurements"]) == 2
