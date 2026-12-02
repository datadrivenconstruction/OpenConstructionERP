"""Site notice lifecycle: draft -> issued (frozen, stored, linked) -> reply -> verified closed."""

from __future__ import annotations

import io
from datetime import date, timedelta

import pytest
from docx import Document as DocxDocument
from httpx import AsyncClient

BASE = "/api/v1/site-notices/"


def _png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), (200, 10, 10)).save(buf, format="PNG")
    return buf.getvalue()


async def _draft(client: AsyncClient, header, project_id: str, **over) -> dict:
    body = {
        "project_id": project_id,
        "kind": "site_instruction",
        "preset": "ISO",
        "subject": "Fire stopping level 3",
        "recipient_name": "Builder Ltd",
        "remarks": [
            {"description": "Penetrations not sealed at grid C4", "location": "Level 3", "required_action": "Seal"},
            {"description": "Missing labels on fire doors", "due_date": (date.today() + timedelta(days=3)).isoformat()},
        ],
    }
    body.update(over)
    resp = await client.post(BASE, json=body, headers=header)
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_draft_edit_issue_and_freeze(client, admin_auth, project_id):
    _, header = admin_auth
    notice = await _draft(client, header, project_id)
    assert notice["status"] == "draft" and notice["notice_number"] is None
    assert [r["ordinal"] for r in notice["remarks"]] == [1, 2]
    assert all(r["due_date"] for r in notice["remarks"])

    patched = await client.patch(f"{BASE}{notice['id']}", json={"subject": "Fire stopping L3"}, headers=header)
    assert patched.status_code == 200 and patched.json()["subject"] == "Fire stopping L3"

    preview = await client.get(f"{BASE}{notice['id']}/file.docx", headers=header)
    assert preview.status_code == 200, preview.text
    text = "\n".join(p.text for p in DocxDocument(io.BytesIO(preview.content)).paragraphs)
    assert "Site instruction" in text or "SITE INSTRUCTION" in text.upper()

    issued = await client.post(f"{BASE}{notice['id']}/issue", headers=header)
    assert issued.status_code == 200, issued.text
    body = issued.json()
    assert body["status"] == "issued"
    assert body["notice_number"].endswith("-0001")
    assert body["document_id"] and body["docx_document_id"] and body["file_sha256"]

    again = await _draft(client, header, project_id)
    second = (await client.post(f"{BASE}{again['id']}/issue", headers=header)).json()
    assert second["notice_number"].endswith("-0002")

    frozen = await client.patch(f"{BASE}{notice['id']}", json={"subject": "x"}, headers=header)
    assert frozen.status_code == 409
    add = await client.post(f"{BASE}{notice['id']}/remarks", json={"description": "late"}, headers=header)
    assert add.status_code == 409
    assert (await client.post(f"{BASE}{notice['id']}/issue", headers=header)).status_code == 409

    pdf = await client.get(f"{BASE}{notice['id']}/file.pdf", headers=header)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    import hashlib

    assert hashlib.sha256(pdf.content).hexdigest() == body["file_sha256"]

    refs = await client.get(
        "/api/v1/file-references/",
        params={"project_id": project_id, "target_type": "site_notice", "target_id": notice["id"]},
        headers=header,
    )
    if refs.status_code == 200:
        payload = refs.json()
        items = payload.get("items", payload) if isinstance(payload, dict) else payload
        assert {r["relation"] for r in items} >= {"issued_as"}


@pytest.mark.asyncio
async def test_issue_blocked_without_recipient_or_preset_fields(client, admin_auth, project_id):
    _, header = admin_auth
    notice = await _draft(client, header, project_id, recipient_name="", preset="RU", language="ru")
    resp = await client.post(f"{BASE}{notice['id']}/issue", headers=header)
    assert resp.status_code == 422
    codes = {p["code"] for p in resp.json()["detail"]["problems"]}
    assert "no_recipient" in codes
    assert any(p.get("field") == "norm_ref" for p in resp.json()["detail"]["problems"])


@pytest.mark.asyncio
async def test_reply_evidence_verify_close(client, admin_auth, project_id):
    _, header = admin_auth
    notice = await _draft(client, header, project_id)
    nid = notice["id"]
    assert (await client.post(f"{BASE}{nid}/issue", headers=header)).status_code == 200
    r1, r2 = (x["id"] for x in notice["remarks"])

    reply = await client.post(
        f"{BASE}{nid}/respond",
        json={"response_text": "Done", "remarks": [{"remark_id": r1, "response_text": "Sealed"}]},
        headers=header,
    )
    assert reply.status_code == 200, reply.text
    assert reply.json()["status"] == "responded"

    blocked = await client.post(f"{BASE}{nid}/remarks/{r1}/verify", json={"accepted": True}, headers=header)
    assert blocked.status_code == 422
    assert blocked.json()["detail"]["code"] == "evidence_required"

    bad = await client.post(
        f"{BASE}{nid}/remarks/{r1}/evidence", files={"file": ("x.png", b"not an image", "image/png")}, headers=header
    )
    assert bad.status_code == 415

    up = await client.post(
        f"{BASE}{nid}/remarks/{r1}/evidence", files={"file": ("fixed.png", _png(), "image/png")}, headers=header
    )
    assert up.status_code == 200, up.text
    ev = next(r for r in up.json()["remarks"] if r["id"] == r1)["evidence"]
    assert len(ev) == 1 and ev[0]["document_id"]

    rejected = await client.post(f"{BASE}{nid}/remarks/{r2}/verify", json={"accepted": False}, headers=header)
    assert rejected.status_code == 422
    rejected = await client.post(
        f"{BASE}{nid}/remarks/{r2}/verify", json={"accepted": False, "comment": "Still missing"}, headers=header
    )
    assert next(r for r in rejected.json()["remarks"] if r["id"] == r2)["rejection_count"] == 1

    ok = await client.post(f"{BASE}{nid}/remarks/{r1}/verify", json={"accepted": True}, headers=header)
    assert ok.status_code == 200 and ok.json()["status"] == "responded"

    await client.post(
        f"{BASE}{nid}/remarks/{r2}/evidence", files={"file": ("l.png", _png(), "image/png")}, headers=header
    )
    closed = await client.post(f"{BASE}{nid}/remarks/{r2}/verify", json={"accepted": True}, headers=header)
    assert closed.status_code == 200
    assert closed.json()["status"] == "closed" and closed.json()["verified_by"]

    stats = (await client.get(f"{BASE}stats", params={"project_id": project_id}, headers=header)).json()
    assert stats["closed"] >= 1
    assert any(c["contractor"] == "Builder Ltd" for c in stats["by_contractor"])


