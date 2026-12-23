# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠BIM Hub Pydantic schemas - request/response models.

Defines create, update, and response schemas for BIM models, elements,
BOQ links, quantity maps, element groups, and model diffs.
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator
from pydantic_core import PydanticCustomError

from app.core.decimal_types import FiniteDecimal
from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.bim_hub.rule_operators import ConditionError, check_property_filter


# ── v3 §10 money serialisation helper ─────────────────────────────────────
# Money fields are stored / accepted as ``Decimal`` but emitted as plain
# decimal *strings* in JSON. Float forces every consumer to parse a
# locale-coloured number and silently drops precision past ~15 sig figs.
# Mirrors ``backend/app/modules/boq/schemas.py::PositionResponse``.
def _serialise_money(v: Decimal | None) -> str | None:
    if v is None:
        return None
    if not isinstance(v, Decimal):
        try:
            v = Decimal(str(v))
        except (InvalidOperation, ValueError):
            return "0"
    if not v.is_finite():
        return "0"
    return format(v, "f")


def _validate_property_filter(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    """Reject a property condition the rule engine cannot evaluate.

    The message is translated into the caller's language and the error type
    (``bim_rule_condition``) plus ``ctx.code`` stay stable for clients.
    """
    try:
        return check_property_filter(raw)
    except ConditionError as exc:
        message = translate(exc.code, locale=get_locale(), prop=exc.key, value=exc.value)
        raise PydanticCustomError(
            "bim_rule_condition",
            message.replace("{", "{{").replace("}", "}}"),
            {"code": exc.code, "key": exc.key, "op": exc.op},
        ) from exc


_GROUP_LIST_KEYS = ("element_type", "category", "discipline", "storey")
_HEX_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


def _validate_group_filter_criteria(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    """Reject a saved-group filter the resolver would silently misread.

    List keys take a string or a list of strings, ``name_contains`` a string,
    ``property_filter`` the same conditions a quantity rule accepts.
    """
    if raw is None:
        return None
    for key in _GROUP_LIST_KEYS:
        value = raw.get(key)
        if value is None:
            continue
        items = value if isinstance(value, list) else [value]
        if not all(isinstance(item, str) for item in items):
            raise PydanticCustomError(
                "bim_group_filter",
                "Filter '{key}' must be a text value or a list of text values",
                {"key": key},
            )
    name_contains = raw.get("name_contains")
    if name_contains is not None and not isinstance(name_contains, str):
        raise PydanticCustomError("bim_group_filter", "Filter '{key}' must be a text value", {"key": "name_contains"})
    if raw.get("property_filter") is not None:
        if not isinstance(raw["property_filter"], dict):
            raise PydanticCustomError(
                "bim_group_filter", "Filter '{key}' must be an object", {"key": "property_filter"}
            )
        raw = {**raw, "property_filter": _validate_property_filter(raw["property_filter"])}
    return raw


def _validate_group_color(raw: str | None) -> str | None:
    """A group colour paints the 3D model, so it must be a CSS hex colour."""
    if raw is None or raw == "":
        return None
    if not _HEX_COLOR.match(raw):
        raise PydanticCustomError("bim_group_color", "Colour must be a hex value such as #2979ff", {})
    return raw


def _validate_multiplier(raw: str | None) -> str | None:
    """QR-001 - reject a structurally invalid quantity-map multiplier.

    The multiplier feeds ``qty * multiplier * (1 + waste/100)`` at
    apply-time. A free string previously let ``"1e500"`` (overflows to
    ``inf`` after ``float()`` and serialises to JSON ``null``),
    ``"-2"`` (silently flips sign of every matched quantity), or
    ``"__import__('os')"`` (a rule that always hard-fails at apply
    time, silently dropping every matched element) be persisted as a
    "valid" rule.

    A valid multiplier is a *finite, strictly-positive* decimal. We
    parse with :class:`~decimal.Decimal` (locale-independent, no
    binary float rounding) and bound the magnitude so the downstream
    ``float()`` cannot reach non-finite territory. ``None`` / unset is
    left untouched (the create-schema default ``"1"`` applies).
    """
    if raw is None:
        return raw
    text = raw.strip()
    if not text:
        # Empty string is meaningless for a multiplier - treat as the
        # neutral element rather than rejecting (back-compat with rows
        # that stored "").
        return "1"
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"multiplier must be a finite positive number, got {raw!r}") from exc
    if not value.is_finite():
        raise ValueError(f"multiplier must be finite, got {raw!r}")
    if value <= 0:
        raise ValueError(
            f"multiplier must be strictly positive, got {raw!r} "
            f"(a non-positive multiplier would zero-out or sign-flip "
            f"every matched quantity)"
        )
    # 1e15 is already absurd for any real construction quantity factor;
    # keeping well under float-overflow territory means the apply-time
    # float() can never yield inf even after the waste multiplier.
    if value > Decimal("1e15"):
        raise ValueError(f"multiplier {raw!r} is implausibly large (max 1e15)")
    return text


def _validate_waste_pct(raw: str | None) -> str | None:
    """QR-001 - bound the quantity-map waste factor to a sane percentage.

    ``waste_factor_pct`` enters the apply-time math as
    ``(1 + waste/100)``. A negative value (e.g. ``"-50"``) silently
    *halves* every matched quantity instead of adding waste - the
    opposite of the field's intent and impossible to spot in the
    dry-run preview. We require ``0 <= waste <= 100`` (a >100 % waste
    factor on a takeoff quantity is never legitimate). ``None`` / unset
    is left untouched.
    """
    if raw is None:
        return raw
    text = raw.strip()
    if not text:
        return "0"
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"waste_factor_pct must be a number 0-100, got {raw!r}") from exc
    if not value.is_finite():
        raise ValueError(f"waste_factor_pct must be finite, got {raw!r}")
    if value < 0 or value > 100:
        raise ValueError(f"waste_factor_pct must be between 0 and 100, got {raw!r}")
    return text


# ── BIMModel schemas ─────────────────────────────────────────────────────────


