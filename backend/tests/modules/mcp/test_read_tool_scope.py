# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""MCP read tools: which projects, bill and schedule they answer from, and how a client reaches the rest."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.modules.boq.models import BOQ, Position
from app.modules.documents.models import Document
from app.modules.schedule.models import Activity, Schedule
from app.modules.submittals.models import Submittal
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

T0 = datetime(2026, 1, 1, tzinfo=UTC)


async def _call(session, token: str, name: str, **arguments: Any) -> dict[str, Any]:
    async with http_client(build_app(session)) as client:
        resp = await client.post(
            f"{API_PREFIX}/",
            json=rpc("tools/call", {"name": "call_tool", "arguments": {"name": name, "arguments": arguments}}),
            headers=auth(token),
        )
    result = resp.json()["result"]
    assert result["isError"] is False, result
    return result


async def _owner(session):
    user = await make_user(session)
    await enable_mcp(session, user.id)
    return user


async def test_a_token_limited_to_an_old_project_still_sees_it(session) -> None:
    user = await _owner(session)
    old = await make_project(session, user.id, name="Old one")
    old.created_at = T0
    for _ in range(51):
        await make_project(session, user.id)
    await session.flush()
    token, _ = await issue_token(session, user.id, project_ids=[old.id])
    result = await _call(session, token, "list_projects")
    assert [p["name"] for p in result["structuredContent"]["projects"]] == ["Old one"]
    assert result["structuredContent"]["total"] == 1


async def test_get_schedule_takes_the_newest_schedule_that_is_not_archived(session) -> None:
    user = await _owner(session)
    project = await make_project(session, user.id)
    for day, (name, status) in enumerate((("Oldest", "archived"), ("Current", "active"), ("Newest", "archived"))):
        schedule = Schedule(project_id=project.id, name=name, status=status, created_at=T0 + timedelta(days=day))
        session.add(schedule)
        await session.flush()
        session.add_all(
            Activity(
                schedule_id=schedule.id,
                name=f"{name} {n}",
                wbs_code=str(n),
                start_date="2027-03-01",
                end_date="2027-03-05",
                duration_days=5,
                sort_order=n,
            )
            for n in range(3)
        )
    await session.flush()
    token, _ = await issue_token(session, user.id)
    data = (await _call(session, token, "get_schedule", project_id=str(project.id), limit=2))["structuredContent"]
    assert data["schedule"]["name"] == "Current"
    assert data["schedule"]["activities"][0]["is_critical"] is None
    assert data["schedule"]["critical_path"] is None
    assert data["page"]["next_offset"] == 2
    rest = await _call(session, token, "get_schedule", project_id=str(project.id), limit=2, offset=2)
    assert [a["name"] for a in rest["structuredContent"]["schedule"]["activities"]] == ["Current 2"]


async def test_get_boq_marks_the_current_bills_and_adds_them_up(session) -> None:
    user = await _owner(session)
    project = await make_project(session, user.id)
    for day, (name, status) in enumerate((("Shell", "draft"), ("Fit-out", "draft"), ("Old", "archived"))):
        boq = BOQ(project_id=project.id, name=name, status=status, created_at=T0 + timedelta(days=day))
        session.add(boq)
        await session.flush()
        session.add_all(
            Position(
                boq_id=boq.id,
                ordinal=f"0{n}",
                description=f"{name} row {n}",
                unit="m",
                quantity="1",
                unit_rate="50",
                total="50",
                sort_order=n,
            )
            for n in range(1, 3)
        )
    await session.flush()
    token, _ = await issue_token(session, user.id)
    result = await _call(session, token, "get_boq", project_id=str(project.id), limit=1)
    data = result["structuredContent"]
    assert data["boq"]["name"] == "Fit-out"
    assert {b["name"]: b["current"] for b in data["boqs"]} == {"Shell": True, "Fit-out": True, "Old": False}
    assert float(data["current_grand_total"]) == 200
    assert data["page"]["next_offset"] == 1
    assert "Shell" in result["content"][0]["text"]
    found = await _call(session, token, "search_boq", project_id=str(project.id), query="row", limit=2)
    assert found["structuredContent"]["page"]["total"] == 6
    assert found["structuredContent"]["page"]["next_offset"] == 2
    compared = await _call(session, token, "compare_boq_with_takeoff", project_id=str(project.id))
    assert {b["name"] for b in compared["structuredContent"]["boqs"]} == {"Shell", "Fit-out"}


async def test_an_item_without_a_due_date_is_not_reported_as_on_time(session) -> None:
    user = await _owner(session)
    project = await make_project(session, user.id)
    for number, due in (("S-1", "2020-01-01"), ("S-2", None)):
        session.add(
            Submittal(
                project_id=project.id,
                submittal_number=number,
                title=number,
                submittal_type="shop_drawing",
                status="submitted",
                date_required=due,
            )
        )
    await session.flush()
    token, _ = await issue_token(session, user.id)
    data = (await _call(session, token, "get_site_issues_summary", project_id=str(project.id)))["structuredContent"]
    assert {i["number"]: i["overdue"] for i in data["submittals"]["open_items"]} == {"S-1": True, "S-2": None}


async def test_documents_beyond_the_page_are_reachable(session) -> None:
    user = await _owner(session)
    project = await make_project(session, user.id)
    session.add_all(
        Document(project_id=project.id, name=f"D{n}.pdf", category="drawing", file_path=f"d{n}.pdf") for n in range(3)
    )
    await session.flush()
    token, _ = await issue_token(session, user.id)
    first = (await _call(session, token, "list_documents", project_id=str(project.id), limit=2))["structuredContent"]
    assert (first["total"], first["page"]["next_offset"]) == (3, 2)
    rest = await _call(session, token, "list_documents", project_id=str(project.id), limit=2, offset=2)
    names = {d["name"] for d in (*first["documents"], *rest["structuredContent"]["documents"])}
    assert names == {"D0.pdf", "D1.pdf", "D2.pdf"}
