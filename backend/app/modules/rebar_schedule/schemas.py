# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Rebar schedule Pydantic schemas (request/response models)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.decimal_types import Decimal8_2, Decimal10_1, Decimal12_2, Decimal12_4, Decimal14_3
from app.modules.rebar_schedule.abs_format import SUPER_GROUPS

_GROUP_PATTERN = "^(" + "|".join(SUPER_GROUPS) + ")$"


class AbsFinding(BaseModel):
    """One validation finding against one record."""

    rule_id: str
    rule_name: str
    severity: str
    category: str
    passed: bool
    message: str
    element_ref: str | None = None
    suggestion: str | None = None


class AbsValidationSummary(BaseModel):
    """What the ``bvbs_abs`` rule set made of a file."""

    status: str = Field(description="passed, info, warnings or errors")
    error_count: int = 0
    warning_count: int = 0
    info_count: int = 0
    # Only failing results travel; a report over a thousand shapes would
    # otherwise be almost entirely rows saying OK.
    findings: list[AbsFinding] = Field(default_factory=list)


class RebarShapeResponse(BaseModel):
    """One bending shape."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    import_id: UUID
    project_id: UUID
    line_no: int
    super_group: str
    project_ref: str | None = None
    drawing_ref: str | None = None
    drawing_index: str | None = None
    position: str | None = None
    length_mm: Decimal | None = None
    quantity: int | None = None
    weight_kg: Decimal | None = None
    diameter_mm: Decimal | None = None
    steel_grade: str | None = None
    bending_roller_mm: Decimal | None = None
    mesh_type: str | None = None
    width_mm: Decimal | None = None
    height_mm: Decimal | None = None
    layer: int | None = None
    stagger_group: str | None = None
    geometry: dict | None = None
    block_layout: str | None = None
    checksum_ok: bool = True
    raw: str


class RebarShapeListResponse(BaseModel):
    """A page of bending shapes."""

    items: list[RebarShapeResponse]
    total: int
    offset: int
    limit: int


class RebarImportResponse(BaseModel):
    """One imported ABS file."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    filename: str
    content_sha256: str
    encoding: str
    record_count: int
    total_weight_kg: Decimal | None = None
    validation_status: str
    error_count: int
    warning_count: int
    created_by: str | None = None
    created_at: datetime | None = None


class RebarImportListResponse(BaseModel):
    """A page of imports."""

    items: list[RebarImportResponse]
    total: int
    offset: int
    limit: int


class RebarImportResult(BaseModel):
    """What an import call returns: the stored file plus its findings."""

    import_record: RebarImportResponse
    validation: AbsValidationSummary
    # True when the file's bytes were already imported into this project and
    # the existing import was returned untouched.
    duplicate: bool = False


class AbsPreviewRequest(BaseModel):
    """A dry run: parse and validate without storing anything."""

    model_config = ConfigDict(str_strip_whitespace=False)

    # Matches the router's upload cap, so the text route cannot take a file
    # the upload routes would refuse.
    content: str = Field(min_length=1, max_length=16 * 1024 * 1024, description="The ABS file's text")
    locale: str | None = Field(default=None, max_length=16)


class AbsPreviewShape(BaseModel):
    """One shape as seen by a dry run, before anything is stored."""

    line_no: int
    super_group: str
    drawing_ref: str | None = None
    position: str | None = None
    length_mm: Decimal12_2 | None = None
    quantity: int | None = None
    weight_kg: Decimal12_4 | None = None
    diameter_mm: Decimal8_2 | None = None
    steel_grade: str | None = None
    checksum_ok: bool
    block_layout: str


class AbsPreviewResponse(BaseModel):
    """The result of a dry run."""

    record_count: int
    encoding: str
    total_weight_kg: Decimal | None = None
    shapes: list[AbsPreviewShape]
    validation: AbsValidationSummary


class CuttingItem(BaseModel):
    """One diameter row in a cutting summary."""

    diameter_mm: str
    bars: int
    weight_kg: float


class SuperGroupInfo(BaseModel):
    """One super-group of the standard, for a picker."""

    code: str = Field(pattern=_GROUP_PATTERN)
    kind: str = Field(description="i18n key naming what the super-group covers")