class BIMUnitsMetadata(BaseModel):
    """Resolved IFCUNITASSIGNMENT for a converted BIM model.

    Populated by the IFC text-fallback parser
    (``bim_hub/ifc_processor.py::_parse_unit_assignment``) per ISO
    16739-1:2024 §5.4.3 and copied into ``BIMModel.metadata_['units']``
    by the bim_hub router.  Surfaces the unit system the IFC was
    authored in PLUS the scale table that was applied to convert
    extracted quantities into canonical SI (metres, m², m³, kg, s).

    Quantities stored on ``BIMElement.quantities`` are always already
    in canonical SI - this block exists so the frontend viewer can
    display the SOURCE unit label ("12.5 mm originally → 0.0125 m"),
    validation rules can branch on imperial vs metric authoring, and
    the BOQ aggregator can detect mixed-system projects.
    """

    model_config = ConfigDict(extra="allow")

    # ``metric`` | ``imperial`` | ``mixed`` | ``unknown``
    unit_system: str = "metric"
    # True iff the IFC declared an IFCUNITASSIGNMENT block.  False
    # means the parser fell back to ISO 16739 metric defaults.
    had_assignment: bool = False
    # True iff every declared unit has scale 1.0 (canonical SI).
    is_canonical: bool = True
    # ISO 4217 currency code resolved from IfcMonetaryUnit, if any.
    currency_code: str | None = None
    # {IfcUnitEnum → scale multiplier applied to source values}
    scale_table: dict[str, float] = Field(default_factory=dict)
    # {IfcUnitEnum → human-readable unit name as resolved}
    label_table: dict[str, str] = Field(default_factory=dict)
    # {IfcUnitEnum → canonical SI base symbol (e.g. "m", "m^2")}
    canonical_base: dict[str, str] = Field(default_factory=dict)


class BIMModelCreate(BaseModel):
    """Create a new BIM model record."""

    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: UUID
    name: str = Field(..., min_length=1, max_length=255)
    discipline: str | None = Field(default=None, max_length=50)
    model_format: str | None = Field(default=None, max_length=20)
    version: str = Field(default="1", max_length=20)
    import_date: str | None = Field(default=None, max_length=20)
    status: str = Field(default="processing", max_length=50)
    bounding_box: dict[str, Any] | None = None
    original_file_id: str | None = Field(default=None, max_length=36)
    canonical_file_path: str | None = Field(default=None, max_length=500)
    parent_model_id: UUID | None = None
    # The ``metadata`` blob accepts an optional ``units`` sub-key
    # following the ``BIMUnitsMetadata`` schema above - see audit C2.
    metadata: dict[str, Any] = Field(default_factory=dict)


class CreateModelFromDocumentRequest(BaseModel):
    """Create a BIM model from a file already uploaded to Project Documents.

    Files uploaded straight from the Documents hub are stored but never
    converted, so opening them in the BIM viewer found no model (issue #273).
    This turns such a document into a BIM model on demand, reusing the same
    conversion pipeline as a direct CAD upload."""

    model_config = ConfigDict(str_strip_whitespace=True)

    document_id: UUID
    name: str | None = Field(default=None, max_length=255)
    discipline: str = Field(default="architecture", max_length=50)
    conversion_depth: Literal["standard", "medium", "complete"] = "standard"


class BIMModelUpdate(BaseModel):
    """Partial update for a BIM model."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    discipline: str | None = Field(default=None, max_length=50)
    model_format: str | None = Field(default=None, max_length=20)
    version: str | None = Field(default=None, max_length=20)
    import_date: str | None = Field(default=None, max_length=20)
    status: str | None = Field(default=None, max_length=50)
    element_count: int | None = None
    storey_count: int | None = None
    bounding_box: dict[str, Any] | None = None
    original_file_id: str | None = Field(default=None, max_length=36)
    canonical_file_path: str | None = Field(default=None, max_length=500)
    parent_model_id: UUID | None = None
    error_message: str | None = None
    metadata: dict[str, Any] | None = None


class BIMModelResponse(BaseModel):
    """BIM model returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    project_id: UUID
    name: str
    discipline: str | None = None
    model_format: str | None = None
    version: str
    import_date: str | None = None
    status: str
    element_count: int
    storey_count: int
    bounding_box: dict[str, Any] | None = None
    original_file_id: str | None = None
    canonical_file_path: str | None = None
    parent_model_id: UUID | None = None
    error_message: str | None = None
    # ``error_code`` is a stable machine-readable identifier copied out of
    # ``metadata`` so the frontend can branch on it without parsing the
    # blob.  Common values: ``ddc_not_found``, ``ddc_failed``,
    # ``zero_elements``, ``no_products``, ``unclassified_rows``,
    # ``no_entities``, ``convert_timeout``, ``unexpected``.
    error_code: str | None = None
    # Total disk usage of the conversion artifacts (GLB, DAE, parquet,
    # thumbnails) for this model, in megabytes.  ``None`` when the backend
    # could not be probed (set on every successful list response).
    conversion_artifact_size_mb: float | None = None
    # ``True`` iff the raw uploaded ``original.{ext}`` blob is still on
    # storage.  Drives the "Reconvert from original" affordance and the
    # disk-usage tooltip.  Pre-v2.6.29 rows in the DB still report this
    # field; the value just reflects the present state of the storage.
    has_original: bool | None = None
    # ``True`` iff geometry (GLB or DAE) is available for this model.
    # Derived at response time from ``canonical_file_path`` (set by the
    # background converter when DDC produced a usable mesh) - the
    # frontend BIM viewer uses this to decide whether to mount the 3D
    # canvas vs. show the "data only" element list. Defaults to False
    # so the field is always present in the JSON response (frontend
    # treats undefined as false, which is correct but noisy).
    has_geometry: bool = False
    # While ``status == "processing"``: the step the background conversion is on
    # (``preparing_converter`` / ``converting`` / ``building_3d`` / ``reading_elements``),
    # when it began (ISO 8601) and how many seconds one conversion may take.
    conversion_stage: str | None = None
    conversion_started_at: str | None = None
    conversion_timeout_s: int | None = None
    created_by: UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _lift_conversion_progress(self) -> BIMModelResponse:
        if self.status == "processing" and isinstance(self.metadata, dict):
            stage = self.metadata.get("conversion_stage")
            started = self.metadata.get("conversion_started_at")
            limit = self.metadata.get("conversion_timeout_s")
            self.conversion_stage = stage if isinstance(stage, str) else None
            self.conversion_started_at = started if isinstance(started, str) else None
            self.conversion_timeout_s = limit if isinstance(limit, int) else None
        return self


class BIMModelListResponse(BaseModel):
    """Paginated list of BIM models."""

    items: list[BIMModelResponse] = Field(default_factory=list)
    total: int = 0
    offset: int = 0
    limit: int = 50
    # Aggregate disk usage across all models in the list response.
    # Surfaced in the BIM page header chip.
    total_artifact_size_mb: float = 0.0
    total_original_size_mb: float = 0.0
    storage_root_label: str | None = None


# ── BIMElement schemas ───────────────────────────────────────────────────────


