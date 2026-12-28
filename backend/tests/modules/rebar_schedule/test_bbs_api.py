# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Manual bar bending schedule API on real PostgreSQL: entry, totals, rules, CSV."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

import app.core.audit_log  # noqa: F401 - registers ActivityLog with Base
from app.dependencies import get_current_user_id, get_current_user_payload, get_session
from app.modules.boq.models import BOQ, Position
from app.modules.construction_control.models import Inspection
from app.modules.documents.models import Sheet
from app.modules.projects.models import Project
from app.modules.rebar_schedule.bbs_validators import register_bbs_rules
from app.modules.rebar_schedule.member_validators import register_member_rules
from app.modules.rebar_schedule.models import BarBendingEntry
from app.modules.rebar_schedule.router import router as rebar_router
from app.modules.users.models import User
from tests._pg import transactional_session

pytestmark = pytest.mark.asyncio

BASE = "/v1/rebar-schedule"


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator:
    register_bbs_rules()
    register_member_rules()
    async with transactional_session() as s:
        yield s


def _app(session, caller: uuid.UUID) -> FastAPI:
    app = FastAPI()
    app.include_router(rebar_router, prefix=BASE)

    async def _session():
        yield session

    async def _uid() -> str:
        return str(caller)

    async def _payload() -> dict:
        return {"sub": str(caller), "role": "admin", "permissions": []}

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_current_user_id] = _uid
    app.dependency_overrides[get_current_user_payload] = _payload
    return app


