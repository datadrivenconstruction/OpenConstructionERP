"""Integration: project organisations isolate each other's work in progress.

Cast: the project owner (a manager), organisation A (lead A1, member A2),
organisation B (lead B1) and C, a plain project member without an organisation.
A WIP container of A, with a revision materialised into the Documents hub, must be
invisible to B1 and C on every read path (list, total, stats, detail, revisions,
history, update, the document, its download, batch references and file search),
visible to A2 and the owner, and visible to everyone once it is SHARED.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.main import create_app


@pytest_asyncio.fixture(scope="module")
async def client():
    app = create_app()

    @asynccontextmanager
    async def lifespan_ctx():
        async with app.router.lifespan_context(app):
            yield

    async with lifespan_ctx():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            yield ac


async def _user(role: str) -> tuple[str, dict[str, str]]:
    from app.config import get_settings
    from app.database import async_session_factory
    from app.modules.users.models import User
    from app.modules.users.service import create_access_token, hash_password

    async with async_session_factory() as s:
        user = User(
            email=f"org-{uuid.uuid4().hex[:10]}@test.io",
            hashed_password=hash_password("OrgIsolation123"),
            full_name="Org Tester",
            role=role,
            is_active=True,
        )
        s.add(user)
        await s.commit()
        await s.refresh(user)
        token = create_access_token(user, get_settings())
        return str(user.id), {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture(scope="module")
async def world(client: AsyncClient) -> dict:
    owner_id, owner = await _user("manager")
    a1_id, a1 = await _user("editor")
    a2_id, a2 = await _user("editor")
    b1_id, b1 = await _user("editor")
    c_id, c = await _user("editor")

    r = await client.post("/api/v1/projects/", json={"name": f"Org iso {uuid.uuid4().hex[:6]}"}, headers=owner)
    assert r.status_code == 201, r.text
    pid = r.json()["id"]

    r = await client.post(
        "/api/v1/cde/organisations/",
        json={
            "project_id": pid,
            "name": "Design Studio A",
            "code": "orga",
            "role": "lead_appointed_party",
            "lead_user_id": a1_id,
        },
        headers=owner,
    )
    assert r.status_code == 201, r.text
    org_a = r.json()
    assert org_a["code"] == "ORGA" and org_a["status"] == "invited"
    r = await client.post(
        "/api/v1/cde/organisations/",
        json={
            "project_id": pid,
            "name": "Engineering B",
            "code": "ORGB",
            "role": "appointed_party",
            "lead_user_id": b1_id,
        },
        headers=owner,
    )
    assert r.status_code == 201, r.text
    org_b = r.json()

    r = await client.post(f"/api/v1/cde/organisations/{org_a['id']}/accept/", headers=a1)
    assert r.status_code == 200 and r.json()["status"] == "active", r.text
    # The accepted lead of A assigns their own colleague.
    r = await client.post(f"/api/v1/cde/organisations/{org_a['id']}/members/", json={"user_id": a2_id}, headers=a1)
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/v1/projects/{pid}/members", json={"user_id": c_id}, headers=owner)
    assert r.status_code == 201, r.text

    r = await client.post(
        "/api/v1/cde/containers/",
        json={
            "project_id": pid,
            "container_code": "AUTO",
            "sequence_number": "0001",
            "title": "A draft",
            "cde_state": "wip",
        },
        headers=a1,
    )
    assert r.status_code == 201, r.text
    container = r.json()
    r = await client.post(
        f"/api/v1/cde/containers/{container['id']}/revisions/",
        json={"file_name": "a-draft.pdf", "storage_key": f"cde/{uuid.uuid4().hex}/a-draft.pdf"},
        headers=a1,
    )
    assert r.status_code == 201, r.text
    revision = r.json()

    r = await client.post(
        "/api/v1/cde/containers/",
        json={
            "project_id": pid,
            "container_code": f"OPEN-{uuid.uuid4().hex[:4]}",
            "title": "Legacy",
            "cde_state": "wip",
        },
        headers=owner,
    )
    assert r.status_code == 201, r.text
    legacy = r.json()

    return {
        "pid": pid,
        "org_a": org_a,
        "org_b": org_b,
        "container": container,
        "revision": revision,
        "legacy": legacy,
        "owner": owner,
        "a1": a1,
        "a2": a2,
        "a2_id": a2_id,
        "b1": b1,
        "b1_id": b1_id,
        "c": c,
        "owner_id": owner_id,
    }


async def test_container_is_stamped_with_owner_and_originator(world):
    container = world["container"]
    assert container["owner_org_id"] == world["org_a"]["id"]
    assert container["originator_code"] == "ORGA"
    assert container["owner_org_code"] == "ORGA"
    assert world["revision"]["document_id"]


@pytest.mark.parametrize("who", ["b1", "c"])
async def test_outsiders_cannot_read_wip(client, world, who):
    h, pid = world[who], world["pid"]
    cid, rid, did = world["container"]["id"], world["revision"]["id"], world["revision"]["document_id"]

    r = await client.get(f"/api/v1/cde/containers/?project_id={pid}", headers=h)
    assert r.status_code == 200
    ids = {x["id"] for x in r.json()}
    assert cid not in ids and world["legacy"]["id"] in ids
    r = await client.get(f"/api/v1/cde/stats/?project_id={pid}", headers=h)
    assert r.status_code == 200 and r.json()["total"] == 1

    for path in (
        f"/api/v1/cde/containers/{cid}",
        f"/api/v1/cde/containers/{cid}/revisions/",
        f"/api/v1/cde/containers/{cid}/history/",
        f"/api/v1/cde/containers/{cid}/transmittals/",
        f"/api/v1/cde/revisions/{rid}",
        f"/api/v1/documents/{did}",
        f"/api/v1/documents/{did}/download",
    ):
        r = await client.get(path, headers=h)
        assert r.status_code == 404, (path, r.status_code, r.text)
    r = await client.patch(f"/api/v1/cde/containers/{cid}", json={"title": "x"}, headers=h)
    assert r.status_code == 404

    r = await client.get(f"/api/v1/documents/?project_id={pid}", headers=h)
    assert r.status_code == 200
    body = r.json()
    assert did not in {d["id"] for d in body["items"]} and body["total"] == len(body["items"])
    r = await client.post("/api/v1/documents/batch/references/", json={"ids": [did]}, headers=h)
    if r.status_code == 200:
        assert did not in str(r.json())


@pytest.mark.parametrize("who", ["a2", "owner"])
async def test_insiders_read_wip(client, world, who):
    h, cid, did = world[who], world["container"]["id"], world["revision"]["document_id"]
    assert (await client.get(f"/api/v1/cde/containers/{cid}", headers=h)).status_code == 200
    assert (await client.get(f"/api/v1/cde/containers/{cid}/revisions/", headers=h)).status_code == 200
    assert (await client.get(f"/api/v1/documents/{did}", headers=h)).status_code == 200
    r = await client.get(f"/api/v1/documents/?project_id={world['pid']}", headers=h)
    assert did in {d["id"] for d in r.json()["items"]}


async def test_hidden_ids_and_file_search_helper(world):
    from app.database import async_session_factory
    from app.modules.cde.organisations import hidden_document_ids

    did = world["revision"]["document_id"]
    async with async_session_factory() as s:
        assert await hidden_document_ids(s, uuid.UUID(world["pid"]), world["b1_id"], [did]) == {did}
        assert await hidden_document_ids(s, uuid.UUID(world["pid"]), None, [did]) == set()


async def test_b_cannot_join_or_manage_a(client, world):
    org_a = world["org_a"]["id"]
    r = await client.post(
        f"/api/v1/cde/organisations/{org_a}/members/", json={"user_id": world["b1_id"]}, headers=world["b1"]
    )
    assert r.status_code == 403
    r = await client.patch(f"/api/v1/cde/organisations/{org_a}", json={"code": "HACK"}, headers=world["b1"])
    assert r.status_code == 403
    # A1 leads an active lead appointed party, but B1 already sits in B: one organisation per user.
    r = await client.post(
        f"/api/v1/cde/organisations/{org_a}/members/", json={"user_id": world["b1_id"]}, headers=world["a1"]
    )
    assert r.status_code == 409


async def test_org_listing_roles_and_mine(client, world):
    r = await client.get(f"/api/v1/cde/organisations/?project_id={world['pid']}", headers=world["c"])
    assert r.status_code == 200
    by_code = {o["code"]: o for o in r.json()["items"]}
    assert by_code["ORGA"]["container_count"] == 1 and len(by_code["ORGA"]["members"]) == 2
    r = await client.get("/api/v1/cde/organisations/roles/", headers=world["c"])
    assert {x["key"] for x in r.json()} == {"appointing_party", "lead_appointed_party", "appointed_party"}
    r = await client.get(f"/api/v1/cde/organisations/mine/?project_id={world['pid']}", headers=world["a2"])
    assert r.json()["organisation"]["code"] == "ORGA" and r.json()["bypass"] is False
    r = await client.post(
        "/api/v1/cde/organisations/",
        json={"project_id": world["pid"], "name": "Dup", "code": "orgb"},
        headers=world["owner"],
    )
    assert r.status_code == 409


async def test_lead_is_notified_and_audited(world):
    from sqlalchemy import select

    from app.core.audit import AuditEntry
    from app.database import async_session_factory
    from app.modules.notifications.models import Notification

    async with async_session_factory() as s:
        n = (
            (await s.execute(select(Notification).where(Notification.entity_id == world["org_b"]["id"])))
            .scalars()
            .all()
        )
        assert n and n[0].notification_type == "cde_org_invited"
        audit = (
            (await s.execute(select(AuditEntry).where(AuditEntry.entity_id == world["org_a"]["id"]))).scalars().all()
        )
        assert {"invite", "accept", "member_add"} <= {a.action for a in audit}


async def test_naming_mask_gets_org_codes(world):
    from app.database import async_session_factory
    from app.modules.cde.naming import DEFAULT_PRESET, preset_scheme
    from app.modules.cde.naming_service import NamingRules
    from app.modules.cde.organisations import with_org_codes

    scheme = preset_scheme(DEFAULT_PRESET)
    field = scheme.field("originator")
    assert field is not None
    rules = NamingRules(mode="warn", scheme=scheme, preset_id=DEFAULT_PRESET, source="project", folder_id=None)
    async with async_session_factory() as s:
        out = await with_org_codes(s, uuid.UUID(world["pid"]), rules)
    if field.code_list == "free":
        assert out.scheme.field("originator").codes() == {"ORGA", "ORGB"}
    else:
        assert out.scheme.field("originator").codes() == field.codes()


async def test_transmittal_carries_sender_org(client, world):
    r = await client.post(
        "/api/v1/transmittals/",
        json={"project_id": world["pid"], "subject": "Issue", "purpose_code": "for_information"},
        headers=world["a1"],
    )
    if r.status_code == 422:
        pytest.skip(f"purpose code differs here: {r.text[:200]}")
    assert r.status_code == 201, r.text
    assert r.json()["sender_org_id"] == world["org_a"]["id"]


async def test_search_and_opencde_hide_foreign_wip(client, world):
    pid, did, cid = world["pid"], world["revision"]["document_id"], world["container"]["id"]
    q = {"q": "a-draft", "types": "oe_documents"}

    def _ids(r) -> set[str]:
        assert r.status_code == 200, r.text
        return {h["id"] for h in r.json()["hits"]}

    for scoped in (True, False):
        params = {**q, "project_id": pid} if scoped else q
        assert did in _ids(await client.get("/api/v1/search/", params=params, headers=world["a2"]))
        assert did not in _ids(await client.get("/api/v1/search/", params=params, headers=world["b1"]))

    r = await client.get(f"/api/v1/opencde/bcf/3.0/projects/{pid}/topics/", headers=world["b1"])
    assert r.status_code in (200, 403, 404), r.text
    assert cid not in r.text and did not in r.text
    r = await client.get(f"/api/v1/opencde/documents/1.0/projects/{pid}/documents/{did}", headers=world["b1"])
    assert r.status_code == 404


async def _seed_punch(world: dict) -> None:
    """One punch item on A's WIP document, one on no document."""
    if "punch" in world:
        return
    from app.database import async_session_factory
    from app.modules.punchlist.models import PunchItem

    async with async_session_factory() as s:
        linked = PunchItem(
            project_id=uuid.UUID(world["pid"]), title="On the draft", document_id=world["revision"]["document_id"]
        )
        plain = PunchItem(project_id=uuid.UUID(world["pid"]), title="Loose")
        s.add_all([linked, plain])
        await s.commit()
        world["punch"] = {"linked": str(linked.id), "plain": str(plain.id)}


