"""4D on projects authored in the design tools: linking, autolink, logic check, revision carry-over, cost weights.

The fixture is a real ddc-rev package uploaded through the design API (register_bim_model), as the editor does.
"""

from __future__ import annotations

import copy
import uuid

import pytest

from .conftest import make_project, make_user
from .ddcrev import example_rows, package
from .test_design_revisions import _linked_project, _upload

pytestmark = pytest.mark.asyncio

V2 = "/api/v2/schedules"
BIM = "/api/v1/bim_hub"


def _row(key, etype, ifc, storey, box, **kw):
    r = copy.deepcopy(example_rows()[0])
    nulls = dict.fromkeys(
        ("length_m", "area_m2", "area_gross_m2", "volume_m3", "volume_gross_m3", "weight_kg", "count", "space")
    )
    r.update(
        id=key,
        stable_id=key,
        element_key=key,
        element_type=etype,
        ifc_class=ifc,
        storey=storey,
        type_key=f"{etype.lower()}/t",
        name=etype,
        geometry_hash=(key.encode().hex() + "0" * 16)[:16],
        props=None,
    )
    r.update(nulls)
    r.update(kw)
    r.update(
        zip(("bbox_min_x", "bbox_min_y", "bbox_min_z", "bbox_max_x", "bbox_max_y", "bbox_max_z"), box, strict=True)
    )
    return r


def rows_v1():
    # German category names: only the IFC class tells the rule table what they are.
    return [
        _row("b1/EG/wand/0", "Wand", "IfcWall", "EG", (0, 0, 0, 10, 0.3, 3), volume_m3=3.0),
        _row("b1/EG/wand/1", "Wand", "IfcWall", "EG", (0, 5, 0, 10, 5.3, 3), volume_m3=1.0),
        _row("b1/EG/tuer/0", "Tuer", "IfcDoor", "EG", (4, 0, 0, 5, 0.3, 2.1)),
        _row("b1/EG/raum/0", "Raum", "IfcSpace", "EG", (0, 0, 0, 10, 5, 3)),
        _row("b1/1.OG/decke/0", "Decke", "IfcSlab", "1.OG", (0, 0, 3, 10, 5, 3.2)),
    ]


def rows_v2(v1):
    out = [r for r in v1 if r["element_key"] != "b1/EG/wand/1"]  # removed
    out[0] = {**out[0], "geometry_hash": "aaaaaaaaaaaaaaaa"}  # changed
    out.append(_row("b1/EG/wand/2", "Wand", "IfcWall", "EG", (0, 8, 0, 10, 8.3, 3)))  # added
    return out


async def _upload_rows(client, pid, tok, rows, parent=None, parent_rows=None):
    data, manifest = package(pid, rows, parent_id=parent["revision_id"] if parent else None, parent_rows=parent_rows)
    r = await _upload(client, pid, tok, data)
    assert r.status_code == 201, r.text
    return r.json()


async def _elements(client, h, model_id):
    r = await client.get(f"{BIM}/models/{model_id}/elements/", headers=h)
    assert r.status_code == 200, r.text
    return {e["stable_id"]: e for e in r.json()["items"]}


async def _schedule(pid, names, links=None):
    from app.database import async_session_factory
    from app.modules.schedule.models import Activity, Schedule

    async with async_session_factory() as s:
        sched = Schedule(project_id=pid, name="S")
        s.add(sched)
        await s.flush()
        acts = {}
        for i, (name, start, end) in enumerate(names):
            a = Activity(
                schedule_id=sched.id,
                name=name,
                wbs_code=str(i),
                start_date=start,
                end_date=end,
                duration_days=10,
                progress_pct="0",
                sort_order=i,
            )
            s.add(a)
            await s.flush()
            acts[name] = a.id
        await s.commit()
        return sched.id, acts


