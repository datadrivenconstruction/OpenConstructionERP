# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Norms registry request/response schemas, and the documented pack format.

Pack format ``oe-norms-pack/1`` (JSON; CSV carries the same clause columns)::

    {
      "format": "oe-norms-pack/1",
      "documents": [
        {
          "country": "DE", "jurisdiction": "", "issuing_body": "DIN",
          "code": "DIN 276", "edition": "2018-12", "title": "Kosten im Bauwesen",
          "effective_from": "2018-12-01", "effective_to": null,
          "status": "current", "superseded_by": null,
          "language": "de", "licence_mode": "summary", "licence_note": "",
          "source_url": "", "disciplines": ["cost"], "verification": "verified",
          "clauses": [
            {"number": "5", "title": "Kostengliederung", "summary": "...", "text": null,
             "discipline": "", "tags": [], "tables_refs": [], "figures_refs": []}
          ]
        }
      ]
    }

``licence_mode``: ``full_text`` stores clause text, ``summary`` keeps only
titles and summaries, ``reference`` keeps only numbers and titles. The server
enforces it on every write; a pack cannot smuggle text past its licence.
CSV columns: ``number,title,summary,text,discipline,tags`` (tags separated by
``;``); the document metadata comes with the upload request.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.norms_registry.models import DOCUMENT_STATUSES, LICENCE_MODES

PACK_FORMAT = "oe-norms-pack/1"


class ClauseIn(BaseModel):
    """One clause in a pack, an import review or a manual add."""

    number: str = Field(..., min_length=1, max_length=60)
    title: str = Field(default="", max_length=1000)
    summary: str | None = Field(default=None, max_length=20000)
    text: str | None = Field(default=None, max_length=200000)
    discipline: str = Field(default="", max_length=60)
    tags: list[str] = Field(default_factory=list)
    tables_refs: list[str] = Field(default_factory=list)
    figures_refs: list[str] = Field(default_factory=list)


