# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The four notice kinds in the document generator, and the notice as a printable record.

Each kind (site instruction, notice of non-conformance, stop-work order, defect
notice) is a ``pdf`` document kind, so a firm edits its wording in Document
templates, uploads a Word template for it, and issues it as PDF or DOCX. The
built-in wording per language comes from the country presets
(:mod:`app.core.site_notice_presets`); the preset chosen on a notice decides
the wording, labels, locked statements and signature blocks it prints, unless
the firm has published its own wording for that kind and language.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.doc_templates.pdf import LegalNote, TableSpec
from app.core.doc_templates.registry import DocumentKind, MergeField, RecordDocument, register_kind
from app.core.site_notice_presets import (
    NOTICE_KINDS,
    get_preset,
    kind_wording,
    preset_for_language,
)

__all__ = [
    "KIND_LABELS",
    "kind_key",
    "notice_blocks",
    "notice_legal",
    "notice_record",
    "register_notice_kinds",
]

KIND_LABELS: dict[str, str] = {
    "site_instruction": "Site instruction",
    "nonconformance_notice": "Notice of non-conformance",
    "stop_work_order": "Stop-work order",
    "defect_notice": "Defect notice",
}
_BLOCKS: tuple[str, ...] = ("title", "intro", "terms", "closing", "signature", "footer")
_LANGUAGES: tuple[str, ...] = ("en", "de", "fr", "ru")
_FIELDS = (
    MergeField("project.name", "text", "Riverside Block B", "project"),
    MergeField("project.code", "text", "RB-B", "project"),
    MergeField("entity.legal_name", "text", "Muster Bau GmbH", "company"),
    MergeField("entity.address", "text", "Hauptstr. 1, 10115 Berlin", "company"),
    MergeField("doc.number", "text", "SI-0007", "document"),
    MergeField("doc.subject", "text", "Fire stopping level 3", "document"),
    MergeField("doc.date", "date", "01.12.2026", "document"),
    MergeField("doc.due_date", "date", "15.12.2026", "document"),
    MergeField("recipient.name", "text", "Builder Ltd", "recipient"),
    MergeField("sender.name", "text", "Jane Smith", "sender"),
)
_COLUMNS: tuple[tuple[str, str, float], ...] = (
    ("no", "col_no", 9),
    ("remark", "col_remark", 62),
    ("location", "col_location", 26),
    ("norm", "col_norm", 26),
    ("action", "col_action", 34),
    ("due", "col_due", 20),
)
_FIELD_OF_COLUMN = {"location": "location", "norm": "norm_ref", "action": "required_action", "due": "due_date"}


def kind_key(kind: str) -> str:
    """Document kind key of a notice kind, e.g. ``site_notices.site_instruction``."""
    return f"site_notices.{kind}"


def _signature_text(preset: dict[str, Any]) -> str:
    return "\n\n".join(f"{s.get('label', '')}: ______________________" for s in preset.get("signatures") or [])


def notice_blocks(preset_code: str | None, kind: str) -> dict[str, str]:
    """The preset's wording of *kind* as document blocks."""
    preset = get_preset(preset_code)
    wording = kind_wording(preset_code, kind)
    blocks = {b: str(wording.get(b) or "") for b in ("title", "intro", "terms", "closing")}
    blocks["signature"] = _signature_text(preset)
    blocks["footer"] = ""
    return blocks


def notice_legal(preset_code: str | None, kind: str) -> list[LegalNote]:
    """The preset's locked statements of *kind*; printed on every issue, never editable."""
    preset = get_preset(preset_code)
    return [LegalNote(str(t), preset.get("label", "")) for t in kind_wording(preset_code, kind).get("legal") or []]


def _defaults_for(kind: str):  # type: ignore[no-untyped-def]
    def _defaults(lang: str) -> dict[str, str]:
        code = preset_for_language(lang)
        if get_preset(code).get("language") != lang:
            return {}
        return notice_blocks(code, kind)

    return _defaults


