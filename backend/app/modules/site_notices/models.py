# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site notice ORM models.

Tables:
    oe_site_notices_notice - a site instruction, notice of non-conformance,
        stop-work order or defect notice addressed to a contractor. Drafted
        from remarks, issued once (the issued file is frozen in the project's
        CDE), answered by the contractor and closed by a verifier.
    oe_site_notices_remark - one remark of a notice: what was found, where,
        the cited requirement, the action required and its own due date. A
        remark keeps the record it came from as ``(source_type, source_id)``
        and a copy of its text, so the issued notice never changes when the
        source record is edited later.

Statuses are open strings, never DB enums, so a pack can add one without a
migration. ``overdue`` is derived from the remark due dates when read; it is
not stored.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import GUID, Base


class SiteNotice(Base):
    """A notice to a contractor, made of one or more remarks."""

    __tablename__ = "oe_site_notices_notice"
    __table_args__ = (UniqueConstraint("project_id", "notice_number", name="uq_site_notices_notice_project_number"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: Empty while a draft; assigned per project and kind when issued.
    notice_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    sequence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: site_instruction | nonconformance_notice | stop_work_order | defect_notice
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    #: Country preset code (ISO, UK, DE, FR, US, RU, KZ, AE, CUSTOM).
    preset: Mapped[str] = mapped_column(String(16), nullable=False, default="ISO", server_default="ISO")
    language: Mapped[str] = mapped_column(String(10), nullable=False, default="en", server_default="en")
    #: draft | issued | responded | escalated | closed | withdrawn
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft", server_default="draft", index=True)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)

    recipient_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    recipient_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    recipient_contact_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    #: Platform users who answer for the contractor; they are notified and own the deadlines.
    recipient_user_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")  # type: ignore[type-arg]
    sender_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")

    require_photo_evidence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    response_due_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    issued_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    #: The issued PDF in the Documents hub and its CDE container / revision.
    document_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    docx_document_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    cde_container_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    cde_revision_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    transmittal_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    responded_by: Mapped[str | None] = mapped_column(String(36), nullable=True)

    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalation_level: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[str | None] = mapped_column(String(36), nullable=True)

    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[type-arg]
        "metadata", JSON, nullable=False, default=dict, server_default="{}"
    )

    remarks: Mapped[list[SiteNoticeRemark]] = relationship(
        back_populates="notice",
        cascade="all, delete-orphan",
        order_by="SiteNoticeRemark.ordinal",
        lazy="selectin",
    )

    def __repr__(self) -> str:
        return f"<SiteNotice {self.notice_number or 'draft'} {self.kind} {self.status}>"


class SiteNoticeRemark(Base):
    """One remark of a notice, with its own due date, reply and verification."""

    __tablename__ = "oe_site_notices_remark"

    notice_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_site_notices_notice.id", ondelete="CASCADE"), nullable=False, index=True
    )
    project_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    #: ncr | inspection | punch_item | supervision_entry | manual
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="manual", server_default="manual")
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    source_label: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")

    description: Mapped[str] = mapped_column(Text, nullable=False)
    location: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    #: The cited requirement as printed; ``norm_clause_id`` when it came from the norms registry.
    norm_ref: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    norm_clause_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    norm_source: Mapped[str] = mapped_column(String(16), nullable=False, default="free", server_default="free")
    required_action: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)

    #: open | responded | verified
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open", server_default="open", index=True)
    response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    responded_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    #: Evidence records: ``{document_id, sha256, filename, captured_at, uploaded_by, ...}``.
    evidence: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")  # type: ignore[type-arg]
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    verifier_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejection_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    notice: Mapped[SiteNotice] = relationship(back_populates="remarks", lazy="raise_on_sql")

    def __repr__(self) -> str:
        return f"<SiteNoticeRemark {self.ordinal} {self.status} notice={self.notice_id}>"


__all__ = ["SiteNotice", "SiteNoticeRemark"]