async def _set_links(act_id, ids):
    from app.database import async_session_factory
    from app.modules.schedule.models import Activity

    async with async_session_factory() as s:
        (await s.get(Activity, act_id)).bim_element_ids = ids
        await s.commit()


async def _links(act_id):
    from app.database import async_session_factory
    from app.modules.schedule.models import Activity

    async with async_session_factory() as s:
        return list((await s.get(Activity, act_id)).bim_element_ids or [])


async def _env(client):
    uid, h, pid, tok = await _linked_project(client)
    v1 = rows_v1()
    rev1 = await _upload_rows(client, pid, tok, v1)
    return uid, h, pid, tok, v1, rev1


async def test_links_resolve_to_design_elements(client):
    uid, h, pid, tok, v1, rev1 = await _env(client)
    els = await _elements(client, h, rev1["bim_model_id"])
    sid, acts = await _schedule(pid, [("Walls EG", "2026-01-01", "2026-01-10")])
    wall = els["b1/EG/wand/0"]
    assert wall["mesh_ref"] == "b1/EG/wand/0"  # the viewer binds the GLB node by this
    await _set_links(acts["Walls EG"], [wall["id"]])
    found = [r for r in client._transport.app.routes if getattr(r, "path", "").endswith("/activities/by-bim-element/")]
    assert found, "reverse link lookup is mounted"
    r = await client.get(found[0].path, params={"element_id": wall["id"], "project_id": str(pid)}, headers=h)
    assert r.status_code == 200, r.text
    assert [a["name"] for a in r.json()] == ["Walls EG"]
    assert r.json()[0]["bim_element_ids"] == [wall["id"]]


async def test_autolink_maps_design_categories_and_levels(client):
    uid, h, pid, tok, v1, rev1 = await _env(client)
    els = await _elements(client, h, rev1["bim_model_id"])
    sid, acts = await _schedule(
        pid,
        [
            ("Walls EG", "2026-01-01", "2026-01-10"),
            ("Slab 1. OG", "2026-01-11", "2026-01-20"),
            ("Doors ground floor", "2026-01-21", "2026-01-30"),
            ("Walls 1.OG", "2026-02-01", "2026-02-10"),
        ],
    )
    r = await client.post(f"{V2}/{sid}/autolink/preview", json={"model_version_id": rev1["bim_model_id"]}, headers=h)
    assert r.status_code == 200, r.text
    a = {x["activity_name"]: x for x in r.json()["activities"]}
    assert a["Walls EG"]["status"] == "matched" and a["Walls EG"]["matched_count"] == 2
    assert a["Slab 1. OG"]["matched_count"] == 1
    assert a["Doors ground floor"]["matched_count"] == 1
    assert a["Walls 1.OG"]["status"] == "no_elements"
    ap = await client.post(f"{V2}/{sid}/autolink", json={"model_version_id": rev1["bim_model_id"]}, headers=h)
    assert ap.status_code == 200, ap.text
    assert set(await _links(acts["Walls EG"])) == {els["b1/EG/wand/0"]["id"], els["b1/EG/wand/1"]["id"]}