@asynccontextmanager
async def _http(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_manual_schedule_totals_rules_and_csv(db_session) -> None:
    user = User(email=f"bbs-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="admin")
    db_session.add(user)
    await db_session.flush()
    project = Project(name="BBS test", owner_id=user.id, currency="PKR")
    db_session.add(project)
    await db_session.flush()
    boq = BOQ(project_id=project.id, name="Main")
    db_session.add(boq)
    await db_session.flush()
    steel = Position(boq_id=boq.id, ordinal="05.010", description="Reinforcement", unit="kg", quantity="200")
    db_session.add(steel)
    await db_session.flush()

    async with _http(_app(db_session, user.id)) as c:
        codes = (await c.get(f"{BASE}/shape-codes/")).json()
        assert any(s["code"] == "VIII-A" and s["source"] == "IS 2502:1963, Table VIII, A" for s in codes)

        base = {"project_id": str(project.id), "shape_standard": "BS8666", "boq_position_id": str(steel.id)}
        r = await c.post(
            f"{BASE}/bbs/",
            json={
                **base,
                "member": "Beam B1",
                "bar_mark": "01",
                "diameter_mm": "12",
                "shape_code": "00",
                "dim_a": "6000",
                "members_count": 4,
                "bars_per_member": 10,
                "lap_length_mm": "400",
            },
        )
        assert r.status_code == 201, r.text
        assert r.json()["weight_kg"] == "213.072"

        missing = await c.post(
            f"{BASE}/bbs/",
            json={
                **base,
                "member": "Beam B1",
                "bar_mark": "02",
                "diameter_mm": "10",
                "shape_code": "21",
                "dim_a": "300",
            },
        )
        assert missing.status_code == 422

        dup = await c.post(
            f"{BASE}/bbs/",
            json={**base, "member": "Beam B1", "bar_mark": "01", "diameter_mm": "12", "shape_code": "00", "dim_a": "1"},
        )
        assert dup.status_code == 409

    async with _http(_app(db_session, user.id)) as c:
        schedule = (await c.get(f"{BASE}/bbs/", params={"project_id": str(project.id)})).json()
        assert schedule["totals_by_diameter"][0]["bar_count"] == 40
        assert schedule["total_weight_kg"] == "213.072"

        v = (await c.get(f"{BASE}/bbs/validation/", params={"project_id": str(project.id)})).json()
        ids = {x["rule_id"] for x in v["results"]}
        # 400 mm lap is under 50 x 12 = 600; 213 kg against 200 kg is 6.7 percent over 5.
        assert ids == {"bar_bending_schedule.lap_length_min", "bar_bending_schedule.total_vs_boq"}

        csv = await c.get(f"{BASE}/bbs/export.csv", params={"project_id": str(project.id)})
        assert csv.status_code == 200
        assert "Beam B1,01,BS8666,00,12" in csv.text


async def _project(session) -> tuple[User, Project]:
    user = User(email=f"bbs-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="admin")
    session.add(user)
    await session.flush()
    project = Project(name="Member test", owner_id=user.id, currency="INR")
    session.add(project)
    await session.flush()
    return user, project


def _finding_ids(page: dict) -> set[str]:
    return {f["rule_id"].removeprefix("rebar_member.") for f in page["findings"]}


async def test_member_page_from_schedule_to_a_changed_drawing(db_session) -> None:
    user, project = await _project(db_session)
    sheet = Sheet(project_id=project.id, page_number=1, sheet_number="S-101", sheet_title="Columns", revision="A")
    check = Inspection(project_id=project.id, inspection_number="I-001", inspection_type="inspection", title="C1 rebar")
    db_session.add_all([sheet, check])
    await db_session.flush()
    pid = str(project.id)

    async with _http(_app(db_session, user.id)) as c:
        base = {"project_id": pid, "member": "C1", "shape_standard": "BS8666", "members_count": 4}
        ids = []
        for bar in (
            {"bar_mark": "01", "diameter_mm": "20", "shape_code": "00", "dim_a": "3900", "bars_per_member": 8},
            {
                "bar_mark": "02",
                "diameter_mm": "10",
                "shape_code": "51",
                "dim_a": "320",
                "dim_b": "320",
                "dim_c": "100",
                "bars_per_member": 20,
            },
        ):
            r = await c.post(f"{BASE}/bbs/", json={**base, **bar})
            assert r.status_code == 201, r.text
            ids.append(r.json()["id"])

        # Opened from the schedule before anyone set the member up: the bars are only suggested.
        page = (await c.get(f"{BASE}/members/page/", params={"project_id": pid, "name": "C1"})).json()
        assert page["member"] is None and page["bars"] == [] and len(page["candidates"]) == 2

        options = (await c.get(f"{BASE}/members/options/", params={"project_id": pid})).json()
        assert [s["sheet_number"] for s in options["sheets"]] == ["S-101"]

        r = await c.post(
            f"{BASE}/members/",
            json={
                "project_id": pid,
                "name": "C1",
                "sheet_id": str(sheet.id),
                "width_mm": "400",
                "depth_mm": "400",
                "length_mm": "3000",
                "cover_mm": "40",
                "tie_zones": [
                    {"length_mm": "600", "spacing_mm": "100"},
                    {"length_mm": "1800", "spacing_mm": "200"},
                    {"length_mm": "600", "spacing_mm": "100"},
                ],
                "ties": [{"bar_mark": "02", "per_set": 1}],
                "inspection_ids": [str(check.id)],
                "entry_ids": ids,
            },
        )
        assert r.status_code == 201, r.text
        page = r.json()
        member_id = page["member"]["id"]
        assert page["layout"]["tie_count"] == 22 and page["candidates"] == []
        assert page["tie_checks"][0]["difference"] == -2
        assert _finding_ids(page) == {"tie_count_matches_zones"}
        assert page["drawing"]["state"] == "current" and page["drawing"]["revision"] == "A"
        assert [i["inspection_number"] for i in page["inspections"]] == ["I-001"]

        # The schedule corrected to 22 ties clears the finding and gives the worked total.
        await c.patch(f"{BASE}/bbs/{ids[1]}", json={"bars_per_member": 22})
        page = (await c.get(f"{BASE}/members/page/", params={"project_id": pid, "member_id": member_id})).json()
        assert page["findings"] == [] and page["total_weight_kg"] == "382.650"
        assert [r["pieces"] for r in page["cutting_list"]] == [88, 32]

        # A bar typed as "c1" opens the member C1, as its bars are matched without regard to case.
        lower = (await c.get(f"{BASE}/members/page/", params={"project_id": pid, "name": "c1"})).json()
        assert lower["member"]["id"] == member_id

        duplicate = await c.post(f"{BASE}/members/", json={"project_id": pid, "name": "C1"})
        assert duplicate.status_code == 409

    newer = Sheet(
        project_id=project.id, page_number=1, sheet_number="S-101", revision="B", previous_version_id=sheet.id
    )
    sheet.is_current = False
    db_session.add(newer)
    await db_session.flush()
    async with _http(_app(db_session, user.id)) as c:
        before = page
        page = (await c.get(f"{BASE}/members/page/", params={"project_id": pid, "member_id": member_id})).json()
        assert _finding_ids(page) == {"drawing_current"}
        assert (page["drawing"]["revision"], page["drawing"]["current_revision"]) == ("A", "B")
        assert page["bars"] == before["bars"] and page["layout"] == before["layout"]

        # A person takes over the new revision.
        r = await c.patch(f"{BASE}/members/{member_id}", json={"sheet_id": page["drawing"]["current_sheet_id"]})
        assert r.json()["drawing"]["state"] == "current" and r.json()["drawing"]["revision"] == "B"
        assert len(r.json()["member"]["tie_zones"]) == 3

        # A bar renamed to another member leaves this one and needs a new confirmation.
        renamed = await c.patch(f"{BASE}/bbs/{ids[0]}", json={"member": "C2"})
        assert renamed.json()["member_id"] is None

        assert (await c.delete(f"{BASE}/members/{member_id}")).status_code == 204
        bars = (await c.get(f"{BASE}/bbs/", params={"project_id": pid})).json()["items"]
        assert len(bars) == 2 and all(b["member_id"] is None for b in bars)


async def test_a_bar_of_a_withdrawn_shape_keeps_its_length_until_its_shape_is_entered(db_session) -> None:
    user, project = await _project(db_session)
    old = BarBendingEntry(
        project_id=project.id,
        member="B1",
        bar_mark="01",
        diameter_mm=Decimal("8"),
        shape_standard="IS2502",
        shape_code="F",
        dim_a=Decimal("200"),
        dim_b=Decimal("400"),
        cut_length_mm=Decimal("1265"),
        unit_weight_kg_m=Decimal("0.3951"),
        total_length_m=Decimal("1.265"),
        weight_kg=Decimal("0.500"),
    )
    db_session.add(old)
    await db_session.flush()
    async with _http(_app(db_session, user.id)) as c:
        r = await c.patch(f"{BASE}/bbs/{old.id}", json={"bars_per_member": 10})
        assert r.status_code == 200, r.text
        assert Decimal(r.json()["cut_length_mm"]) == Decimal("1265")
        assert Decimal(r.json()["total_length_m"]) == Decimal("12.65")
        found = (await c.get(f"{BASE}/bbs/validation/", params={"project_id": str(project.id)})).json()["results"]
        assert "bar_bending_schedule.cut_length_current" in {f["rule_id"] for f in found}
        r = await c.patch(f"{BASE}/bbs/{old.id}", json={"shape_code": "VIII-A"})
        assert Decimal(r.json()["cut_length_mm"]) == Decimal("1400")


async def test_member_refuses_links_into_another_project_and_other_callers(db_session) -> None:
    user, project = await _project(db_session)
    _, other = await _project(db_session)
    foreign_sheet = Sheet(project_id=other.id, page_number=1, sheet_number="X-1")
    foreign_check = Inspection(project_id=other.id, inspection_number="I-9", inspection_type="inspection", title="X")
    db_session.add_all([foreign_sheet, foreign_check])
    await db_session.flush()
    async with _http(_app(db_session, user.id)) as c:
        base = {"project_id": str(project.id), "name": "B1"}
        for extra in ({"sheet_id": str(foreign_sheet.id)}, {"inspection_ids": [str(foreign_check.id)]}):
            assert (await c.post(f"{BASE}/members/", json={**base, **extra})).status_code == 422
        assert (await c.post(f"{BASE}/members/", json={**base, "entry_ids": [str(uuid.uuid4())]})).status_code == 404

    stranger = User(email=f"bbs-{uuid.uuid4().hex[:8]}@example.com", hashed_password="x", role="editor")
    db_session.add(stranger)
    await db_session.flush()
    async with _http(_app(db_session, stranger.id)) as c:
        r = await c.get(f"{BASE}/members/page/", params={"project_id": str(project.id), "name": "B1"})
        assert r.status_code in (403, 404)
