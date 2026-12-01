"""Site walks against PostgreSQL: panorama upload, ordering, repeat and compare, issues, pins, links, permissions."""

from __future__ import annotations

import io
import uuid

import pytest
from httpx import AsyncClient

from tests.modules.photos.test_logic import _jpeg

BASE = "/api/v1/photos"
WALKS = f"{BASE}/walks"


def _pano(size: tuple[int, int] = (4096, 2048)) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("L", size, 128).save(buf, format="JPEG")
    return buf.getvalue()


async def _sheet(project_id: str) -> str:
    from app.database import async_session_factory
    from app.modules.documents.models import Document

    async with async_session_factory() as session:
        doc = Document(project_id=uuid.UUID(project_id), name="L01 floor plan.pdf")
        session.add(doc)
        await session.commit()
        return str(doc.id)


async def _walk(client, header, project_id, **extra) -> dict:
    body = {"project_id": project_id, "title": "Level 1 weekly", "walk_date": "2026-11-02", **extra}
    resp = await client.post(f"{WALKS}/", json=body, headers=header)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _point(client, header, walk_id, x, y, **extra) -> dict:
    resp = await client.post(f"{WALKS}/{walk_id}/points/", json={"x": x, "y": y, **extra}, headers=header)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _capture(client, header, walk_id, point_id, content=None, heading=None) -> dict:
    data = {"heading_deg": str(heading)} if heading is not None else {}
    resp = await client.post(
        f"{WALKS}/{walk_id}/points/{point_id}/capture/",
        files=[("file", ("pano.jpg", content or _pano(), "image/jpeg"))],
        data=data,
        headers=header,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_large_panorama_upload_is_detected_and_previewed(client: AsyncClient, admin_auth, project_id):
    _, header = admin_auth
    big = _pano((12000, 6000))  # 72 MP: above the ordinary photo cap
    resp = await client.post(
        f"{BASE}/upload/?project_id={project_id}", files=[("files", ("big.jpg", big, "image/jpeg"))], headers=header
    )
    assert resp.status_code == 201, resp.text
    photo = resp.json()["items"][0]
    assert photo["is_panorama"] is True and photo["projection"] == "equirectangular"
    assert photo["preview_url"].endswith(f"/{photo['id']}/preview/")
    preview = await client.get(f"{BASE}/{photo['id']}/preview/", headers=header)
    assert preview.status_code == 200 and len(preview.content) < len(big)

    flat = (
        await client.post(
            f"{BASE}/upload/?project_id={project_id}",
            files=[("files", ("f.jpg", _jpeg(), "image/jpeg"))],
            headers=header,
        )
    ).json()["items"][0]
    assert flat["is_panorama"] is False and flat["preview_url"] is None
    marked = await client.patch(f"{BASE}/{flat['id']}/", json={"is_panorama": True}, headers=header)
    assert marked.json()["is_panorama"] is True and marked.json()["panorama_source"] == "manual"


@pytest.mark.asyncio
async def test_walk_routes_are_not_shadowed_and_points_keep_their_order(client: AsyncClient, admin_auth, project_id):
    _, header = admin_auth
    listing = await client.get(f"{WALKS}/?project_id={project_id}", headers=header)
    assert listing.status_code == 200
    walk = await _walk(client, header, project_id, zone="Zone A")
    a = await _point(client, header, walk["id"], 0.2, 0.5, heading_deg=90)
    b = await _point(client, header, walk["id"], 0.6, 0.5)
    c = await _point(client, header, walk["id"], 0.6, 0.1, station="Lobby")
    assert [p["station"] for p in (a, b, c)] == ["P1", "P2", "Lobby"]
    assert a["zone"] == "Zone A"
    dup = await client.post(f"{WALKS}/{walk['id']}/points/", json={"x": 0.1, "y": 0.1, "station": "P1"}, headers=header)
    assert dup.status_code == 409

    got = (await client.get(f"{WALKS}/{walk['id']}/", headers=header)).json()
    assert [p["station"] for p in got["points"]] == ["P1", "P2", "Lobby"]
    assert got["points"][0]["hotspots"][0]["yaw_deg"] == pytest.approx(0.0)

    order = [c["id"], a["id"], b["id"]]
    reordered = await client.post(f"{WALKS}/{walk['id']}/points/reorder/", json={"point_ids": order}, headers=header)
    assert reordered.status_code == 200 and [p["id"] for p in reordered.json()] == order
    assert [p["seq"] for p in reordered.json()] == [1, 2, 3]
    bad = await client.post(f"{WALKS}/{walk['id']}/points/reorder/", json={"point_ids": order[:2]}, headers=header)
    assert bad.status_code == 422

    off = await client.patch(f"{WALKS}/{walk['id']}/points/{b['id']}/", json={"x": 1.4}, headers=header)
    assert off.status_code == 200
    report = (await client.get(f"{WALKS}/{walk['id']}/validation/", headers=header)).json()
    rules = {f["rule_id"] for f in report["findings"]}
    assert {"site_walks.point_on_sheet", "site_walks.heading_present"} <= rules


@pytest.mark.asyncio
async def test_repeat_and_compare_the_same_station_across_dates(client: AsyncClient, admin_auth, project_id):
    _, header = admin_auth
    first = await _walk(client, header, project_id, title="Core walk")
    p1 = await _point(client, header, first["id"], 0.3, 0.3, heading_deg=0)
    captured = await _capture(client, header, first["id"], p1["id"], heading=45)
    assert captured["photo"]["is_panorama"] is True and captured["heading_deg"] == 45
    assert (await client.get(f"{WALKS}/{first['id']}/", headers=header)).json()["status"] == "in_progress"
    done = await client.post(f"{WALKS}/{first['id']}/complete/", headers=header)
    assert done.json()["status"] == "completed"

    second = (
        await client.post(f"{WALKS}/{first['id']}/repeat/", json={"walk_date": "2026-11-09"}, headers=header)
    ).json()
    assert second["route_key"] == first["route_key"] and second["repeat_count"] == 2
    assert [p["station"] for p in second["points"]] == ["P1"] and second["points"][0]["photo"] is None
    q1 = second["points"][0]
    await _capture(client, header, second["id"], q1["id"])

    hist = (await client.get(f"{WALKS}/{second['id']}/points/{q1['id']}/history/", headers=header)).json()
    assert hist["station"] == "P1"
    assert [i["walk_date"] for i in hist["items"]] == ["2026-11-02", "2026-11-09"]
    assert all(i["point"]["photo"] for i in hist["items"])

    by_route = (
        await client.get(f"{WALKS}/?project_id={project_id}&route_key={first['route_key']}", headers=header)
    ).json()
    assert by_route["total"] == 2
    unknown = await client.post(
        f"{WALKS}/",
        json={"project_id": project_id, "title": "x", "walk_date": "2026-11-09", "route_key": "ab" * 8},
        headers=header,
    )
    assert unknown.status_code == 404


@pytest.mark.asyncio
async def test_issues_pins_and_links_from_a_point(client: AsyncClient, admin_auth, project_id):
    from app.database import async_session_factory
    from app.modules.ncr.models import NCR
    from app.modules.punchlist.models import PunchItem

    _, header = admin_auth
    sheet = await _sheet(project_id)
    walk = await _walk(client, header, project_id, document_id=sheet, page=1)
    point = await _point(client, header, walk["id"], 0.4, 0.6, heading_deg=90)
    photo_id = (await _capture(client, header, walk["id"], point["id"]))["photo_id"]
    view = {"yaw_deg": 30, "pitch_deg": -10, "fov_deg": 75}

    punch = await client.post(
        f"{WALKS}/{walk['id']}/points/{point['id']}/issues/punch/",
        json={"title": "Missing fire stopping", "view": view},
        headers=header,
    )
    assert punch.status_code == 201, punch.text
    ncr = await client.post(
        f"{WALKS}/{walk['id']}/points/{point['id']}/issues/ncr/",
        json={"title": "Rebar cover too thin", "severity": "major", "view": view},
        headers=header,
    )
    assert ncr.status_code == 201, ncr.text
    rfi = await client.post(
        f"{WALKS}/{walk['id']}/points/{point['id']}/issues/rfi/", json={"title": "Duct clash?"}, headers=header
    )
    assert rfi.status_code == 201, rfi.text
    issues = rfi.json()["point"]["issues"]
    assert [i["kind"] for i in issues] == ["punch", "ncr", "rfi"]
    assert issues[0]["bearing_deg"] == pytest.approx(120.0)

    async with async_session_factory() as session:
        item = await session.get(PunchItem, uuid.UUID(punch.json()["id"]))
        assert item.document_id == sheet and item.location_x == pytest.approx(0.4)
        assert item.metadata_["site_walk"]["photo_id"] == photo_id
        assert item.metadata_["site_walk"]["yaw_deg"] == 30
        assert any(photo_id in p for p in item.photos)
        ncr_row = await session.get(NCR, uuid.UUID(ncr.json()["id"]))
        assert ncr_row.metadata_["site_walk"]["bearing_deg"] == pytest.approx(120.0)

    for kind, target in (("punch_item", punch.json()["id"]), ("ncr", ncr.json()["id"]), ("rfi", rfi.json()["id"])):
        linked = await client.get(f"{BASE}/by-target/?project_id={project_id}&kind={kind}&id={target}", headers=header)
        assert photo_id in [p["id"] for p in linked.json()["items"]], kind

    pin = await client.post(f"{WALKS}/{walk['id']}/points/{point['id']}/pin/", json={"view": view}, headers=header)
    assert pin.status_code == 201 and pin.json()["document_id"] == sheet

    kpis = (await client.get(f"{WALKS}/kpis/?project_id={project_id}&weeks=52", headers=header)).json()
    assert kpis["issues_raised"] >= 3 and kpis["walks_in_period"] >= 1

    no_sheet = await _walk(client, header, project_id)
    loose = await _point(client, header, no_sheet["id"], 0.5, 0.5)
    resp = await client.post(f"{WALKS}/{no_sheet['id']}/points/{loose['id']}/pin/", json={}, headers=header)
    assert resp.status_code == 409


@pytest.mark.asyncio
async def test_walk_feeds_a_progress_entry_or_diary(client: AsyncClient, admin_auth, project_id):
    _, header = admin_auth
    walk = await _walk(client, header, project_id)
    point = await _point(client, header, walk["id"], 0.5, 0.5)
    photo_id = (await _capture(client, header, walk["id"], point["id"]))["photo_id"]
    await _point(client, header, walk["id"], 0.6, 0.5)  # not captured: skipped
    missing = await client.post(
        f"{WALKS}/{walk['id']}/links/", json={"target_kind": "diary", "target_id": str(uuid.uuid4())}, headers=header
    )
    assert missing.status_code == 404
    from app.database import async_session_factory
    from app.modules.daily_diary.models import DailyDiary

    async with async_session_factory() as session:
        diary = DailyDiary(project_id=uuid.UUID(project_id), diary_date="2026-11-02")
        session.add(diary)
        await session.commit()
        diary_id = str(diary.id)
    fed = await client.post(
        f"{WALKS}/{walk['id']}/links/", json={"target_kind": "diary", "target_id": diary_id}, headers=header
    )
    assert fed.status_code == 200 and fed.json()["linked"] == 1
    linked = await client.get(f"{BASE}/by-target/?project_id={project_id}&kind=diary&id={diary_id}", headers=header)
    assert [p["id"] for p in linked.json()["items"]] == [photo_id]


@pytest.mark.asyncio
async def test_walk_permissions(client: AsyncClient, admin_auth, project_id, role_headers, outsider_header):
    _, header = admin_auth
    viewer, editor, manager = role_headers["viewer"], role_headers["editor"], role_headers["manager"]
    walk = await _walk(client, header, project_id)
    point = await _point(client, header, walk["id"], 0.5, 0.5)

    assert (await client.get(f"{WALKS}/{walk['id']}/", headers=viewer)).status_code == 200
    body = {"project_id": project_id, "title": "v", "walk_date": "2026-11-02"}
    assert (await client.post(f"{WALKS}/", json=body, headers=viewer)).status_code == 403
    assert (
        await client.post(f"{WALKS}/{walk['id']}/points/", json={"x": 0.1, "y": 0.1}, headers=viewer)
    ).status_code == 403
    issue = await client.post(
        f"{WALKS}/{walk['id']}/points/{point['id']}/issues/punch/", json={"title": "v"}, headers=viewer
    )
    assert issue.status_code == 403

    assert (await client.post(f"{WALKS}/", json=body, headers=editor)).status_code == 201
    assert (await client.delete(f"{WALKS}/{walk['id']}/", headers=editor)).status_code == 403
    assert (await client.delete(f"{WALKS}/{walk['id']}/", headers=manager)).status_code == 204
    assert (await client.get(f"{WALKS}/{walk['id']}/", headers=manager)).status_code == 404

    other = await _walk(client, header, project_id)
    assert (await client.get(f"{WALKS}/{other['id']}/", headers=outsider_header)).status_code in (403, 404)
    assert (await client.get(f"{WALKS}/?project_id={project_id}", headers=outsider_header)).status_code in (403, 404)