async def test_logic_check_reads_boxes_storeys_and_rooms_of_a_design_model(client):
    uid, h, pid, tok, v1, rev1 = await _env(client)
    els = await _elements(client, h, rev1["bim_model_id"])
    # the door is scheduled before the wall that hosts it
    sid, acts = await _schedule(pid, [("Door", "2026-01-01", "2026-01-05"), ("Wall", "2026-02-01", "2026-02-10")])
    await _set_links(acts["Door"], [els["b1/EG/tuer/0"]["id"]])
    await _set_links(acts["Wall"], [els["b1/EG/wand/0"]["id"]])
    r = await client.get(f"{V2}/{sid}/logic-check", params={"model_version_id": rev1["bim_model_id"]}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["elements"] == 5 and body["linked_elements"] == 2
    assert body["total_findings"] >= 1, body
    assert any(
        f["successor_activity_name"] == "Door" or f["predecessor_activity_name"] == "Wall" for f in body["findings"]
    )
    assert any(room["room_id"] == "b1/EG/raum/0" or room["room"] for room in body["rooms"])


async def test_links_follow_the_next_revision_and_scope_diff_is_reported(client):
    uid, h, pid, tok, v1, rev1 = await _env(client)
    v2 = rows_v2(v1)
    rev2 = await _upload_rows(client, pid, tok, v2, parent=rev1, parent_rows=v1)
    e1 = await _elements(client, h, rev1["bim_model_id"])
    e2 = await _elements(client, h, rev2["bim_model_id"])
    assert e1["b1/EG/wand/0"]["id"] != e2["b1/EG/wand/0"]["id"]
    sid, acts = await _schedule(pid, [("Walls", "2026-01-01", "2026-01-10"), ("Slab", "2026-01-11", "2026-01-20")])
    await _set_links(acts["Walls"], [e1["b1/EG/wand/0"]["id"], e1["b1/EG/wand/1"]["id"]])
    await _set_links(acts["Slab"], [e1["b1/1.OG/decke/0"]["id"]])
    body = {"from_model_id": rev1["bim_model_id"], "to_model_id": rev2["bim_model_id"]}
    pv = await client.post(f"{V2}/{sid}/model-carry/preview", json=body, headers=h)
    assert pv.status_code == 200, pv.text
    p = pv.json()
    assert p["scope"]["added"] == ["b1/EG/wand/2"]
    assert p["scope"]["removed"] == ["b1/EG/wand/1"]
    assert p["scope"]["changed"] == ["b1/EG/wand/0"]
    walls = next(a for a in p["activities"] if a["activity_name"] == "Walls")
    assert walls["carried"] == 1 and walls["removed_keys"] == ["b1/EG/wand/1"]
    assert len(await _links(acts["Walls"])) == 2, "preview writes nothing"
    ap = await client.post(f"{V2}/{sid}/model-carry", json=body, headers=h)
    assert ap.status_code == 200, ap.text
    assert await _links(acts["Walls"]) == [e2["b1/EG/wand/0"]["id"]]
    assert await _links(acts["Slab"]) == [e2["b1/1.OG/decke/0"]["id"]]
    again = (await client.post(f"{V2}/{sid}/model-carry", json=body, headers=h)).json()
    assert again["carried_total"] == 0 and await _links(acts["Slab"]) == [e2["b1/1.OG/decke/0"]["id"]]
    other = await make_project((await make_user(client))[0])
    bad = await client.post(
        f"{V2}/{sid}/model-carry/preview", json={**body, "to_model_id": str(uuid.uuid4())}, headers=h
    )
    assert bad.status_code == 404 and other


async def test_cost_overlay_and_plan_actual_work_on_design_elements(client):
    uid, h, pid, tok, v1, rev1 = await _env(client)
    sid, acts = await _schedule(pid, [("Walls EG", "2026-01-01", "2026-01-31")])
    mv = rev1["bim_model_id"]
    ap = await client.post(f"{V2}/{sid}/autolink", json={"model_version_id": mv}, headers=h)
    assert ap.status_code == 200, ap.text
    pa = await client.get(
        f"{V2}/{sid}/plan-actual", params={"model_version_id": mv, "as_of_date": "2026-01-15"}, headers=h
    )
    assert pa.status_code == 200, pa.text
    row = pa.json()["activities"][0]
    assert sorted(row["element_ids"]) == ["b1/EG/wand/0", "b1/EG/wand/1"]
    from app.modules.schedule.snapshot_cost import pick_weights

    els = await _elements(client, h, mv)
    canon = {k: {"quantities": e["quantities"]} for k, e in els.items()}
    w = pick_weights(canon, ["b1/EG/wand/0", "b1/EG/wand/1"])
    assert w is not None and [float(x) for x in w.values()] == [3.0, 1.0]
