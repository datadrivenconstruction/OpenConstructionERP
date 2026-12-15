# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Requirement specification ORM models.

Tables (all prefixed ``oe_reqspec_``):
    profile       -- how one kind of source (a document type, a model export) is read into requirements
    source        -- processing state of one concrete source: content hash, extraction, review
    article       -- an engineering article whose specification the requirements make up
    target        -- a requirement applied to an article, addressed to design elements
    release       -- an issued, immutable version of an article's specification
    verification  -- the recorded proof that a released requirement is met

The requirements themselves stay rows of ``oe_requirements_item``; nothing here copies them. A target
addresses elements through a selector (``element_key`` of a project made in the design tools, ``ifc_class``
or ``ifc_guid`` of an imported model, or ``any``), so the same article works for both kinds of project.
No ``relationship()``: rows reference each other by id and the service loads explicitly.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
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


def _project_fk(name: str) -> Any:
    return mapped_column(GUID(), ForeignKey("oe_projects_project.id", ondelete="CASCADE", name=name), nullable=False)


class SourceProfile(Base):
    """How a kind of source is read: the column map and the defaults a requirement draft starts from."""

    __tablename__ = "oe_reqspec_profile"
    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_oe_rs_profile_code"),)

    project_id: Mapped[uuid.UUID] = _project_fk("fk_oe_rs_profile_project")
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # document | model | import | manual
    source_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="document")
    # element_key | ifc | any: which element addressing the sources of this profile use
    element_scheme: Mapped[str] = mapped_column(String(20), nullable=False, default="any")
    # {"columns": {field: source column}, "defaults": {field: value}}
    mapping: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)


class SourceState(Base):
    """One concrete source (a document, an export) and where it stands: extracted, reviewed, stale or failed."""

    __tablename__ = "oe_reqspec_source"
    __table_args__ = (
        UniqueConstraint("profile_id", "source_ref", name="uq_oe_rs_source_ref"),
        Index("ix_oe_rs_source_project", "project_id"),
    )

    project_id: Mapped[uuid.UUID] = _project_fk("fk_oe_rs_source_project")
    profile_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_reqspec_profile.id", ondelete="CASCADE", name="fk_oe_rs_source_profile"), nullable=False
    )
    source_ref: Mapped[str] = mapped_column(String(500), nullable=False)
    source_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    # registered | extracted | reviewed | stale | failed
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="registered")
    requirement_set_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("oe_requirements_set.id", ondelete="SET NULL", name="fk_oe_rs_source_req_set"), nullable=True
    )
    requirement_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    extracted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class Article(Base):
    """An engineering article (material, component, assembly, service) whose specification is being built."""

    __tablename__ = "oe_reqspec_article"
    __table_args__ = (UniqueConstraint("project_id", "code", name="uq_oe_rs_article_code"),)

    project_id: Mapped[uuid.UUID] = _project_fk("fk_oe_rs_article_project")
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # material | component | assembly | service
    article_kind: Mapped[str] = mapped_column(String(30), nullable=False, default="component")
    # {attribute: {"value": ..., "unit": ...}}: the article's own declared properties
    attributes: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # draft | released
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    released_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    __mapper_args__ = {"version_id_col": version}


class Target(Base):
    """A requirement applied to an article, addressed to elements by a selector."""

    __tablename__ = "oe_reqspec_target"
    __table_args__ = (
        UniqueConstraint("article_id", "requirement_id", "selector_kind", "selector_ref", name="uq_oe_rs_target"),
        Index("ix_oe_rs_target_project", "project_id"),
        Index("ix_oe_rs_target_requirement", "requirement_id"),
    )

    project_id: Mapped[uuid.UUID] = _project_fk("fk_oe_rs_target_project")
    article_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_reqspec_article.id", ondelete="CASCADE", name="fk_oe_rs_target_article"), nullable=False
    )
    requirement_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_requirements_item.id", ondelete="CASCADE", name="fk_oe_rs_target_req"), nullable=False
    )
    # element_key | ifc_class | ifc_guid | any
    selector_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="any")
    selector_ref: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # manual | extracted | ai: a suggestion stays out of releases until a person confirms it
    link_source: Mapped[str] = mapped_column(String(20), nullable=False, default="manual")
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Release(Base):
    """An issued version of an article's specification: the resolved lines and attributes, frozen."""

    __tablename__ = "oe_reqspec_release"
    __table_args__ = (
        UniqueConstraint("article_id", "version_no", name="uq_oe_rs_release_version"),
        Index("ix_oe_rs_release_project", "project_id"),
    )

    project_id: Mapped[uuid.UUID] = _project_fk("fk_oe_rs_release_project")
    article_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("oe_reqspec_article.id", ondelete="CASCADE", name="fk_oe_rs_release_article"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    # current | superseded
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="current")
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # The latest issued requirements specification of the brief at release time (soft reference).
    brief_issue_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    released_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    released_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")


class Verification(Base):
    """The recorded proof, by one method, that one requirement of an article is met (or not)."""

    __tablename__ = "oe_reqspec_verification"
    __table_args__ = (
        Index("ix_oe_rs_verification_project", "project_id"),
        Index("ix_oe_rs_verification_article", "article_id", "requirement_id"),
    )

    project_id: Mapped[uuid.UUID] = _project_fk("fk_oe_rs_verification_project")
    article_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_reqspec_article.id", ondelete="CASCADE", name="fk_oe_rs_verification_article"),
        nullable=False,
    )
    release_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("oe_reqspec_release.id", ondelete="SET NULL", name="fk_oe_rs_verification_release"),
        nullable=True,
    )
    requirement_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_requirements_item.id", ondelete="CASCADE", name="fk_oe_rs_verification_req"),
        nullable=False,
    )
    method: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    # pass | fail | waived | pending
    outcome: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    actual_value: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    evidence_ref: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    verified_by: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