async def _register(client: AsyncClient, world: dict, who: str) -> tuple[set[str], int]:
    params = {"project_id": world["pid"], "source": "punch"}
    r = await client.get("/api/v1/issues/", params=params, headers=world[who])
    assert r.status_code == 200, r.text
    raw = {i["raw_id"] for i in r.json()["items"]}
    r = await client.get("/api/v1/issues/kpis/", params={"project_id": world["pid"]}, headers=world[who])
    assert r.status_code == 200, r.text
    return raw, r.json()["by_source"]["punch"]["open"]


@pytest.mark.parametrize("who", ["b1", "c"])
async def test_issues_register_hides_records_on_foreign_wip(client, world, who):
    await _seed_punch(world)
    raw, open_n = await _register(client, world, who)
    assert world["punch"]["plain"] in raw and world["punch"]["linked"] not in raw
    assert open_n == 1


@pytest.mark.parametrize("who", ["a2", "owner"])
async def test_issues_register_shows_own_wip_records(client, world, who):
    await _seed_punch(world)
    raw, open_n = await _register(client, world, who)
    assert {world["punch"]["plain"], world["punch"]["linked"]} <= raw
    assert open_n == 2


async def test_aggregates_skip_foreign_wip(client, world):
    from sqlalchemy import func, select

    from app.database import async_session_factory
    from app.modules.bi_dashboards.kpi_spec_site import _bind_cde_container, _bind_cde_revision
    from app.modules.cde.naming_service import _named_files
    from app.modules.cde.organisations import OrgScope

    pid = uuid.UUID(world["pid"])
    cid, legacy, did = world["container"]["id"], world["legacy"]["id"], world["revision"]["document_id"]
    async with async_session_factory() as s:
        box = _bind_cde_container()
        ids = {
            str(i)
            for i in (await s.execute(select(box.model.id).where(box.project_column == pid, *box.where))).scalars()
        }
        assert cid not in ids and legacy in ids
        rev = _bind_cde_revision()
        stmt = select(func.count()).select_from(rev.model)
        for target, on in rev.joins:
            stmt = stmt.join(target, on)
        assert (await s.execute(stmt.where(rev.project_column == pid, *rev.where))).scalar_one() == 0
        names = {f["id"] for f in await _named_files(s, pid, OrgScope(bypass=False))}
        assert cid not in names and did not in names and legacy in names
        assert {cid, did} <= {f["id"] for f in await _named_files(s, pid)}
    totals = {}
    for who in ("a2", "b1"):
        r = await client.get(f"/api/v1/projects/{world['pid']}/dashboard/", headers=world[who])
        assert r.status_code == 200, r.text
        totals[who] = r.json()["documents"]["total"]
    assert totals["a2"] == totals["b1"] + 1


