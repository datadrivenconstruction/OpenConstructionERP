# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issued minutes become a real CDE document, filed in a project folder and linked.

Issuing renders the minutes through the document-template ``meetings.minutes`` kind
(the structured PDF is the fallback), writes the PDF, files a Documents hub row in a
folder derived from the series, adds it as a revision of the meeting's CDE container
(shared, suitable for information), and links it back to the meeting, the follow-up
tasks and the records the decisions and actions refer to.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.json_merge import merge_metadata
from app.modules.meetings import logic
from app.modules.meetings.models import Meeting, MeetingMinutes
from app.modules.meetings.schemas import MinutesFolderPreview, MinutesSettings

logger = logging.getLogger(__name__)

SETTINGS_KEY = "meetings_minutes"
DEFAULT_FOLDER_TEMPLATE = "Meetings/{series}"
CONTAINER_SOURCE = "meetings.minutes"
SUITABILITY = "S2"  # shared, suitable for information
CDE_STATE = "shared"
_SEGMENT_MAX = 80


def minutes_storage_dir(project_id: uuid.UUID) -> Path:
    """Directory the issued minutes PDFs are written to (below the operator data dir when set)."""
    from app.core.home_state import LEGACY_HOME_ROOT, home_state_dir

    return home_state_dir(LEGACY_HOME_ROOT, "uploads", str(project_id), "minutes")


