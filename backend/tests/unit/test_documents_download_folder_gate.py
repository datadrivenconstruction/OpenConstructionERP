"""Folder read gate on the document byte and link endpoints.

``GET /documents/{id}`` 404s a member with no grant on a restricted folder, but the
download, signed-link and share-link endpoints only checked project access, so the
same member could fetch the bytes or mint a public link to them. These tests call the
handlers directly with the service and access helpers stubbed.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.modules.documents import router as documents_router

_FPS = "app.modules.documents.folder_permissions_service"


def _doc() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        category="contract",
        name="contract.pdf",
        mime_type="application/pdf",
        file_path=None,
        metadata_={},
    )


def _service(doc: SimpleNamespace) -> AsyncMock:
    service = AsyncMock()
    service.get_document = AsyncMock(return_value=doc)
    return service


def _patches(role: str | None, restricted: set[tuple[str, str | None]]):
    return (
        patch.object(documents_router, "verify_project_access", new=AsyncMock(return_value=None)),
        patch.object(documents_router, "_assert_org_visible", new=AsyncMock(return_value=None)),
        patch(f"{_FPS}.folder_access_for", new=AsyncMock(return_value=role)),
        patch(f"{_FPS}.restricted_scopes_for_project", new=AsyncMock(return_value=restricted)),
    )


@pytest.mark.asyncio
async def test_download_refused_without_grant_on_restricted_folder() -> None:
    doc = _doc()
    p1, p2, p3, p4 = _patches(None, {("document", "contract")})
    with p1, p2, p3, p4, pytest.raises(HTTPException) as exc:
        await documents_router.download_document(
            document_id=doc.id, user_id=str(uuid.uuid4()), session=AsyncMock(), service=_service(doc)
        )
    assert exc.value.status_code == 404
    assert exc.value.detail != "File not found on disk"


@pytest.mark.asyncio
async def test_signed_link_refused_without_grant_on_restricted_folder() -> None:
    doc = _doc()
    signed = AsyncMock()
    p1, p2, p3, p4 = _patches(None, {("document", "contract")})
    with p1, p2, p3, p4, patch("app.modules.file_links.service.signed_url", new=signed):
        with pytest.raises(HTTPException) as exc:
            await documents_router.create_document_signed_link(
                document_id=doc.id,
                body=SimpleNamespace(expires_in=3600, disposition="attachment", one_time=False),
                user_id=str(uuid.uuid4()),
                session=AsyncMock(),
                service=_service(doc),
            )
    assert exc.value.status_code == 404
    signed.assert_not_called()


@pytest.mark.asyncio
async def test_share_link_needs_folder_write() -> None:
    doc = _doc()
    created = AsyncMock()
    p1, p2, p3, p4 = _patches("viewer", {("document", "contract")})
    with p1, p2, p3, p4, patch("app.modules.documents.share_service.create_share_link", new=created):
        with pytest.raises(HTTPException) as exc:
            await documents_router.create_document_share_link(
                document_id=doc.id,
                body=SimpleNamespace(password=None, expires_in_days=7, permission="view", label=None),
                user_id=str(uuid.uuid4()),
                session=AsyncMock(),
                _perm=None,
                service=_service(doc),
            )
    assert exc.value.status_code == 404
    created.assert_not_called()


@pytest.mark.asyncio
async def test_project_access_without_folder_membership_reads_open_folder() -> None:
    """A caller admitted by project access but unknown to the folder service keeps open folders."""
    doc = _doc()
    p1, p2, p3, p4 = _patches(None, set())
    with p1, p2, p3, p4:
        await documents_router._require_folder_access(AsyncMock(), doc, str(uuid.uuid4()))


@pytest.mark.asyncio
async def test_viewer_grant_reads() -> None:
    doc = _doc()
    p1, p2, p3, p4 = _patches("viewer", {("document", "contract")})
    with p1, p2, p3, p4:
        await documents_router._require_folder_access(AsyncMock(), doc, str(uuid.uuid4()))


@pytest.mark.asyncio
async def test_get_document_admits_project_access_like_the_download() -> None:
    """Metadata and bytes share one gate: project access, then folder read."""
    doc = _doc()
    p1, p2, p3, p4 = _patches(None, set())
    with p1, p2, p3, p4, patch.object(documents_router, "_doc_to_response", new=lambda d: d):
        result = await documents_router.get_document(
            document_id=doc.id, user_id=str(uuid.uuid4()), session=AsyncMock(), service=_service(doc)
        )
    assert result is doc


@pytest.mark.asyncio
async def test_get_document_refused_on_restricted_folder() -> None:
    doc = _doc()
    p1, p2, p3, p4 = _patches(None, {("document", "contract")})
    with p1, p2, p3, p4, pytest.raises(HTTPException) as exc:
        await documents_router.get_document(
            document_id=doc.id, user_id=str(uuid.uuid4()), session=AsyncMock(), service=_service(doc)
        )
    assert exc.value.status_code == 404
