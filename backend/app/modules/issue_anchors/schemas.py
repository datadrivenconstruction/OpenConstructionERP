# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Issue location anchor value objects and API schemas.

A :class:`LocationAnchor` says where an issue is: on a sheet (a document page,
normalised 0..1 coordinates with the origin top-left, optionally a region
polygon) and/or in a model (a BIM model, element stable ids and the camera the
issue was raised from). It is stored as JSON on every anchored record type
(``location_anchor``), next to an indexed copy of the sheet's document id.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

#: Record types that can carry an anchor. ``bcf`` keeps its anchor in the topic
#: metadata (its viewpoint already holds camera and elements).
AnchorKind = Literal["rfi", "ncr", "punch", "inspection", "task", "bcf", "interface"]

AnchorOrigin = Literal["sheet_click", "markup", "model_selection", "manual"]


class SheetAnchor(BaseModel):
    """A point (and optional region) on one page of a document revision."""

    model_config = ConfigDict(extra="ignore")

    document_id: str = Field(..., min_length=1, max_length=36)
    file_version_id: str | None = Field(default=None, max_length=36)
    page: int = Field(default=1, ge=1, le=100_000)
    x: float = Field(..., ge=0.0, le=1.0)
    y: float = Field(..., ge=0.0, le=1.0)
    #: Optional polygon around the pin, normalised like ``x`` / ``y``.
    region: list[list[float]] | None = Field(default=None, max_length=500)
    #: Page size in PDF points at scale 1, when the viewer knew it. Lets the
    #: server re-derive the pin from a markup drawn in PDF user space.
    page_width: float | None = Field(default=None, gt=0)
    page_height: float | None = Field(default=None, gt=0)
    #: Revision label of the sheet at anchoring time (server-filled).
    revision_code: str | None = Field(default=None, max_length=50)

    @model_validator(mode="after")
    def _region_is_normalised(self) -> SheetAnchor:
        if self.region is None:
            return self
        if len(self.region) < 3:
            raise ValueError("region needs at least three points")
        for point in self.region:
            if len(point) != 2 or not all(0.0 <= v <= 1.0 for v in point):
                raise ValueError("region points are [x, y] pairs between 0 and 1")
        return self


class ModelAnchor(BaseModel):
    """Elements of one BIM model, with the camera the issue was raised from."""

    model_config = ConfigDict(extra="ignore")

    bim_model_id: str = Field(..., min_length=1, max_length=36)
    element_stable_ids: list[str] = Field(default_factory=list, max_length=500)
    #: Viewer camera ``{position: {x,y,z}, target: {x,y,z}}`` (viewer frame).
    camera: dict[str, Any] | None = None


class LocationAnchor(BaseModel):
    """Where an issue is: on a sheet, in a model, or both."""

    model_config = ConfigDict(extra="ignore")

    sheet: SheetAnchor | None = None
    model: ModelAnchor | None = None
    #: Markup the issue was raised from; edits to the markup move the pin.
    markup_id: str | None = Field(default=None, max_length=36)
    origin: AnchorOrigin = "manual"

    @model_validator(mode="after")
    def _has_a_place(self) -> LocationAnchor:
        if self.sheet is None and self.model is None:
            raise ValueError("an anchor needs a sheet or a model location")
        return self


# ── Requests ──────────────────────────────────────────────────────────────


class AnchoredIssueCreate(BaseModel):
    """Raise a new issue of ``kind`` at ``anchor``."""

    model_config = ConfigDict(str_strip_whitespace=True)

    kind: AnchorKind
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(default="", max_length=5000)
    priority: str | None = Field(default=None, max_length=20)
    assigned_to: str | None = Field(default=None, max_length=36)
    due_date: str | None = Field(default=None, max_length=40)
    #: Kind-specific values (``ncr_type``, ``severity``, ``inspection_type``, ``task_type``).
    fields: dict[str, Any] = Field(default_factory=dict)
    anchor: LocationAnchor


