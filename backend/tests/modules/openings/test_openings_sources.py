"""Opening requests created from a clash, a BCF topic and a markup, and closed when the clash disappears."""

from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

pytestmark = pytest.mark.asyncio

BASE = "/api/v1/openings"


@pytest_asyncio.fixture(scope="module")
async def seeded(project_id, admin_auth):
    """A wall (rated, 200 mm) and a 400 x 300 duct clashing with it on L03."""
    from app.database import async_session_factory
    from app.modules.bcf.models import BCFTopic, BCFViewpoint
    from app.modules.bim_hub.models import BIMElement, BIMModel
    from app.modules.clash.models import ClashIssue, ClashResult, ClashRun
    from app.modules.markups.models import Markup

    pid = uuid.UUID(project_id)
    uid = admin_auth[0]
    tag = uuid.uuid4().hex[:6]
    async with async_session_factory() as s:
        model = BIMModel(project_id=pid, name="Coordination model")
        s.add(model)
        await s.flush()
        wall = BIMElement(
            model_id=model.id,
            stable_id=f"wall-{tag}",
            element_type="IfcWall",
            name="Basic Wall 200",
            storey="L03",
            discipline="architectural",
            properties={"Pset_WallCommon": {"FireRating": "EI 60"}},
            bounding_box={"min_x": 0, "min_y": 0, "min_z": 0, "max_x": 6.0, "max_y": 0.2, "max_z": 3.0},
        )
        duct = BIMElement(
            model_id=model.id,
            stable_id=f"duct-{tag}",
            element_type="IfcDuctSegment",
            name="Supply duct",
            storey="L03",
            discipline="mechanical",
            properties={},
            bounding_box={"min_x": 2.0, "min_y": -2.0, "min_z": 2.0, "max_x": 2.4, "max_y": 3.0, "max_z": 2.3},
        )
        s.add_all([wall, duct])
        await s.flush()
        run = ClashRun(project_id=pid, name="Run 1", created_by=uid, status="completed")
        s.add(run)
        await s.flush()
        issue = ClashIssue(
            project_id=pid,
            signature_hash=f"sig{tag}",
            server_assigned_id=f"CL{tag}",
            first_seen_run_id=run.id,
            last_seen_run_id=run.id,
            status="new",
        )
        s.add(issue)
        await s.flush()
        result = ClashResult(
            run_id=run.id,
            issue_id=issue.id,
            a_element_id=duct.id,
            b_element_id=wall.id,
            a_stable_id=duct.stable_id,
            b_stable_id=wall.stable_id,
            a_model_id=model.id,
            b_model_id=model.id,
            a_name=duct.name,
            b_name=wall.name,
            a_discipline="mechanical",
            b_discipline="architectural",
            a_element_type="IfcDuctSegment",
            b_element_type="IfcWall",
            cx=2.2,
            cy=0.1,
            cz=2.15,
            penetration_m=0.2,
            signature_hash=f"sig{tag}",
        )
        s.add(result)
        topic = BCFTopic(guid=str(uuid.uuid4()), project_id=pid, title="Pipe through slab at grid C4")
        s.add(topic)
        await s.flush()
        s.add(
            BCFViewpoint(
                guid=str(uuid.uuid4()),
                topic_id=topic.id,
                element_stable_ids=[duct.stable_id, wall.stable_id],
                camera={"camera_view_point": {"x": 1, "y": 2, "z": 3}},
                components={},
            )
        )
        markup = Markup(
            project_id=pid,
            type="cloud",
            author_id=uid,
            page=2,
            geometry={"x": 0.4, "y": 0.6},
            text="Cable tray opening 600x150",
        )
        s.add(markup)
        await s.commit()
        return {
            "run_id": run.id,
            "issue_id": issue.id,
            "result_id": result.id,
            "topic_id": topic.id,
            "markup_id": markup.id,
            "wall": wall.stable_id,
            "duct": duct.stable_id,
        }


async def test_from_clash_prefills_host_and_size(client, admin_auth, seeded) -> None:
    _, h = admin_auth
    resp = await client.post(f"{BASE}/from-clash/", json={"result_id": str(seeded["result_id"])}, headers=h)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["source_kind"] == "clash"
    assert body["clash_issue_id"] == str(seeded["issue_id"])
    assert body["host_stable_id"] == seeded["wall"], "the wall is the host, not the duct"
    assert body["penetrating_stable_id"] == seeded["duct"]
    assert body["penetrating_system"] == "duct"
    assert body["shape"] == "rect"
    assert (float(body["width_mm"]), float(body["height_mm"])) == (400.0, 300.0)
    assert float(body["host_thickness_mm"]) == 200.0
    assert body["host_fire_rating"] == "EI 60"
    assert body["firestop_required"] is True
    assert body["level"] == "L03"
    assert body["x"] == pytest.approx(2.2)

    again = await client.post(f"{BASE}/from-clash/", json={"result_id": str(seeded["result_id"])}, headers=h)
    assert again.status_code == 200
    assert again.json()["id"] == body["id"]


