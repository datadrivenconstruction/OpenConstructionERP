# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Opening requests as BCF topics (topic GUID = request id), built with the bcf module's writer."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, time
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.openings.models import OpeningRequest
from app.modules.openings.repository import OpeningRepository

OPENING_LABEL = "Opening"

_BCF_STATUS = {
    "draft": "Open",
    "submitted": "Open",
    "under_review": "In Progress",
    "approved": "Active",
    "approved_with_changes": "Active",
    "rejected": "Closed",
    "built": "Resolved",
    "verified": "Closed",
    "withdrawn": "Closed",
    "resolved": "Closed",
}


def _aware(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return datetime.combine(value, time(0, 0), tzinfo=UTC)


def _description(item: OpeningRequest) -> str:
    from app.modules.openings.service import _size_text  # noqa: PLC0415

    lines = [item.description or ""]
    lines.append(
        f"{item.number}: {item.penetrating_system} through {item.host_element_name or item.host_stable_id or '-'}"
    )
    lines.append(f"Size: {_size_text(item)}")
    if item.seal_system:
        lines.append(f"Seal: {item.seal_system}")
    if item.level:
        lines.append(f"Level: {item.level}")
    return "\n".join(line for line in lines if line).strip()


def topic_for(item: OpeningRequest, author: str) -> Any:
    from app.modules.bcf import bcf_xml  # noqa: PLC0415

    labels = [OPENING_LABEL, item.penetrating_system]
    if item.fire_rating_required:
        labels.append(item.fire_rating_required)
    topic = bcf_xml.ParsedTopic(
        guid=str(item.id),
        title=f"{item.number} {item.title}"[:500],
        description=_description(item),
        topic_type="Opening request",
        topic_status=_BCF_STATUS.get(item.status, "Open"),
        priority="High" if item.fire_rating_required else "Normal",
        assigned_to=item.reviewer_id,
        due_date=_aware(item.due_date),
        labels=[label for label in labels if label],
        creation_author=item.created_by or author,
        creation_date=_aware(item.created_at),
        modified_author=author,
        modified_date=_aware(item.updated_at),
    )
    selection = [s for s in (item.host_stable_id, item.penetrating_stable_id) if s]
    if item.x is not None and item.y is not None:
        z = item.z or 0.0
        # Look down-and-in at the opening from 3 m away so the host and the system are both in view.
        topic.viewpoints.append(
            bcf_xml.ParsedViewpoint(
                guid=str(uuid.uuid5(item.id, "viewpoint")),
                camera_type="perspective",
                camera={
                    "camera_view_point": {"x": item.x - 2.0, "y": item.y - 2.0, "z": z + 1.0},
                    "camera_direction": {"x": 2.0, "y": 2.0, "z": -1.0},
                    "camera_up_vector": {"x": 0.0, "y": 0.0, "z": 1.0},
                },
                components={"selection": selection},
                field_of_view=60.0,
            )
        )
    elif selection:
        topic.viewpoints.append(
            bcf_xml.ParsedViewpoint(guid=str(uuid.uuid5(item.id, "viewpoint")), components={"selection": selection})
        )
    return topic


async def export_openings_bcf(
    session: AsyncSession,
    project_id: uuid.UUID,
    *,
    ids: Sequence[uuid.UUID] | None = None,
    statuses: Sequence[str] | None = None,
    version: str = "2.1",
    author: str = "",
) -> tuple[bytes, int]:
    """``(archive, topic_count)``; ``ValueError`` for an unknown version or an empty selection."""
    from app.modules.bcf import bcf_xml  # noqa: PLC0415
    from app.modules.projects.models import Project  # noqa: PLC0415

    if version not in bcf_xml.SUPPORTED_VERSIONS:
        raise ValueError(f"Unsupported BCF version {version!r}")
    rows = await OpeningRepository(session).all_for_project(project_id, statuses=statuses)
    if ids is not None:
        wanted = {str(i) for i in ids}
        rows = [r for r in rows if str(r.id) in wanted]
    if not rows:
        raise ValueError("No opening requests matched the selection")
    topics = [topic_for(r, author) for r in rows]
    project = await session.get(Project, project_id)
    name = getattr(project, "name", None) or str(project_id)
    archive = await asyncio.to_thread(
        bcf_xml.build_bcfzip, version=version, project_id=str(project_id), project_name=name, topics=topics
    )
    return archive, len(topics)