def _segment(text: str) -> str:
    cleaned = re.sub(r"[\x00-\x1f\\/]+", "-", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .-")
    return cleaned[:_SEGMENT_MAX]


def folder_path(template: str, series: str) -> str:
    """Resolve ``Meetings/{series}`` into clean path segments; the series name never adds levels."""
    parts = [_segment((seg or "").replace("{series}", _segment(series))) for seg in str(template).split("/")]
    parts = [p for p in parts if p]
    return "/".join(parts) or _segment(series) or "Meetings"


def _slug(segment: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", segment.lower()).strip("-") or "folder"


async def load_settings(session: AsyncSession, project_id: uuid.UUID) -> MinutesSettings:
    """The project's minutes filing settings; defaults when none are saved."""
    from app.modules.projects.models import Project

    project = await session.get(Project, project_id)
    raw = (project.metadata_ or {}).get(SETTINGS_KEY) if project is not None else None
    try:
        return MinutesSettings.model_validate(raw or {})
    except ValueError:
        return MinutesSettings()


async def save_settings(session: AsyncSession, project_id: uuid.UUID, data: MinutesSettings) -> MinutesSettings:
    """Persist the project's minutes filing settings."""
    from app.modules.projects.models import Project

    project = await session.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    project.metadata_ = merge_metadata(project.metadata_, {SETTINGS_KEY: data.model_dump()})
    await session.flush()
    return data


async def series_title(session: AsyncSession, meeting: Meeting) -> str:
    """Name of the meeting's series: the master meeting's title, else the meeting type."""
    if meeting.series_id:
        try:
            master = await session.get(Meeting, uuid.UUID(str(meeting.series_id)))
        except ValueError:
            master = None
        if master is not None and master.title:
            return master.title
    return (meeting.meeting_type or meeting.title or "Meeting").replace("_", " ").title()


def file_name_for(code: str, revision: int) -> str:
    """The stored file name; preview and issue use the same one."""
    return f"{code}_R{revision:02d}.pdf"


def container_code_for(meeting: Meeting) -> str:
    base = _segment(meeting.meeting_number or "") or str(meeting.id)[:8]
    return f"MIN-{base}".replace(" ", "-")[:120]


async def _naming_violations(session: AsyncSession, meeting: Meeting, code: str) -> list[dict[str, Any]]:
    """Ask the project's numbering scheme (if one is pinned) about the container code."""
    try:
        from app.core.cde_naming import check_container_code
    except ImportError:
        return []
    digits = re.sub(r"\D", "", meeting.meeting_number or "")
    parts = {"form_code": "MIN", "sequence_number": digits[-6:] or None}
    try:
        await check_container_code(session, meeting.project_id, code, parts)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        return [v for v in (detail.get("violations") or []) if isinstance(v, dict)]
    except Exception:  # noqa: BLE001 - a broken checker never blocks the minutes
        logger.warning("minutes: numbering check failed for %s", code, exc_info=True)
    return []


async def _existing_container(session: AsyncSession, project_id: uuid.UUID, code: str) -> Any | None:
    from app.modules.cde.models import DocumentContainer

    stmt = select(DocumentContainer).where(
        DocumentContainer.project_id == project_id, DocumentContainer.container_code == code
    )
    return (await session.execute(stmt)).scalars().first()


async def preview(
    session: AsyncSession,
    meeting: Meeting,
    minutes: MeetingMinutes | None,
    *,
    folder_override: str | None = None,
) -> MinutesFolderPreview:
    """Where and under which name issuing would file the minutes. Writes nothing."""
    settings = await load_settings(session, meeting.project_id)
    series = await series_title(session, meeting)
    template = folder_override or settings.folder_template
    code = container_code_for(meeting)
    container = await _existing_container(session, meeting.project_id, code)
    next_rev = 1
    if container is not None:
        from app.modules.cde.repository import RevisionRepository

        next_rev = await RevisionRepository(session).next_revision_number(container.id)
    content = minutes.content if minutes is not None and isinstance(minutes.content, dict) else {}
    recipients = {str(a.get("user_id")) for a in (meeting.attendees or []) if isinstance(a, dict) and a.get("user_id")}
    return MinutesFolderPreview(
        folder=folder_path(template, series),
        folder_template=template,
        file_name=file_name_for(code, minutes.revision_number if minutes is not None else next_rev),
        container_code=code,
        next_revision=next_rev,
        existing_container=container is not None,
        suitability_code=SUITABILITY,
        cde_state=CDE_STATE,
        naming_violations=await _naming_violations(session, meeting, code),
        recipients=len(recipients),
        problems=logic.minutes_issue_problems(content) if minutes is not None else [],
    )


async def ensure_folder(session: AsyncSession, project_id: uuid.UUID, path: str) -> Any:
    """Find or create the nested Documents folders of ``path``; returns the leaf folder."""
    from app.modules.documents.models import DocumentFolder

    parent: Any = None
    code_parts: list[str] = []
    for name in [p for p in path.split("/") if p]:
        code_parts.append(_slug(name))
        code = "/".join(code_parts)[:120]
        stmt = select(DocumentFolder).where(DocumentFolder.project_id == project_id, DocumentFolder.code == code)
        folder = (await session.execute(stmt)).scalars().first()
        if folder is None:
            folder = DocumentFolder(
                project_id=project_id,
                code=code,
                parent_id=parent.id if parent is not None else None,
                name=name,
                source="manual",
            )
            session.add(folder)
            await session.flush()
        parent = folder
    return parent


async def render_pdf(session: AsyncSession, meeting: Meeting, minutes: MeetingMinutes, locale: str | None) -> bytes:
    """Render through the ``meetings.minutes`` document template; fall back to the structured PDF."""
    try:
        from app.core.doc_templates.registry import get_kind
        from app.modules.doc_templates import service as dt_service
        from app.modules.doc_templates.kinds import register_builtin_kinds

        register_builtin_kinds()
        kind = get_kind("meetings.minutes")
        if kind is not None:
            async with session.begin_nested():
                pdf, _name, _lang = await dt_service.issue(
                    session, kind, str(meeting.id), locale, [], str(minutes.issued_by or ""), None
                )
            if pdf:
                return pdf
    except Exception:  # noqa: BLE001 - a template problem must not stop the minutes going out
        logger.warning(
            "minutes: template render failed for meeting %s, using the structured PDF", meeting.id, exc_info=True
        )

    from types import SimpleNamespace

    from app.core.regional_format import project_country
    from app.modules.meetings.pdf import build_minutes_pdf, resolve_minutes_locale
    from app.modules.projects.models import Project

    project = await session.get(Project, meeting.project_id)
    content = minutes.content if isinstance(minutes.content, dict) else {}
    doc_locale = resolve_minutes_locale(locale, {"language": content.get("language")})
    meeting_snapshot = SimpleNamespace(
        title=meeting.title, meeting_date=meeting.meeting_date, meeting_number=meeting.meeting_number
    )
    minutes_snapshot = SimpleNamespace(content=minutes.content, status=minutes.status, issued_at=minutes.issued_at)
    return await asyncio.to_thread(
        build_minutes_pdf,
        meeting_snapshot,
        minutes_snapshot,
        project.name if project else "",
        doc_locale,
        project_country(project),
    )


async def _link(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    file_kind: str,
    file_id: str,
    target_type: str,
    target_id: str,
    relation: str,
    label: str | None = None,
    user_id: str | None = None,
) -> None:
    from app.modules.file_references.schemas import FileReferenceCreate
    from app.modules.file_references.service import create_reference

    try:
        actor = uuid.UUID(str(user_id)) if user_id else None
    except ValueError:
        actor = None
    try:
        async with session.begin_nested():
            await create_reference(
                session,
                FileReferenceCreate(
                    project_id=project_id,
                    file_kind=file_kind,
                    file_id=file_id,
                    target_type=target_type,
                    target_id=target_id,
                    relation=relation,
                    target_label=(label or None),
                ),
                actor,
            )
    except Exception:  # noqa: BLE001 - one bad link never blocks issuing
        logger.warning(
            "minutes: could not link %s %s -> %s %s", file_kind, file_id, target_type, target_id, exc_info=True
        )


async def link_minutes_document(
    session: AsyncSession,
    meeting: Meeting,
    minutes: MeetingMinutes,
    document_id: str,
    *,
    user_id: str | None,
) -> int:
    """Link the stored PDF to the meeting, its follow-up tasks and every record the minutes refer to."""
    pid = meeting.project_id
    count = 0

    async def link(target_type: str, target_id: str, relation: str, label: str | None = None) -> None:
        nonlocal count
        await _link(
            session,
            project_id=pid,
            file_kind="document",
            file_id=document_id,
            target_type=target_type,
            target_id=target_id,
            relation=relation,
            label=label,
            user_id=user_id,
        )
        count += 1

    await link("meeting", str(meeting.id), "minutes_of", f"{meeting.meeting_number} {meeting.title}"[:255])

    content = minutes.content if isinstance(minutes.content, dict) else {}
    refs: list[dict[str, str]] = []
    for action in content.get("action_items") or []:
        if not isinstance(action, dict):
            continue
        if action.get("task_id"):
            await link("task", str(action["task_id"]), "action", str(action.get("description") or "")[:255])
        refs.extend(logic.clean_references(action.get("references")))
    for item in content.get("agenda") or []:
        if isinstance(item, dict):
            refs.extend(logic.clean_references(item.get("references")))

    seen: set[tuple[str, str]] = set()
    for ref in refs:
        key = (ref["type"], ref["id"])
        if key in seen:
            continue
        seen.add(key)
        if ref["type"] == "document":
            # The referenced file is the one being linked: it is discussed in this meeting.
            await _link(
                session,
                project_id=pid,
                file_kind="document",
                file_id=ref["id"],
                target_type="meeting",
                target_id=str(meeting.id),
                relation="discussed_in",
                label=ref["label"] or None,
                user_id=user_id,
            )
            count += 1
        else:
            await link(ref["type"], ref["id"], "references", ref["label"] or None)
    return count


async def store_issued_minutes(
    session: AsyncSession,
    meeting: Meeting,
    minutes: MeetingMinutes,
    *,
    user_id: str | None,
    folder_override: str | None = None,
    locale: str | None = None,
) -> dict[str, Any]:
    """File the issued minutes as a CDE document revision and link it. Returns what was stored."""
    from app.core.cde_naming import server_write
    from app.modules.cde.schemas import ContainerCreate, RevisionCreate
    from app.modules.cde.service import CDEService
    from app.modules.documents.models import Document

    settings = await load_settings(session, meeting.project_id)
    series = await series_title(session, meeting)
    path = folder_path(folder_override or settings.folder_template, series)
    folder = await ensure_folder(session, meeting.project_id, path)
    code = container_code_for(meeting)
    violations = await _naming_violations(session, meeting, code)

    pdf = await render_pdf(session, meeting, minutes, locale)

    cde = CDEService(session)
    container = await _existing_container(session, meeting.project_id, code)
    if container is None:
        with server_write():
            container = await cde.create_container(
                ContainerCreate(
                    project_id=meeting.project_id,
                    container_code=code,
                    form_code="MIN",
                    cde_state=CDE_STATE,
                    suitability_code=SUITABILITY,
                    title=f"{meeting.meeting_number} {meeting.title}"[:500],
                    description="Meeting minutes",
                    metadata={
                        "source": CONTAINER_SOURCE,
                        "meeting_id": str(meeting.id),
                        "series_id": meeting.series_id,
                        "folder": path,
                        "naming_violations": violations,
                    },
                ),
                user_id=user_id,
            )
    file_name = file_name_for(code, minutes.revision_number)

    target_dir = minutes_storage_dir(meeting.project_id)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{uuid.uuid4().hex[:12]}_{file_name}"
    await asyncio.to_thread(target.write_bytes, pdf)

    doc = Document(
        project_id=meeting.project_id,
        name=file_name[:255],
        description=f"Minutes {meeting.meeting_number}: {meeting.title}"[:2000],
        category="correspondence",
        file_size=len(pdf),
        mime_type="application/pdf",
        file_path=str(target),
        version=minutes.revision_number,
        uploaded_by=str(user_id) if user_id else "",
        tags=["meeting", "minutes", series[:60]],
        metadata_={
            "source": CONTAINER_SOURCE,
            "meeting_id": str(meeting.id),
            "minutes_id": str(minutes.id),
            "minutes_revision": minutes.revision_number,
        },
        cde_state=CDE_STATE,
        suitability_code=SUITABILITY,
        is_current_revision=True,
        folder_id=folder.id if folder is not None else None,
    )
    session.add(doc)
    await session.flush()

    revision = await cde.create_revision(
        container.id,
        RevisionCreate(
            file_name=file_name,
            file_size=str(len(pdf)),
            mime_type="application/pdf",
            document_id=doc.id,
            is_preliminary=False,
            change_summary=minutes.change_summary,
            metadata={"minutes_id": str(minutes.id), "minutes_revision": minutes.revision_number},
        ),
        user_id=user_id,
    )
    doc.revision_code = revision.revision_code

    # Earlier revisions of the same minutes stop being the current file.
    prior_ids = [
        uuid.UUID(d)
        for d in (
            await session.execute(
                select(MeetingMinutes.document_id).where(
                    MeetingMinutes.meeting_id == meeting.id,
                    MeetingMinutes.id != minutes.id,
                    MeetingMinutes.document_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
        if d
    ]
    if prior_ids:
        previous = (await session.execute(select(Document).where(Document.id.in_(prior_ids)))).scalars().all()
        for old in previous:
            old.is_current_revision = False
        doc.parent_document_id = max(previous, key=lambda d: d.version or 0).id

    minutes.document_id = str(doc.id)
    minutes.cde_container_id = container.id
    minutes.cde_revision_id = revision.id
    minutes.storage_folder = path

    # The meeting lists its minutes file next to its other documents.
    meeting.document_ids = [*[d for d in (meeting.document_ids or []) if d != str(doc.id)], str(doc.id)]

    links = await link_minutes_document(session, meeting, minutes, str(doc.id), user_id=user_id)
    await session.flush()
    return {
        "document_id": str(doc.id),
        "container_id": str(container.id),
        "revision_id": str(revision.id),
        "revision_code": revision.revision_code,
        "folder": path,
        "file_name": file_name,
        "links": links,
        "naming_violations": violations,
    }
