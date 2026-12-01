# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""File-version linkage shared by every issue raised against a document.

Two revision mechanisms coexist in the documents module:

* a re-upload on the same document row registers a new ``FileVersion`` in the
  chain keyed by ``(project_id, file_kind, canonical_name)``;
* a formal revision is a new ``Document`` row whose ``parent_document_id`` is the
  chain root, labelled with ``revision_code`` (see ``documents/revisions.py``).

:func:`resolve_file_version_id` stamps the chain head at creation time, and
:func:`staleness_for` answers "raised on rev C, current rev E" for either
mechanism. Both are best effort: a missing table or row never fails the caller.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Staleness:
    """Revision state of one issue's source file."""

    raised_label: str | None
    current_label: str | None
    current_document_id: str | None
    is_stale: bool


def _as_uuid(value: object) -> uuid.UUID | None:
    if value is None or value == "":
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


async def resolve_file_version_id(
    session: AsyncSession,
    *,
    document_id: str | uuid.UUID | None,
    explicit: uuid.UUID | None = None,
) -> uuid.UUID | None:
    """The version an issue is raised against: ``explicit``, else the chain head of ``document_id``."""
    if explicit is not None:
        return explicit
    if not document_id:
        return None
    try:
        from app.modules.file_versions.repository import FileVersionRepository

        repo = FileVersionRepository(session)
        seeds = await repo.list_for_file_id(str(document_id), "document")
        if not seeds:
            return None
        chain = await repo.list_chain(
            project_id=seeds[0].project_id,
            file_kind=seeds[0].file_kind,
            canonical_name=seeds[0].canonical_name,
        )
        current = next((r for r in chain if r.is_current), None)
        return current.id if current else None
    except Exception:
        logger.debug("file_version_id default failed; leaving NULL", exc_info=True)
        return None


def _doc_label(doc: object | None) -> str | None:
    if doc is None:
        return None
    code = (getattr(doc, "revision_code", None) or "").strip()
    if code:
        return code
    version = getattr(doc, "version", None)
    return f"v{version}" if version else None


async def staleness_for(
    session: AsyncSession,
    *,
    document_id: str | None,
    file_version_id: str | None,
) -> Staleness | None:
    """Revision state for one issue, or ``None`` when it is not tied to a file."""
    fv_id = _as_uuid(file_version_id)
    doc_id = _as_uuid(document_id)
    if fv_id is None and doc_id is None:
        return None
    try:
        from app.modules.documents import revisions
        from app.modules.documents.models import Document
        from app.modules.file_versions.models import FileVersion

        raised_label: str | None = None
        current_label: str | None = None
        current_doc_id: str | None = str(doc_id) if doc_id else None
        stale = False

        doc = await session.get(Document, doc_id) if doc_id else None
        if fv_id is not None:
            fv = await session.get(FileVersion, fv_id)
            if fv is not None:
                raised_label = f"v{fv.version_number}"
                if not fv.is_current:
                    head = (
                        await session.execute(
                            select(FileVersion).where(
                                FileVersion.project_id == fv.project_id,
                                FileVersion.file_kind == fv.file_kind,
                                FileVersion.canonical_name == fv.canonical_name,
                                FileVersion.is_current.is_(True),
                            )
                        )
                    ).scalar_one_or_none()
                    if head is not None and head.id != fv.id:
                        stale = True
                        current_label = f"v{head.version_number}"
                if current_label is None:
                    current_label = raised_label
        if doc is not None:
            # A formal revision code outranks the internal upload counter.
            if (getattr(doc, "revision_code", None) or "").strip():
                raised_label = _doc_label(doc)
                if not stale:
                    current_label = raised_label
            if revisions.is_superseded(doc):
                current = await revisions.current_revision(session, doc)
                if current is not None and current.id != doc.id:
                    stale = True
                    current_label = _doc_label(current)
                    current_doc_id = str(current.id)
            raised_label = raised_label or _doc_label(doc)
            current_label = current_label or raised_label
        return Staleness(
            raised_label=raised_label,
            current_label=current_label,
            current_document_id=current_doc_id,
            is_stale=stale,
        )
    except Exception:
        logger.debug("staleness lookup failed", exc_info=True)
        return None
