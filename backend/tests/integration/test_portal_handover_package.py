# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""A handover package of manuals, warranties and maintenance material reaches the end client.

Surface:
    PUT    /api/v1/portal/admin/projects/{project_id}/handover
    DELETE /api/v1/portal/admin/projects/{project_id}/handover/{document_id}
    GET    /api/v1/portal/me/projects/{project_id}/handover

Tests:
* Published documents show to the project's client with kind and video link;
  unpublished documents of the same project do not.
* A client of another project reads the project as missing.
* The shared-document content endpoint serves the item and writes the audit log.
* A document of another project cannot be published.
* Unpublishing removes the item and the client's access to it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient


@pytest.fixture(autouse=True)
def _no_detached_events(monkeypatch):
    from app.core import events

    monkeypatch.setattr(events.event_bus, "publish_detached", lambda *a, **k: None)


@pytest_asyncio.fixture(scope="module")
async def app_instance():
    from app.config import get_settings

    get_settings.cache_clear()

    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        from app.database import Base, engine
        from app.modules.portal import models as _portal_models  # noqa: F401

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield app


@pytest_asyncio.fixture(scope="module")
async def http_client(app_instance):
    transport = ASGITransport(app=app_instance)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


async def _portal_client(s, project_id, label):
    from app.modules.portal.models import PortalAccessRule, PortalSession, PortalUser
    from app.modules.portal.service import generate_token, hash_token

    now = datetime.now(UTC)
    user = PortalUser(
        id=uuid.uuid4(),
        email=f"{label}-{uuid.uuid4().hex[:6]}@handover.io",
        portal_role="client",
        full_name=label,
        status="active",
    )
    s.add(user)
    await s.flush()
    s.add(PortalAccessRule(portal_user_id=user.id, resource_type="project", resource_id=project_id, permission="view"))
    token = generate_token()
    s.add(
        PortalSession(
            portal_user_id=user.id,
            session_token_hash=hash_token(token),
            ip_address="127.0.0.1",
            user_agent="pytest",
            started_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(hours=1),
        )
    )
    return user, {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture(scope="module")
async def seeded(http_client, tmp_path_factory):
    from app.config import get_settings
    from app.database import async_session_factory
    from app.modules.documents.models import Document
    from app.modules.projects.models import Project
    from app.modules.users.models import User
    from app.modules.users.service import create_access_token, hash_password

    async with async_session_factory() as s:
        owner = User(
            id=uuid.uuid4(),
            email=f"owner-{uuid.uuid4().hex[:8]}@handover.io",
            full_name="Builder",
            hashed_password=hash_password("Handover123x"),
            role="admin",
            is_active=True,
        )
        s.add(owner)
        await s.flush()
        mine = Project(name=f"Handover-{uuid.uuid4().hex[:6]}", owner_id=owner.id, currency="USD")
        other = Project(name=f"Handover-other-{uuid.uuid4().hex[:6]}", owner_id=owner.id, currency="USD")
        s.add_all([mine, other])
        await s.flush()

        pdf = tmp_path_factory.mktemp("handover") / "manual.pdf"
        pdf.write_bytes(b"%PDF-1.4 heat pump manual")

        def doc(project, name, path=""):
            return Document(
                project_id=project.id,
                name=name,
                category="other",
                file_path=str(path),
                file_size=25,
                mime_type="application/pdf",
                uploaded_by=str(owner.id),
            )

        manual, warranty, internal, foreign = (
            doc(mine, "Heat pump manual.pdf", pdf),
            doc(mine, "Roof warranty.pdf"),
            doc(mine, "Internal cost sheet.pdf"),
            doc(other, "Their manual.pdf"),
        )
        s.add_all([manual, warranty, internal, foreign])
        client, headers = await _portal_client(s, mine.id, "owner")
        _, other_headers = await _portal_client(s, other.id, "neighbour")
        await s.commit()
        admin = {"Authorization": f"Bearer {create_access_token(owner, get_settings())}"}
    return {
        "project_id": str(mine.id),
        "other_id": str(other.id),
        "manual": str(manual.id),
        "warranty": str(warranty.id),
        "foreign": str(foreign.id),
        "admin": admin,
        "headers": headers,
        "other_headers": other_headers,
        "client_id": client.id,
    }


def _publish(http_client, seeded, items):
    return http_client.put(
        f"/api/v1/portal/admin/projects/{seeded['project_id']}/handover",
        json={"items": items},
        headers=seeded["admin"],
    )


@pytest.mark.asyncio
async def test_the_client_sees_only_the_published_items(http_client, seeded):
    before = await http_client.get(
        f"/api/v1/portal/me/projects/{seeded['project_id']}/handover", headers=seeded["headers"]
    )
    assert before.status_code == 200, before.text
    assert before.json() == {"items": [], "total": 0}

    resp = await _publish(
        http_client,
        seeded,
        [
            {"document_id": seeded["manual"], "kind": "manual", "video_url": "https://videos.example.com/heat-pump"},
            {"document_id": seeded["warranty"], "kind": "warranty"},
        ],
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"published": 2, "recipients": 1}

    resp = await http_client.get(
        f"/api/v1/portal/me/projects/{seeded['project_id']}/handover", headers=seeded["headers"]
    )
    body = resp.json()
    assert body["total"] == 2
    by_name = {i["name"]: i for i in body["items"]}
    assert set(by_name) == {"Heat pump manual.pdf", "Roof warranty.pdf"}
    assert by_name["Heat pump manual.pdf"]["kind"] == "manual"
    assert by_name["Heat pump manual.pdf"]["video_url"] == "https://videos.example.com/heat-pump"
    assert by_name["Roof warranty.pdf"]["video_url"] is None


@pytest.mark.asyncio
async def test_another_projects_client_reads_the_project_as_missing(http_client, seeded):
    resp = await http_client.get(
        f"/api/v1/portal/me/projects/{seeded['project_id']}/handover", headers=seeded["other_headers"]
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_opening_an_item_is_audited(http_client, seeded):
    from sqlalchemy import select

    from app.database import async_session_factory
    from app.modules.portal.models import PortalDocumentAccessLog

    await _publish(http_client, seeded, [{"document_id": seeded["manual"], "kind": "manual"}])
    resp = await http_client.get(f"/api/v1/portal/me/documents/{seeded['manual']}/content", headers=seeded["headers"])
    assert resp.status_code == 200, resp.text
    assert resp.content.startswith(b"%PDF")
    async with async_session_factory() as s:
        logged = (
            (
                await s.execute(
                    select(PortalDocumentAccessLog).where(
                        PortalDocumentAccessLog.portal_user_id == seeded["client_id"],
                        PortalDocumentAccessLog.document_id == uuid.UUID(seeded["manual"]),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert logged


@pytest.mark.asyncio
async def test_a_document_of_another_project_cannot_be_published(http_client, seeded):
    resp = await _publish(http_client, seeded, [{"document_id": seeded["foreign"], "kind": "manual"}])
    assert resp.status_code == 404
    bad = await _publish(http_client, seeded, [{"document_id": seeded["manual"], "kind": "invoice"}])
    assert bad.status_code == 422
    http_only = await _publish(
        http_client,
        seeded,
        [{"document_id": seeded["manual"], "kind": "manual", "video_url": "javascript:alert(1)"}],
    )
    assert http_only.status_code == 422


@pytest.mark.asyncio
async def test_unpublishing_removes_the_item_and_the_access(http_client, seeded):
    published = await _publish(
        http_client,
        seeded,
        [{"document_id": seeded["manual"], "kind": "manual"}, {"document_id": seeded["warranty"], "kind": "warranty"}],
    )
    assert published.status_code == 200, published.text
    resp = await http_client.delete(
        f"/api/v1/portal/admin/projects/{seeded['project_id']}/handover/{seeded['warranty']}",
        headers=seeded["admin"],
    )
    assert resp.status_code == 204
    listed = await http_client.get(
        f"/api/v1/portal/me/projects/{seeded['project_id']}/handover", headers=seeded["headers"]
    )
    assert [i["name"] for i in listed.json()["items"]] == ["Heat pump manual.pdf"]
    content = await http_client.get(
        f"/api/v1/portal/me/documents/{seeded['warranty']}/content", headers=seeded["headers"]
    )
    assert content.status_code == 403
    again = await http_client.delete(
        f"/api/v1/portal/admin/projects/{seeded['project_id']}/handover/{seeded['warranty']}",
        headers=seeded["admin"],
    )
    assert again.status_code == 404


@pytest.mark.asyncio
async def test_a_manager_outside_the_project_cannot_publish_or_unpublish(http_client, seeded):
    from app.config import get_settings
    from app.database import async_session_factory
    from app.modules.users.models import User
    from app.modules.users.service import create_access_token, hash_password

    async with async_session_factory() as s:
        manager = User(
            id=uuid.uuid4(),
            email=f"manager-{uuid.uuid4().hex[:8]}@handover.io",
            full_name="Other manager",
            hashed_password=hash_password("Handover123x"),
            role="manager",
            is_active=True,
        )
        s.add(manager)
        await s.commit()
        headers = {"Authorization": f"Bearer {create_access_token(manager, get_settings())}"}

    url = f"/api/v1/portal/admin/projects/{seeded['project_id']}/handover"
    put = await http_client.put(
        url, json={"items": [{"document_id": seeded["manual"], "kind": "manual"}]}, headers=headers
    )
    assert put.status_code == 404
    delete = await http_client.delete(f"{url}/{seeded['manual']}", headers=headers)
    assert delete.status_code == 404
    anonymous = await http_client.put(url, json={"items": []})
    assert anonymous.status_code == 401
