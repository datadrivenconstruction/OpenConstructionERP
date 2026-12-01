# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document tables ORM models.

Tables:
    oe_document_tables_set     - the tables found in one revision of a source
                                 (a document or a model), the schedule document
                                 they were exported to and the tables as of that
                                 schedule's current version
    oe_document_tables_mapping - a saved column mapping from table headers to the
                                 fields of a BOQ position or a requirement

The source and the schedule document are referenced by id, not foreign key:
the source may be a document or a BIM model, and a table set outlives a
deleted source as the record of what was extracted from it.
"""

from __future__ import annotations

import uuid

from sqlalchemy import JSON, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import GUID, Base

SOURCE_KINDS: tuple[str, ...] = ("document", "bim_model")
SOURCE_FORMATS: tuple[str, ...] = ("pdf", "xlsx", "csv", "bim")
SET_STATUSES: tuple[str, ...] = ("extracted", "exported")
MAPPING_TARGETS: tuple[str, ...] = ("boq", "requirements")


class DocumentTableSet(Base):
    """The tables of one source revision and the schedule document they became.

    ``tables`` is the extraction as found and never changes. ``current_tables``
    is the content of the schedule's current version: the export writes the
    selected tables there, every confirmed upload replaces it, and the next
    upload is diffed against it.
    """

    __tablename__ = "oe_document_tables_set"
    __table_args__ = (Index("ix_oe_document_tables_set_source", "project_id", "source_kind", "source_id"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="document")
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    source_format: Mapped[str] = mapped_column(String(16), nullable=False, default="pdf")
    # Version of the source at extraction: the file-version number of a document,
    # or the element count signature of a model (see the service).
    source_version: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="extracted")
    decimal_hint: Mapped[str | None] = mapped_column(String(1), nullable=True, default=None)
    tables: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")  # type: ignore[assignment]
    selected: Mapped[list] = mapped_column(JSON, nullable=False, default=list, server_default="[]")  # type: ignore[assignment]
    current_tables: Mapped[list] = mapped_column(  # type: ignore[assignment]
        JSON, nullable=False, default=list, server_default="[]"
    )
    info: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")  # type: ignore[assignment]
    schedule_document_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, default=None, index=True)
    schedule_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_by: Mapped[str] = mapped_column(String(36), nullable=False, default="")

    def __repr__(self) -> str:
        return f"<DocumentTableSet {self.source_kind}/{self.source_id} tables={len(self.tables or [])}>"


class TableMappingTemplate(Base):
    """A named mapping of table headers to target fields, reused across uploads.

    ``column_map`` is ``{target_field: source_header}``, e.g.
    ``{"ordinal": "Pos.", "description": "Text", "unit": "Unit", "quantity": "Qty"}``.
    """

    __tablename__ = "oe_document_tables_mapping"
    __table_args__ = (UniqueConstraint("project_id", "target", "name", name="uq_oe_document_tables_mapping_name"),)

    project_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("oe_projects_project.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    target: Mapped[str] = mapped_column(String(32), nullable=False)
    column_map: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")  # type: ignore[assignment]
    created_by: Mapped[str] = mapped_column(String(36), nullable=False, default="")

    def __repr__(self) -> str:
        return f"<TableMappingTemplate {self.target}:{self.name}>"
