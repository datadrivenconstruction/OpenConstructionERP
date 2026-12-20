# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Dashboard snapshots: a dashboard's readings as a PDF filed in the project.

A snapshot is a report definition whose ``query_spec_json`` reads::

    {"kind": "dashboard_snapshot", "dashboard_id": "...", "project_id": "...",
     "include_in_digest": true}

so it is scheduled, run and downloaded like any other report. What differs is
what happens to the file: it is filed as a project document, added as a new
revision of the dashboard's container in the CDE, linked back to the dashboard
through ``file_references``, and - when asked - offered to the schedule's
recipients through the notification digest.

The document is the one hard requirement. The CDE revision, the link and the
digest are each attempted in their own savepoint, so a project without a CDE
set up still gets its PDF.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.bi_dashboards.models import Dashboard

logger = logging.getLogger(__name__)

SNAPSHOT_KIND = "dashboard_snapshot"
SNAPSHOT_EVENT = "bi.dashboard.snapshot_stored"
DIGEST_EVENT = "bi.dashboard.snapshot"
FOLDER_SNAPSHOTS = ("bi_dashboards.snapshots", "Dashboard snapshots", "bi.snapshot.folder")
CONTAINER_PREFIX = "DSH"
#: How many breakdown groups a snapshot row spells out.
BREAKDOWN_GROUPS_SHOWN = 5


def is_snapshot_spec(spec: dict[str, Any] | None) -> bool:
    return isinstance(spec, dict) and spec.get("kind") == SNAPSHOT_KIND


def _uuid(raw: Any) -> uuid.UUID | None:
    if isinstance(raw, uuid.UUID):
        return raw
    try:
        return uuid.UUID(str(raw)) if raw else None
    except ValueError:
        return None


def snapshot_target(spec: dict[str, Any], project_override: uuid.UUID | None = None) -> tuple[uuid.UUID, uuid.UUID]:
    """``(dashboard_id, project_id)`` a snapshot spec names.

    Raises:
        ValueError: Either id is missing or malformed.
    """
    dashboard_id = _uuid(spec.get("dashboard_id"))
    project_id = project_override or _uuid(spec.get("project_id"))
    if dashboard_id is None or project_id is None:
        raise ValueError("a dashboard snapshot needs a dashboard_id and a project_id")
    return dashboard_id, project_id


def _breakdown_text(breakdown: dict[str, Any]) -> str:
    """The first mapping in a breakdown, as ``group: value`` pairs."""
    for key, groups in breakdown.items():
        if not isinstance(groups, dict) or not groups:
            continue
        parts = []
        for group, value in list(groups.items())[:BREAKDOWN_GROUPS_SHOWN]:
            shown = value.get("pct", value.get("total")) if isinstance(value, dict) else value
            parts.append(f"{group}: {shown}")
        return f"{key}: " + ", ".join(parts)
    return ""


async def snapshot_rows(session: AsyncSession, dashboard_id: uuid.UUID, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """One row per widget: its title, KPI, value, unit and leading breakdown."""
    from app.modules.bi_dashboards.service import BIDashboardsService

    # Scoped to the one project: a project dashboard reads it directly, any
    # other dashboard reads its portfolio narrowed to that project.
    rendered = await BIDashboardsService(session).render_dashboard(dashboard_id, allowed_project_ids={project_id})
    if rendered is None:
        raise ValueError("dashboard not found")
    rows: list[dict[str, Any]] = []
    for item in rendered.widgets:
        config = item.widget.config_json or {}
        rows.append(
            {
                "widget": config.get("title") or item.widget.kpi_code or item.widget.widget_type,
                "kpi_code": item.widget.kpi_code or "",
                "value": "" if item.value is None else str(item.value),
                "unit": item.unit or "",
                "breakdown": _breakdown_text(item.breakdown or {}),
            }
        )
    return rows


def _filename(dashboard: Dashboard, moment: datetime) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (dashboard.name or "dashboard").lower()).strip("-")[:60] or "dashboard"
    return f"{slug}-{moment:%Y%m%d-%H%M}.pdf"


async def _store_in_cde(
    session: AsyncSession, dashboard: Dashboard, project_id: uuid.UUID, document: Any, user_id: str
) -> uuid.UUID | None:
    from app.modules.cde.models import DocumentContainer
    from app.modules.cde.schemas import ContainerCreate, RevisionCreate
    from app.modules.cde.service import CDEService

    code = f"{CONTAINER_PREFIX}-{dashboard.id.hex[:8].upper()}"
    service = CDEService(session)
    container = (
        await session.execute(
            select(DocumentContainer).where(
                DocumentContainer.project_id == project_id, DocumentContainer.container_code == code
            )
        )
    ).scalar_one_or_none()
    if container is None:
        container = await service.create_container(
            ContainerCreate(project_id=project_id, container_code=code, title=dashboard.name[:500]),
            user_id=user_id,
        )
    revision = await service.create_revision(
        container.id,
        RevisionCreate(file_name=document.name, document_id=document.id, mime_type="application/pdf"),
        user_id=user_id,
    )
    return revision.id


