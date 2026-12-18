# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issues register export: a workbook or a PDF, filed as a project document.

The register is a record a team sends out ("open issues as at Friday"), so the
export is not a throwaway download: it is written to the project's upload
store, gets a ``Document`` row like any upload, and is linked to the project
through ``file_references`` (relation ``issues_register``), which puts it in
the document register and its revision and share tooling.

Words come from ``document_forms.issues_register`` in ``backend/locales``,
the layout from :mod:`app.core.register_export`.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.document_forms_i18n import register_form_catalogue
from app.core.regional_format import format_timestamp
from app.core.register_context import load_project_header
from app.core.register_export import (
    RegisterColumn,
    RegisterDocument,
    build_register_pdf,
    build_register_xlsx,
    export_filename,
)
from app.modules.issues.schemas import IssueOut

CATALOGUE = register_form_catalogue("issues_register")

MIME = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


def _revision(item: IssueOut) -> str:
    s = item.staleness
    if s is None or not s.raised_label:
        return ""
    if s.is_stale and s.current_label:
        return f"{s.raised_label} -> {s.current_label}"
    return s.raised_label


def register_document(items: list[IssueOut], *, project: Any, locale: str, generated: str) -> RegisterDocument:
    """Describe the register for the PDF and workbook renderers."""
    locale = CATALOGUE.normalize(locale)
    tr = CATALOGUE.tr
    columns = [
        RegisterColumn(tr(locale, "col_reference"), weight=1.2, xlsx_width=16, nobreak=True),
        RegisterColumn(tr(locale, "col_source"), weight=1.1, xlsx_width=14),
        RegisterColumn(tr(locale, "col_title"), weight=3.2, xlsx_width=48, wrap=True),
        RegisterColumn(tr(locale, "col_status"), weight=1.1, xlsx_width=14),
        RegisterColumn(tr(locale, "col_priority"), weight=1.0, xlsx_width=12),
        RegisterColumn(tr(locale, "col_assignee"), weight=1.6, xlsx_width=24),
        RegisterColumn(tr(locale, "col_company"), weight=1.5, xlsx_width=24),
        RegisterColumn(tr(locale, "col_due"), kind="date", weight=1.1, xlsx_width=13),
        RegisterColumn(tr(locale, "col_location"), weight=1.4, xlsx_width=22, wrap=True),
        RegisterColumn(tr(locale, "col_revision"), weight=1.1, xlsx_width=14),
    ]
    rows = [
        [
            i.reference or i.raw_id[:8],
            CATALOGUE.label("source", i.source, locale),
            i.title,
            CATALOGUE.label("status", i.status, locale),
            CATALOGUE.label("priority", i.priority, locale),
            i.assignee_name or i.assignee or "",
            i.company or "",
            i.due_date,
            i.location or "",
            _revision(i),
        ]
        for i in items
    ]
    return RegisterDocument(
        title=tr(locale, "register_title"),
        columns=columns,
        rows=rows,
        details=CATALOGUE.register_details(locale, project, count=len(rows)),
        locale=locale,
        number_style=project.number_style,
        generated=generated,
        empty_text=tr(locale, "empty_register"),
        **CATALOGUE.furniture(locale, project),
    )


def render(items: list[IssueOut], *, project: Any, locale: str, fmt: str) -> tuple[bytes, str]:
    """The export's bytes and its file name."""
    now = datetime.now(tz=UTC)
    doc = register_document(
        items, project=project, locale=locale, generated=format_timestamp(now, getattr(project, "country", None))
    )
    data = build_register_pdf(doc) if fmt == "pdf" else build_register_xlsx(doc).getvalue()
    stem = f"{CATALOGUE.tr(locale, 'register_filename')}-{now:%Y%m%d-%H%M}"
    return data, export_filename(stem, "issues-register", fmt)


async def store_export(
    session: AsyncSession,
    *,
    project_id: uuid.UUID,
    items: list[IssueOut],
    fmt: str,
    locale: str,
    user_id: str,
) -> Any:
    """Render the register, file it as a project document and link it to the project."""
    from app.modules.documents.models import Document
    from app.modules.documents.service import UPLOAD_BASE
    from app.modules.file_references.schemas import FileReferenceCreate
    from app.modules.file_references.service import create_reference

    project = await load_project_header(session, project_id)
    data, name = await asyncio.to_thread(render, items, project=project, locale=locale, fmt=fmt)
    upload_dir = UPLOAD_BASE / str(project_id)
    await asyncio.to_thread(upload_dir.mkdir, parents=True, exist_ok=True)
    path = upload_dir / f"{uuid.uuid4().hex[:12]}_{name}"
    await asyncio.to_thread(path.write_bytes, data)

    doc = Document(
        project_id=project_id,
        name=name,
        description=CATALOGUE.tr(locale, "register_title"),
        category="other",
        file_size=len(data),
        mime_type=MIME[fmt],
        file_path=str(path),
        uploaded_by=str(user_id),
        tags=["issues-register"],
        metadata_={"generated_by": "oe_issues", "rows": len(items), "format": fmt},
    )
    session.add(doc)
    await session.flush()
    await create_reference(
        session,
        FileReferenceCreate(
            project_id=project_id,
            file_kind="document",
            file_id=str(doc.id),
            target_type="project",
            target_id=str(project_id),
            relation="issues_register",
            target_label=CATALOGUE.tr(locale, "register_title"),
        ),
        uuid.UUID(str(user_id)),
    )
    return doc