@pytest.mark.asyncio
async def test_evidence_not_required_when_switched_off(client, admin_auth, project_id):
    _, header = admin_auth
    notice = await _draft(client, header, project_id, require_photo_evidence=False, remarks=[{"description": "One"}])
    nid = notice["id"]
    await client.post(f"{BASE}{nid}/issue", headers=header)
    rid = notice["remarks"][0]["id"]
    resp = await client.post(f"{BASE}{nid}/remarks/{rid}/verify", json={"accepted": True}, headers=header)
    assert resp.status_code == 200 and resp.json()["status"] == "closed"


@pytest.mark.asyncio
async def test_overdue_collector_and_escalation(client, admin_auth, project_id):
    _, header = admin_auth
    past = (date.today() - timedelta(days=4)).isoformat()
    notice = await _draft(client, header, project_id, remarks=[{"description": "Late one", "due_date": past}])
    nid = notice["id"]
    await client.post(f"{BASE}{nid}/issue", headers=header)
    listed = (await client.get(BASE, params={"project_id": project_id, "status": "overdue"}, headers=header)).json()
    assert nid in {n["id"] for n in listed["items"]}

    import uuid

    from app.database import async_session_factory
    from app.modules.deadlines.service import _collect_site_notice_remarks
    from app.modules.site_notices.service import escalate_from_deadline

    async with async_session_factory() as session:
        items = await _collect_site_notice_remarks(session, [uuid.UUID(project_id)], date.today(), 3)
        mine = [i for i in items if i.entity_id == notice["remarks"][0]["id"]]
        assert mine and mine[0].classification == "overdue" and mine[0].days_overdue == 4
        assert await escalate_from_deadline(session, mine[0].entity_id)
        await session.commit()
    got = (await client.get(f"{BASE}{nid}", headers=header)).json()
    assert got["status"] == "escalated" and got["escalation_level"] == 1 and got["is_overdue"]


@pytest.mark.asyncio
async def test_candidates_from_punch_item(client, admin_auth, project_id):
    _, header = admin_auth
    punch = await client.post(
        "/api/v1/punchlist/items/",
        json={"project_id": project_id, "title": "Cracked tile in lobby", "description": "Replace"},
        headers=header,
    )
    if punch.status_code not in (200, 201):
        pytest.skip(f"punch list unavailable: {punch.status_code}")
    pid = punch.json()["id"]
    cands = await client.get(
        f"{BASE}candidates", params={"project_id": project_id, "source_type": "punch_item"}, headers=header
    )
    assert cands.status_code == 200
    assert pid in {c["source_id"] for c in cands.json()["items"]}
    notice = await _draft(
        client, header, project_id, kind="defect_notice", remarks=[{"source_type": "punch_item", "source_id": pid}]
    )
    assert notice["remarks"][0]["description"].startswith("Cracked tile")
    by_source = await client.get(BASE, params={"source_type": "punch_item", "source_id": pid}, headers=header)
    assert notice["id"] in {n["id"] for n in by_source.json()["items"]}


@pytest.mark.asyncio
async def test_issue_files_cde_revision_transmittal_links_and_notification(
    client, admin_auth, other_user_auth, project_id
):
    import uuid as _uuid

    from sqlalchemy import select

    from app.database import async_session_factory
    from app.modules.cde.models import DocumentRevision
    from app.modules.file_references.models import FileReference
    from app.modules.notifications.models import Notification
    from app.modules.transmittals.models import Transmittal

    _, header = admin_auth
    recipient_id, _ = other_user_auth
    notice = await _draft(client, header, project_id, recipient_user_ids=[recipient_id])
    issued = await client.post(f"{BASE}{notice['id']}/issue", headers=header)
    assert issued.status_code == 200, issued.text
    body = issued.json()
    assert body["cde_container_id"] and body["cde_revision_id"] and body["transmittal_id"]

    async with async_session_factory() as s:
        rev = await s.get(DocumentRevision, _uuid.UUID(body["cde_revision_id"]))
        assert rev is not None and str(rev.document_id) == body["document_id"]
        assert await s.get(Transmittal, _uuid.UUID(body["transmittal_id"])) is not None
        refs = (
            await s.execute(
                select(FileReference.relation, FileReference.file_id).where(
                    FileReference.target_type == "site_notice", FileReference.target_id == notice["id"]
                )
            )
        ).all()
        assert ("issued_as", body["document_id"]) in {(r, str(f)) for r, f in refs}
        assert "issued_as_docx" in {r for r, _ in refs}
        notes = (
            (
                await s.execute(
                    select(Notification.title_key).where(
                        Notification.user_id == _uuid.UUID(recipient_id), Notification.entity_id == notice["id"]
                    )
                )
            )
            .scalars()
            .all()
        )
        assert "notifications.site_notice.issued.title" in notes