async def test_summary_hides_foreign_wip(client, world):
    got = {}
    for who in ("a2", "b1"):
        r = await client.get(f"/api/v1/documents/summary/?project_id={world['pid']}", headers=world[who])
        assert r.status_code == 200, r.text
        got[who] = r.json()
    assert got["a2"]["total"] == got["b1"]["total"] + 1
    assert len(got["b1"]["recent_uploads"]) == len(got["a2"]["recent_uploads"]) - 1


async def test_similar_refuses_foreign_wip_source(client, world):
    did = world["revision"]["document_id"]
    r = await client.get(f"/api/v1/documents/{did}/similar/", headers=world["b1"])
    assert r.status_code == 404, r.text


async def test_folder_share_is_bounded_by_creator_rights(client, world):
    from sqlalchemy import update

    from app.database import async_session_factory
    from app.modules.documents.file_links import KIND
    from app.modules.documents.folder_permissions_models import FolderPermission
    from app.modules.documents.models import Document, DocumentFolder
    from app.modules.file_links.service import signed_url

    pid, did = uuid.UUID(world["pid"]), uuid.UUID(world["revision"]["document_id"])
    async with async_session_factory() as s:
        top = DocumentFolder(project_id=pid, code=f"SEC-{uuid.uuid4().hex[:6]}", name="Top")
        s.add(top)
        await s.flush()
        sub = DocumentFolder(project_id=pid, code=f"SUB-{uuid.uuid4().hex[:6]}", name="Sub", parent_id=top.id)
        s.add(sub)
        await s.flush()
        await s.execute(update(Document).where(Document.id == did).values(folder_id=sub.id))
        contract = Document(project_id=pid, name="restricted.pdf", category="contract", folder_id=top.id)
        s.add(contract)
        s.add(
            FolderPermission(
                project_id=pid,
                scope_kind="document",
                scope_path="contract",
                user_id=uuid.UUID(world["a2_id"]),
                role="viewer",
                granted_by=uuid.UUID(world["owner_id"]),
            )
        )
        await s.commit()
        top_id, sub_id, contract_id = top.id, sub.id, contract.id

    # A member without the contract grant cannot share a folder holding a contract.
    r = await client.post(f"/api/v1/documents/folders/{top_id}/share-links/", json={}, headers=world["c"])
    assert r.status_code == 404, r.text

    # B may share the sub folder, but A's WIP never reaches the guest.
    r = await client.post(f"/api/v1/documents/folders/{sub_id}/share-links/", json={}, headers=world["b1"])
    assert r.status_code == 201, r.text
    token = r.json()["token"]
    r = await client.post(f"/api/v1/documents/share-links/{token}/folder/", json={})
    assert r.status_code == 200 and str(did) not in {f["id"] for f in r.json()["files"]}, r.text
    async with async_session_factory() as s:
        sig = (await signed_url(s, (KIND, did), expires_in=600, audience="share_link")).token
        await s.commit()
    r = await client.get(f"/api/v1/documents/share-links/{token}/folder/{did}/file/?sig={sig}")
    assert r.status_code == 404
    r = await client.get(f"/api/v1/documents/share-links/{token}/folder/{did}/file/?password=x")
    assert r.status_code == 422

    # The owner sees everything; each file URL carries a short grant, never the password.
    r = await client.post(
        f"/api/v1/documents/folders/{top_id}/share-links/", json={"password": "Guest-pass-1"}, headers=world["owner"]
    )
    assert r.status_code == 201, r.text
    r = await client.post(
        f"/api/v1/documents/share-links/{r.json()['token']}/folder/", json={"password": "Guest-pass-1"}
    )
    files = {f["id"]: f["download_url"] for f in r.json()["files"]}
    assert {str(did), str(contract_id)} <= set(files)
    assert all("?sig=" in u and "password" not in u for u in files.values())