class BIMElementCreate(BaseModel):
    """Create a single BIM element."""

    model_config = ConfigDict(str_strip_whitespace=True)

    stable_id: str = Field(..., min_length=1, max_length=255)
    element_type: str | None = Field(default=None, max_length=100)
    name: str | None = Field(default=None, max_length=500)
    storey: str | None = Field(default=None, max_length=255)
    discipline: str | None = Field(default=None, max_length=50)
    properties: dict[str, Any] = Field(default_factory=dict)
    quantities: dict[str, Any] = Field(default_factory=dict)
    geometry_hash: str | None = Field(default=None, max_length=64)
    bounding_box: dict[str, Any] | None = None
    mesh_ref: str | None = Field(default=None, max_length=500)
    lod_variants: dict[str, Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class BIMElementBulkImport(BaseModel):
    """Bulk import of elements for a model."""

    model_config = ConfigDict(str_strip_whitespace=True)

    elements: list[BIMElementCreate] = Field(..., min_length=1, max_length=50000)


class BOQElementLinkBrief(BaseModel):
    """Lightweight BOQ link summary embedded in a BIM element response.

    Contains just enough data for the viewer to render a link badge and
    navigate to the linked BOQ position without a second round trip.
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    boq_position_id: UUID
    boq_position_ordinal: str | None = None
    boq_position_description: str | None = None
    boq_position_quantity: float | None = None  # measurement, not money
    boq_position_unit: str | None = None
    # v3 §10 - money as Decimal, serialised to JSON as a plain string.
    boq_position_unit_rate: FiniteDecimal | None = None
    boq_position_total: FiniteDecimal | None = None
    link_type: str
    confidence: str | None = None

    @field_serializer("boq_position_unit_rate", "boq_position_total", when_used="json")
    def _ser_money(self, v: Decimal | None) -> str | None:
        return _serialise_money(v)


class DocumentLinkBrief(BaseModel):
    """Lightweight Document link summary embedded in a BIM element response.

    Mirrors ``BOQElementLinkBrief`` but lives in ``bim_hub.schemas`` to avoid
    a circular import with ``documents.schemas.DocumentBIMLinkBrief``. The
    two shapes must stay in sync - add fields in both files.
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    document_id: UUID
    document_name: str | None = None
    document_category: str | None = None
    link_type: str
    confidence: str | None = None


class TaskBrief(BaseModel):
    """Lightweight Task summary embedded in a BIM element response.

    Mirrors ``app.modules.tasks.schemas.TaskBrief`` but is defined locally
    here to avoid a circular import between ``bim_hub.schemas`` and
    ``tasks.schemas``. The two shapes MUST stay in sync - add fields in
    both files.
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    project_id: UUID
    title: str
    status: str
    task_type: str
    due_date: str | None = None


class ActivityBrief(BaseModel):
    """Lightweight schedule activity summary embedded in a BIM element response.

    Mirrors ``app.modules.schedule.schemas.ActivityBrief`` but is defined
    locally here to avoid a circular import between ``bim_hub.schemas`` and
    ``schedule.schemas``. The two shapes MUST stay in sync - add fields in
    both files.
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    name: str
    start_date: str | None = None
    end_date: str | None = None
    status: str
    percent_complete: float = 0.0


class ElementValidationSummary(BaseModel):
    """Lightweight per-element validation finding.

    Mirrors the shape stored inside ``ValidationReport.results`` when the
    report's ``target_type`` is ``'bim_model'``. Only failing checks
    produce these entries - a fully-passing element receives an empty
    ``validation_results`` list and ``validation_status='pass'``.
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    rule_id: str
    severity: Literal["error", "warning", "info"]
    message: str


class RequirementBrief(BaseModel):
    """Lightweight requirement summary embedded in a BIM element response.

    Mirrors a subset of
    ``app.modules.requirements.schemas.RequirementResponse`` but is
    defined locally to avoid a circular import between ``bim_hub`` and
    ``requirements``.  Deliberately a subset, not a copy: this is
    embedded in every element of a model response, so prose fields stay
    out of it.  What it does carry has to keep meaning the same thing as
    the field it was named after, and
    ``tests/unit/requirements/test_a_duplicated_shape_needs_a_gate_not_a_comment.py``
    fails if a name here stops existing over there.

    Surfaces the EAC triplet (entity / attribute / constraint) so the
    BIM viewer's "Linked requirements" section can render a meaningful
    one-line summary without an extra Postgres roundtrip, plus the two
    cycle answers that decide whether a requirement is actionable at the
    element in front of you: ``phase`` is when it applies and
    ``verification_method`` is how it would be proven.  Both are neutral
    keys the viewer renders through its own locale.
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    requirement_set_id: UUID
    entity: str
    attribute: str
    constraint_type: str = "equals"
    constraint_value: str
    unit: str = ""
    category: str = "general"
    priority: str = "must"
    status: str = "open"
    phase: str = ""
    verification_method: str = ""


_TYPE_ONLY_PARAMETERS = frozenset({"export type to ifc", "export type to ifc as"})


def is_revit_type_definition(
    properties: dict[str, Any] | None,
    storey: str | None,
    bounding_box: dict[str, Any] | None,
) -> bool:
    """True for a Revit family-type row: a type-only parameter, no level, no bbox."""
    if storey or bounding_box or not properties:
        return False
    for key, value in properties.items():
        if isinstance(key, str) and key.strip().lower() in _TYPE_ONLY_PARAMETERS and value not in (None, ""):
            return True
    return False


class BIMElementResponse(BaseModel):
    """BIM element returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    model_id: UUID
    stable_id: str
    element_type: str | None = None
    name: str | None = None
    storey: str | None = None
    discipline: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)
    quantities: dict[str, Any] = Field(default_factory=dict)
    geometry_hash: str | None = None
    bounding_box: dict[str, Any] | None = None
    mesh_ref: str | None = None
    lod_variants: dict[str, Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    asset_info: dict[str, Any] = Field(default_factory=dict)
    is_tracked_asset: bool = False
    boq_links: list[BOQElementLinkBrief] = Field(default_factory=list)
    linked_documents: list[DocumentLinkBrief] = Field(default_factory=list)
    linked_tasks: list[TaskBrief] = Field(default_factory=list)
    linked_activities: list[ActivityBrief] = Field(default_factory=list)
    linked_requirements: list[RequirementBrief] = Field(default_factory=list)
    validation_results: list[ElementValidationSummary] = Field(default_factory=list)
    validation_status: Literal["pass", "warning", "error", "unchecked"] = "unchecked"
    # Latest percent-complete (0-100) of the BOQ position(s) this element is
    # linked to, taken as the MAX across linked positions. ``None`` means the
    # element is unlinked or no ProgressEntry has been recorded yet - the BIM
    # viewer paints those neutral grey in the "By progress" colour mode.
    current_pct: float | None = None
    # ISO-8601 recorded date of the headline progress entry (the same entry
    # whose percentage lands in ``current_pct``). Lets the "By progress"
    # element info panel show "65% as of <date>". ``None`` when there is no
    # linked progress or the winning entry has no recorded date.
    current_pct_date: str | None = None
    # A Revit family type exported as a row of its own (DDC gives it the
    # instances' category). Computed here, before the skeleton listing drops
    # ``properties``, so element counts and filters can leave it out.
    is_type_definition: bool = False
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="after")
    def _flag_type_definition(self) -> BIMElementResponse:
        if not self.is_type_definition:
            self.is_type_definition = is_revit_type_definition(self.properties, self.storey, self.bounding_box)
        return self


class BIMElementListResponse(BaseModel):
    """Paginated list of BIM elements."""

    items: list[BIMElementResponse] = Field(default_factory=list)
    total: int = 0
    offset: int = 0
    limit: int = 200


# ── Asset Register schemas (v2.3.0) ──────────────────────────────────────────


class AssetInfoPayload(BaseModel):
    """Operational-phase metadata written into ``BIMElement.asset_info``.

    All fields optional - the asset workflow is incremental (user fills
    in what they know, updates later). Extra keys outside this schema
    are preserved on write so tenants can extend the bag.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="allow")

    manufacturer: str | None = Field(default=None, max_length=255)
    model: str | None = Field(default=None, max_length=255)
    serial_number: str | None = Field(default=None, max_length=255)
    # ISO-8601 date - stored as string for cross-DB portability.
    warranty_until: str | None = Field(default=None, max_length=20)
    commissioned_at: str | None = Field(default=None, max_length=20)
    # operational | decommissioned | under_maintenance | retired | unknown
    operational_status: str | None = Field(default=None, max_length=50)
    # Parent system grouping for COBie System-sheet and hierarchy views.
    # Free-form string (e.g. "HVAC-01", "Electrical Main Board").
    parent_system: str | None = Field(default=None, max_length=255)
    # Stable asset tag used on physical labels / QR stickers.
    asset_tag: str | None = Field(default=None, max_length=100)
    # Notes field - whatever the facility manager wants to remember.
    notes: str | None = Field(default=None, max_length=2000)


