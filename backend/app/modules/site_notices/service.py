# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site notice lifecycle: draft, issue, contractor reply, verification, escalation.

``draft`` -> ``issued`` -> ``responded`` -> ``closed``; ``issued``/``responded`` ->
``escalated`` (by hand or when the deadline sweep escalates an overdue remark);
an issued notice can be ``withdrawn`` (a stop-work order lifted, a notice sent
in error). Only a draft can be edited. Issuing renders the notice once with the
country preset (or the firm's published wording), stores the PDF and the DOCX
in the Documents hub, files the PDF as a revision of a CDE container, links
both back with file references, sends the PDF by transmittal and notifies the
contractor's users. From then on the stored bytes are what every download
returns; the notice is never re-rendered.

A remark is closed by a verifier (``site_notices.verify``); with photo evidence
required (the preset default, changeable per notice) a remark without an
evidence photo cannot be accepted. When every remark is verified the notice
closes. Overdue is derived from remark due dates; the deadlines sweep reminds
and escalates, this module only reacts to its escalation event.
"""

from __future__ import annotations

import hashlib
import io
import logging
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_after_commit
from app.core.i18n import get_locale
from app.core.site_notice_presets import get_preset, number_prefix, preset_for_country, required_fields
from app.core.validation.engine import ValidationReport, validation_engine
from app.core.validation.quality_rules import rule_errors_detail, warning_findings
from app.modules.site_notices import norms
from app.modules.site_notices.documents import kind_key, notice_blocks, notice_legal, notice_record
from app.modules.site_notices.models import SiteNotice, SiteNoticeRemark
from app.modules.site_notices.repository import SiteNoticeRepository
from app.modules.site_notices.schemas import (
    LIVE_STATUSES,
    NoticeCreate,
    NoticeRespond,
    NoticeUpdate,
    RemarkIn,
    RemarkUpdate,
    RemarkVerify,
)
from app.modules.site_notices.sources import remark_from_source
from app.modules.site_notices.validators import SITE_NOTICE_RULE_SET, notice_state

logger = logging.getLogger(__name__)

SOURCE_MODULE = "site_notices"
TARGET_TYPE = "site_notice"
DOCUMENT_CATEGORY = "correspondence"
EVIDENCE_MAX_BYTES = 15 * 1024 * 1024
_EVIDENCE_TYPES = frozenset({"jpeg", "png", "gif", "webp"})


def _now() -> datetime:
    return datetime.now(UTC)


def _today() -> date:
    return _now().date()


def remark_overdue(remark: SiteNoticeRemark, notice_status: str, today: date | None = None) -> bool:
    """A remark the contractor has not answered past its due date, on a live notice."""
    return (
        notice_status in LIVE_STATUSES
        and remark.status == "open"
        and remark.due_date is not None
        and remark.due_date < (today or _today())
    )


def notice_overdue(notice: SiteNotice, today: date | None = None) -> bool:
    """Whether any remark of a live notice is past its due date unanswered."""
    return any(remark_overdue(r, notice.status, today) for r in notice.remarks or [])


class SiteNoticeService:
    """Stateless operations on notices; the caller commits."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = SiteNoticeRepository(session)

    # ── Read ────────────────────────────────────────────────────────────

    async def get(self, notice_id: uuid.UUID) -> SiteNotice:
        notice = await self.repo.get(notice_id)
        if notice is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notice not found")
        return notice

    async def list(
        self,
        project_ids: set[uuid.UUID] | None,
        *,
        project_id: uuid.UUID | None = None,
        status_filter: str | None = None,
        kind: str | None = None,
        source_type: str | None = None,
        source_id: str | None = None,
        limit: int = 500,
    ) -> list[SiteNotice]:
        rows = await self.repo.list(
            project_ids,
            project_id=project_id,
            status=None if status_filter == "overdue" else status_filter,
            kind=kind,
            source_type=source_type,
            source_id=source_id,
            limit=limit,
        )
        if status_filter == "overdue":
            rows = [n for n in rows if notice_overdue(n)]
        return rows

    async def notices_citing(self, project_id: uuid.UUID, source_type: str) -> dict[str, list[str]]:
        """``source_id -> [notice numbers]`` for every remark of a source on a project."""
        out: dict[str, list[str]] = {}
        for sid, number, st in await self.repo.citations(project_id, source_type):
            if sid and st != "withdrawn":
                out.setdefault(sid, []).append(number or "draft")
        return out

    # ── Draft ───────────────────────────────────────────────────────────

    async def _project(self, project_id: uuid.UUID) -> Any:
        from app.modules.projects.models import Project

        project = await self.session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        return project

    async def _remark_values(self, project_id: uuid.UUID, data: RemarkIn, preset: dict[str, Any]) -> dict[str, Any]:
        values: dict[str, Any] = {
            "source_type": data.source_type,
            "source_id": None,
            "source_label": "",
            "description": "",
            "location": "",
            "norm_ref": "",
            "required_action": "",
            "due_date": None,
        }
        if data.source_type != "manual":
            if not data.source_id:
                raise HTTPException(status_code=422, detail="A remark from a register needs its source_id")
            found = await remark_from_source(self.session, project_id, data.source_type, data.source_id)
            if found is None:
                raise HTTPException(
                    status_code=422, detail=f"{data.source_type} {data.source_id} is not on this project"
                )
            values.update(found)
        for key in ("description", "location", "norm_ref", "required_action"):
            given = getattr(data, key)
            if given:
                values[key] = given
        if data.due_date is not None:
            values["due_date"] = data.due_date
        if values["due_date"] is None:
            values["due_date"] = _today() + timedelta(days=int(preset.get("response_days") or 7))
        values["norm_clause_id"], values["norm_source"] = None, "free"
        if data.norm_clause_id:
            citation = await norms.cite(self.session, data.norm_clause_id)
            if citation is not None:
                values["norm_ref"] = citation.reference[:500]
                values["norm_clause_id"] = citation.clause_id
                values["norm_source"] = "registry"
        if not str(values["description"]).strip():
            raise HTTPException(status_code=422, detail="A remark needs a description")
        return values

    def _refresh_due(self, notice: SiteNotice) -> None:
        dues = [r.due_date for r in notice.remarks or [] if r.due_date is not None]
        notice.response_due_date = max(dues) if dues else None

    def _require_draft(self, notice: SiteNotice) -> None:
        if notice.status != "draft":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An issued notice cannot be changed; withdraw it and issue a new one",
            )

    async def create(self, data: NoticeCreate, user_id: str) -> SiteNotice:
        project = await self._project(data.project_id)
        code = data.preset or preset_for_country(getattr(project, "country_code", None))
        preset = get_preset(code)
        notice = SiteNotice(
            project_id=data.project_id,
            kind=data.kind,
            preset=preset["code"],
            language=(data.language or preset.get("language") or "en")[:10],
            status="draft",
            subject=data.subject,
            recipient_name=data.recipient_name or "",
            recipient_email=data.recipient_email,
            recipient_contact_id=data.recipient_contact_id,
            recipient_user_ids=[str(u) for u in data.recipient_user_ids],
            sender_name=data.sender_name or "",
            require_photo_evidence=(
                data.require_photo_evidence
                if data.require_photo_evidence is not None
                else bool(preset.get("require_photo_evidence", True))
            ),
            created_by=user_id,
            metadata_={},
        )
        notice.remarks = []
        for n, item in enumerate(data.remarks, 1):
            values = await self._remark_values(data.project_id, item, preset)
            notice.remarks.append(SiteNoticeRemark(project_id=data.project_id, ordinal=n, **values))
        self._refresh_due(notice)
        if not notice.sender_name:
            notice.sender_name = await self._user_name(user_id)
        self.session.add(notice)
        await self.session.flush()
        publish_after_commit(
            self.session,
            "site_notices.notice.created",
            self._event(notice),
            source_module=SOURCE_MODULE,
        )
        return notice

    async def update(self, notice: SiteNotice, data: NoticeUpdate) -> SiteNotice:
        self._require_draft(notice)
        fields = data.model_dump(exclude_unset=True)
        if "preset" in fields and fields["preset"]:
            fields["preset"] = get_preset(fields["preset"])["code"]
        if "recipient_user_ids" in fields and fields["recipient_user_ids"] is not None:
            fields["recipient_user_ids"] = [str(u) for u in fields["recipient_user_ids"]]
        for key, value in fields.items():
            if value is not None or key in ("recipient_email", "recipient_contact_id"):
                setattr(notice, key, value)
        await self.session.flush()
        return notice

    async def add_remark(self, notice: SiteNotice, data: RemarkIn) -> SiteNoticeRemark:
        self._require_draft(notice)
        values = await self._remark_values(notice.project_id, data, get_preset(notice.preset))
        ordinal = max((r.ordinal for r in notice.remarks or []), default=0) + 1
        remark = SiteNoticeRemark(project_id=notice.project_id, ordinal=ordinal, **values)
        notice.remarks.append(remark)
        self._refresh_due(notice)
        await self.session.flush()
        return remark

    def _remark(self, notice: SiteNotice, remark_id: uuid.UUID) -> SiteNoticeRemark:
        for r in notice.remarks or []:
            if r.id == remark_id:
                return r
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Remark not found")

    async def update_remark(self, notice: SiteNotice, remark_id: uuid.UUID, data: RemarkUpdate) -> SiteNoticeRemark:
        self._require_draft(notice)
        remark = self._remark(notice, remark_id)
        fields = data.model_dump(exclude_unset=True)
        clause = fields.pop("norm_clause_id", None)
        for key, value in fields.items():
            if value is not None:
                setattr(remark, key, value)
        if "norm_ref" in fields:
            remark.norm_clause_id, remark.norm_source = None, "free"
        if clause:
            citation = await norms.cite(self.session, clause)
            if citation is not None:
                remark.norm_ref = citation.reference[:500]
                remark.norm_clause_id = citation.clause_id
                remark.norm_source = "registry"
        self._refresh_due(notice)
        await self.session.flush()
        return remark

    async def delete_remark(self, notice: SiteNotice, remark_id: uuid.UUID) -> None:
        self._require_draft(notice)
        remark = self._remark(notice, remark_id)
        notice.remarks.remove(remark)
        for n, r in enumerate(sorted(notice.remarks, key=lambda x: x.ordinal), 1):
            r.ordinal = n
        self._refresh_due(notice)
        await self.session.flush()

    async def delete(self, notice: SiteNotice) -> None:
        self._require_draft(notice)
        await self.session.delete(notice)
        await self.session.flush()

    # ── Issue ───────────────────────────────────────────────────────────

    def issue_problems(self, notice: SiteNotice) -> list[dict[str, Any]]:
        """What stops a notice from being issued; empty when it can go."""
        problems: list[dict[str, Any]] = []
        if not notice.remarks:
            problems.append({"code": "no_remarks"})
        if not (notice.recipient_name or "").strip():
            problems.append({"code": "no_recipient"})
        needed = required_fields(notice.preset, notice.kind)
        for r in notice.remarks or []:
            if r.due_date is None:
                problems.append({"code": "no_due_date", "remark": r.ordinal})
            problems.extend(
                {"code": "missing_field", "field": f, "remark": r.ordinal}
                for f in needed
                if not str(getattr(r, f, "") or "").strip()
            )
        return problems

    async def check_rules(self, notice: SiteNotice, operation: str, as_status: str) -> ValidationReport:
        """Run the ``site_notices`` rule set over *notice* as it will be stored with *as_status*.

        ERROR findings answer 422; WARNING findings land on ``notice.validation_warnings``.
        """
        state = {**notice_state(notice), "status": as_status}
        report = await validation_engine.validate(
            data={"notice": state},
            rule_sets=[SITE_NOTICE_RULE_SET],
            target_type="site_notice",
            target_id=state["id"],
            project_id=str(notice.project_id),
            metadata={"locale": get_locale(), "operation": operation},
        )
        if report.errors:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=rule_errors_detail(
                    report, f"This notice cannot be {operation} until the errors listed below are corrected."
                ),
            )
        notice.validation_warnings = warning_findings(report)  # type: ignore[attr-defined]
        return report

    async def _next_number(self, notice: SiteNotice) -> tuple[str, int]:
        seq = await self.repo.max_sequence(notice.project_id, notice.kind) + 1
        return f"{number_prefix(notice.preset, notice.kind)}-{seq:04d}", seq

    async def _wording(self, notice: SiteNotice) -> tuple[dict[str, str], dict[str, Any]]:
        """Blocks and options to print: the firm's published wording, else the preset's."""
        from app.modules.doc_templates import service as dt_service
        from app.modules.doc_templates.models import DocTemplateVersion

        blocks = notice_blocks(notice.preset, notice.kind)
        options: dict[str, Any] = {}
        resolved = await dt_service.resolve(self.session, kind_key(notice.kind), notice.language)
        if resolved is not None and resolved.source == "published" and resolved.locale == notice.language:
            blocks = {b: (resolved.blocks.get(b) or "").strip() or blocks.get(b, "") for b in blocks}
            if resolved.version_id is not None:
                version = await self.session.get(DocTemplateVersion, resolved.version_id)
                options = dict(getattr(version, "options", None) or {}) if version is not None else {}
        return blocks, options

    async def render(self, notice: SiteNotice, fmt: str, countries: list[str] | None = None) -> tuple[bytes, str]:
        """Render the notice as ``pdf`` or ``docx`` from its current data. Returns bytes and file name."""
        from app.core.doc_templates.registry import get_kind
        from app.modules.doc_templates import service as dt_service
        from app.modules.site_notices.documents import register_notice_kinds

        kind = get_kind(kind_key(notice.kind))
        if kind is None:
            register_notice_kinds()
            kind = get_kind(kind_key(notice.kind))
        assert kind is not None
        record = await notice_record(self.session, notice, notice.language)
        blocks, options = await self._wording(notice)
        data, _issues = await dt_service.render_record_document(
            self.session,
            kind,
            record,
            notice.language,
            blocks,
            options,
            countries or [],
            strict=False,
            fmt=fmt,
            legal_extra=notice_legal(notice.preset, notice.kind),
        )
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in record.filename)[:120] or "notice"
        return data, f"{safe}.{fmt}"

    async def _store_document(self, notice: SiteNotice, data: bytes, filename: str, user_id: str) -> Any:
        from starlette.datastructures import UploadFile as StarletteUpload

        from app.modules.documents.service import DocumentService

        upload = StarletteUpload(file=io.BytesIO(data), filename=filename)
        doc = await DocumentService(self.session).upload_document(notice.project_id, upload, DOCUMENT_CATEGORY, user_id)
        doc.description = f"{notice.notice_number}: {notice.subject}"[:500]
        doc.metadata_ = {
            **(doc.metadata_ or {}),
            "site_notice": {"id": str(notice.id), "number": notice.notice_number, "kind": notice.kind},
        }
        return doc

    async def _link(self, notice: SiteNotice, document_id: Any, relation: str, user_id: str | None) -> None:
        from app.modules.file_references.schemas import FileReferenceCreate
        from app.modules.file_references.service import create_reference

        try:
            async with self.session.begin_nested():
                await create_reference(
                    self.session,
                    FileReferenceCreate(
                        project_id=notice.project_id,
                        file_kind="document",
                        file_id=str(document_id),
                        target_type=TARGET_TYPE,
                        target_id=str(notice.id),
                        relation=relation,
                        target_label=(notice.notice_number or "")[:255] or None,
                    ),
                    uuid.UUID(user_id) if user_id else None,
                )
        except Exception:  # noqa: BLE001 - a link is navigation, the notice stands without it
            logger.warning("site_notices: file reference not created", exc_info=True)

    async def _file_in_cde(self, notice: SiteNotice, doc: Any, user_id: str) -> None:
        from app.modules.cde.schemas import ContainerCreate, RevisionCreate
        from app.modules.cde.service import CDEService

        try:
            async with self.session.begin_nested():
                svc = CDEService(self.session)
                container = await svc.create_container(
                    ContainerCreate(
                        project_id=notice.project_id,
                        container_code=f"NOTICE-{notice.notice_number}"[:255],
                        cde_state="shared",
                        suitability_code="S2",
                        title=f"{notice.notice_number}: {notice.subject}"[:500],
                        description="Site notice issued to the contractor",
                        metadata={"site_notice_id": str(notice.id), "kind": notice.kind},
                    ),
                    user_id=user_id,
                )
                revision = await svc.create_revision(
                    container.id,
                    RevisionCreate(
                        file_name=Path(doc.file_path).name[:500] if doc.file_path else f"{notice.notice_number}.pdf",
                        document_id=doc.id,
                        content_hash=notice.file_sha256,
                        is_preliminary=False,
                        change_summary="Issued",
                        metadata={"site_notice_id": str(notice.id)},
                    ),
                    user_id=user_id,
                )
                notice.cde_container_id = container.id
                notice.cde_revision_id = revision.id
        except Exception:  # noqa: BLE001 - the Documents hub copy stands without the CDE entry
            logger.warning("site_notices: CDE revision not created", exc_info=True)

    async def _send_transmittal(self, notice: SiteNotice, doc: Any, user_id: str) -> None:
        from app.modules.transmittals.schemas import ItemCreate, RecipientCreate, TransmittalCreate
        from app.modules.transmittals.service import TransmittalService

        recipients = [RecipientCreate(recipient_user_id=uuid.UUID(u)) for u in notice.recipient_user_ids or []]
        if notice.recipient_name or notice.recipient_email or notice.recipient_contact_id:
            recipients.append(
                RecipientCreate(
                    recipient_org_id=notice.recipient_contact_id,
                    recipient_name=(notice.recipient_name or None) and notice.recipient_name[:200],
                    recipient_email=notice.recipient_email,
                )
            )
        if not recipients:
            return
        try:
            async with self.session.begin_nested():
                svc = TransmittalService(self.session)
                tm = await svc.create_transmittal(
                    TransmittalCreate(
                        project_id=notice.project_id,
                        subject=f"{notice.notice_number}: {notice.subject}"[:500],
                        purpose_code="for_review",
                        issued_date=_today().isoformat(),
                        response_due_date=notice.response_due_date.isoformat() if notice.response_due_date else None,
                        recipients=recipients,
                        items=[ItemCreate(document_id=doc.id, item_number=1, description=notice.subject[:500])],
                        metadata={"site_notice_id": str(notice.id)},
                    ),
                    user_id=user_id,
                )
                await svc.issue_transmittal(tm.id)
                notice.transmittal_id = tm.id
        except Exception:  # noqa: BLE001 - delivery by notification still happens
            logger.warning("site_notices: transmittal not created", exc_info=True)

    async def _notify(
        self, user_ids: list[str], title_key: str, body_key: str, notice: SiteNotice, ntype: str = "info"
    ) -> None:
        from app.modules.notifications.service import NotificationService

        targets = []
        for u in user_ids:
            try:
                targets.append(uuid.UUID(str(u)))
            except (TypeError, ValueError):
                continue
        if not targets:
            return
        try:
            async with self.session.begin_nested():
                await NotificationService(self.session).notify_users(
                    list(dict.fromkeys(targets)),
                    ntype,
                    title_key,
                    entity_type=TARGET_TYPE,
                    entity_id=str(notice.id),
                    body_key=body_key,
                    body_context={
                        "number": notice.notice_number or "",
                        "subject": notice.subject,
                        "due_date": notice.response_due_date.isoformat() if notice.response_due_date else "",
                    },
                    action_url=f"/site-notices?highlight={notice.id}",
                    metadata={"kind": notice.kind, "status": notice.status},
                )
        except Exception:  # noqa: BLE001 - a notification never fails the action
            logger.warning("site_notices: notification failed", exc_info=True)

    async def _user_name(self, user_id: str | None) -> str:
        if not user_id:
            return ""
        try:
            from app.modules.users.models import User

            user = await self.session.get(User, uuid.UUID(str(user_id)))
        except (ValueError, TypeError):
            return ""
        return (getattr(user, "full_name", None) or getattr(user, "email", "") or "") if user else ""

    async def issue(self, notice: SiteNotice, user_id: str, countries: list[str] | None = None) -> SiteNotice:
        """Number, render, store and deliver the notice. 422 with ``detail.problems`` when it cannot go."""
        self._require_draft(notice)
        problems = self.issue_problems(notice)
        if problems:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"message": "The notice is not ready to issue", "problems": problems},
            )
        await self.check_rules(notice, "issued", "issued")
        notice.notice_number, notice.sequence = await self._next_number(notice)
        notice.issued_at = _now()
        notice.issued_by = user_id
        pdf, pdf_name = await self.render(notice, "pdf", countries)
        try:
            docx, docx_name = await self.render(notice, "docx", countries)
        except ImportError:  # python-docx absent: the PDF is the record, Word is a convenience
            logger.warning("site_notices: python-docx missing, issuing %s as PDF only", notice.id)
            docx = None
        notice.file_sha256 = hashlib.sha256(pdf).hexdigest()
        pdf_doc = await self._store_document(notice, pdf, pdf_name, user_id)
        notice.document_id = pdf_doc.id
        docx_doc = await self._store_document(notice, docx, docx_name, user_id) if docx is not None else None
        notice.docx_document_id = docx_doc.id if docx_doc is not None else None
        notice.status = "issued"
        await self.session.flush()
        await self._link(notice, pdf_doc.id, "issued_as", user_id)
        if docx_doc is not None:
            await self._link(notice, docx_doc.id, "issued_as_docx", user_id)
        await self._file_in_cde(notice, pdf_doc, user_id)
        await self._send_transmittal(notice, pdf_doc, user_id)
        await self._notify(
            notice.recipient_user_ids or [],
            "notifications.site_notice.issued.title",
            "notifications.site_notice.issued.body",
            notice,
        )
        await self.session.flush()
        publish_after_commit(
            self.session, "site_notices.notice.issued", self._event(notice), source_module=SOURCE_MODULE
        )
        return notice

    async def stored_file(self, notice: SiteNotice, fmt: str) -> tuple[bytes, str] | None:
        """The bytes issued, read from the Documents hub; ``None`` for a draft."""
        from app.modules.documents.models import Document

        doc_id = notice.docx_document_id if fmt == "docx" else notice.document_id
        if notice.status == "draft" or doc_id is None:
            return None
        doc = await self.session.get(Document, doc_id)
        if doc is None or not doc.file_path or not Path(doc.file_path).is_file():
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="The issued file is no longer stored")
        return Path(doc.file_path).read_bytes(), f"{notice.kind}-{notice.notice_number}.{fmt}"

    async def withdraw(self, notice: SiteNotice, user_id: str, reason: str | None) -> SiteNotice:
        if notice.status not in LIVE_STATUSES:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Only an issued notice can be withdrawn")
        notice.status = "withdrawn"
        notice.closed_at = _now()
        notice.metadata_ = {**(notice.metadata_ or {}), "withdrawn_by": user_id, "withdraw_reason": reason or ""}
        await self.session.flush()
        publish_after_commit(
            self.session, "site_notices.notice.withdrawn", self._event(notice), source_module=SOURCE_MODULE
        )
        return notice

    # ── Contractor reply ────────────────────────────────────────────────

    def _require_live(self, notice: SiteNotice) -> None:
        if notice.status not in LIVE_STATUSES:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The notice is not open for replies")

    async def respond(self, notice: SiteNotice, data: NoticeRespond, user_id: str) -> SiteNotice:
        self._require_live(notice)
        if not data.response_text and not data.remarks:
            raise HTTPException(status_code=422, detail="A reply needs a text or a reply to a remark")
        now = _now()
        for item in data.remarks:
            remark = self._remark(notice, item.remark_id)
            if remark.status == "verified":
                continue
            remark.response_text = item.response_text
            remark.responded_at = now
            remark.responded_by = user_id
            remark.status = "responded"
        if data.response_text:
            notice.response_text = data.response_text
        notice.responded_at = now
        notice.responded_by = user_id
        if notice.status == "issued":
            notice.status = "responded"
        await self.session.flush()
        await self._notify(
            [notice.issued_by or notice.created_by or ""],
            "notifications.site_notice.responded.title",
            "notifications.site_notice.responded.body",
            notice,
        )
        publish_after_commit(
            self.session, "site_notices.notice.responded", self._event(notice), source_module=SOURCE_MODULE
        )
        return notice

    async def add_evidence(
        self, notice: SiteNotice, remark_id: uuid.UUID, file: UploadFile, user_id: str, caption: str | None = None
    ) -> SiteNoticeRemark:
        """Attach an evidence photo to a remark: stored as a project document, linked and fingerprinted."""
        from starlette.datastructures import UploadFile as StarletteUpload

        from app.core.file_signature import FileSignatureMismatch
        from app.core.file_signature import require as require_signature
        from app.core.photo_evidence import build_evidence_record, prepare_stored_photo
        from app.modules.documents.service import DocumentService

        self._require_live(notice)
        remark = self._remark(notice, remark_id)
        content = await file.read(EVIDENCE_MAX_BYTES + 1)
        if len(content) > EVIDENCE_MAX_BYTES:
            raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Photo larger than 15 MB")
        try:
            require_signature(content[:64], _EVIDENCE_TYPES, filename=file.filename)
        except FileSignatureMismatch as exc:
            raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)) from exc
        content, exif, original_sha = prepare_stored_photo(content)
        name = f"{notice.notice_number}-{remark.ordinal}-{uuid.uuid4().hex[:6]}{Path(file.filename or 'p.jpg').suffix}"
        doc = await DocumentService(self.session).upload_document(
            notice.project_id, StarletteUpload(file=io.BytesIO(content), filename=name), "photo", user_id
        )
        record = build_evidence_record(
            content, path=str(doc.id), exif=exif, uploaded_by=user_id, original_sha256=original_sha
        )
        record.update({"document_id": str(doc.id), "filename": name, "caption": caption or ""})
        remark.evidence = [*(remark.evidence or []), record]
        await self.session.flush()
        await self._link(notice, doc.id, "evidence", user_id)
        return remark

    # ── Verification ────────────────────────────────────────────────────

    async def verify_remark(
        self, notice: SiteNotice, remark_id: uuid.UUID, data: RemarkVerify, user_id: str
    ) -> SiteNotice:
        self._require_live(notice)
        remark = self._remark(notice, remark_id)
        if remark.status == "verified":
            return notice
        now = _now()
        if data.accepted:
            if notice.require_photo_evidence and not remark.evidence:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={"message": "Photo evidence is required to close this remark", "code": "evidence_required"},
                )
            remark.status = "verified"
            remark.verified_at = now
            remark.verified_by = user_id
            remark.verifier_comment = data.comment
        else:
            if not data.comment:
                raise HTTPException(status_code=422, detail="Say why the remark is not accepted")
            remark.status = "open"
            remark.verifier_comment = data.comment
            remark.rejection_count = (remark.rejection_count or 0) + 1
        if all(r.status == "verified" for r in notice.remarks):
            await self.check_rules(notice, "closed", "closed")
            notice.status = "closed"
            notice.closed_at = now
            notice.verified_by = user_id
        await self.session.flush()
        publish_after_commit(
            self.session,
            "site_notices.remark.verified" if data.accepted else "site_notices.remark.rejected",
            {**self._event(notice), "remark_id": str(remark.id), "ordinal": remark.ordinal},
            source_module=SOURCE_MODULE,
        )
        if notice.status == "closed":
            await self._notify(
                notice.recipient_user_ids or [],
                "notifications.site_notice.closed.title",
                "notifications.site_notice.closed.body",
                notice,
            )
            publish_after_commit(
                self.session, "site_notices.notice.closed", self._event(notice), source_module=SOURCE_MODULE
            )
        return notice

    async def escalate(self, notice: SiteNotice, user_id: str | None, reason: str | None = None) -> SiteNotice:
        self._require_live(notice)
        notice.status = "escalated"
        notice.escalated_at = _now()
        notice.escalation_level = (notice.escalation_level or 0) + 1
        notice.metadata_ = {
            **(notice.metadata_ or {}),
            "escalations": [
                *((notice.metadata_ or {}).get("escalations") or []),
                {"at": notice.escalated_at.isoformat(), "by": user_id, "reason": reason or ""},
            ],
        }
        await self.session.flush()
        publish_after_commit(
            self.session, "site_notices.notice.escalated", self._event(notice), source_module=SOURCE_MODULE
        )
        return notice

    # ── Figures ─────────────────────────────────────────────────────────

    async def stats(self, project_ids: set[uuid.UUID] | None, project_id: uuid.UUID | None = None) -> dict[str, Any]:
        rows = await self.list(project_ids, project_id=project_id, limit=5000)
        return compute_stats(rows)

    @staticmethod
    def _event(notice: SiteNotice) -> dict[str, Any]:
        return {
            "notice_id": str(notice.id),
            "project_id": str(notice.project_id),
            "notice_number": notice.notice_number,
            "kind": notice.kind,
            "status": notice.status,
            "recipient_name": notice.recipient_name,
        }