async def test_snapshot_schedule_rejects_outside_recipients(client, world):
    outsider_id, _ = await _user("editor")
    r = await client.post(
        "/api/v1/bi-dashboards/dashboards",
        json={"name": "Weekly", "scope": "project", "project_id": world["pid"]},
        headers=world["owner"],
    )
    assert r.status_code in (200, 201), r.text
    dash = r.json()["id"]
    url = f"/api/v1/bi-dashboards/dashboards/{dash}/snapshot-schedule"
    body = {"project_id": world["pid"], "include_in_digest": True, "recipient_user_ids": [outsider_id]}
    r = await client.post(url, json=body, headers=world["owner"])
    assert r.status_code == 422, r.text
    body["recipient_user_ids"] = [world["a2_id"]]
    r = await client.post(url, json=body, headers=world["owner"])
    assert r.status_code == 201, r.text


async def _visible_containers(pid: uuid.UUID, viewer: str | None) -> set[str]:
    from sqlalchemy import select

    from app.database import async_session_factory
    from app.modules.bi_dashboards.kpi_spec import bind_entity

    box = bind_entity("cde_container", viewer=viewer)
    async with async_session_factory() as s:
        stmt = select(box.model.id).where(box.project_column == pid, *box.where)
        return {str(i) for i in (await s.execute(stmt)).scalars()}