class AssetInfoUpdateRequest(BaseModel):
    """Request body for PATCH /assets/{element_id}/asset-info.

    Merges into the existing ``asset_info`` JSON. Pass ``is_tracked_asset``
    explicitly to override the auto-derived flag (auto: ``True`` when any
    asset_info field is set for the first time).
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    asset_info: AssetInfoPayload
    is_tracked_asset: bool | None = None


class AssetSummary(BaseModel):
    """Thin row for the Assets list view - does NOT hydrate relationships.

    Joins BIMElement + BIMModel so the list shows project/model context
    without a second round-trip.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    model_id: UUID
    project_id: UUID
    model_name: str
    stable_id: str
    element_type: str | None = None
    name: str | None = None
    storey: str | None = None
    discipline: str | None = None
    asset_info: dict[str, Any] = Field(default_factory=dict)
    # Convenience copies lifted out of asset_info so the frontend can
    # render sortable columns without peeking into the JSON blob.
    manufacturer: str | None = None
    model: str | None = None
    serial_number: str | None = None
    warranty_until: str | None = None
    operational_status: str | None = None
    asset_tag: str | None = None


class AssetListResponse(BaseModel):
    """Paginated Assets list response."""

    items: list[AssetSummary] = Field(default_factory=list)
    total: int = 0
    offset: int = 0
    limit: int = 100


# ── BOQElementLink schemas ───────────────────────────────────────────────────


class BOQElementLinkCreate(BaseModel):
    """Create a link between a BOQ position and a BIM element."""

    model_config = ConfigDict(str_strip_whitespace=True)

    boq_position_id: UUID
    bim_element_id: UUID
    link_type: str = Field(default="manual", max_length=50)
    confidence: str | None = Field(default=None, max_length=10)
    rule_id: str | None = Field(default=None, max_length=100)
    metadata: dict[str, Any] = Field(default_factory=dict)


class BOQElementLinkResponse(BaseModel):
    """BOQ-BIM link returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    boq_position_id: UUID
    bim_element_id: UUID
    link_type: str
    confidence: str | None = None
    rule_id: str | None = None
    created_by: UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


class BOQElementLinkListResponse(BaseModel):
    """List of BOQ-BIM links."""

    items: list[BOQElementLinkResponse] = Field(default_factory=list)
    total: int = 0


#: Upper bound for one bulk link call. A whole-category selection in a large
#: model stays well under it; the client splits anything bigger.
BULK_LINK_MAX_ELEMENTS = 5000


class BOQElementLinkBulkCreate(BaseModel):
    """Link many BIM elements to one BOQ position in a single request."""

    model_config = ConfigDict(str_strip_whitespace=True)

    boq_position_id: UUID
    bim_element_ids: list[UUID] = Field(..., min_length=1, max_length=BULK_LINK_MAX_ELEMENTS)
    link_type: str = Field(default="manual", max_length=50)
    confidence: str | None = Field(default=None, max_length=10)


class BOQElementLinkBulkResponse(BaseModel):
    """Outcome of a bulk link call.

    ``skipped`` counts elements already linked to the position, so a repeated
    call is a no-op rather than an error.
    """

    boq_position_id: UUID
    created: int = 0
    skipped: int = 0


class BIMUploadDuplicate(BaseModel):
    """An existing model in the project that was uploaded from the same file."""

    model_id: UUID
    name: str
    version: str
    status: str
    created_at: datetime | None = None


class BIMUploadDuplicateListResponse(BaseModel):
    """Models whose source file matches a file about to be uploaded."""

    items: list[BIMUploadDuplicate] = Field(default_factory=list)


class BIMModelBOQLinkAggregate(BaseModel):
    """Aggregated BOQ position + linked BIM element IDs for one model.

    Returned by ``GET /models/{model_id}/boq-links/``. Each entry is a BOQ
    position linked to at least one element in the model, with the full
    list of element UUIDs so the viewer can highlight the selection.
    Cheaper than fetching enriched elements and aggregating client-side
    when the model has thousands of elements.
    """

    model_config = ConfigDict(from_attributes=True)

    boq_position_id: UUID
    boq_id: UUID
    boq_position_ordinal: str | None = None
    boq_position_description: str | None = None
    boq_position_quantity: float | None = None  # measurement, not money
    boq_position_unit: str | None = None
    # v3 §10 - money as Decimal, serialised to JSON as a plain string.
    boq_position_unit_rate: FiniteDecimal | None = None
    boq_position_total: FiniteDecimal | None = None
    link_type: str
    confidence: str | None = None
    element_ids: list[UUID] = Field(default_factory=list)

    @field_serializer("boq_position_unit_rate", "boq_position_total", when_used="json")
    def _ser_money(self, v: Decimal | None) -> str | None:
        return _serialise_money(v)


class BIMModelBOQLinksResponse(BaseModel):
    """Aggregated BOQ links for a whole BIM model."""

    items: list[BIMModelBOQLinkAggregate] = Field(default_factory=list)
    total: int = 0


class BIMLinkCheckType(BaseModel):
    """Elements of one type linked to no BOQ position."""

    element_type: str = ""
    count: int = 0


class BIMLinkCheckPosition(BaseModel):
    """A BOQ position bound to the model, with its live link count."""

    id: str
    ordinal: str | None = None
    unit: str | None = None
    linked: int = 0
    status: str = ""
    manual_kept: bool = False


class BIMLinkCheckResponse(BaseModel):
    """Coverage of one model in the bill and the ``bim_link`` rule findings."""

    model_id: str
    element_total: int = 0
    unlinked_total: int = 0
    unlinked_by_type: list[BIMLinkCheckType] = Field(default_factory=list)
    positions: list[BIMLinkCheckPosition] = Field(default_factory=list)
    findings: list[dict[str, Any]] = Field(default_factory=list)


class CompletenessElement(BaseModel):
    """A model element linked to no BOQ position."""

    id: str
    stable_id: str = ""
    name: str = ""
    element_type: str = ""


class CompletenessModel(BaseModel):
    """Link coverage of one model."""

    model_id: str
    name: str = ""
    version: str = ""
    element_total: int = 0
    unlinked_total: int = 0
    unlinked_by_type: list[BIMLinkCheckType] = Field(default_factory=list)
    unlinked_elements: list[CompletenessElement] = Field(default_factory=list)


class CompletenessPosition(BaseModel):
    """A measurable BOQ position linked to no model element."""

    id: str
    boq_id: str
    ordinal: str | None = None
    description: str = ""
    unit: str | None = None


class CompletenessElements(BaseModel):
    total: int = 0
    unlinked: int = 0
    coverage_pct: float = 100.0
    models: list[CompletenessModel] = Field(default_factory=list)


class CompletenessPositions(BaseModel):
    total: int = 0
    unlinked: int = 0
    coverage_pct: float = 100.0
    items: list[CompletenessPosition] = Field(default_factory=list)


class CompletenessReportResponse(BaseModel):
    """Both directions of the model/bill link: elements without a position, positions without an element."""

    project_id: str
    elements: CompletenessElements
    positions: CompletenessPositions


class BIMUnlinkedElementsResponse(BaseModel):
    """Ids of a model's elements linked to no BOQ position."""

    model_id: str
    element_ids: list[str] = Field(default_factory=list)