def compute_stats(rows: list[SiteNotice], today: date | None = None) -> dict[str, Any]:
    """Open / overdue / closed counts and average days to close, overall and per contractor."""
    today = today or _today()
    by: dict[str, dict[str, Any]] = {}
    open_count = overdue = closed = 0
    days: list[float] = []
    for n in rows:
        who = (n.recipient_name or "").strip() or "-"
        row = by.setdefault(who, {"contractor": who, "open": 0, "overdue": 0, "closed": 0, "_days": []})
        if n.status in LIVE_STATUSES:
            open_count += 1
            row["open"] += 1
            if notice_overdue(n, today):
                overdue += 1
                row["overdue"] += 1
        elif n.status == "closed":
            closed += 1
            row["closed"] += 1
            if n.issued_at and n.closed_at:
                d = (n.closed_at - n.issued_at).total_seconds() / 86400
                days.append(d)
                row["_days"].append(d)
    contractors = []
    for row in by.values():
        d = row.pop("_days")
        row["avg_days_to_close"] = round(sum(d) / len(d), 1) if d else None
        contractors.append(row)
    contractors.sort(key=lambda r: (-r["overdue"], -r["open"], r["contractor"]))
    return {
        "open": open_count,
        "overdue": overdue,
        "closed": closed,
        "avg_days_to_close": round(sum(days) / len(days), 1) if days else None,
        "by_contractor": contractors,
    }


async def escalate_from_deadline(session: AsyncSession, remark_id: str) -> bool:
    """Mark the notice of an overdue remark escalated after the deadline sweep escalated it."""
    try:
        rid = uuid.UUID(str(remark_id))
    except (TypeError, ValueError):
        return False
    remark = await session.get(SiteNoticeRemark, rid)
    if remark is None:
        return False
    notice = await session.get(SiteNotice, remark.notice_id)
    if notice is None or notice.status not in LIVE_STATUSES or notice.status == "escalated":
        return False
    await SiteNoticeService(session).escalate(notice, None, "overdue")
    return True
