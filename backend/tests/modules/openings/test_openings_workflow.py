"""Opening request workflow over the API: create, validate, submit, decide, build, verify, register."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.asyncio

BASE = "/api/v1/openings"


async def _create(client, header, project_id, **fields):
    body = {"project_id": project_id, "title": "Duct through wall W-12", **fields}
    resp = await client.post(f"{BASE}/", json=body, headers=header)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _move(client, header, opening_id, to_status, note=None):
    return await client.post(
        f"{BASE}/{opening_id}/transition/", json={"to_status": to_status, "note": note}, headers=header
    )


async def test_full_workflow_to_verified(client, admin_auth, project_id) -> None:
    _, h = admin_auth
    created = await _create(
        client,
        h,
        project_id,
        shape="rect",
        width_mm="400",
        height_mm="300",
        clearance_mm="25",
        host_fire_rating="EI 90",
        host_thickness_mm="200",
        level="L02",
        penetrating_system="duct",
    )
    assert created["number"].startswith("OPN-")
    assert created["status"] == "draft"
    assert created["allowed_transitions"] == ["submitted", "withdrawn"]
    assert any(w.get("rule_id") == "openings.fire_rating_on_rated_host" for w in created["validation_warnings"])

    # A rated host without a stated rating cannot be submitted.
    resp = await _move(client, h, created["id"], "submitted")
    assert resp.status_code == 422, resp.text

    resp = await client.patch(
        f"{BASE}/{created['id']}",
        json={"fire_rating_required": "EI 90", "firestop_required": True, "seal_system": "EN 1366-3", "note": "rated"},
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["revision"] == 1

    resp = await _move(client, h, created["id"], "submitted")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["submitted_at"] and body["due_date"]

    assert (await _move(client, h, created["id"], "approved")).status_code == 409
    assert (await _move(client, h, created["id"], "under_review")).status_code == 200
    # A conditional approval must say what changes.
    assert (await _move(client, h, created["id"], "approved_with_changes")).status_code == 422
    resp = await _move(client, h, created["id"], "approved_with_changes", note="Move 50 mm up")
    assert resp.status_code == 200, resp.text
    assert resp.json()["decision_note"] == "Move 50 mm up"

    resp = await _move(client, h, created["id"], "built")
    assert resp.status_code == 200, resp.text
    built = resp.json()
    assert built["inspection_id"], "a fire-rated opening gets its seal inspection when built"

    resp = await _move(client, h, created["id"], "verified")
    assert resp.status_code == 200
    final = resp.json()
    actions = [e["action"] for e in final["history"]]
    assert actions[0] == "created" and "edited" in actions and "handoff:inspection" in actions
    assert [e["to_status"] for e in final["history"] if e["action"] == "status"] == [
        "submitted",
        "under_review",
        "approved_with_changes",
        "built",
        "verified",
    ]

    # Inspection carries the opening back-reference and a seal question.
    from app.database import async_session_factory
    from app.modules.inspections.models import QualityInspection

    async with async_session_factory() as session:
        insp = await session.get(QualityInspection, __import__("uuid").UUID(built["inspection_id"]))
        assert insp.inspection_type == "fire_stopping"
        assert insp.metadata_["opening_id"] == created["id"]
        assert any(item["id"] == "seal" for item in insp.checklist_data)

    # Only drafts can be deleted.
    assert (await client.delete(f"{BASE}/{created['id']}", headers=h)).status_code == 409

    stats = (await client.get(f"{BASE}/stats/", params={"project_id": project_id}, headers=h)).json()
    assert stats["verified"] >= 1
    assert stats["avg_approval_days"] is not None

    register = (await client.get(f"{BASE}/register/", params={"project_id": project_id}, headers=h)).json()["items"]
    assert created["id"] in [r["id"] for r in register]


async def test_size_required_on_submit_and_reject_cycle(client, admin_auth, project_id) -> None:
    _, h = admin_auth
    created = await _create(client, h, project_id, shape="rect", width_mm="300")
    assert (await _move(client, h, created["id"], "submitted")).status_code == 422
    await client.patch(f"{BASE}/{created['id']}", json={"height_mm": "150"}, headers=h)
    assert (await _move(client, h, created["id"], "submitted")).status_code == 200
    assert (await _move(client, h, created["id"], "under_review")).status_code == 200
    assert (await _move(client, h, created["id"], "rejected")).status_code == 422
    resp = await _move(client, h, created["id"], "rejected", note="Beam zone")
    assert resp.status_code == 200
    # Back to draft opens a new revision.
    resp = await _move(client, h, created["id"], "draft")
    assert resp.status_code == 200
    assert resp.json()["revision"] == 2


async def test_round_opening_and_delete_draft(client, admin_auth, project_id) -> None:
    _, h = admin_auth
    created = await _create(client, h, project_id, shape="round", diameter_mm="110", penetrating_system="pipe")
    assert (await client.delete(f"{BASE}/{created['id']}", headers=h)).status_code == 204
    assert (await client.get(f"{BASE}/{created['id']}", headers=h)).status_code == 404


async def test_settings_prefix_and_presets(client, admin_auth, project_id) -> None:
    _, h = admin_auth
    resp = await client.put(
        f"{BASE}/settings/", params={"project_id": project_id}, json={"number_prefix": "pen", "preset": "US"}, headers=h
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["number_prefix"] == "PEN"
    assert body["effective"]["code"] == "US"
    assert body["effective"]["classes"]
    created = await _create(client, h, project_id)
    assert created["number"].startswith("PEN-")

    custom = [{"code": "F 2", "label": "2 hour"}]
    body = (
        await client.put(
            f"{BASE}/settings/", params={"project_id": project_id}, json={"fire_rating_classes": custom}, headers=h
        )
    ).json()
    assert body["effective"]["classes"] == custom and body["effective"]["overridden"] is True
    body = (
        await client.put(
            f"{BASE}/settings/", params={"project_id": project_id}, json={"reset_overrides": True}, headers=h
        )
    ).json()
    assert body["effective"]["overridden"] is False
    codes = [p["code"] for p in (await client.get(f"{BASE}/presets/", headers=h)).json()]
    assert {"ISO", "US", "RU", "KZ", "DE"} <= set(codes)


async def test_exports_register_cde_and_bcf(client, admin_auth, project_id) -> None:
    _, h = admin_auth
    resp = await client.get(f"{BASE}/export/register/", params={"project_id": project_id}, headers=h)
    assert resp.status_code == 200, resp.text
    assert resp.content[:2] == b"PK"
    assert resp.headers["content-language"] == "en"

    resp = await client.post(f"{BASE}/export/register/file/", params={"project_id": project_id}, headers=h)
    assert resp.status_code == 200, resp.text
    first = resp.json()
    again = (await client.post(f"{BASE}/export/register/file/", params={"project_id": project_id}, headers=h)).json()
    assert again["document_id"] == first["document_id"], "a repeat export is a new revision of the same document"

    refs = await client.get(
        "/api/v1/file-references/",
        params={"project_id": project_id, "file_kind": "document", "file_id": first["document_id"]},
        headers=h,
    )
    if refs.status_code == 200:
        payload = refs.json()
        items = payload.get("items", payload) if isinstance(payload, dict) else payload
        assert any(r["target_type"] == "opening_request" for r in items)

    resp = await client.get(f"{BASE}/export/bcf/", params={"project_id": project_id}, headers=h)
    assert resp.status_code == 200, resp.text
    assert int(resp.headers["x-topic-count"]) >= 1
    assert resp.content[:2] == b"PK"


async def test_permissions(client, admin_auth, viewer_auth, editor_auth, project_id, other_user_auth) -> None:
    _, h = admin_auth
    _, viewer = viewer_auth
    _, editor = editor_auth
    _, other = other_user_auth
    created = await _create(client, h, project_id, shape="round", diameter_mm="100")

    resp = await client.post(f"{BASE}/", json={"project_id": project_id, "title": "x"}, headers=viewer)
    assert resp.status_code == 403
    assert (await client.delete(f"{BASE}/{created['id']}", headers=editor)).status_code == 403
    resp = await _move(client, editor, created["id"], "approved")
    assert resp.status_code == 403
    resp = await client.put(f"{BASE}/settings/", params={"project_id": project_id}, json={}, headers=editor)
    assert resp.status_code == 403
    # A manager of another project cannot read this one.
    resp = await client.get(f"{BASE}/{created['id']}", headers=other)
    assert resp.status_code in (403, 404)
    resp = await client.get(f"{BASE}/", params={"project_id": project_id}, headers=other)
    assert resp.status_code in (403, 404)