async def store_snapshot(
    session: AsyncSession,
    *,
    dashboard_id: uuid.UUID,
    project_id: uuid.UUID,
    file_path: str,
    user_id: uuid.UUID | None,
    include_in_digest: bool = False,
    recipients: list[Any] | None = None,
) -> dict[str, Any]:
    """File the rendered PDF and fan it out; returns the ids it produced."""
    from app.core.events import publish_after_commit
    from app.modules.site_sensors.evidence import file_project_document

    dashboard = await session.get(Dashboard, dashboard_id)
    if dashboard is None:
        raise ValueError("dashboard not found")
    actor = str(user_id or dashboard.owner_user_id or "")
    now = datetime.now(UTC)
    document = await file_project_document(
        session,
        project_id=project_id,
        user_id=actor,
        filename=_filename(dashboard, now),
        content=Path(file_path).read_bytes(),
        folder_path=(FOLDER_SNAPSHOTS,),
        description=dashboard.name,
        tags=[SNAPSHOT_KIND],
        metadata={"dashboard_id": str(dashboard.id), "generated_at": now.isoformat()},
    )

    revision_id: uuid.UUID | None = None
    try:
        async with session.begin_nested():
            revision_id = await _store_in_cde(session, dashboard, project_id, document, actor)
    except Exception:
        logger.warning("dashboard snapshot: CDE revision skipped for %s", dashboard.id, exc_info=True)

    try:
        from app.modules.file_references.schemas import FileReferenceCreate
        from app.modules.file_references.service import create_reference

        async with session.begin_nested():
            await create_reference(
                session,
                FileReferenceCreate(
                    project_id=project_id,
                    file_kind="document",
                    file_id=str(document.id),
                    target_type="dashboard",
                    target_id=str(dashboard.id),
                    relation="snapshot",
                    target_label=dashboard.name[:255],
                ),
                _uuid(actor),
            )
    except Exception:
        logger.warning("dashboard snapshot: file reference skipped for %s", dashboard.id, exc_info=True)

    payload = {
        "dashboard_id": str(dashboard.id),
        "project_id": str(project_id),
        "document_id": str(document.id),
        "cde_revision_id": str(revision_id) if revision_id else None,
        "file_name": document.name,
    }
    if include_in_digest:
        await _offer_in_digest(session, dashboard, project_id, payload, recipients or [])
    publish_after_commit(session, SNAPSHOT_EVENT, payload, source_module="oe_bi_dashboards")
    return payload


async def can_receive_snapshot(session: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """A snapshot of project data only goes to a project member or a platform admin."""
    from app.modules.documents.folder_permissions_service import is_project_member
    from app.modules.users.models import User

    if await is_project_member(session, project_id, user_id):
        return True
    user = await session.get(User, user_id)
    return user is not None and user.role == "admin" and bool(user.is_active)


async def _offer_in_digest(
    session: AsyncSession,
    dashboard: Dashboard,
    project_id: uuid.UUID,
    payload: dict[str, Any],
    recipients: list[Any],
) -> None:
    """Queue the snapshot for each recipient; their preference picks digest or now."""
    from app.core.events import publish_after_commit
    from app.modules.notifications.service import NotificationService

    # A recipient is a user id, or a ``{"user_id": ...}`` entry from a schedule.
    raw = [r.get("user_id") if isinstance(r, dict) else r for r in recipients]
    users = [u for u in (_uuid(r) for r in raw) if u is not None]
    if not users and dashboard.owner_user_id is not None:
        users = [dashboard.owner_user_id]
    users = [u for u in users if await can_receive_snapshot(session, project_id, u)]
    outbox: list[tuple[str, dict[str, Any]]] = []
    service = NotificationService(session)
    for user in users:
        try:
            async with session.begin_nested():
                await service.enqueue_or_dispatch(
                    DIGEST_EVENT,
                    user,
                    {
                        "title_key": "notifications.bi.dashboard_snapshot.title",
                        "body_key": "notifications.bi.dashboard_snapshot.body",
                        "body_context": {"dashboard": dashboard.name},
                        "action_url": f"/projects/{project_id}/cde",
                        "entity_type": "document",
                        "entity_id": payload["document_id"],
                        "project_id": str(project_id),
                    },
                    channel="email",
                    deferred=outbox,
                )
        except Exception:
            logger.warning("dashboard snapshot: digest skipped for user %s", user, exc_info=True)
    for name, data in outbox:
        publish_after_commit(session, name, data, source_module="oe_notifications")


__all__ = [
    "SNAPSHOT_EVENT",
    "SNAPSHOT_KIND",
    "is_snapshot_spec",
    "snapshot_rows",
    "snapshot_target",
    "store_snapshot",
]