class RestoredModelQuantityResponse(BaseModel):
    """A position's quantity after the model figure replaced a manual one, with the provenance written."""

    position_id: str
    quantity: str | None = None
    unit: str | None = None
    provenance: dict[str, Any] | None = None


# ── BIMQuantityMap schemas ───────────────────────────────────────────────────


class BIMQuantityMapCreate(BaseModel):
    """Create a quantity mapping rule."""

    model_config = ConfigDict(str_strip_whitespace=True)

    org_id: UUID | None = None
    project_id: UUID | None = None
    name: str = Field(..., min_length=1, max_length=255)
    name_translations: dict[str, str] | None = None
    element_type_filter: str | None = Field(default=None, max_length=100)
    property_filter: dict[str, Any] | None = None
    quantity_source: str = Field(..., min_length=1, max_length=100)
    multiplier: str = Field(default="1", max_length=20)
    unit: str | None = Field(default=None, max_length=20)
    waste_factor_pct: str = Field(default="0", max_length=10)
    boq_target: dict[str, Any] | None = None
    is_active: bool = True
    metadata: dict[str, Any] = Field(default_factory=dict)

    _check_multiplier = field_validator("multiplier")(_validate_multiplier)
    _check_waste = field_validator("waste_factor_pct")(_validate_waste_pct)
    _check_property_filter = field_validator("property_filter")(_validate_property_filter)


class BIMQuantityMapUpdate(BaseModel):
    """Partial update for a quantity mapping rule."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    name_translations: dict[str, str] | None = None
    element_type_filter: str | None = Field(default=None, max_length=100)
    property_filter: dict[str, Any] | None = None
    quantity_source: str | None = Field(default=None, min_length=1, max_length=100)
    multiplier: str | None = Field(default=None, max_length=20)
    unit: str | None = Field(default=None, max_length=20)
    waste_factor_pct: str | None = Field(default=None, max_length=10)
    boq_target: dict[str, Any] | None = None
    is_active: bool | None = None
    metadata: dict[str, Any] | None = None

    _check_multiplier = field_validator("multiplier")(_validate_multiplier)
    _check_waste = field_validator("waste_factor_pct")(_validate_waste_pct)
    _check_property_filter = field_validator("property_filter")(_validate_property_filter)


class BIMQuantityMapResponse(BaseModel):
    """Quantity mapping rule returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    org_id: UUID | None = None
    project_id: UUID | None = None
    name: str
    name_translations: dict[str, str] | None = None
    element_type_filter: str | None = None
    property_filter: dict[str, Any] | None = None
    quantity_source: str
    multiplier: str
    unit: str | None = None
    waste_factor_pct: str
    boq_target: dict[str, Any] | None = None
    is_active: bool
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


class BIMQuantityMapListResponse(BaseModel):
    """List of quantity mapping rules."""

    items: list[BIMQuantityMapResponse] = Field(default_factory=list)
    total: int = 0


class QuantityMapApplyRequest(BaseModel):
    """Request to apply quantity mapping rules to a model's elements."""

    model_config = ConfigDict(str_strip_whitespace=True)

    model_id: UUID
    preview_fingerprint: str | None = Field(default=None, min_length=64, max_length=64)
    dry_run: bool = Field(
        default=True,
        description=(
            "If True (default), return the preview without creating any "
            "BOQElementLink or BOQPosition rows. Set to False to actually "
            "persist links and auto-created positions."
        ),
    )
    target_boq_id: UUID | None = Field(
        default=None,
        description=(
            "Which bill of quantities auto-created positions are written "
            "into. Optional: a project holding a single unlocked bill needs "
            "no answer here. A project holding several has no default - the "
            "apply is refused with the candidates rather than writing into "
            "whichever bill happens to be oldest - and naming one here is "
            "how that refusal is answered."
        ),
    )


