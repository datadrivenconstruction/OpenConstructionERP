# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Product specification ORM models.

Tables:
    oe_product_specs_spec           - a project-scoped product requirement (placeholder
                                      until a catalogue item is approved for it).
    oe_product_specs_candidate      - one catalogue item proposed for a spec, with its
                                      per-parameter compliance and the human decision.
    oe_product_specs_position_link  - which BOQ positions a spec prices. BIM elements are
                                      reached through ``bim_hub``'s element-to-position link,
                                      so the model itself never carries a product.
    oe_product_specs_evidence       - documents a candidate holds for its mandatory parameters
                                      (data sheet, test report, DoP, listing...), optionally
                                      pointing at a supplier-catalogue attachment.
    oe_product_specs_event          - append-only history: approvals, supplier changes,
                                      procurement. A changed supplier never rewrites the past.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import GUID, Base

SPEC_STATUSES: tuple[str, ...] = ("placeholder", "candidates", "approved", "procured")
DECISIONS: tuple[str, ...] = ("pending", "accepted", "rejected")
SPEC_TYPES: tuple[str, ...] = ("performance", "proprietary", "proprietary_or_equal", "descriptive")
CLIENT_APPROVAL_STATES: tuple[str, ...] = ("required", "approved")


class ProductSpec(Base):
    """A product requirement that BOQ positions are priced against.

    ``required_params`` is a list of ``{"name", "constraint", "value", "unit"}``
    plus ``mandatory`` and ``evidence_type``, where ``constraint`` is one of ``min``, ``max``, ``equals``, ``in``,
    ``between``, ``exists``. Until a candidate is approved the spec is priced at
    ``benchmark_unit_rate``; that is the cost exposure the summary reports.
    """

    __tablename__ = "oe_product_specs_spec"
    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_oe_product_specs_spec_project_code"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    classification_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    spec_type: Mapped[str] = mapped_column(
        String(30), nullable=False, default="performance", server_default="performance"
    )
    unit: Mapped[str] = mapped_column(String(20), nullable=False, default="pcs")
    required_params: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=list, server_default="[]"
    )
    benchmark_unit_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="", server_default="")
    rate_source: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="placeholder", server_default="placeholder")
    approved_item_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_supplier_catalogs_catalog_item.id", ondelete="SET NULL"), nullable=True
    )
    # Plain id: a FK here would make spec and candidate reference each other.
    approved_candidate_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    approved_unit_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    override_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    submittal_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_submittals_submittal.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Unconfirmed cost is carried in an allowances row and drawn down on approval.
    allowance_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_allowances_allowance.id", ondelete="SET NULL"), nullable=True
    )
    # [{"derived_code", "description", "unit", "basis", "factor", "waste_pct", "source", "component_id"}]
    derived_rules: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=list, server_default="[]"
    )
    # None, "required" (named product or swap over threshold) or "approved" by the client.
    client_approval: Mapped[str | None] = mapped_column(String(20), nullable=True)
    client_approval_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)

    candidates: Mapped[list["ProductSpecCandidate"]] = relationship(
        back_populates="spec", cascade="all, delete-orphan", lazy="selectin", order_by="ProductSpecCandidate.created_at"
    )
    position_links: Mapped[list["ProductSpecPositionLink"]] = relationship(
        back_populates="spec", cascade="all, delete-orphan", lazy="selectin"
    )
    events: Mapped[list["ProductSpecEvent"]] = relationship(
        back_populates="spec", cascade="all, delete-orphan", lazy="raise_on_sql"
    )

    def __repr__(self) -> str:
        return f"<ProductSpec {self.code} {self.status}>"


class ProductSpecCandidate(Base):
    """A catalogue item proposed for a spec.

    ``compliance`` is ``{"overall": pass|fail|unknown, "params": [...]}``, computed
    from the item's ``spec_json`` against the spec's ``required_params``. SKU and
    name are snapshotted so the history still reads if the catalogue row goes.
    """

    __tablename__ = "oe_product_specs_candidate"

    spec_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_product_specs_spec.id", ondelete="CASCADE"), nullable=False, index=True
    )
    catalog_item_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_supplier_catalogs_catalog_item.id", ondelete="SET NULL"), nullable=True, index=True
    )
    item_sku: Mapped[str] = mapped_column(String(100), nullable=False, default="", server_default="")
    item_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    unit_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="", server_default="")
    compliance: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=dict, server_default="{}"
    )
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    added_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decision: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    spec: Mapped[ProductSpec] = relationship(back_populates="candidates", lazy="raise_on_sql")
    evidence: Mapped[list["ProductSpecEvidence"]] = relationship(
        back_populates="candidate",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="ProductSpecEvidence.created_at",
    )


class ProductSpecEvidence(Base):
    """A document proving a candidate meets a parameter: type, reference, issuer, expiry."""

    __tablename__ = "oe_product_specs_evidence"

    candidate_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_product_specs_candidate.id", ondelete="CASCADE"), nullable=False, index=True
    )
    evidence_type: Mapped[str] = mapped_column(String(40), nullable=False)
    ref: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    issuer: Mapped[str | None] = mapped_column(String(255), nullable=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    attachment_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_supplier_catalogs_item_attachment.id", ondelete="SET NULL"), nullable=True
    )
    added_by: Mapped[str | None] = mapped_column(String(36), nullable=True)

    candidate: Mapped[ProductSpecCandidate] = relationship(back_populates="evidence", lazy="raise_on_sql")


class ProductSpecPositionLink(Base):
    """A BOQ position priced against a spec."""

    __tablename__ = "oe_product_specs_position_link"
    __table_args__ = (UniqueConstraint("spec_id", "boq_position_id", name="uq_oe_product_specs_link_spec_position"),)

    spec_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_product_specs_spec.id", ondelete="CASCADE"), nullable=False, index=True
    )
    boq_position_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_boq_position.id", ondelete="CASCADE"), nullable=False, index=True
    )

    spec: Mapped[ProductSpec] = relationship(back_populates="position_links", lazy="raise_on_sql")


class ProductSpecEvent(Base):
    """One entry in a spec's approval and supplier history."""

    __tablename__ = "oe_product_specs_event"

    spec_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_product_specs_spec.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    from_item_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    to_item_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    unit_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    payload: Mapped[dict] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=dict, server_default="{}"
    )

    spec: Mapped[ProductSpec] = relationship(back_populates="events", lazy="raise_on_sql")
