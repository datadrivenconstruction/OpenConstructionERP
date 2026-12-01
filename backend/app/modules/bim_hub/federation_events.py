# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Federation reaction to ``cde.revision.published``.

A federation member filed under a CDE container learns that a newer revision
exists: the member gets an update notice (the workspace shows "update
available"), a ``latest`` member switches itself when a model converted from
that revision is ready, and the project owner gets an in-app notification.

Published: ``bim_hub.federation.update_available`` (one per touched member)
with ``federation_id``, ``project_id``, ``model_id``, ``container_id``,
``revision_id``, ``revision_code`` and ``switched``.
"""

from __future__ import annotations

import logging
import uuid

from app.core.events import Event, event_bus, publish_after_commit

logger = logging.getLogger(__name__)

NOTIFICATION_TYPE = "federation_update_available"


async def apply_revision_published(session, container_id: uuid.UUID, revision_id: uuid.UUID, revision_code: str) -> int:
    """Record the revision on every member under the container; returns members touched."""
    from app.modules.bim_hub.federation_workspace import FederationWorkspaceService

    touched = await FederationWorkspaceService(session).note_cde_revision(container_id, revision_id, revision_code)
    for federation, member, switched in touched:
        publish_after_commit(
            session,
            "bim_hub.federation.update_available",
            {
                "federation_id": str(federation.id),
                "project_id": str(federation.project_id),
                "model_id": str(member.bim_model_id),
                "container_id": str(container_id),
                "revision_id": str(revision_id),
                "revision_code": revision_code,
                "switched": switched,
            },
            source_module="oe_bim_hub",
        )
        await _notify_owner(session, federation, revision_code, switched)
    return len(touched)


async def _notify_owner(session, federation, revision_code: str, switched: bool) -> None:
    try:
        from app.modules.notifications.service import NotificationService
        from app.modules.projects.models import Project

        project = await session.get(Project, federation.project_id)
        if project is None or project.owner_id is None:
            return
        async with session.begin_nested():
            await NotificationService(session).create(
                project.owner_id,
                NOTIFICATION_TYPE,
                "notifications.federation.update_available.title",
                entity_type="bim_federation",
                entity_id=str(federation.id),
                body_key="notifications.federation.update_available.body",
                body_context={"federation": federation.name, "revision": revision_code, "switched": switched},
                action_url=f"/bim/federations/{federation.id}",
            )
    except Exception:
        logger.debug("federation update notification skipped", exc_info=True)


async def _on_revision_published(event: Event) -> None:
    data = event.data or {}
    try:
        container_id = uuid.UUID(str(data.get("container_id")))
        revision_id = uuid.UUID(str(data.get("revision_id")))
    except (ValueError, TypeError):
        return
    try:
        from app.database import async_session_factory

        async with async_session_factory() as session:
            touched = await apply_revision_published(
                session, container_id, revision_id, str(data.get("revision_code") or "")
            )
            if touched:
                await session.commit()
    except Exception:
        logger.exception("federation handling of cde.revision.published failed for %s", container_id)


event_bus.subscribe_once("cde.revision.published", _on_revision_published)