async def test_kpi_entities_follow_the_viewer(world):
    pid, cid, legacy = uuid.UUID(world["pid"]), world["container"]["id"], world["legacy"]["id"]
    assert {cid, legacy} <= await _visible_containers(pid, world["a2_id"])
    seen_b = await _visible_containers(pid, world["b1_id"])
    assert cid not in seen_b and legacy in seen_b
    nobody = await _visible_containers(pid, None)
    assert cid not in nobody and legacy in nobody


async def test_shared_is_visible_to_everyone(client, world):
    cid = world["container"]["id"]
    r = await client.post(
        f"/api/v1/cde/containers/{cid}/transition/",
        json={"target_state": "shared", "reason": "Ready for coordination"},
        headers=world["owner"],
    )
    assert r.status_code == 200, r.text
    assert r.json()["cde_state"] == "shared"
    for who in ("b1", "c"):
        assert (await client.get(f"/api/v1/cde/containers/{cid}", headers=world[who])).status_code == 200
        did = world["revision"]["document_id"]
        assert (await client.get(f"/api/v1/documents/{did}", headers=world[who])).status_code == 200


async def test_issues_register_shows_shared_records(client, world):
    await _seed_punch(world)
    raw, open_n = await _register(client, world, "b1")
    assert {world["punch"]["plain"], world["punch"]["linked"]} <= raw
    assert open_n == 2