class QuantityMapApplyResult(BaseModel):
    """Result of applying quantity mapping rules.

    ``links_created`` and ``positions_created`` are always reported - they
    stay at 0 on a ``dry_run`` so the caller can safely display them as
    "would-be" counters without extra branching.

    ``skipped_count`` / ``skipped`` surface every (element, rule) pair
    that the engine considered but could not extract a quantity from.
    Each skip carries a ``reason`` so estimators can see at a glance
    *why* their expected elements were excluded - the previous version
    silently dropped these and made under-population invisible.
    """

    matched_elements: int = 0
    rules_applied: int = 0
    links_created: int = 0
    positions_created: int = 0
    preview_fingerprint: str | None = None
    links_to_create: int = 0
    positions_to_create: int = 0
    replayed: bool = False
    skipped_count: int = 0
    results: list[dict[str, Any]] = Field(default_factory=list)
    skipped: list[dict[str, Any]] = Field(default_factory=list)
    target_boq_ambiguous: bool = Field(
        default=False,
        description=(
            "Set on a dry run when at least one rule would auto-create a "
            "position and the project cannot say which bill of quantities it "
            "would land in - it holds more than one unlocked bill, or none "
            "that can be written to. The apply itself refuses with 409 rather "
            "than guessing; this flag is how the preview says so ahead of "
            "time instead of promising a destination it cannot keep."
        ),
    )


class QuantityRuleDraft(BaseModel):
    """A quantity rule as the editor holds it, saved or not.

    No multiplier / waste validators on purpose: a half-typed value is what
    the person is testing, and the preview reports it the way apply would,
    as an ``invalid_decimal`` skip.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    element_type_filter: str | None = Field(default=None, max_length=100)
    property_filter: dict[str, Any] | None = None
    quantity_source: str = Field(default="count", min_length=1, max_length=100)
    multiplier: str = Field(default="1", max_length=20)
    waste_factor_pct: str = Field(default="0", max_length=10)
    unit: str | None = Field(default=None, max_length=20)
    # The saved element group or Smart View the rule takes its elements from;
    # a saved rule keeps it in ``metadata.element_group_id``.
    element_group_id: UUID | None = None

    _check_property_filter = field_validator("property_filter")(_validate_property_filter)


class QuantityRulePreviewRequest(BaseModel):
    """Run one unsaved rule against a model, through the apply engine."""

    model_id: UUID
    rule: QuantityRuleDraft


class QuantityRulePreviewMatch(BaseModel):
    """An element the rule selects, with its quantity."""

    element_id: str
    stable_id: str
    element_type: str
    name: str
    raw_quantity: float
    adjusted_quantity: float


class QuantityRulePreviewSkip(BaseModel):
    """An element the rule selects but cannot take a quantity from."""

    element_id: str
    stable_id: str
    element_type: str
    reason: str


class QuantityRulePreviewResult(BaseModel):
    """What applying the rule would select; nothing is written."""

    matches: list[QuantityRulePreviewMatch] = Field(default_factory=list)
    skips: list[QuantityRulePreviewSkip] = Field(default_factory=list)
    # Every match and skip, while the lists above hold the first ones only.
    match_count: int = 0
    skip_count: int = 0
    matched_types: list[str] = Field(default_factory=list)
    total_adjusted: float = 0.0
    scanned: int = 0
    # Where properties the import's 30-per-element cap left out come from:
    # "full" (the converter's sidecar), "rebuilt" (rebuilt from the database
    # rows, so they are gone until a re-import) or "missing" (no sidecar).
    sidecar: str = "full"


# ── BIMModelDiff schemas ─────────────────────────────────────────────────────


class BIMModelDiffResponse(BaseModel):
    """Model diff returned from the API."""

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    old_model_id: UUID
    new_model_id: UUID
    diff_summary: dict[str, Any]
    diff_details: dict[str, Any] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime


# ── BIMElementGroup schemas ──────────────────────────────────────────────────


class BIMElementGroupCreate(BaseModel):
    """Create a new BIM element group (saved selection).

    When ``is_dynamic`` is True (default), ``filter_criteria`` is evaluated
    against ``oe_bim_element`` at create time and the resolved ids are cached
    in ``element_ids`` automatically; callers do not need to send
    ``element_ids``.

    When ``is_dynamic`` is False, the caller is expected to send an explicit
    ``element_ids`` list.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    folder: str | None = Field(default=None, max_length=255)
    model_id: UUID | None = None
    is_dynamic: bool = True
    filter_criteria: dict[str, Any] = Field(default_factory=dict)
    element_ids: list[UUID] = Field(default_factory=list)
    color: str | None = Field(default=None, max_length=20)
    metadata: dict[str, Any] = Field(default_factory=dict)

    _check_filter = field_validator("filter_criteria")(_validate_group_filter_criteria)
    _check_color = field_validator("color")(_validate_group_color)