class DocumentIn(BaseModel):
    """Document metadata, with optional clauses."""

    country: str = Field(..., min_length=2, max_length=8)
    jurisdiction: str = Field(default="", max_length=120)
    issuing_body: str = Field(default="", max_length=255)
    code: str = Field(..., min_length=1, max_length=120)
    title: str = Field(..., min_length=1, max_length=1000)
    edition: str = Field(default="", max_length=60)
    effective_from: date | None = None
    effective_to: date | None = None
    status: str = "current"
    superseded_by: str | None = Field(
        default=None, max_length=120, description="Code of the successor in the same pack"
    )
    language: str = Field(default="en", min_length=2, max_length=8)
    licence_mode: str = "reference"
    licence_note: str = Field(default="", max_length=4000)
    source_url: str = Field(default="", max_length=1000)
    disciplines: list[str] = Field(default_factory=list)
    verification: str = "verified"
    clauses: list[ClauseIn] = Field(default_factory=list)

    @field_validator("country")
    @classmethod
    def _upper_country(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("language")
    @classmethod
    def _lower_language(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("status")
    @classmethod
    def _known_status(cls, value: str) -> str:
        if value not in DOCUMENT_STATUSES:
            raise ValueError(f"status must be one of {', '.join(DOCUMENT_STATUSES)}")
        return value

    @field_validator("licence_mode")
    @classmethod
    def _known_licence(cls, value: str) -> str:
        if value not in LICENCE_MODES:
            raise ValueError(f"licence_mode must be one of {', '.join(LICENCE_MODES)}")
        return value


class PackIn(BaseModel):
    """A structured norms pack (``oe-norms-pack/1``)."""

    format: str = PACK_FORMAT
    preset: str | None = None
    label: str = ""
    countries: list[str] = Field(default_factory=list)
    licence_note: str = ""
    documents: list[DocumentIn] = Field(..., min_length=1)

    @field_validator("format")
    @classmethod
    def _known_format(cls, value: str) -> str:
        if value != PACK_FORMAT:
            raise ValueError(f"unsupported pack format {value!r}; expected {PACK_FORMAT}")
        return value


class DocumentUpdate(BaseModel):
    """Editable document fields."""

    jurisdiction: str | None = Field(default=None, max_length=120)
    issuing_body: str | None = Field(default=None, max_length=255)
    title: str | None = Field(default=None, max_length=1000)
    edition: str | None = Field(default=None, max_length=60)
    effective_from: date | None = None
    effective_to: date | None = None
    status: str | None = None
    superseded_by_id: uuid.UUID | None = None
    licence_mode: str | None = None
    licence_note: str | None = Field(default=None, max_length=4000)
    source_url: str | None = Field(default=None, max_length=1000)
    disciplines: list[str] | None = None
    verification: str | None = None

    @field_validator("status")
    @classmethod
    def _known_status(cls, value: str | None) -> str | None:
        if value is not None and value not in DOCUMENT_STATUSES:
            raise ValueError(f"status must be one of {', '.join(DOCUMENT_STATUSES)}")
        return value

    @field_validator("licence_mode")
    @classmethod
    def _known_licence(cls, value: str | None) -> str | None:
        if value is not None and value not in LICENCE_MODES:
            raise ValueError(f"licence_mode must be one of {', '.join(LICENCE_MODES)}")
        return value


class DocumentOut(BaseModel):
    """A norm document as listed."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    country: str
    jurisdiction: str
    issuing_body: str
    code: str
    title: str
    edition: str
    effective_from: date | None = None
    effective_to: date | None = None
    status: str
    superseded_by_id: uuid.UUID | None = None
    language: str
    licence_mode: str
    licence_note: str
    source_url: str
    disciplines: list[str] = Field(default_factory=list)
    preset_key: str | None = None
    verification: str
    is_shared: bool = False
    clause_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ClauseNode(BaseModel):
    """A clause in the document tree, without its text."""

    id: uuid.UUID
    parent_id: uuid.UUID | None = None
    number: str
    title: str
    depth: int
    discipline: str = ""
    has_text: bool = False


class ClauseOut(BaseModel):
    """One clause with its citation and deep link."""

    id: uuid.UUID
    document_id: uuid.UUID
    parent_id: uuid.UUID | None = None
    number: str
    title: str
    text: str | None = None
    summary: str | None = None
    discipline: str = ""
    tags: list[str] = Field(default_factory=list)
    tables_refs: list[str] = Field(default_factory=list)
    figures_refs: list[str] = Field(default_factory=list)
    citation: str
    deep_link: str
    document_code: str
    document_title: str
    document_status: str
    country: str


class SearchHit(BaseModel):
    """One ranked search result; ``highlight`` marks matches with \\u0002 ... \\u0003."""

    clause_id: uuid.UUID
    document_id: uuid.UUID
    number: str
    title: str
    highlight: str = ""
    rank: float
    citation: str
    deep_link: str
    document_code: str
    document_title: str
    document_status: str
    country: str
    discipline: str = ""
    match: str = "text"


class SearchResponse(BaseModel):
    """Search results and the mode that produced them."""

    query: str
    items: list[SearchHit]
    total: int
    trigram: bool = False


class SelectionIn(BaseModel):
    """One applicability row."""

    kind: str = Field(..., pattern="^(country|document)$")
    country: str = Field(default="", max_length=8)
    jurisdiction: str = Field(default="", max_length=120)
    document_id: uuid.UUID | None = None
    mode: str = Field(default="include", pattern="^(include|exclude)$")


class ApplicabilityIn(BaseModel):
    """The whole applicability of a project, replaced at once."""

    selections: list[SelectionIn] = Field(default_factory=list)


class SelectionOut(SelectionIn):
    """A stored applicability row."""

    id: uuid.UUID


class ApplicabilityOut(BaseModel):
    """Stored selections, the documents they resolve to and a suggestion for an empty project."""

    project_id: uuid.UUID
    project_country: str | None = None
    selections: list[SelectionOut]
    documents: list[DocumentOut]
    suggested_countries: list[str] = Field(default_factory=list)


class LinkIn(BaseModel):
    """Link a clause to a record of another module."""

    clause_id: uuid.UUID
    target_kind: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_.]*$")
    target_id: uuid.UUID
    project_id: uuid.UUID | None = None
    relation: str = Field(default="cites", max_length=30)
    note: str = Field(default="", max_length=4000)


class LinkOut(BaseModel):
    """A stored link with the clause it cites."""

    id: uuid.UUID
    clause_id: uuid.UUID
    target_kind: str
    target_id: uuid.UUID
    project_id: uuid.UUID | None = None
    relation: str
    note: str
    clause: ClauseOut


class DraftOut(BaseModel):
    """An import draft for review."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    source_filename: str
    payload: dict[str, Any]
    confidence: float
    engine: str
    status: str
    reviewed_at: str | None = None
    review_note: str | None = None
    applied_record_id: str | None = None
    created_at: datetime | None = None


class DraftReview(BaseModel):
    """Accept (with the confirmed, possibly edited, split) or reject an import draft."""

    decision: str = Field(..., pattern="^(accepted|rejected)$")
    note: str | None = Field(default=None, max_length=4000)
    document: DocumentIn | None = None


class PresetOut(BaseModel):
    """A shipped preset pack."""

    key: str
    label: str
    countries: list[str]
    document_count: int
    clause_count: int
    licence_note: str
    installed: bool


class ImportResult(BaseModel):
    """What a pack import created."""

    documents_created: int
    documents_skipped: int
    clauses_created: int
    document_ids: list[uuid.UUID]


class Finding(BaseModel):
    """One validation finding."""

    rule_id: str
    severity: str
    message: str
    suggestion: str | None = None
    element_ref: str | None = None


class ValidationOut(BaseModel):
    """Validation of a project's norm references."""

    project_id: uuid.UUID
    status: str
    findings: list[Finding]


class StatsOut(BaseModel):
    """Registry figures for the KPI band."""

    documents: int
    clauses: int
    countries: int
    superseded: int
    links: int
    pending_drafts: int


class DraftListResponse(BaseModel):
    items: list[DraftOut]
    total: int
    offset: int = 0
    limit: int = 500


class LinkListResponse(BaseModel):
    items: list[LinkOut]
    total: int
    offset: int = 0
    limit: int = 500
