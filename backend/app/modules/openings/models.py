# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Opening / penetration request ORM models.

Tables:
    oe_openings_request  - one requested opening (sleeve, core, slot) through a host element
    oe_openings_settings - per-project numbering prefix and the editable fire-rating preset
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base


class OpeningRequest(Base):
    """A request by one discipline for an opening through another discipline's element."""

    __tablename__ = "oe_openings_request"
    __table_args__ = (
        # ``seq`` is MAX+1 per project; the constraint turns a concurrent create into a retry.
        UniqueConstraint("project_id", "seq", name="uq_oe_openings_request_project_seq"),
        Index("ix_oe_openings_request_project_status", "project_id", "status"),
        Index("ix_oe_openings_request_clash_issue", "clash_issue_id"),
        Index("ix_oe_openings_request_source", "source_kind", "source_id"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    number: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="draft", server_default="draft")

    requesting_discipline: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    host_discipline: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")

    # Host element: the wall / slab / beam the opening goes through. Snapshotted so the
    # register and the rules stay readable after the model is re-imported.
    host_model_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    host_element_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    host_stable_id: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    host_element_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    host_element_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    host_thickness_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 1), nullable=True)
    host_fire_rating: Mapped[str | None] = mapped_column(String(60), nullable=True)

    # The element that passes through (duct, pipe, tray).
    penetrating_model_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    penetrating_stable_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    penetrating_element_name: Mapped[str | None] = mapped_column(String(500), nullable=True)
    penetrating_system: Mapped[str] = mapped_column(String(40), nullable=False, default="other", server_default="other")

    shape: Mapped[str] = mapped_column(String(10), nullable=False, default="rect", server_default="rect")
    width_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 1), nullable=True)
    height_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 1), nullable=True)
    diameter_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 1), nullable=True)
    clearance_mm: Mapped[Decimal | None] = mapped_column(Numeric(10, 1), nullable=True)

    fire_rating_required: Mapped[str | None] = mapped_column(String(60), nullable=True)
    seal_system: Mapped[str | None] = mapped_column(String(200), nullable=True)
    sleeve_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    firestop_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    level: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    elevation_m: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    # Model coordinates (metres) of the opening centre, as the clash engine reports them.
    x: Mapped[float | None] = mapped_column(Float, nullable=True)
    y: Mapped[float | None] = mapped_column(Float, nullable=True)
    z: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Sheet pin: a document page and a position normalised to 0..1 of the page.
    document_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sheet_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    sheet_y: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Where the request came from: manual | clash | bcf | markup. Clash requests also keep
    # the persistent clash issue (not the run-scoped result) so a re-run can resolve them.
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="manual", server_default="manual")
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    clash_result_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    clash_issue_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    clash_signature_hash: Mapped[str | None] = mapped_column(String(40), nullable=True)
    clash_resolved_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    clash_resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    reviewer_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    built_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    inspection_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    punch_item_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # Append-only: {rev, ts, actor, action, from_status, to_status, changes: {field: [before, after]}, note}.
    history: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=list, server_default="[]"
    )
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    metadata_: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        "metadata", JSON, nullable=False, default=dict, server_default="{}"
    )

    def __repr__(self) -> str:
        return f"<OpeningRequest {self.number} ({self.status})>"


class OpeningSettings(Base):
    """Per-project numbering and fire-rating preset; overrides edit the country preset."""

    __tablename__ = "oe_openings_settings"

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    number_prefix: Mapped[str] = mapped_column(String(16), nullable=False, default="OPN", server_default="OPN")
    preset: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Replaces the preset's lists when set: [{code, label}] / [{code, label, standard}].
    fire_rating_classes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    seal_systems: Mapped[list | None] = mapped_column(JSON, nullable=True)
    review_days: Mapped[int] = mapped_column(Integer, nullable=False, default=10, server_default="10")

    def __repr__(self) -> str:
        return f"<OpeningSettings {self.project_id} {self.number_prefix}>"