class BIMElementGroupUpdate(BaseModel):
    """Partial update for a BIM element group.

    Any field can be omitted. If ``filter_criteria`` or ``is_dynamic`` is
    supplied, the service re-resolves the member list and re-caches
    ``element_ids`` + ``element_count``.
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    # Pass "" to move the group out of its folder (back to ungrouped).
    folder: str | None = Field(default=None, max_length=255)
    model_id: UUID | None = None
    is_dynamic: bool | None = None
    filter_criteria: dict[str, Any] | None = None
    element_ids: list[UUID] | None = None
    color: str | None = Field(default=None, max_length=20)
    metadata: dict[str, Any] | None = None

    _check_filter = field_validator("filter_criteria")(_validate_group_filter_criteria)
    _check_color = field_validator("color")(_validate_group_color)


class BIMElementGroupResponse(BaseModel):
    """BIM element group returned from the API.

    ``member_element_ids`` is the resolved list of element UUIDs. For dynamic
    groups this mirrors the freshly-recomputed cache; for static groups it
    mirrors the persisted ``element_ids`` snapshot. Clients should use this
    field for rendering instead of ``element_ids``.
    """

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: UUID
    project_id: UUID
    model_id: UUID | None = None
    name: str
    description: str | None = None
    folder: str | None = None
    is_dynamic: bool
    filter_criteria: dict[str, Any] = Field(default_factory=dict)
    element_ids: list[UUID] = Field(default_factory=list)
    element_count: int = 0
    color: str | None = None
    created_by: UUID | None = None
    metadata: dict[str, Any] = Field(default_factory=dict, validation_alias="metadata_")
    created_at: datetime
    updated_at: datetime
    member_element_ids: list[UUID] = Field(default_factory=list)


# ── Smart Views - canonical-format rule builder (Phase 2.A) ─────────────────


class SmartViewPropertyEntry(BaseModel):
    """One row in the Property Catalog returned to the Smart View builder.

    The catalog is the union of every queryable field exposed by the
    canonical element format, grouped by Identity / Geometry / Quantities
    / Properties and stamped with the source-format badge ("RVT" / "IFC"
    / "DWG" / "DGN" / "PDF").  ``sample_values`` is the alphabetically
    sorted prefix of the distinct values observed in the model - feeds
    enum dropdowns in the UI without an extra fetch.
    """

    model_config = ConfigDict(extra="forbid")

    field: str
    label: str
    group: Literal["identity", "geometry", "quantities", "properties"]
    data_type: Literal["string", "number", "enum", "boolean"]
    source_formats: list[str] = Field(default_factory=list)
    sample_values: list[str] = Field(default_factory=list)
    distinct_count: int = 0
    truncated: bool = False


class SmartViewPropertyCatalogResponse(BaseModel):
    """Property catalog payload returned by ``GET /smart-views/properties``."""

    model_config = ConfigDict(extra="forbid")

    model_id: UUID | None = None
    source_format: str = "other"
    element_count: int = 0
    entries: list[SmartViewPropertyEntry] = Field(default_factory=list)


class SmartViewPreviewRequest(BaseModel):
    """Body of ``POST /smart-views/preview``.

    ``rule_tree`` is the validated rule tree (see ``smart_views.py``);
    callers may also send the legacy ``filter_criteria`` shape and the
    server will up-convert it on the fly.
    """

    model_config = ConfigDict(extra="forbid")

    model_id: UUID | None = None
    project_id: UUID | None = None
    rule_tree: dict[str, Any] | None = None
    filter_criteria: dict[str, Any] | None = None
    sample_limit: int = Field(default=20, ge=0, le=200)


class SmartViewPreviewResponse(BaseModel):
    """Element count + sample id list for a Smart View rule tree."""

    model_config = ConfigDict(extra="forbid")

    matched_count: int = 0
    sample_element_ids: list[UUID] = Field(default_factory=list)
    truncated: bool = False
    normalised_rule_tree: dict[str, Any] = Field(default_factory=dict)


# ── BOQ export (IFC/RVT quantities to a single Excel Bill of Quantities) ──


class BoqExportFilters(BaseModel):
    """Optional element filters for the BOQ export. Each field, when set,
    keeps only elements whose attribute value is in the given list."""

    model_config = ConfigDict(extra="forbid")

    storey: list[str] | None = None
    element_type: list[str] | None = None
    discipline: list[str] | None = None


class BoqExportRequest(BaseModel):
    """Body of ``POST /models/{id}/export/boq.xlsx``.

    Selection precedence (most specific wins): ``element_ids`` (export
    exactly the elements the user has visible / selected in the viewer),
    then ``group_id`` (a saved Smart View / element group), then
    ``filters``, else the whole model. ``group_by`` controls how the
    summary sheet rolls quantities up.
    """

    model_config = ConfigDict(extra="forbid")

    element_ids: list[str] | None = None
    group_id: UUID | None = None
    filters: BoqExportFilters | None = None
    group_by: Literal["element_type", "storey", "discipline", "element_type_storey"] = "element_type"
    title: str | None = Field(default=None, max_length=200)


# ── Model schema introspection (RFC 24 - Quantity Rules editor) ──────────────


class BIMModelSchemaResponse(BaseModel):
    """Distinct types + property keys/values harvested from a BIM model.

    Feeds the quantity-rule editor comboboxes so the user picks real values
    from their actual model instead of typing blindly. Caps at 1000 distinct
    values per property to protect the response payload.
    """

    distinct_types: list[str] = Field(default_factory=list)
    property_keys: dict[str, list[str]] = Field(default_factory=dict)
    property_keys_truncated: dict[str, bool] = Field(default_factory=dict)
    available_quantities: list[str] = Field(
        default_factory=lambda: ["area_m2", "volume_m3", "length_m", "weight_kg", "count"],
    )
    element_count: int = 0
    member_element_ids: list[UUID] = Field(default_factory=list)


# ── BIM Federation schemas (v4.0 / Slice 1) ──────────────────────────────────


FederationDiscipline = Literal[
    "arch",
    "struct",
    "mep",
    "landscape",
    "civil",
    "other",
]


class FederationOriginOffset(BaseModel):
    """Shared origin offset applied to every federation member at render time."""

    model_config = ConfigDict(extra="forbid")

    x: float = 0.0
    y: float = 0.0
    z: float = 0.0


class FederationCreate(BaseModel):
    """Create a new BIM federation under a project."""

    model_config = ConfigDict(str_strip_whitespace=True)

    project_id: UUID
    name: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    origin_offset: FederationOriginOffset = Field(default_factory=FederationOriginOffset)
    shared_units: str = Field(default="m", min_length=1, max_length=20)


class FederationUpdate(BaseModel):
    """Partial update for a federation header (metadata only)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    origin_offset: FederationOriginOffset | None = None
    shared_units: str | None = Field(default=None, min_length=1, max_length=20)

    @field_validator("name", "shared_units", "origin_offset")
    @classmethod
    def _not_explicit_null(cls, v: object) -> object:
        # Omit the key to leave a column unchanged; an explicit null would
        # write NULL into a NOT NULL column and surface as a 500.
        if v is None:
            raise ValueError("must not be null")
        return v


class FederationModelAdd(BaseModel):
    """Add an existing BIM model to a federation."""

    model_config = ConfigDict(str_strip_whitespace=True)

    bim_model_id: UUID
    discipline: FederationDiscipline = "other"
    color_hint: str | None = Field(default=None, max_length=20)
    visible: bool = True
    z_order: int = 0
    opacity: float = Field(default=1.0, ge=0.05, le=1.0)
    pin_mode: Literal["pinned", "latest"] = "pinned"


class FederationModelResponse(BaseModel):
    """A single member-model link inside a federation."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    federation_id: UUID
    bim_model_id: UUID
    discipline: str
    color_hint: str | None = None
    visible: bool
    z_order: int
    opacity: float = 1.0
    pin_mode: str = "pinned"
    cde_container_id: UUID | None = None
    cde_revision_id: UUID | None = None
    cde_revision_code: str | None = None
    update_notice: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class FederationResponse(BaseModel):
    """Federation header (no members) returned from list / create endpoints."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    name: str
    description: str | None = None
    origin_offset: dict[str, Any] = Field(default_factory=dict)
    shared_units: str
    member_count: int = 0
    version_number: int = 0
    created_at: datetime
    updated_at: datetime


class FederationFullResponse(FederationResponse):
    """Federation header *plus* its members, ordered by z_order ascending."""

    members: list[FederationModelResponse] = Field(default_factory=list)


class FederationListResponse(BaseModel):
    """Paginated federation list."""

    items: list[FederationResponse] = Field(default_factory=list)
    total: int = 0


# ── Federation Type Tree (v4.0 / Slice 2) ─────────────────────────────────
#
# Counter-intuitive design note
# -----------------------------
# Most BIM viewers nest the federation tree as
# ``Federation › Model › Storey › Element``. some coordination tools invert it to
# ``Federation › IfcClass › [all instances across all models]``. The flat-
# by-class layout is what makes "color all mechanical ducts red across 12
# models" a single click instead of a 12-step traversal. The endpoint and
# schemas below model the flat-by-class shape; the per-model split is
# kept as a drill-down (``member_breakdown``) so the user can still see
# how a given class is distributed across the federation members.