class MarkupIssueCreate(BaseModel):
    """Raise an issue from an existing markup; the markup stays linked."""

    model_config = ConfigDict(str_strip_whitespace=True)

    kind: AnchorKind
    title: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=5000)
    priority: str | None = Field(default=None, max_length=20)
    assigned_to: str | None = Field(default=None, max_length=36)
    due_date: str | None = Field(default=None, max_length=40)
    fields: dict[str, Any] = Field(default_factory=dict)
    #: Normalised pin computed by the viewer. Without it the pin is derived
    #: from the markup geometry, which needs normalised geometry or a page size.
    sheet: SheetAnchor | None = None


# ── Responses ─────────────────────────────────────────────────────────────


class AnchorProblem(BaseModel):
    """One reason an anchor no longer resolves."""

    code: str
    message: str
    severity: Literal["error", "warning"] = "error"


class AnchorResolution(BaseModel):
    """What an anchor points at today."""

    ok: bool
    problems: list[AnchorProblem] = Field(default_factory=list)
    #: The sheet's document still exists in the project.
    document_exists: bool | None = None
    #: The anchored file version still exists.
    version_exists: bool | None = None
    #: Current revision of the anchored sheet's chain, when it moved on.
    current_document_id: str | None = None
    current_revision_code: str | None = None
    model_exists: bool | None = None
    missing_element_ids: list[str] = Field(default_factory=list)
    #: BIM element row ids of the anchored stable ids (for viewer isolation).
    element_ids: list[str] = Field(default_factory=list)
    #: Centre of the anchored elements' bounding boxes (canonical Z-up frame).
    centre: dict[str, float] | None = None


class AnchoredRecord(BaseModel):
    """An anchored record with its anchor, resolution and navigation links."""

    kind: AnchorKind
    id: str
    project_id: str
    number: str | None = None
    title: str
    status: str | None = None
    status_bucket: Literal["open", "closed"] = "open"
    anchor: LocationAnchor | None = None
    resolution: AnchorResolution | None = None
    record_link: str
    sheet_link: str | None = None
    model_link: str | None = None


class SheetPin(BaseModel):
    """An issue pin on the sheet being viewed."""

    kind: AnchorKind
    id: str
    number: str | None = None
    title: str
    status: str | None = None
    status_bucket: Literal["open", "closed"] = "open"
    priority: str | None = None
    x: float
    y: float
    region: list[list[float]] | None = None
    markup_id: str | None = None
    #: Document the pin was raised on (an earlier revision when carried over).
    source_document_id: str
    raised_on_revision: str | None = None
    carried_over: bool = False
    #: ``same`` (raised here), ``aligned`` (mapped through a drawing compare)
    #: or ``unaligned`` (same coordinates on a newer revision, check it).
    mapping: Literal["same", "aligned", "unaligned"] = "same"
    record_link: str


class SheetPinsResponse(BaseModel):
    """Every issue pin on one document page."""

    document_id: str
    page: int
    revision_code: str | None = None
    pins: list[SheetPin] = Field(default_factory=list)
    carried_over: int = 0
    unaligned: int = 0


class ModelMarker(BaseModel):
    """An issue marker in a model, at the centre of its elements."""

    kind: AnchorKind
    id: str
    number: str | None = None
    title: str
    status: str | None = None
    status_bucket: Literal["open", "closed"] = "open"
    #: Canonical Z-up centre of the anchored elements' bounding boxes.
    centre: dict[str, float] | None = None
    element_ids: list[str] = Field(default_factory=list)
    missing_element_ids: list[str] = Field(default_factory=list)
    camera: dict[str, Any] | None = None
    record_link: str
    #: Plan Room route to the same issue's sheet pin, when it has one.
    sheet_link: str | None = None


class ModelMarkersResponse(BaseModel):
    """Every issue marker of one model."""

    bim_model_id: str
    markers: list[ModelMarker] = Field(default_factory=list)


class RecordCandidate(BaseModel):
    """An existing record offered for pinning (the "attach existing issue" picker)."""

    kind: AnchorKind
    id: str
    number: str | None = None
    title: str
    status: str | None = None
    status_bucket: Literal["open", "closed"] = "open"
    anchored: bool = False


class AnchorValidateRequest(BaseModel):
    """Check an anchor before saving it."""

    project_id: str
    anchor: LocationAnchor


class RecordCandidateListResponse(BaseModel):
    items: list[RecordCandidate]
    total: int
    offset: int = 0
    limit: int = 500
