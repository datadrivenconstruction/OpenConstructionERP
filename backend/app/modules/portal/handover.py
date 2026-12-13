"""Handover package: manuals, warranties and maintenance material for the end client.

No new table. A person marks existing project documents as published
handover items (``Document.metadata["portal_handover"]``) and the module grants
the project's end-client portal users a normal ``document`` view rule on each.
The portal then reads the package through the same access rules and audit log
as every other shared document.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.documents.models import Document
from app.modules.portal.models import PortalAccessRule, PortalUser
from app.modules.portal.service import PortalService, now_utc

META_KEY = "portal_handover"
HANDOVER_KINDS = ("manual", "warranty", "maintenance")
# Roles that receive the package: the project's end client and its building users.
HANDOVER_ROLES = ("client", "building_user")


def _item(doc: Document) -> dict[str, Any] | None:
    raw = (doc.metadata_ or {}).get(META_KEY)
    return raw if isinstance(raw, dict) else None


async def _recipients(session: AsyncSession, project_id: uuid.UUID) -> list[uuid.UUID]:
    now = now_utc()
    stmt = (
        select(PortalUser.id)
        .join(PortalAccessRule, PortalAccessRule.portal_user_id == PortalUser.id)
        .where(
            PortalAccessRule.resource_type == "project",
            PortalAccessRule.resource_id == project_id,
            PortalUser.status == "active",
            PortalUser.portal_role.in_(HANDOVER_ROLES),
            or_(PortalAccessRule.expires_at.is_(None), PortalAccessRule.expires_at >= now),
        )
    )
    return list((await session.execute(stmt)).scalars().all())


async def publish_items(
    session: AsyncSession,
    project_id: uuid.UUID,
    items: list[dict[str, Any]],
    granted_by: str | None,
) -> dict[str, int]:
    """Publish documents of ``project_id`` as handover items. Returns counts.

    Documents of another project are rejected (``LookupError``) so an id never
    leaks across projects. Re-running is idempotent and also reaches users who
    were given project access since the last run.
    """
    ids = [it["document_id"] for it in items]
    rows = {
        d.id: d
        for d in (
            await session.execute(select(Document).where(Document.id.in_(ids), Document.project_id == project_id))
        )
        .scalars()
        .all()
    }
    if len(rows) != len(set(ids)):
        raise LookupError("document not in project")

    svc = PortalService(session)
    users = await _recipients(session, project_id)
    stamp = now_utc().isoformat()
    for it in items:
        doc = rows[it["document_id"]]
        meta = dict(doc.metadata_ or {})
        meta[META_KEY] = {"kind": it["kind"], "video_url": it.get("video_url"), "published_at": stamp}
        doc.metadata_ = meta
        for uid in users:
            await svc.grant_access(uid, "document", doc.id, "view", granted_by=granted_by)
    await session.flush()
    return {"published": len(rows), "recipients": len(users)}


async def unpublish_item(session: AsyncSession, project_id: uuid.UUID, document_id: uuid.UUID) -> bool:
    doc = (
        await session.execute(select(Document).where(Document.id == document_id, Document.project_id == project_id))
    ).scalar_one_or_none()
    if doc is None or _item(doc) is None:
        return False
    meta = dict(doc.metadata_ or {})
    meta.pop(META_KEY, None)
    doc.metadata_ = meta
    svc = PortalService(session)
    for uid in await _recipients(session, project_id):
        await svc.revoke_access(uid, "document", doc.id)
    await session.flush()
    return True


async def list_published(session: AsyncSession, project_id: uuid.UUID) -> list[Document]:
    docs = (await session.execute(select(Document).where(Document.project_id == project_id))).scalars().all()
    return sorted((d for d in docs if _item(d) is not None), key=lambda d: (_item(d)["kind"], d.name))


async def list_for_portal_user(
    service: PortalService, portal_user_id: uuid.UUID, project_id: uuid.UUID
) -> list[dict[str, Any]]:
    """Published items the caller holds a live ``document`` rule on."""
    allowed = set(await service.list_accessible_resources(portal_user_id, "document"))
    return [
        {
            "id": d.id,
            "name": d.name,
            "kind": _item(d)["kind"],
            "video_url": _item(d).get("video_url"),
            "file_size": d.file_size,
            "mime_type": d.mime_type,
        }
        for d in await list_published(service.session, project_id)
        if d.id in allowed
    ]


__all__ = ["HANDOVER_KINDS", "list_for_portal_user", "list_published", "publish_items", "unpublish_item"]
