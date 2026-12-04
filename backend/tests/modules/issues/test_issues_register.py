"""Issues register: aggregation, permissions, filters, staleness, guest links."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest_asyncio
from httpx import AsyncClient

TODAY = datetime.now(tz=UTC).date()


async def _documents(project_id: str) -> tuple[str, str, str]:
    """A superseded revision C, its current revision E, and a folder holding E."""
    from app.database import async_session_factory
    from app.modules.documents.models import Document, DocumentFolder

    async with async_session_factory() as session:
        folder = DocumentFolder(project_id=uuid.UUID(project_id), code="WIP", name="Work in progress")
        session.add(folder)
        await session.flush()
        old = Document(
            project_id=uuid.UUID(project_id),
            name="A-101.pdf",
            category="drawing",
            file_path="",
            uploaded_by="test",
            revision_code="C",
            is_current_revision=False,
        )
        session.add(old)
        await session.flush()
        new = Document(
            project_id=uuid.UUID(project_id),
            name="A-101.pdf",
            category="drawing",
            file_path="",
            uploaded_by="test",
            revision_code="E",
            is_current_revision=True,
            parent_document_id=old.id,
            folder_id=folder.id,
        )
        session.add(new)
        await session.commit()
        return str(old.id), str(new.id), str(folder.id)


@pytest_asyncio.fixture(scope="module")
async def seeded(client: AsyncClient, admin_auth, project_id: str) -> dict:
    uid, h = admin_auth
    old_doc, new_doc, folder = await _documents(project_id)
    overdue = (TODAY - timedelta(days=3)).isoformat()
    punch = await client.post(
        "/api/v1/punchlist/items/",
        json={
            "project_id": project_id,
            "title": "Missing fire stopping",
            "priority": "high",
            "assigned_to": uid,
            "due_date": overdue,
            "document_id": old_doc,
        },
        headers=h,
    )
    assert punch.status_code == 201, punch.text
    ncr = await client.post(
        "/api/v1/ncr/",
        json={
            "project_id": project_id,
            "title": "Rebar cover",
            "description": "Cover below spec",
            "ncr_type": "workmanship",
            "severity": "major",
            "document_id": new_doc,
        },
        headers=h,
    )
    assert ncr.status_code == 201, ncr.text
    rfi = await client.post(
        "/api/v1/rfi/",
        json={"project_id": project_id, "subject": "Door schedule", "question": "Which hardware set?"},
        headers=h,
    )
    assert rfi.status_code == 201, rfi.text
    topic = await client.post(
        "/api/v1/tasks/",
        json={"project_id": project_id, "title": "Ceiling clash at grid C4", "task_type": "topic"},
        headers=h,
    )
    assert topic.status_code == 201, topic.text
    todo = await client.post(
        "/api/v1/tasks/",
        json={"project_id": project_id, "title": "Order coffee", "task_type": "task"},
        headers=h,
    )
    assert todo.status_code == 201, todo.text
    return {
        "punch": punch.json()["id"],
        "ncr": ncr.json()["id"],
        "rfi": rfi.json()["id"],
        "topic": topic.json()["id"],
        "todo": todo.json()["id"],
        "old_doc": old_doc,
        "new_doc": new_doc,
        "folder": folder,
        "uid": uid,
    }


async def _list(client: AsyncClient, h: dict, project_id: str, **params) -> dict:
    q = "&".join(f"{k}={x}" for k, v in params.items() for x in (v if isinstance(v, list) else [v]))
    resp = await client.get(f"/api/v1/issues/?project_id={project_id}&{q}", headers=h)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_register_unions_every_source(client, admin_auth, project_id, seeded) -> None:
    _, h = admin_auth
    body = await _list(client, h, project_id)
    ids = {i["id"] for i in body["items"]}
    assert f"punch:{seeded['punch']}" in ids
    assert f"ncr:{seeded['ncr']}" in ids
    assert f"rfi:{seeded['rfi']}" in ids
    assert f"task:{seeded['topic']}" in ids
    assert f"task:{seeded['todo']}" not in ids, "a plain to-do is not an issue"
    states = {s["source"]: s["status"] for s in body["sources"]}
    assert all(v == "ok" for v in states.values()), states
    assert body["counts"]["by_source"]["punch"] == 1
    assert body["total"] == len(body["items"])
    rfi = next(i for i in body["items"] if i["source"] == "rfi")
    assert rfi["deep_link"] == f"/rfi/{seeded['rfi']}"


async def test_paging_keeps_counts_over_the_whole_set(client, admin_auth, project_id, seeded) -> None:
    _, h = admin_auth
    body = await _list(client, h, project_id, limit=1)
    assert len(body["items"]) == 1
    assert body["total"] >= 4
    assert body["counts"]["total"] == body["total"]
    # Priority sort: the high punch item comes before the rest.
    assert body["items"][0]["source"] == "punch"


async def test_filters(client, admin_auth, project_id, seeded) -> None:
    _, h = admin_auth
    overdue = await _list(client, h, project_id, overdue="true")
    assert [i["id"] for i in overdue["items"]] == [f"punch:{seeded['punch']}"]
    mine = await _list(client, h, project_id, assigned_to_me="true")
    assert {i["source"] for i in mine["items"]} == {"punch"}
    issued = await _list(client, h, project_id, issued_by_me="true")
    assert f"rfi:{seeded['rfi']}" in {i["id"] for i in issued["items"]}
    rfis = await _list(client, h, project_id, source="rfi")
    assert {i["source"] for i in rfis["items"]} == {"rfi"}
    by_doc = await _list(client, h, project_id, document_id=seeded["new_doc"])
    assert [i["id"] for i in by_doc["items"]] == [f"ncr:{seeded['ncr']}"]
    text = await _list(client, h, project_id, q="fire")
    assert [i["source"] for i in text["items"]] == ["punch"]
    closed_only = await _list(client, h, project_id, status="closed")
    assert closed_only["items"] == []


async def test_staleness_against_the_current_revision(client, admin_auth, project_id, seeded) -> None:
    _, h = admin_auth
    body = await _list(client, h, project_id, source="punch")
    s = body["items"][0]["staleness"]
    assert s == {
        "raised_label": "C",
        "current_label": "E",
        "current_document_id": seeded["new_doc"],
        "is_stale": True,
    }
    ncr = (await _list(client, h, project_id, source="ncr"))["items"][0]["staleness"]
    assert ncr["is_stale"] is False and ncr["raised_label"] == "E"
    stale = await _list(client, h, project_id, stale_only="true")
    assert [i["source"] for i in stale["items"]] == ["punch"]


async def test_outsider_is_refused(client, other_user_auth, project_id, seeded) -> None:
    _, h = other_user_auth
    resp = await client.get(f"/api/v1/issues/?project_id={project_id}", headers=h)
    assert resp.status_code in (403, 404)


async def test_kpis_and_checks(client, admin_auth, project_id, seeded) -> None:
    _, h = admin_auth
    k = await client.get(f"/api/v1/issues/kpis/?project_id={project_id}", headers=h)
    assert k.status_code == 200, k.text
    body = k.json()
    assert body["overdue"] == 1 and body["open"] >= 4
    assert body["by_source"]["punch"]["overdue"] == 1
    c = await client.get(f"/api/v1/issues/checks/?project_id={project_id}", headers=h)
    assert c.status_code == 200, c.text
    rules = {f["rule_id"] for f in c.json()["failed"]}
    assert {"issues.overdue_open", "issues.stale_revision"} <= rules


async def test_saved_view_and_export_filed_as_document(client, admin_auth, project_id, seeded) -> None:
    _, h = admin_auth
    v = await client.post(
        "/api/v1/issues/views/",
        json={"project_id": project_id, "name": "Overdue", "filters": {"overdue": True}, "sort": "due"},
        headers=h,
    )
    assert v.status_code == 201, v.text
    views = await client.get(f"/api/v1/issues/views/?project_id={project_id}", headers=h)
    assert [x["name"] for x in views.json()] == ["Overdue"] and views.json()[0]["is_mine"]
    for fmt in ("xlsx", "pdf"):
        e = await client.post(
            "/api/v1/issues/export/",
            json={"project_id": project_id, "format": fmt, "view_id": v.json()["id"]},
            headers=h,
        )
        assert e.status_code == 200, e.text
        assert e.json()["rows"] == 1
        doc = await client.get(f"/api/v1/documents/{e.json()['document_id']}", headers=h)
        assert doc.status_code == 200, doc.text


async def _expire(link_id: str) -> None:
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.documents.share_models import DocumentShareLink

    async with async_session_factory() as session:
        await session.execute(
            update(DocumentShareLink)
            .where(DocumentShareLink.id == uuid.UUID(link_id))
            .values(expires_at=datetime.now(tz=UTC) - timedelta(minutes=1))
        )
        await session.commit()


async def test_issue_set_share_view_only(client, admin_auth, project_id, seeded) -> None:
    _, h = admin_auth
    r = await client.post(
        "/api/v1/issues/share-links/",
        json={"project_id": project_id, "filters": {"sources": ["punch", "rfi"]}, "password": "s3cret!"},
        headers=h,
    )
    assert r.status_code == 201, r.text
    link = r.json()
    assert link["scope"] == "issue_set" and link["permission"] == "view"
    token = link["public_url"].rsplit("/", 1)[-1]
    info = await client.get(f"/api/v1/issues/public/{token}/")
    assert info.json()["requires_password"] is True
    assert (await client.post(f"/api/v1/issues/public/{token}/issues/", json={})).status_code == 401
    listed = await client.post(f"/api/v1/issues/public/{token}/issues/", json={"password": "s3cret!"})
    assert listed.status_code == 200, listed.text
    assert {i["source"] for i in listed.json()["items"]} == {"punch", "rfi"}
    assert "assignee" not in listed.json()["items"][0]
    issue = f"rfi:{seeded['rfi']}"
    denied = await client.post(
        f"/api/v1/issues/public/{token}/issues/{issue}/responses/",
        json={"password": "s3cret!", "guest_name": "G", "guest_email": "g@ext.io", "body": "hi"},
    )
    assert denied.status_code == 403
    # A document route never serves an issue-set token.
    assert (await client.get(f"/api/v1/documents/share-links/{token}/file/?password=s3cret!")).status_code == 404
    events = await client.get(f"/api/v1/issues/share-links/{link['id']}/events/", headers=h)
    assert {"view", "denied"} <= {e["action"] for e in events.json()["items"]}
    assert (await client.delete(f"/api/v1/issues/share-links/{link['id']}/", headers=h)).status_code == 204
    gone = await client.post(f"/api/v1/issues/public/{token}/issues/", json={"password": "s3cret!"})
    assert gone.status_code == 404


async def test_guest_response_is_recorded_and_scoped(client, admin_auth, project_id, seeded) -> None:
    _, h = admin_auth
    r = await client.post(
        "/api/v1/issues/share-links/",
        json={"project_id": project_id, "filters": {"sources": ["rfi"]}, "permission": "respond"},
        headers=h,
    )
    link = r.json()
    token = link["public_url"].rsplit("/", 1)[-1]
    issue = f"rfi:{seeded['rfi']}"
    resp = await client.post(
        f"/api/v1/issues/public/{token}/issues/{issue}/responses/",
        json={"guest_name": "Ann Guest", "guest_email": "Ann@Ext.io", "guest_company": "Hardware Ltd", "body": "Set 4"},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["kind"] == "response"
    outside = await client.post(
        f"/api/v1/issues/public/{token}/issues/punch:{seeded['punch']}/responses/",
        json={"guest_name": "Ann", "guest_email": "ann@ext.io", "body": "x"},
    )
    assert outside.status_code == 404, "an issue outside the shared set"
    team = await client.get(f"/api/v1/issues/guest-responses/?project_id={project_id}&issue_id={issue}", headers=h)
    row = team.json()["items"][0]
    assert row["guest_email"] == "ann@ext.io" and row["guest_company"] == "Hardware Ltd"
    listed = (await client.get(f"/api/v1/issues/?project_id={project_id}&source=rfi", headers=h)).json()
    assert listed["items"][0]["guest_responses"] == 1
    events = (await client.get(f"/api/v1/issues/share-links/{link['id']}/events/", headers=h)).json()["items"]
    respond = next(e for e in events if e["action"] == "respond")
    assert respond["guest_email"] == "ann@ext.io" and respond["target_id"] == issue
    ack = await client.post(f"/api/v1/issues/guest-responses/{row['id']}/acknowledge/", headers=h)
    assert ack.json()["acknowledged"] is True
    await _expire(link["id"])
    expired = await client.post(f"/api/v1/issues/public/{token}/issues/", json={})
    assert expired.status_code == 404
    assert (await client.get(f"/api/v1/issues/public/{token}/")).json()["expired"] is True


async def test_guest_response_notifies_assignee(client, admin_auth, project_id, seeded) -> None:
    from app.core.events import Event
    from app.modules.issues.events import _on_guest_response

    uid = seeded["uid"]
    await _on_guest_response(
        Event(
            name="issues.guest_response.created",
            data={
                "project_id": project_id,
                "source": "punch",
                "source_id": seeded["punch"],
                "guest_name": "Ann",
                "guest_company": "Hardware Ltd",
                "title": "Missing fire stopping",
                "assignee": uid,
            },
        )
    )
    from sqlalchemy import select

    from app.database import async_session_factory
    from app.modules.notifications.models import Notification

    async with async_session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(Notification).where(
                        Notification.user_id == uuid.UUID(uid),
                        Notification.notification_type == "issue_guest_response",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert ("punch", seeded["punch"]) in {(r.entity_type, r.entity_id) for r in rows}


async def test_folder_share_serves_only_its_subtree(client, admin_auth, project_id, seeded) -> None:
    _, h = admin_auth
    r = await client.post(f"/api/v1/documents/folders/{seeded['folder']}/share-links/", json={}, headers=h)
    assert r.status_code == 201, r.text
    token = r.json()["url"].rsplit("/", 1)[-1]
    info = await client.get(f"/api/v1/documents/share-links/{token}/")
    assert info.json()["scope"] == "folder" and info.json()["filename"] == "Work in progress"
    listing = await client.post(f"/api/v1/documents/share-links/{token}/folder/", json={})
    assert [f["id"] for f in listing.json()["files"]] == [seeded["new_doc"]]
    inside_url = listing.json()["files"][0]["download_url"]
    sig = inside_url.rsplit("sig=", 1)[-1]
    outside_url = f"/api/v1/documents/share-links/{token}/folder/{seeded['old_doc']}/file/"
    # The file route needs a grant, and a grant minted for one file opens no other.
    assert (await client.get(outside_url)).status_code == 422
    assert (await client.get(outside_url, params={"sig": sig})).status_code == 404
    # The single-document routes refuse a folder token.
    assert (await client.post(f"/api/v1/documents/share-links/{token}/access/", json={})).status_code == 404
    events = await client.get(f"/api/v1/documents/share-links/by-id/{r.json()['id']}/events/", headers=h)
    assert [e["action"] for e in events.json()["items"]] == ["view"]


def test_week_bounds_follow_the_country_preset() -> None:
    from app.modules.issues.presets import preset_for, week_bounds

    wed = date(2026, 12, 2)
    assert week_bounds(wed, preset_for("DE")["week_start"]) == (date(2026, 11, 30), date(2026, 12, 6))
    assert week_bounds(wed, preset_for("US")["week_start"]) == (date(2026, 11, 29), date(2026, 12, 5))
    assert preset_for("XX") == preset_for(None) == preset_for("generic")
    assert preset_for("uk") == preset_for("GB")


async def test_issue_kpis_skip_sources_the_viewer_cannot_read(
    client, admin_auth, other_user_auth, project_id, seeded, monkeypatch
) -> None:
    from app.core.audit_log import AuditContext, reset_audit_context, set_audit_context
    from app.core.permissions import permission_registry
    from app.database import async_session_factory
    from app.modules.bi_dashboards import kpis as bi_kpis

    async with async_session_factory() as session:
        system = await bi_kpis.compute("issues_open", session, project_id=uuid.UUID(project_id))
    ncr_open = system.breakdown["by_source"].get("ncr", 0)
    assert ncr_open >= 1

    real = permission_registry.role_has_permission
    monkeypatch.setattr(
        permission_registry,
        "role_has_permission",
        lambda role, perm: False if perm == "ncr.read" else real(role, perm),
    )
    manager_id, _ = other_user_auth
    token = set_audit_context(AuditContext(actor_id=str(manager_id)))
    try:
        async with async_session_factory() as session:
            mine = await bi_kpis.compute("issues_open", session, project_id=uuid.UUID(project_id))
    finally:
        reset_audit_context(token)
    assert "ncr" not in mine.breakdown["by_source"]
    assert mine.breakdown["by_source"].get("punch") == system.breakdown["by_source"].get("punch")
    assert mine.value == system.value - ncr_open