async def notice_record(session: AsyncSession, notice: Any, lang: str | None = None) -> RecordDocument:
    """Everything the generator needs to print *notice*, formatted in its language."""
    from app.modules.doc_templates.documents import _date, _project, _seller_values

    lang = lang or notice.language or "en"
    preset = get_preset(notice.preset)
    labels = preset.get("labels") or {}
    project = await _project(session, notice.project_id)
    values = {
        **_seller_values(),
        "project.name": getattr(project, "name", "") or "",
        "project.code": getattr(project, "code", "") or "",
        "doc.number": notice.notice_number or "",
        "doc.subject": notice.subject or "",
        "doc.date": _date(notice.issued_at or notice.created_at, lang),
        "doc.due_date": _date(notice.response_due_date, lang),
        "recipient.name": notice.recipient_name or "",
        "sender.name": notice.sender_name or "",
    }
    meta = [
        (labels.get("number", "Number"), values["doc.number"]),
        (labels.get("date", "Date"), values["doc.date"]),
        (labels.get("project", "Project"), values["project.name"]),
        (labels.get("recipient", "To"), values["recipient.name"]),
        (labels.get("issuer", "Issued by"), values["sender.name"]),
        (labels.get("response_due", "Reply due"), values["doc.due_date"]),
    ]
    remarks = list(notice.remarks or [])
    shown = set(preset.get("fields") or ())
    cols = [
        c
        for c in _COLUMNS
        if c[0] in ("no", "remark")
        or (_FIELD_OF_COLUMN[c[0]] in shown and any(getattr(r, _FIELD_OF_COLUMN[c[0]]) for r in remarks))
    ]

    def _cell(r: Any, key: str) -> str:
        if key == "no":
            return str(r.ordinal)
        if key == "remark":
            return r.description or ""
        if key == "location":
            return r.location or ""
        if key == "norm":
            return r.norm_ref or ""
        if key == "action":
            return r.required_action or ""
        return _date(r.due_date, lang)

    table = TableSpec(
        header=[labels.get(c[1], c[0]) for c in cols],
        rows=[[_cell(r, c[0]) for c in cols] for r in remarks],
        col_widths_mm=None,
        keys=tuple(c[0] for c in cols),
    )
    number = notice.notice_number or "draft"
    return RecordDocument(
        values=values,
        meta=[m for m in meta if m[1]],
        table=table if remarks else None,
        project_id=notice.project_id,
        filename=f"{notice.kind}-{number}",
        locale=lang,
    )


def _records_for(kind: str):  # type: ignore[no-untyped-def]
    async def _records(session: Any, project_ids: set[Any] | None) -> list[tuple[str, str]]:
        from app.modules.site_notices.models import SiteNotice

        stmt = (
            select(SiteNotice.id, SiteNotice.notice_number, SiteNotice.subject)
            .where(SiteNotice.kind == kind)
            .order_by(SiteNotice.created_at.desc())
            .limit(50)
        )
        if project_ids is not None:
            stmt = stmt.where(SiteNotice.project_id.in_(project_ids))
        return [(str(i), f"{n or 'draft'} {s}") for i, n, s in (await session.execute(stmt)).all()]

    return _records


def _record_document_for(kind: str):  # type: ignore[no-untyped-def]
    async def _record(session: Any, record_id: str, lang: str) -> RecordDocument:
        from app.modules.site_notices.models import SiteNotice

        notice = await session.get(SiteNotice, uuid.UUID(record_id))
        if notice is None or notice.kind != kind:
            raise LookupError(record_id)
        return await notice_record(session, notice, lang)

    return _record


def register_notice_kinds() -> None:
    """Register the four notice kinds with the document generator. Idempotent."""
    for kind in NOTICE_KINDS:
        register_kind(
            DocumentKind(
                key=kind_key(kind),
                channel="pdf",
                module="site_notices",
                label=KIND_LABELS[kind],
                blocks=_BLOCKS,
                fields=_FIELDS,
                defaults=_defaults_for(kind),
                languages=_LANGUAGES,
                required_blocks=("title",),
                records=_records_for(kind),
                record_document=_record_document_for(kind),
            )
        )
