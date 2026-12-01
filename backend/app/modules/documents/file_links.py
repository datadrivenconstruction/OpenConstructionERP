# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Signed-link resolver for ``document`` files.

Applies the containment rules of the authenticated download route on every redeem:
the blob must sit under a safe data root, inside the document's own project, and must
not be a symlink.
"""

from __future__ import annotations

import mimetypes
import uuid
from pathlib import Path
from typing import Any

from app.core.signed_urls import ResolvedFile, register_file_resolver
from app.core.storage import is_within_project_scope, is_within_safe_root

KIND = "document"


def _media_type(name: str | None, stored: str | None) -> str:
    if stored and stored.lower() != "application/octet-stream":
        return stored
    return mimetypes.guess_type(name or "")[0] or "application/octet-stream"


async def resolve_document(session: Any, file_id: str) -> ResolvedFile | None:
    """Locate a document's stored file, or None when it is gone or escapes its roots."""
    from app.modules.documents.models import Document
    from app.modules.documents.service import UPLOAD_BASE

    try:
        doc_id = uuid.UUID(str(file_id))
    except ValueError:
        return None
    doc = await session.get(Document, doc_id)
    if doc is None or not doc.file_path:
        return None
    upload_base = Path(UPLOAD_BASE).resolve()
    raw = Path(doc.file_path)
    path = (raw if raw.is_absolute() else upload_base / raw).resolve()
    if not (
        is_within_safe_root(path, extra_roots=[upload_base])
        and is_within_project_scope(path, doc.project_id, extra_roots=[upload_base, upload_base.parent])
    ):
        return None
    if path.is_symlink() or not path.is_file():
        return None
    return ResolvedFile(
        filename=doc.name or path.name,
        media_type=_media_type(doc.name, doc.mime_type),
        local_path=path,
        project_id=str(doc.project_id),
    )


register_file_resolver(KIND, resolve_document)