async def test_from_bcf_and_markup(client, admin_auth, seeded) -> None:
    _, h = admin_auth
    resp = await client.post(f"{BASE}/from-bcf/", json={"topic_id": str(seeded["topic_id"])}, headers=h)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["source_kind"] == "bcf"
    assert body["host_stable_id"] == seeded["wall"]
    assert body["penetrating_stable_id"] == seeded["duct"]

    resp = await client.post(f"{BASE}/from-markup/", json={"markup_id": str(seeded["markup_id"])}, headers=h)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["source_kind"] == "markup"
    assert body["page"] == 2
    assert (body["sheet_x"], body["sheet_y"]) == (0.4, 0.6)
    assert body["penetrating_system"] == "cable_tray"


async def test_unknown_sources_404(client, admin_auth) -> None:
    _, h = admin_auth
    for path, key in (("from-clash", "result_id"), ("from-bcf", "topic_id"), ("from-markup", "markup_id")):
        resp = await client.post(f"{BASE}/{path}/", json={key: str(uuid.uuid4())}, headers=h)
        assert resp.status_code == 404, path


async def test_clash_gone_auto_resolves(client, admin_auth, project_id, seeded) -> None:
    from app.core.events import event_bus
    from app.database import async_session_factory
    from app.modules.clash.models import ClashIssue
    from app.modules.openings.events import _on_clash_run_completed
    from app.modules.openings.service import auto_resolve_for_run

    assert _on_clash_run_completed in event_bus._handlers["clash.run.completed"]
    _, h = admin_auth
    opening = (await client.post(f"{BASE}/from-clash/", json={"result_id": str(seeded["result_id"])}, headers=h)).json()

    pid = uuid.UUID(project_id)
    new_run = uuid.uuid4()
    async with async_session_factory() as s:
        assert await auto_resolve_for_run(s, pid, new_run) == [], "a live clash keeps its request open"
        issue = await s.get(ClashIssue, seeded["issue_id"])
        issue.status = "resolved"
        await s.commit()
    async with async_session_factory() as s:
        touched = await auto_resolve_for_run(s, pid, new_run)
        await s.commit()
    assert opening["id"] in touched

    body = (await client.get(f"{BASE}/{opening['id']}", headers=h)).json()
    assert body["status"] == "resolved"
    assert body["clash_resolved_run_id"] == str(new_run)
    assert body["history"][-1]["action"] == "clash_resolved"

    async with async_session_factory() as s:
        assert await auto_resolve_for_run(s, pid, uuid.uuid4()) == [], "resolving is done once"


async def test_auto_resolve_keeps_approved_status(client, admin_auth, project_id) -> None:
    from app.database import async_session_factory
    from app.modules.clash.models import ClashIssue, ClashRun
    from app.modules.openings.models import OpeningRequest
    from app.modules.openings.service import auto_resolve_for_run

    pid = uuid.UUID(project_id)
    async with async_session_factory() as s:
        run = ClashRun(project_id=pid, name="Run A", created_by=admin_auth[0], status="completed")
        s.add(run)
        await s.flush()
        issue = ClashIssue(
            project_id=pid,
            signature_hash="sig-approved",
            server_assigned_id="CL-approved",
            first_seen_run_id=run.id,
            last_seen_run_id=run.id,
            status="resolved",
        )
        s.add(issue)
        await s.flush()
        row = OpeningRequest(
            project_id=pid,
            seq=9000,
            number="OPN-9000",
            title="Approved",
            status="approved",
            clash_issue_id=str(issue.id),
            source_kind="clash",
            source_id=str(issue.id),
            history=[],
        )
        s.add(row)
        await s.commit()
        row_id = row.id
    async with async_session_factory() as s:
        touched = await auto_resolve_for_run(s, pid, run.id)
        await s.commit()
        assert str(row_id) in touched
        fresh = await s.get(OpeningRequest, row_id)
        assert fresh.status == "approved"
        assert fresh.clash_resolved_at is not None