class FederationTypeTreeMember(BaseModel):
    """Per-member breakdown for one IfcClass inside the federation.

    Surfaces in the type-tree drill-down: "IfcWall has 1 234 instances
    across 3 members - 600 in ARCH, 500 in STRUCT, 134 in MEP".
    """

    model_config = ConfigDict(from_attributes=True)

    model_id: UUID
    model_name: str
    discipline: str
    element_count: int


class FederationTypeTreeClass(BaseModel):
    """A single IfcClass row in the federation-flat type tree."""

    model_config = ConfigDict(from_attributes=True)

    ifc_class: str
    display_name: str
    element_count: int
    member_breakdown: list[FederationTypeTreeMember] = Field(default_factory=list)
    sample_properties: list[str] = Field(default_factory=list)


class FederationTypeTreeResponse(BaseModel):
    """Aggregated, federation-flat type tree response.

    Empty (``total_elements=0``, ``classes=[]``) but valid when the
    federation has no members or none of the members have ingested
    elements yet - the page renders an explicit empty state instead of
    blowing up.
    """

    model_config = ConfigDict(from_attributes=True)

    federation_id: UUID
    total_elements: int = 0
    classes: list[FederationTypeTreeClass] = Field(default_factory=list)


# ── Federation Health (v7.x) ───────────────────────────────────────────────
#
# A federation is only as trustworthy as its weakest member. The health
# report walks every member link, resolves the underlying BIM model, and
# classifies each one so the coordinator sees at a glance which models are
# ready to compose, which are still processing, which failed conversion,
# which are stale relative to the rest of the set, and which point at a
# model row that no longer exists (a dangling link). The report is a pure
# read-only computation - it persists nothing.

FederationMemberHealthState = Literal[
    "ready",
    "processing",
    "failed",
    "stale",
    "missing",
    "empty",
]


class FederationMemberHealth(BaseModel):
    """Health classification for one federation member."""

    model_config = ConfigDict(from_attributes=True)

    member_id: UUID
    bim_model_id: UUID
    model_name: str
    discipline: str
    state: FederationMemberHealthState
    # Raw ``BIMModel.status`` (``ready`` / ``processing`` / ``failed`` /
    # ``None`` when the model row is gone).
    model_status: str | None = None
    element_count: int = 0
    # ISO-8601 string of the model's last update, or ``None`` when missing.
    last_updated: datetime | None = None
    # Days between this member's last update and the freshest member in the
    # federation. ``None`` when not computable (missing model / single member).
    staleness_days: int | None = None
    # Human-free, machine-readable reason codes for any warning. The FE
    # translates each code; we never emit prose here.
    warnings: list[str] = Field(default_factory=list)


class FederationHealthResponse(BaseModel):
    """Aggregated health report for a whole federation.

    ``score`` is a 0..1 readiness ratio (ready members / total members),
    rounded to two decimals. An empty federation scores ``0.0`` with an
    explicit ``no_members`` reason so the UI never divides by zero.
    """

    model_config = ConfigDict(from_attributes=True)

    federation_id: UUID
    member_count: int = 0
    ready_count: int = 0
    processing_count: int = 0
    failed_count: int = 0
    stale_count: int = 0
    missing_count: int = 0
    empty_count: int = 0
    total_elements: int = 0
    # Worst single state across all members, surfaced as the federation's
    # headline status (``ready`` only when every member is ready).
    overall_state: FederationMemberHealthState | Literal["no_members"] = "no_members"
    score: float = 0.0
    # Number of days the freshest and stalest members differ by; ``0`` for
    # uniform sets, ``None`` when fewer than two datable members exist.
    spread_days: int | None = None
    members: list[FederationMemberHealth] = Field(default_factory=list)


# ── Federation Snapshot & Diff (v7.x) ──────────────────────────────────────
#
# A snapshot is a portable, point-in-time fingerprint of a federation's
# composition (which models, which disciplines, how many elements each).
# It is deliberately storage-free: the FE downloads the JSON and can later
# upload an older one to diff against the current live state. This gives
# "what changed since the last coordination round" without a new table.


class FederationSnapshotMember(BaseModel):
    """One member's fingerprint inside a snapshot."""

    model_config = ConfigDict(from_attributes=True)

    bim_model_id: UUID
    model_name: str
    discipline: str
    element_count: int = 0
    version: str | None = None


class FederationSnapshot(BaseModel):
    """Portable composition fingerprint of a federation at a point in time."""

    model_config = ConfigDict(str_strip_whitespace=True)

    schema_version: Literal["1"] = "1"
    federation_id: UUID
    name: str
    captured_at: datetime
    member_count: int = 0
    total_elements: int = 0
    members: list[FederationSnapshotMember] = Field(default_factory=list)


class FederationSnapshotMemberDelta(BaseModel):
    """How a single member changed between two snapshots."""

    bim_model_id: UUID
    model_name: str
    discipline: str
    # Element-count change (new - old); ``0`` for members present in both
    # with no drift. Positive = grew, negative = shrank.
    element_count_delta: int = 0
    old_element_count: int = 0
    new_element_count: int = 0


class FederationDiffResponse(BaseModel):
    """Structured diff between two federation snapshots.

    The "old" snapshot is supplied by the caller (an exported file); the
    "new" snapshot is captured live at request time. Members are bucketed
    into added / removed / changed / unchanged so the UI can render a
    classic three-way diff.
    """

    federation_id: UUID
    old_captured_at: datetime
    new_captured_at: datetime
    added: list[FederationSnapshotMember] = Field(default_factory=list)
    removed: list[FederationSnapshotMember] = Field(default_factory=list)
    changed: list[FederationSnapshotMemberDelta] = Field(default_factory=list)
    unchanged: list[FederationSnapshotMember] = Field(default_factory=list)
    # Net element-count drift across the whole federation.
    total_element_drift: int = 0


class BIMDataframeValueCount(BaseModel):
    value: str
    count: int


class BIMDataframeValuePage(BaseModel):
    items: list[BIMDataframeValueCount]
    total: int
    offset: int
    limit: int


class QuantityRuleOfferBOQ(BaseModel):
    """One bill whose positions an earlier model version priced through rules."""

    boq_id: UUID
    boq_name: str
    rule_count: int
    position_count: int


class QuantityRuleOffer(BaseModel):
    """Rules that can be re-applied to a new model version, reviewed per BOQ first."""

    model_id: UUID
    parent_model_id: UUID | None = None
    rule_count: int
    boqs: list[QuantityRuleOfferBOQ] = Field(default_factory=list)
