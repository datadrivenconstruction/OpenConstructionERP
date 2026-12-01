# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Norms registry event subscribers.

When a norm is marked superseded or withdrawn, the owner of every active
project that declares it applicable or cites one of its clauses gets an
in-app notification, so the reference is reviewed rather than discovered at
the next audit.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import or_, select

from app.core.events import Event, event_bus

logger = logging.getLogger(__name__)

NOT_CURRENT_EVENTS = ("norms_registry.document.superseded", "norms_registry.document.withdrawn")


async def affected_project_owners(session, document_id: uuid.UUID) -> dict[uuid.UUID, uuid.UUID]:  # type: ignore[no-untyped-def]
    """``{project_id: owner_id}`` of active projects that select or cite the document."""
    from app.modules.norms_registry.models import NormClause, NormClauseLink, ProjectNormSelection
    from app.modules.norms_registry.service import INACTIVE_PROJECT_STATUSES
    from app.modules.projects.models import Project

    cited = (
        select(NormClauseLink.project_id)
        .join(NormClause, NormClause.id == NormClauseLink.clause_id)
        .where(NormClause.document_id == document_id, NormClauseLink.project_id.is_not(None))
    )
    selected = select(ProjectNormSelection.project_id).where(
        ProjectNormSelection.document_id == document_id, ProjectNormSelection.mode == "include"
    )
    rows = await session.execute(
        select(Project.id, Project.owner_id, Project.status).where(or_(Project.id.in_(cited), Project.id.in_(selected)))
    )
    return {pid: owner for pid, owner, status in rows.all() if (status or "").lower() not in INACTIVE_PROJECT_STATUSES}


async def _on_norm_not_current(event: Event) -> None:
    data = event.data or {}
    raw_id = data.get("document_id")
    if not raw_id:
        return
    try:
        from app.database import async_session_factory
        from app.modules.notifications.service import NotificationService

        async with async_session_factory() as session:
            owners = await affected_project_owners(session, uuid.UUID(str(raw_id)))
            svc = NotificationService(session)
            for project_id, owner_id in owners.items():
                await svc.create(
                    user_id=owner_id,
                    notification_type="warning",
                    title_key="norms_registry.notify.not_current_title",
                    body_key="norms_registry.notify.not_current_body",
                    body_context={"code": str(data.get("code") or "")},
                    entity_type="norm_document",
                    entity_id=str(raw_id),
                    action_url=f"/norms-registry?document={raw_id}&project={project_id}",
                )
            await session.commit()
    except Exception:
        logger.warning("norms_registry: superseded-norm notification failed for %s", raw_id, exc_info=True)


def register_norms_registry_subscribers() -> None:
    """Wire the subscribers to the global event bus (idempotent)."""
    for name in NOT_CURRENT_EVENTS:
        event_bus.subscribe_once(name, _on_norm_not_current)


__all__ = ["affected_project_owners", "register_norms_registry_subscribers"]
