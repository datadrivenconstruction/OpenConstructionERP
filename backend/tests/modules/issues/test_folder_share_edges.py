"""Folder share links: nested subtree, empty folder, password audit, revoke, outsiders."""

from __future__ import annotations

import uuid

import pytest_asyncio

BASE = "/api/v1/documents"


async def _tree(project_id: str) -> dict[str, str]:
    """root/ -> child/ (doc N), sibling/ (doc S), empty/ (nothing)."""
    from app.database import async_session_factory
    from app.modules.documents.models import Document, DocumentFolder

    pid = uuid.UUID(project_id)
    async with async_session_factory() as s:
        root = DocumentFolder(project_id=pid, code="R", name="Root")
        sib = DocumentFolder(project_id=pid, code="S", name="Sibling")
        empty = DocumentFolder(project_id=pid, code="E", name="Empty")
        s.add_all([root, sib, empty])
        await s.flush()
        child = DocumentFolder(project_id=pid, code="C", name="Child", parent_id=root.id)
        s.add(child)
        await s.flush()
        nested = Document(
            project_id=pid, name="nested.pdf", category="drawing", file_path="", uploaded_by="t", folder_id=child.id
        )
        other = Document(
            project_id=pid, name="sibling.pdf", category="drawing", file_path="", uploaded_by="t", folder_id=sib.id
        )
        s.add_all([nested, other])
        await s.commit()
        return {"root": str(root.id), "empty": str(empty.id), "nested": str(nested.id), "sibling": str(other.id)}


@pytest_asyncio.fixture(scope="module")
async def tree(project_id):
    return await _tree(project_id)


async def _share(client, h, folder, **body):
    r = await client.post(f"{BASE}/folders/{folder}/share-links/", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"], r.json()["url"].rsplit("/", 1)[-1]


async def test_nested_subtree_listed_sibling_hidden(client, admin_auth, tree) -> None:
    _, h = admin_auth
    _, token = await _share(client, h, tree["root"])
    listing = await client.post(f"{BASE}/share-links/{token}/folder/", json={})
    assert listing.status_code == 200, listing.text
    assert [f["id"] for f in listing.json()["files"]] == [tree["nested"]]


async def test_empty_folder_lists_nothing(client, admin_auth, tree) -> None:
    _, h = admin_auth
    _, token = await _share(client, h, tree["empty"])
    listing = await client.post(f"{BASE}/share-links/{token}/folder/", json={})
    assert listing.status_code == 200 and listing.json()["files"] == []
    assert listing.json()["folder_name"] == "Empty"


async def test_wrong_password_is_refused_and_audited(client, admin_auth, tree) -> None:
    _, h = admin_auth
    link_id, token = await _share(client, h, tree["root"], password="s3cret-pass")
    assert (await client.post(f"{BASE}/share-links/{token}/folder/", json={})).status_code == 401
    assert (await client.post(f"{BASE}/share-links/{token}/folder/", json={"password": "nope"})).status_code == 401
    ok = await client.post(f"{BASE}/share-links/{token}/folder/", json={"password": "s3cret-pass"})
    assert ok.status_code == 200
    events = await client.get(f"{BASE}/share-links/by-id/{link_id}/events/", headers=h)
    actions = sorted(e["action"] for e in events.json()["items"])
    assert actions == ["denied", "denied", "view"]


async def test_revoke_by_id_closes_the_link(client, admin_auth, tree) -> None:
    _, h = admin_auth
    link_id, token = await _share(client, h, tree["root"])
    assert (await client.delete(f"{BASE}/share-links/by-id/{link_id}/", headers=h)).status_code == 204
    assert (await client.post(f"{BASE}/share-links/{token}/folder/", json={})).status_code == 404
    listed = await client.get(f"{BASE}/folders/{tree['root']}/share-links/", headers=h)
    body = listed.json()
    rows = body["items"] if isinstance(body, dict) else body
    assert link_id not in [x["id"] for x in rows]


async def test_outsider_cannot_share_read_or_revoke(client, admin_auth, other_user_auth, tree) -> None:
    _, h = admin_auth
    _, oh = other_user_auth
    link_id, token = await _share(client, h, tree["root"])
    assert (await client.post(f"{BASE}/folders/{tree['root']}/share-links/", json={}, headers=oh)).status_code in (
        403,
        404,
    )
    assert (await client.get(f"{BASE}/folders/{tree['root']}/share-links/", headers=oh)).status_code in (403, 404)
    assert (await client.get(f"{BASE}/share-links/by-id/{link_id}/events/", headers=oh)).status_code in (403, 404)
    assert (await client.delete(f"{BASE}/share-links/by-id/{link_id}/", headers=oh)).status_code in (403, 404)
    assert (await client.post(f"{BASE}/share-links/{token}/folder/", json={})).status_code == 200


async def test_unknown_folder_and_token_404(client, admin_auth) -> None:
    _, h = admin_auth
    assert (await client.post(f"{BASE}/folders/{uuid.uuid4()}/share-links/", json={}, headers=h)).status_code == 404
    assert (await client.post(f"{BASE}/share-links/not-a-token/folder/", json={})).status_code == 404
