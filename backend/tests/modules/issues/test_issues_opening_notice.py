"""Issues register: opening requests and site notices as sources."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest_asyncio

TODAY = datetime.now(tz=UTC).date()


@pytest_asyncio.fixture(scope="module")
async def seeded(client, admin_auth, project_id: str) -> dict:
    from app.database import async_session_factory
    from app.modules.openings.models import OpeningRequest
    from app.modules.site_notices.models import SiteNotice, SiteNoticeRemark

    pid = uuid.UUID(project_id)
    reviewer = str(uuid.uuid4())
    async with async_session_factory() as session:
        opened = OpeningRequest(
            project_id=pid,
            seq=1,
            number="OPN-001",
            title="Duct through wall",
            status="under_review",
            level="L02",
            host_element_name="Wall W1",
            reviewer_id=reviewer,
            due_date=TODAY - timedelta(days=2),
            firestop_required=True,
        )
        verified = OpeningRequest(project_id=pid, seq=2, number="OPN-002", title="Done sleeve", status="verified")
        draft_notice = SiteNotice(project_id=pid, kind="site_instruction", subject="Not yet sent", status="draft")
        live = SiteNotice(
            project_id=pid,
            kind="site_instruction",
            subject="Remove debris",
            status="escalated",
            notice_number="SN-001",
            response_due_date=TODAY - timedelta(days=1),
            recipient_user_ids=[reviewer],
            issued_at=datetime.now(tz=UTC),
        )
        closed = SiteNotice(project_id=pid, kind="site_instruction", subject="Old notice", status="closed")
        session.add_all([opened, verified, draft_notice, live, closed])
        await session.flush()
        session.add(
            SiteNoticeRemark(
                notice_id=live.id, project_id=pid, ordinal=1, description="Debris", location="Level 3 east"
            )
        )
        await session.commit()
        return {
            "opening": str(opened.id),
            "verified": str(verified.id),
            "live": str(live.id),
            "draft": str(draft_notice.id),
            "closed": str(closed.id),
            "reviewer": reviewer,
        }


async def _list(client, h, project_id: str, query: str = "") -> dict:
    resp = await client.get(f"/api/v1/issues/?project_id={project_id}{query}", headers=h)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_opening_and_notice_are_sources(client, admin_auth, project_id, seeded) -> None:
    _, h = admin_auth
    body = await _list(client, h, project_id)
    by_id = {i["id"]: i for i in body["items"]}
    opening = by_id[f"opening:{seeded['opening']}"]
    assert opening["status"] == "in_progress"
    assert opening["reference"] == "OPN-001"
    assert opening["assignee"] == seeded["reviewer"]
    assert opening["priority"] == "high"
    assert opening["location"] == "L02 / Wall W1"
    assert opening["is_overdue"] is True
    assert opening["deep_link"] == f"/openings/{seeded['opening']}"
    notice = by_id[f"site_notice:{seeded['live']}"]
    assert notice["status"] == "in_progress"
    assert notice["reference"] == "SN-001"
    assert notice["location"] == "Level 3 east"
    assert notice["deep_link"] == f"/site-notices/{seeded['live']}"
    for key in ("verified", "draft", "closed"):
        assert not any(k.endswith(seeded[key]) for k in by_id), key
    assert body["counts"]["by_source"]["opening"] == 1
    assert body["counts"]["by_source"]["site_notice"] == 1


async def test_closed_rows_and_source_filter(client, admin_auth, project_id, seeded) -> None:
    _, h = admin_auth
    body = await _list(client, h, project_id, "&source=opening&source=site_notice&status=closed")
    ids = {i["id"] for i in body["items"]}
    assert f"opening:{seeded['verified']}" in ids
    assert f"site_notice:{seeded['closed']}" in ids
    assert f"site_notice:{seeded['draft']}" not in ids
    assert {i["source"] for i in body["items"]} == {"opening", "site_notice"}


async def test_sources_follow_read_permission(
    client, admin_auth, other_user_auth, project_id, seeded, monkeypatch
) -> None:
    from app.core.audit_log import AuditContext, reset_audit_context, set_audit_context
    from app.core.permissions import permission_registry
    from app.database import async_session_factory
    from app.modules.bi_dashboards import kpis as bi_kpis
    from app.modules.issues.sources import ISSUE_SOURCES

    perms = {s.key: s.permission for s in ISSUE_SOURCES}
    assert perms["opening"] == "openings.read"
    assert perms["site_notice"] == "site_notices.read"
    real = permission_registry.role_has_permission
    monkeypatch.setattr(
        permission_registry,
        "role_has_permission",
        lambda role, perm: False if perm == "openings.read" else real(role, perm),
    )
    manager_id, _ = other_user_auth
    token = set_audit_context(AuditContext(actor_id=str(manager_id)))
    try:
        async with async_session_factory() as session:
            mine = await bi_kpis.compute("issues_open", session, project_id=uuid.UUID(project_id))
    finally:
        reset_audit_context(token)
    assert "opening" not in mine.breakdown["by_source"]
    assert mine.breakdown["by_source"].get("site_notice") == 1


async def test_export_labels_both_sources(client, admin_auth, project_id, seeded) -> None:
    from app.modules.issues.export import CATALOGUE

    assert CATALOGUE.label("source", "opening", "en") == "Opening request"
    assert CATALOGUE.label("source", "site_notice", "de") != "site_notice"