class SuperGroupsResponse(BaseModel):
    """The super-groups the format defines, and the rule set that checks them."""

    groups: list[SuperGroupInfo]
    rule_set: str
    rule_ids: list[str]
    max_record_length: int


# ── Manual bar bending schedule ──────────────────────────────────────────


class ShapeCodeInfo(BaseModel):
    """One shape code and its cut-length formula."""

    standard: str
    code: str
    description: str
    dimensions: list[str]
    formula: str
    # The published table the formula was read in.
    source: str


class BbsEntryBase(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    member: str | None = Field(default=None, min_length=1, max_length=120)
    bar_mark: str | None = Field(default=None, min_length=1, max_length=32)
    diameter_mm: Decimal8_2 | None = Field(default=None, gt=0, le=100)
    shape_standard: str | None = Field(default=None, max_length=16)
    shape_code: str | None = Field(default=None, max_length=8)
    dim_a: Decimal10_1 | None = Field(default=None, ge=0)
    dim_b: Decimal10_1 | None = Field(default=None, ge=0)
    dim_c: Decimal10_1 | None = Field(default=None, ge=0)
    dim_d: Decimal10_1 | None = Field(default=None, ge=0)
    dim_e: Decimal10_1 | None = Field(default=None, ge=0)
    members_count: int | None = Field(default=None, ge=1, le=100000)
    bars_per_member: int | None = Field(default=None, ge=1, le=100000)
    steel_grade: str | None = Field(default=None, max_length=32)
    lap_length_mm: Decimal10_1 | None = Field(default=None, ge=0)
    boq_position_id: UUID | None = None
    notes: str | None = Field(default=None, max_length=2000)


class BbsEntryCreate(BbsEntryBase):
    project_id: UUID
    member: str = Field(..., min_length=1, max_length=120)
    bar_mark: str = Field(..., min_length=1, max_length=32)
    diameter_mm: Decimal8_2 = Field(..., gt=0, le=100)
    shape_standard: str = Field(..., max_length=16)
    shape_code: str = Field(..., max_length=8)
    members_count: int = Field(default=1, ge=1, le=100000)
    bars_per_member: int = Field(default=1, ge=1, le=100000)


class BbsEntryUpdate(BbsEntryBase):
    pass


class BbsEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    member: str
    member_id: UUID | None = None
    bar_mark: str
    diameter_mm: Decimal
    shape_standard: str
    shape_code: str
    dim_a: Decimal | None
    dim_b: Decimal | None
    dim_c: Decimal | None
    dim_d: Decimal | None
    dim_e: Decimal | None
    members_count: int
    bars_per_member: int
    steel_grade: str | None
    lap_length_mm: Decimal | None
    boq_position_id: UUID | None
    notes: str | None
    cut_length_mm: Decimal
    unit_weight_kg_m: Decimal
    total_length_m: Decimal
    weight_kg: Decimal


class BbsDiameterTotal(BaseModel):
    diameter_mm: Decimal8_2
    bar_count: int
    total_length_m: Decimal14_3
    weight_kg: Decimal14_3


class BbsScheduleResponse(BaseModel):
    items: list[BbsEntryResponse]
    totals_by_diameter: list[BbsDiameterTotal]
    total_weight_kg: Decimal


class BbsValidationResponse(BaseModel):
    status: str
    checked: int
    results: list[dict]


class BarMarkSuggestionResponse(BaseModel):
    """A bar-mark callout read from a drawing; the estimator confirms it before it enters the schedule."""

    text: str
    bar_mark: str | None
    bar_type: str
    diameter_mm: Decimal
    count: int | None
    spacing_mm: Decimal | None
    length_mm: Decimal | None
    unit_weight_kg_m: Decimal
    total_length_m: Decimal | None
    weight_kg: Decimal | None
    confidence: float
    assumptions: list[str]
    occurrences: int
    layer: str | None
    position: list[float] | None


class BarMarkSuggestionsResponse(BaseModel):
    drawing_id: UUID
    texts_read: int
    items: list[BarMarkSuggestionResponse]


# ── Member page ──────────────────────────────────────────────────────────


class TieZone(BaseModel):
    """A stretch of the member with one tie spacing."""

    length_mm: Decimal10_1 = Field(gt=0, le=1_000_000)
    spacing_mm: Decimal10_1 = Field(ge=10, le=100_000)


class TieMark(BaseModel):
    """A bar mark that is a tie, and how many of it sit at each tie position."""

    model_config = ConfigDict(str_strip_whitespace=True)

    bar_mark: str = Field(min_length=1, max_length=32)
    per_set: int = Field(default=1, ge=1, le=100)


class RebarMemberBase(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    sheet_id: UUID | None = None
    width_mm: Decimal10_1 | None = Field(default=None, gt=0)
    depth_mm: Decimal10_1 | None = Field(default=None, gt=0)
    length_mm: Decimal10_1 | None = Field(default=None, gt=0)
    cover_mm: Decimal10_1 | None = Field(default=None, ge=0)
    lap_note: str | None = Field(default=None, max_length=2000)


class RebarMemberCreate(RebarMemberBase):
    project_id: UUID
    name: str = Field(min_length=1, max_length=120)
    tie_zones: list[TieZone] = Field(default_factory=list, max_length=50)
    ties: list[TieMark] = Field(default_factory=list, max_length=50)
    inspection_ids: list[UUID] = Field(default_factory=list, max_length=200)
    # Bars of the schedule the person confirmed as belonging to this member.
    entry_ids: list[UUID] = Field(default_factory=list, max_length=1000)


class RebarMemberUpdate(RebarMemberBase):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    tie_zones: list[TieZone] | None = Field(default=None, max_length=50)
    ties: list[TieMark] | None = Field(default=None, max_length=50)
    inspection_ids: list[UUID] | None = Field(default=None, max_length=200)


class RebarMemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    name: str
    sheet_id: UUID | None
    width_mm: Decimal | None
    depth_mm: Decimal | None
    length_mm: Decimal | None
    cover_mm: Decimal | None
    tie_zones: list[TieZone]
    ties: list[TieMark]
    lap_note: str | None
    inspection_ids: list[UUID]


class MemberBarsRequest(BaseModel):
    entry_ids: list[UUID] = Field(min_length=1, max_length=1000)


class TieZoneLayout(BaseModel):
    length_mm: Decimal
    spacing_mm: Decimal
    spaces: int
    # False: the length is not a multiple of the spacing; ``actual_spacing_mm`` is what results.
    even: bool
    actual_spacing_mm: Decimal


class TieLayout(BaseModel):
    zones: list[TieZoneLayout]
    tie_count: int
    total_length_mm: Decimal


class TieCheck(BaseModel):
    bar_mark: str
    per_set: int
    expected: int
    scheduled: int
    difference: int


class CuttingListRow(BaseModel):
    diameter_mm: Decimal
    steel_grade: str | None
    cut_length_mm: Decimal
    bar_marks: list[str]
    pieces: int
    total_length_m: Decimal14_3
    weight_kg: Decimal14_3


class MemberDrawing(BaseModel):
    # "current", "changed", "missing" (sheet deleted) or "unlinked".
    state: str
    number: str | None
    revision: str | None
    title: str | None
    document_id: str | None
    current_revision: str | None
    current_sheet_id: UUID | None


class MemberInspection(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    inspection_number: str
    title: str
    status: str
    result: str | None
    performed_at: str | None


class MemberFinding(BaseModel):
    rule_id: str
    severity: str
    message: str
    details: dict


class RebarMemberPage(BaseModel):
    """The member page: bars, cutting list, ties, drawing, inspections and findings."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    # None until a person sets the member up; its bars are then only candidates.
    member: RebarMemberResponse | None
    bars: list[BbsEntryResponse]
    candidates: list[BbsEntryResponse]
    cutting_list: list[CuttingListRow]
    totals_by_diameter: list[BbsDiameterTotal]
    total_weight_kg: Decimal
    layout: TieLayout | None
    tie_checks: list[TieCheck]
    drawing: MemberDrawing | None
    inspections: list[MemberInspection]
    findings: list[MemberFinding]


class MemberSheetOption(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    sheet_number: str | None
    sheet_title: str | None
    revision: str | None


class MemberOptions(BaseModel):
    sheets: list[MemberSheetOption]
    inspections: list[MemberInspection]
