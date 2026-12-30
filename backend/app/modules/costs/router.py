# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Cost database API routes.

Endpoints:
    GET  /autocomplete    -- Fast text autocomplete for cost items (public)
    POST /                -- Create a cost item (auth required)
    GET  /                -- Search cost items (public, query params)
    GET  /{item_id}       -- Get cost item by ID
    PATCH /{item_id}      -- Update cost item (auth required)
    DELETE /{item_id}     -- Delete cost item (auth required)
    POST /bulk            -- Bulk import cost items (auth required)
    POST /import/file     -- Import cost items from Excel/CSV file (auth required)
    POST /load-cwicr/{db_id} -- Load CWICR regional database (auth required)
    POST /suggest-for-element          -- Rank cost items for a BIM element body
    POST /suggest-for-element/{id}     -- Same, loading the element by its UUID
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import math as _math
import re as _re
import urllib.parse
import uuid
import zipfile
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import cost_scope
from app.core.active_markets import ActiveMarkets
from app.core.document_locale import resolve_document_locale
from app.core.file_signature import (
    SIGNATURE_BYTES_REQUIRED,
    FileSignatureMismatch,
)
from app.core.file_signature import (
    detect as detect_signature,
)
from app.core.file_signature import (
    require as require_signature,
)
from app.core.home_state import LEGACY_HOME_ROOT, home_state_dir_or_legacy
from app.dependencies import (
    CurrentUserId,
    CurrentUserPayload,
    OptionalUserPayload,
    RequirePermission,
    RequirePermissionOrApiKeyPayload,
    RequireRole,
    SessionDep,
    accessible_project_ids,
    verify_project_access,
)
from app.modules.costs import base_registry, base_state
from app.modules.costs.cwicr_variants import (
    CWICR_DATA_REV,
    FACT_COLUMNS,
    OPERATOR_CODE_RE,
    build_component_variant_catalogs,
    build_position_variants,
    position_facts,
    resource_attributes,
    stamp_resource_attributes,
)
from app.modules.costs.from_position import CostItemFromPositionRequest, CostItemRefreshRequest
from app.modules.costs.intelligence import (
    CostCertaintyService,
    CostUsageRecorder,
    RegionalIndexService,
    applied_rate_stats,
)
from app.modules.costs.matcher import (
    MatchResult,
    match_cwicr_for_position,
    match_cwicr_items,
)
from app.modules.costs.models import CostItem
from app.modules.costs.pricelist_router import router as pricelist_router
from app.modules.costs.region_currency import REGION_CURRENCY
from app.modules.costs.repository import synonym_text_predicate  # noqa: F401
from app.modules.costs.resource_pricing import ResourcePriceService
from app.modules.costs.resource_type import parse_resource_type
from app.modules.costs.schemas import (
    BenchmarkRequest,
    BenchmarkResponse,
    CategoryTreeNode,
    CertaintyBadge,
    CostAutocompleteItem,
    CostCatalogCreate,
    CostCatalogResponse,
    CostCatalogUpdate,
    CostItemCreate,
    CostItemResponse,
    CostItemUpdate,
    CostSearchQuery,
    CostSuggestion,
    CwicrMatchFromPositionRequest,
    CwicrMatchRequest,
    MassApplyPreviewResponse,
    MatchIndexRequest,
    RecordUsageRequest,
    RegionalAdjustResponse,
    RegionalIndexResponse,
    RepriceResponse,
    ResourceChangeRequest,
    ResourceImpactResponse,
    ResourcePriceBulkRequest,
    ResourcePriceListResponse,
    ResourcePriceRow,
    ResourcePriceSetRequest,
    ResourcePriceStats,
    ResourceSeedResponse,
    SuggestCostsForElementRequest,
)
from app.modules.costs.service import CostBenchmarkService, CostCatalogService, CostItemService
from app.modules.costs.translations import localize_cost_row

# Round-7 upload safety: cap incoming bulk imports at 100 MB so a renamed
# binary can't waste arbitrary memory on the parse path before the
# magic-byte gate has a chance to reject it. A real-world CWICR
# CSV/Excel of 55K rows is ~8 MB; 100 MB leaves comfortable headroom for
# annotated columns without exposing the parser to multi-GB blobs.
_MAX_COST_UPLOAD_BYTES = 100 * 1024 * 1024

# Zip-bomb guard for OOXML (.xlsx) uploads: openpyxl inflates archive
# entries in memory, so a tiny upload that decompresses to gigabytes
# would bypass the on-the-wire size cap above. Reject archives whose
# declared UNCOMPRESSED payload or entry count is absurd for a workbook.
_MAX_COST_ZIP_UNCOMPRESSED_BYTES = 500 * 1024 * 1024
_MAX_COST_ZIP_ENTRIES = 10_000

# Magic-byte allow-list for the /import/file/ endpoint. ZIP covers OOXML
# (xlsx); OLE covers legacy .xls; pure CSV has no magic so we accept the
# ``None`` signature only when the body decodes as text and contains a
# common delimiter (handled inline in the route).
_ALLOWED_COST_IMPORT_SIGNATURES: frozenset[str] = frozenset({"zip", "ole"})

router = APIRouter(tags=["costs"])

# Read routes of the cost base also accept an X-API-Key whose owner may read costs.
CostReaderPayload = Annotated[dict[str, Any], Depends(RequirePermissionOrApiKeyPayload("costs.read"))]
CostReaderPayloadOptional = Annotated[
    dict[str, Any] | None, Depends(RequirePermissionOrApiKeyPayload("costs.read", optional=True))
]
router.include_router(pricelist_router)  # the loader mounts this router only
logger = logging.getLogger(__name__)


from app.core.sql_json import json_path_text


class CertaintyBatchRequest(BaseModel):
    """Request body for ``POST /v1/costs/certainty/batch``.

    Carries the cost-item ids visible on one list page so the certainty
    badges can be resolved in a single round-trip instead of one HTTP
    request per row (an N+1 the list view fired on every page). Bounded
    to 200 ids - comfortably above the 10-row default page size while
    still capping the ``IN()`` fan-out.
    """

    ids: list[uuid.UUID] = Field(
        ...,
        min_length=1,
        max_length=200,
        description="Cost-item ids to grade (deduplicated server-side; unknown ids dropped).",
    )


class UsageCountsRequest(BaseModel):
    """Request body for ``POST /v1/costs/usage-counts/``.

    Carries the cost-item ids visible on one list page so the "used in N
    estimates" indicator resolves in a single grouped query instead of one
    request per row. Bounded to 200 ids, mirroring the certainty batch.
    """

    ids: list[uuid.UUID] = Field(
        ...,
        min_length=1,
        max_length=200,
        description="Cost-item ids to count usage for (deduplicated server-side).",
    )


# ── Region → currency map ─────────────────────────────────────────────────
#
# CWICR catalogues are imported per-region, but the parquet files don't
# carry an explicit currency column - every rate is denominated in the
# region's local currency. We resolve the right ISO 4217 code at ingestion
# time (so rates persist with their true currency) AND lazily on read for
# legacy rows that landed with ``currency = ''`` before this map existed.
#
# The table lives in :mod:`app.modules.costs.region_currency` and is built
# from the base registry the importer itself reads, so every base that can
# be loaded can be priced. See that module for why: a currency table that
# covered fewer regions than the loader accepted is what let one import
# write 55 718 rows with no currency on them.
_REGION_CURRENCY: dict[str, str] = REGION_CURRENCY


# CWICR region tags follow the convention ``<2-letter country>_<UPPERCASE city>``
# (a few legacy tags use a 3-letter prefix like ``USA_``). Anything that doesn't
# match this shape is almost certainly junk / a typo and should not be silently
# resolved to "EUR" - we log a warning so operations can spot the bad row.
_REGION_FORMAT_RE = _re.compile(r"^[A-Z]{2,3}_[A-Z0-9]+$")


def _is_valid_region_format(region: str) -> bool:
    """Return True when ``region`` looks like a canonical CWICR region tag."""
    return bool(_REGION_FORMAT_RE.match(region))


def _resolve_currency(
    currency: str | None,
    region: str | None,
    *,
    warnings: list[str] | None = None,
) -> str:
    """Return the catalogue currency, deriving it from region when empty.

    The CWICR import historically stored ``currency = ''`` because the source
    parquet doesn't carry the field - every rate is in the region's local
    currency. This helper plugs that hole without forcing a re-import.

    Resolution order:
        1. Non-empty incoming ``currency`` (caller-supplied wins).
        2. ``_REGION_CURRENCY[region]`` when the region matches a known key
           (derived from the v3 catalogue registry, so every shipped region
           resolves to its true ISO code).
        3. ``""`` (unset) when the region is unknown or malformed.

    A genuinely unknown region returns an EMPTY string rather than a wrong
    "EUR" - mislabeling a Kenyan/Thai/Korean rate as EUR silently corrupts
    every downstream cross-currency conversion, whereas an empty currency is
    honestly "unknown" and is rendered as such (and skipped by FX maths).
    When the region can't be resolved a structured warning is emitted via
    ``logger.warning`` and - if a ``warnings`` list is supplied by the caller
    - a short human-readable message is appended so the route handler can
    surface it to the API response (frontend renders as a non-blocking toast).
    """
    if isinstance(currency, str):
        cleaned = currency.strip().upper()
        if cleaned:
            return cleaned
    if isinstance(region, str):
        normalized = region.strip().upper()
        if normalized:
            if not _is_valid_region_format(normalized):
                msg = (
                    f"Cost row uses non-canonical region tag {normalized!r} "
                    f"(expected ``XX_CITY``); currency left unset."
                )
                logger.warning(msg)
                if warnings is not None and msg not in warnings:
                    warnings.append(msg)
            else:
                mapped = _REGION_CURRENCY.get(normalized)
                if mapped:
                    return mapped
                msg = (
                    f"Unknown region {normalized!r} - no entry in _REGION_CURRENCY "
                    f"(add it to the CWICR catalogue registry); currency left unset."
                )
                logger.warning(msg)
                if warnings is not None and msg not in warnings:
                    warnings.append(msg)
    return ""


def _get_service(session: SessionDep) -> CostItemService:
    return CostItemService(session)


def _get_catalog_service(session: SessionDep) -> CostCatalogService:
    return CostCatalogService(session)


def _get_resource_price_service(session: SessionDep) -> ResourcePriceService:
    return ResourcePriceService(session)


def _parse_user_uuid(user_id: str | None) -> uuid.UUID | None:
    """Best-effort UUID parse of the auth user id (None for non-UUID ids)."""
    if not user_id:
        return None
    try:
        return uuid.UUID(str(user_id))
    except (ValueError, AttributeError, TypeError):
        return None


# ── Autocomplete metadata helpers (Phase F v2.7.0) ────────────────────────


# ``other_cost`` is the catch-all a reprice stamps for component types that are
# none of the three named buckets, a subcontractor line being the common one.
# Without it the breakdown would be short of the rate it explains.
_BREAKDOWN_KEYS: tuple[str, ...] = ("labor_cost", "material_cost", "equipment_cost", "other_cost")


def _extract_cost_breakdown(metadata: dict[str, Any] | None) -> dict[str, float] | None:
    """Pull labor / material / equipment numbers out of CWICR metadata.

    The CWICR ingest stamps these as ``round(value, 2)`` only when the
    source row carries a non-zero figure - so an absent key really means
    "no data" (not "zero"). Returns ``None`` when none of the three keys
    are present so the tooltip can hide the breakdown section gracefully.
    """
    if not isinstance(metadata, dict) or not metadata:
        return None
    out: dict[str, float] = {}
    for key in _BREAKDOWN_KEYS:
        v = metadata.get(key)
        if isinstance(v, (int, float)) and v >= 0:
            out[key] = float(v)
    return out or None


def _slim_autocomplete_metadata(metadata: dict[str, Any] | None) -> dict[str, Any] | None:
    """Project metadata to a tooltip-sized payload.

    Keeps:
      * ``variant_stats`` - rendered as the "N variants" hint.
      * ``variant_count`` - derived count when ``variants`` is present.
      * ``labor_hours`` / ``workers_per_unit`` - small auxiliary numbers.
      * ``scope_of_work`` - ordered list of work steps (truncated to 8
        entries to keep the payload bounded). Surfaced in the BOQ grid
        as an inline (i) hint next to the description.

    Strips the heavy ``variants`` array - full variant data is fetched
    lazily via ``GET /v1/costs/{id}/`` when the user actually applies
    the suggestion. The slim payload is bounded to roughly < 200 B per
    item so the autocomplete response stays snappy on slow links.
    """
    if not isinstance(metadata, dict) or not metadata:
        return None
    out: dict[str, Any] = {}
    stats = metadata.get("variant_stats")
    if isinstance(stats, dict) and stats:
        out["variant_stats"] = stats
    variants = metadata.get("variants")
    if isinstance(variants, list) and variants:
        out["variant_count"] = len(variants)
    for k in ("labor_hours", "workers_per_unit"):
        v = metadata.get(k)
        if isinstance(v, (int, float)) and v > 0:
            out[k] = float(v)
    sow = metadata.get("scope_of_work")
    if isinstance(sow, list) and sow:
        # Cap at 8 steps to keep the autocomplete payload small. The
        # full list (often 10–20 steps for complex CWICR rates) is
        # available via ``GET /v1/costs/{id}/`` when needed.
        out["scope_of_work"] = [str(s)[:300] for s in sow[:8] if str(s).strip()]
    return out or None


# ── Locale resolution ─────────────────────────────────────────────────────


def _resolve_cost_locale(
    locale_param: str | None,
    accept_language: str | None,
) -> str:
    """Pick the best CWICR translation locale for an HTTP request.

    The rule is the shared one in :func:`app.core.document_locale.
    resolve_document_locale`: explicit ``?locale=`` first, then the first
    ``Accept-Language`` tag whose primary subtag the catalogue holds, then the
    catalogue default. What is local to costs is the catalogue, not the rule.

    That distinction is the whole reason this function still exists. The CWICR
    translations module carries its own SUPPORTED_LOCALES, sixteen entries,
    independently of ``app.core.i18n`` - the sets overlap but CWICR adds ``ro``,
    ``bg``, ``hr``, ``id``, ``th`` and ``vi`` that the UI strings do not ship,
    so resolving cost data against the UI's set would silently lose a
    translation we hold. Passing the catalogue in keeps that decoupling while
    leaving one implementation of the resolution itself.

    This body used to be a line-for-line copy of the shared resolver, written
    before it existed and never folded in. The two were verified to agree on
    all 340 combinations of a deliberately awkward input matrix before the copy
    was removed, so this is the same behaviour and not merely the same
    intention.
    """
    from app.modules.costs.translations import SUPPORTED_LOCALES as COST_LOCALES

    return resolve_document_locale(locale_param, accept_language, COST_LOCALES, "en")


def _localize_response_payload(
    item_response: CostItemResponse,
    locale: str,
) -> dict[str, Any]:
    """Convert a CostItemResponse to a dict with localized mirror fields.

    Pydantic responses are immutable for safety, so we serialize → mutate →
    return a dict.

    Note on the ``metadata_`` key: ``CostItemResponse`` defines its
    metadata field with ``alias="metadata_"`` (SQLAlchemy reserves
    ``metadata`` for its DeclarativeBase namespace).  ``model_dump(
    by_alias=True)`` therefore emits the alias, and frontend clients
    already key off ``metadata_`` (see ``api.ts``
    ``CostItemMetadata``) - keep that contract intact.
    """
    payload = item_response.model_dump(by_alias=True, mode="json")
    cls = payload.get("classification") or {}
    # Schema uses alias="metadata_" → that's the dumped key here.
    md = payload.get("metadata_") or {}
    comps = payload.get("components") or []
    localize_cost_row(
        classification=cls,
        metadata=md,
        components=comps,
        locale=locale,
    )
    payload["classification"] = cls
    payload["metadata_"] = md
    payload["components"] = comps
    return payload


# ── Autocomplete ──────────────────────────────────────────────────────────


@router.get("/autocomplete/", response_model=list[CostAutocompleteItem])
async def autocomplete_cost_items(
    user: CostReaderPayload = None,  # type: ignore[assignment]
    service: CostItemService = Depends(_get_service),
    q: str = Query(
        ...,
        min_length=2,
        max_length=200,
        description=(
            "Search text (min 2 chars). A single word is expanded with "
            "multilingual construction synonyms, so 'rebar' also finds "
            "'reinforcement' / 'Bewehrung' / 'armatura' and 'beton' finds "
            "'concrete'; the word you type still matches as a substring."
        ),
    ),
    region: str | None = Query(default=None, description="Filter by region (e.g. DE_BERLIN)"),
    limit: int = Query(default=20, ge=1, le=200, description="Max results to return"),
    semantic: bool = Query(default=False, description="Use vector semantic search if available"),
    locale: str | None = Query(
        default=None,
        max_length=10,
        description="Localize CWICR-frozen-German fields (see search endpoint).",
    ),
    accept_language: str | None = Header(default=None, alias="accept-language"),
) -> list[CostAutocompleteItem]:
    """Fast autocomplete for cost items. Uses vector semantic search when available.

    When ``semantic=true`` and a vector index exists, uses AI embeddings
    to find semantically similar items (e.g. "concrete wall" finds
    "reinforced partition C30/37"). Falls back to a multilingual synonym
    text search otherwise, so "rebar" also finds "reinforcement" /
    "Bewehrung" / "armatura" without any vector index installed.

    The response carries a slim ``cost_breakdown`` (labor / material /
    equipment) and a thinned ``metadata_`` block so the BOQ description
    cell can render a rich hover tooltip (Phase F, v2.7.0) without a
    second round-trip. The variant array itself is intentionally omitted
    to keep the per-item delta well under 200 B - callers that need the
    full variant catalog should hit ``GET /v1/costs/{id}/`` on hover.
    """
    resolved_locale = _resolve_cost_locale(locale, accept_language)
    # Try vector search first if requested
    if semantic:
        try:
            from app.core.vector import encode_texts, vector_search, vector_status

            status = vector_status()
            if status.get("connected") and status.get("cost_collection"):
                query_vec = encode_texts([q])[0]
                results = vector_search(query_vec, region=region, limit=limit)
                results = await cost_scope.visible_hits(service.session, results)
                if results:
                    # Vector results may not have components - look them up from DB
                    codes = [r.get("code", "") for r in results]
                    components_map: dict[str, list[dict[str, Any]]] = {}
                    metadata_map: dict[str, dict[str, Any]] = {}
                    id_map: dict[str, str] = {}
                    try:
                        items_from_db = await service.get_by_codes(codes)
                        for db_item in items_from_db:
                            components_map[db_item.code] = db_item.components or []
                            metadata_map[db_item.code] = db_item.metadata_ or {}
                            id_map[db_item.code] = str(db_item.id)
                    except Exception:
                        logger.debug("Cost search: component lookup failed", exc_info=True)

                    out: list[CostAutocompleteItem] = []
                    for r in results:
                        cls = dict(r.get("classification") or {})
                        comps = list(components_map.get(r.get("code", ""), []))
                        md_full = metadata_map.get(r.get("code", ""), {})
                        # Mutates cls/comps in place to add *_localized keys.
                        localize_cost_row(
                            classification=cls,
                            metadata=None,
                            components=comps,
                            locale=resolved_locale,
                        )
                        breakdown = _extract_cost_breakdown(md_full)
                        slim_md = _slim_autocomplete_metadata(md_full)
                        out.append(
                            CostAutocompleteItem(
                                id=id_map.get(r.get("code", "")),
                                code=r.get("code", ""),
                                description=r.get("description", ""),
                                unit=r.get("unit", ""),
                                rate=float(r.get("rate", 0)),
                                currency=_resolve_currency(r.get("currency"), r.get("region")),
                                region=r.get("region"),
                                classification=cls,
                                components=comps,
                                cost_breakdown=breakdown,
                                metadata_=slim_md,
                            )
                        )
                    return out
        except Exception:
            logger.debug("Cost search: vector search failed, falling back to text", exc_info=True)

    # Standard text search - the "items WITH components first" priority
    # is pushed into SQL so we fetch exactly ``limit`` rows here (was
    # ``limit*3`` + Python sort). On a 110k-row catalogue this cut the
    # per-keystroke cost from ~80 ms (24-row fetch + 24-row Python sort)
    # to ~8 ms (single SQL roundtrip, no post-processing sort).
    items = await service.search_for_autocomplete(q=q, region=region, limit=limit)

    import json as _json

    def _parse_components(raw: object) -> list[dict[str, Any]]:
        if isinstance(raw, str):
            try:
                parsed = _json.loads(raw)
                return parsed if isinstance(parsed, list) else []
            except Exception:
                return []
        return raw if isinstance(raw, list) else []

    out: list[CostAutocompleteItem] = []
    for item in items:
        cls = dict(item.classification or {})
        comps = _parse_components(item.components)
        localize_cost_row(
            classification=cls,
            metadata=None,
            components=comps,
            locale=resolved_locale,
        )
        md_full = item.metadata_ or {}
        breakdown = _extract_cost_breakdown(md_full)
        slim_md = _slim_autocomplete_metadata(md_full)
        out.append(
            CostAutocompleteItem(
                id=str(item.id),
                code=item.code,
                description=item.description,
                unit=item.unit,
                rate=float(item.rate),
                currency=_resolve_currency(
                    getattr(item, "currency", None),
                    getattr(item, "region", None),
                ),
                region=getattr(item, "region", None),
                classification=cls,
                components=comps,
                cost_breakdown=breakdown,
                metadata_=slim_md,
            )
        )
    return out


# ── Create ────────────────────────────────────────────────────────────────


@router.post(
    "/",
    response_model=CostItemResponse,
    status_code=201,
    dependencies=[Depends(RequirePermission("costs.create"))],
)
async def create_cost_item(
    data: CostItemCreate,
    user: CurrentUserPayload,
    service: CostItemService = Depends(_get_service),
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
) -> CostItemResponse:
    """Create a new cost item.

    When ``catalog_id`` is set, the caller must own that catalog (or be an
    admin) - this is the write-side half of the ownership gate already
    enforced on update/delete (``_enforce_item_catalog_ownership``), closing
    the gap where any caller holding ``costs.create`` could otherwise add a
    position into another user's private catalog by guessing its UUID. A
    non-owner gets a 404 (existence not leaked), matching
    ``get_owned_catalog``. Items with no ``catalog_id`` keep going into the
    shared global catalogue as before.
    """
    if data.catalog_id is not None:
        owner_id = _parse_user_uuid((user or {}).get("sub"))
        is_admin = (user or {}).get("role") == "admin"
        await catalog_service.get_owned_catalog(data.catalog_id, owner_id=owner_id, is_admin=is_admin)
    item = await service.create_cost_item(data)
    return CostItemResponse.model_validate(item)


# ── From a BOQ position ───────────────────────────────────────────────────


async def _position_for_cost_item(
    position_id: uuid.UUID,
    user_id: str,
    payload: dict[str, Any] | None,
    session: AsyncSession,
) -> tuple[Any, str]:
    """Load a position the caller may read, and its project currency (empty when unknown)."""
    from sqlalchemy import select

    from app.modules.boq.models import BOQ, Position
    from app.modules.boq.router import _verify_boq_owner
    from app.modules.projects.models import Project

    position = await session.get(Position, position_id)
    if position is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Position not found")
    await _verify_boq_owner(session, position.boq_id, user_id, payload)
    boq = await session.get(BOQ, position.boq_id)
    if boq is not None:
        await verify_project_access(boq.project_id, str(user_id), session)
    currency = (
        await session.execute(
            select(Project.currency).join(BOQ, BOQ.project_id == Project.id).where(BOQ.id == position.boq_id)
        )
    ).scalar_one_or_none()
    return position, str(currency or "").strip()[:3].upper()


def _fields_or_422(position: Any, currency: str) -> dict[str, Any]:
    from app.modules.costs.from_position import PositionNotSavableError, cost_item_fields_from_position

    try:
        fields = cost_item_fields_from_position(
            position_id=position.id,
            description=position.description,
            unit=position.unit,
            unit_rate=position.unit_rate,
            metadata=position.metadata_,
        )
    except PositionNotSavableError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    if not fields["currency"]:
        fields["currency"] = currency
    return fields


@router.post(
    "/from-boq-position/{position_id}/",
    response_model=CostItemResponse,
    status_code=201,
    summary="Save a BOQ position as a cost item",
    dependencies=[Depends(RequirePermission("costs.create"))],
)
async def create_cost_item_from_boq_position(
    position_id: uuid.UUID,
    user_id: CurrentUserId,
    user: CurrentUserPayload,
    session: SessionDep,
    data: CostItemFromPositionRequest | None = None,
    service: CostItemService = Depends(_get_service),
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
) -> CostItemResponse:
    """Create a cost item from a priced position: description, unit, rate and resource components.

    The code defaults to one derived from the position id, so saving the same
    position twice answers 409 instead of creating a second item. A section
    (no unit) is refused with 422.
    """
    from app.modules.costs.from_position import default_code, resolve_region

    data = data or CostItemFromPositionRequest()
    position, currency = await _position_for_cost_item(position_id, user_id, user, session)
    fields = _fields_or_422(position, currency)
    if data.catalog_id is not None:
        await catalog_service.get_owned_catalog(
            data.catalog_id,
            owner_id=_parse_user_uuid((user or {}).get("sub")),
            is_admin=(user or {}).get("role") == "admin",
        )
    create = CostItemCreate(
        code=data.code or default_code(position.id),
        region=resolve_region(data.region, position.metadata_),
        source="custom",
        catalog_id=data.catalog_id,
        **fields,
    )
    item = await service.create_cost_item(create)
    return CostItemResponse.model_validate(item)


@router.put(
    "/from-boq-position/{cost_item_id}/",
    response_model=CostItemResponse,
    summary="Refresh a cost item from a BOQ position",
    dependencies=[Depends(RequirePermission("costs.update"))],
)
async def update_cost_item_from_boq_position(
    cost_item_id: uuid.UUID,
    data: CostItemRefreshRequest,
    user_id: CurrentUserId,
    user: CurrentUserPayload,
    session: SessionDep,
    service: CostItemService = Depends(_get_service),
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
) -> CostItemResponse:
    """Overwrite description, unit, rate and components of a cost item with the position's current values.

    The code and region stay. The same catalog ownership gate as a plain
    update applies.
    """
    existing = await service.get_cost_item(cost_item_id)
    await _enforce_item_catalog_ownership(existing, user, catalog_service)
    position, currency = await _position_for_cost_item(data.position_id, user_id, user, session)
    fields = _fields_or_422(position, currency)
    item = await service.update_cost_item(cost_item_id, CostItemUpdate(**fields))
    return CostItemResponse.model_validate(item)


# ── Search / List ─────────────────────────────────────────────────────────

# The ``metadata_`` keys a slim (``lite=true``) list row keeps: the small ones
# the list views render or copy onto a new BOQ position. It drops ``variants``
# (a CWICR row's alternate price catalogue, kilobytes per row) and any other
# large array; a caller that needs them reads ``GET /v1/costs/{id}``.
from app.modules.costs.list_projection import LITE_METADATA_KEYS as _LITE_METADATA_KEYS


def _slim_list_row(payload: dict[str, Any]) -> dict[str, Any]:
    """Trim one serialised list row to its ``lite`` shape, in place.

    A CWICR row is mostly its component breakdown (with a variant catalogue on
    every abstract-resource component) and ``metadata_.variants``. A list
    renders neither, so the slim row empties ``components``, keeps their count
    in ``components_count`` for the "has breakdown" badge, and keeps only the
    ``_LITE_METADATA_KEYS`` of ``metadata_``. Every other field is unchanged,
    so a slim row is the full row minus its bulk.
    """
    comps = payload.get("components") or []
    payload["components_count"] = len(comps)
    payload["components"] = []
    md = payload.get("metadata_") or {}
    if isinstance(md, dict):
        payload["metadata_"] = {k: md[k] for k in _LITE_METADATA_KEYS if k in md}
    return payload


@router.get("/")
async def search_cost_items(
    user: CostReaderPayload = None,  # type: ignore[assignment]
    service: CostItemService = Depends(_get_service),
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
    q: str | None = Query(
        default=None,
        description=(
            "Free-text search against code OR description. Routed through the "
            "multilingual construction-vocabulary matcher, so a single-word "
            "query like 'rebar' also finds 'reinforcement' / 'Bewehrung' / "
            "'armatura' and 'beton' finds 'concrete'; the word you type still "
            "matches as an (accent- and case-insensitive) substring. Canonical "
            "param: ``search`` and ``query`` are silently aliased to ``q`` at "
            "this boundary. The vector layer is a best-effort re-rank on top, "
            "never the only source of recall."
        ),
    ),
    search: str | None = Query(
        default=None,
        description="Alias of ``q``. Silently merged when both are passed.",
    ),
    query_param: str | None = Query(
        default=None,
        alias="query",
        description="Alias of ``q``. Silently merged when both are passed.",
    ),
    name: str | None = Query(
        default=None,
        description=(
            "Substring (ILIKE) filter against code only - CostItem rows "
            "have no separate name column, so the catalog code IS the "
            "name. AND-combined with ``q``."
        ),
    ),
    description: str | None = Query(
        default=None,
        description="Substring (ILIKE) filter against description only. AND-combined with ``q``.",
    ),
    unit: str | None = Query(default=None, description="Filter by unit"),
    source: str | None = Query(default=None, description="Filter by source"),
    region: str | None = Query(default=None, description="Filter by region (e.g. DE_BERLIN)"),
    category: str | None = Query(
        default=None, description="Filter by classification.collection (construction category)"
    ),
    resource_type: str | None = Query(
        default=None,
        description="Filter by resource type: labor | material | equipment | subcontractor | other.",
    ),
    classification_path: str | None = Query(
        default=None,
        description=(
            "Slash-delimited classification prefix path "
            "(collection/department/section/subsection). Prefix-matches "
            "at any depth; empty middle segments act as wildcards. "
            "AND-combined with the other filters."
        ),
    ),
    catalog_id: uuid.UUID | None = Query(
        default=None,
        description="Filter to items in one user-owned cost catalog.",
    ),
    min_rate: Decimal | None = Query(default=None, ge=0, description="Minimum rate"),
    max_rate: Decimal | None = Query(default=None, ge=0, description="Maximum rate"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    cursor: str | None = Query(
        default=None,
        description=(
            "Opaque keyset cursor returned in the previous page's "
            "``next_cursor``. When set, ``offset`` is ignored and "
            "``total`` is omitted."
        ),
    ),
    fuzzy: bool = Query(
        default=True,
        description=(
            "Typo- and word-order-tolerant fuzzy ranking for ``q`` via "
            "PostgreSQL trigram similarity. Exact and prefix hits rank first, "
            "then trigram similarity. Falls back automatically to plain "
            "substring matching when the pg_trgm extension is unavailable, so "
            "results never regress. Set false to force the legacy substring path."
        ),
    ),
    lite: bool = Query(
        default=False,
        description=(
            "Return a slim payload - strip the per-row ``components`` "
            "array (cwicr items can carry 16+ resource entries averaging "
            "~31 KB/row) and reduce ``metadata_`` to the list-view fields. "
            "Adds a ``components_count`` integer so list UIs can still show "
            "the breakdown badge without the full array. When the user "
            "drills into a row, callers fetch the full document via "
            "``GET /v1/costs/{id}`` for components and metadata."
        ),
    ),
    locale: str | None = Query(
        default=None,
        max_length=10,
        description=(
            "Localize CWICR-frozen-German fields for this locale "
            "(e.g. 'ro', 'bg', 'sv'). Falls back to Accept-Language. "
            "Mirrors the source values into *_localized keys; the "
            "originals stay untouched for backwards compatibility."
        ),
    ),
    accept_language: str | None = Header(default=None, alias="accept-language"),
) -> dict[str, Any]:
    """Search cost items with optional filters. Public endpoint.

    Returns a keyset-paginated response with items, optional total count,
    next_cursor, and has_more. Each item carries
    ``classification.category_localized``,
    ``metadata.variant_stats.unit_localized`` / ``_group_localized``, and
    per-component ``unit_localized`` mirror fields when the locale has a
    translation table.  Originals are preserved so older clients
    continue to read the German source.

    Backwards compatibility: clients that don't send ``cursor`` continue
    to receive a non-null ``total``. The new fields ``next_cursor`` and
    ``has_more`` are additions to the response shape.

    When ``catalog_id`` is supplied, the caller must own that catalog (or
    be an admin) - listing is otherwise the one place a private catalog's
    items were readable by anyone who could guess its UUID, even though the
    single-item GET/PATCH/DELETE endpoints already scope by ownership. A
    non-owner gets a 404 (existence not leaked), matching
    ``get_owned_catalog``.
    """
    if catalog_id is not None:
        owner_id = _parse_user_uuid((user or {}).get("sub"))
        is_admin = (user or {}).get("role") == "admin"
        await catalog_service.get_owned_catalog(catalog_id, owner_id=owner_id, is_admin=is_admin)

    # Merge canonical ``q`` with the silent aliases ``search`` / ``query``.
    # First non-empty wins; explicit ``q`` always takes precedence so a
    # caller that mistakenly sends both ``q=foo&search=bar`` gets ``foo``
    # rather than a surprise. Empty strings ("") count as absent.
    canonical_q = q or search or query_param or None

    query = CostSearchQuery(
        q=canonical_q,
        name=name,
        description=description,
        unit=unit,
        source=source,
        region=region,
        category=category,
        resource_type=_query_str(resource_type),
        classification_path=classification_path,
        catalog_id=catalog_id,
        min_rate=min_rate,
        max_rate=max_rate,
        limit=limit,
        offset=offset,
        cursor=cursor,
        fuzzy=fuzzy,
    )
    # Fast-path: when no text/category filters are present and we already
    # know the per-region totals from the prewarmed stats cache, skip the
    # COUNT(*) over the filtered subquery on the first page. The user's
    # bug report - "Add from Database" modal hangs - was traced to this
    # cold-cache count: 18 s on a 277 k-row catalog. Subsequent pages use
    # cursors which already skip the count, so this only affects page 1.
    skip_count_via_cache = False
    cached_total: int | None = None
    if (
        cursor is None
        and not canonical_q
        and not name
        and not description
        and not category
        and not resource_type
        and not classification_path
        and catalog_id is None
        and not unit
        and not source
        and min_rate is None
        and max_rate is None
    ):
        stats = _region_cache.get("stats")
        if isinstance(stats, list):
            if region:
                for entry in stats:
                    if entry.get("region") == region:
                        cached_total = int(entry.get("count", 0))
                        skip_count_via_cache = True
                        break
            else:
                # No region filter: the per-region sum omits region-less rows,
                # so use the cached grand total (which includes them). Only skip
                # the COUNT when that accurate total is available.
                total_active = _region_cache.get("total_active")
                if isinstance(total_active, int):
                    cached_total = total_active
                    skip_count_via_cache = True
        if skip_count_via_cache:
            # The cached totals count shared rows only; add what this caller
            # reads on top of them (their own catalogues, or all for an admin).
            cached_total += await _private_row_count(service.session, region)

    if skip_count_via_cache:
        items, _, has_more, next_cursor = await service.search_costs_paginated(
            query,
            skip_count=True,
            lite=lite,
        )
        total = cached_total
    else:
        items, total, has_more, next_cursor = await service.search_costs_paginated(query, lite=lite)
    resolved_locale = _resolve_cost_locale(locale, accept_language)

    # Currency-fallback warnings - accumulate per-row issues so the FE can
    # surface one non-blocking toast per request instead of one per row.
    # _resolve_currency() (called from the schema validator + the manual
    # payload paths below) appends de-duplicated messages here.
    currency_warnings: list[str] = []

    # SQL already projects compact inputs for lite requests, retaining the
    # prices and variant markers needed by buildup_rate. The final trim drops
    # those inputs from the public ``components`` array and trims
    # ``metadata_`` to a small whitelist. CWICR rows average ~38 KB each
    # (31 KB components + 6.6 KB metadata); a 10-row page is 380 KB on
    # the wire, which dominates the perceived load time of /costs even
    # though the SQL is fast. With ``lite=true`` a 10-row page drops to
    # ~3 KB. ``components_count`` preserves the "has breakdown" hint.
    def _serialize(i: Any) -> dict[str, Any]:
        # Funnel each row's empty-currency rows through _resolve_currency()
        # explicitly so the warning list captures bad rows. The schema
        # validator runs internally too, but it can't reach the route-scoped
        # warnings list, so do the resolve here BEFORE model_validate.
        try:
            row_currency = getattr(i, "currency", None) or ""
            row_region = getattr(i, "region", None)
            if not (isinstance(row_currency, str) and row_currency.strip()):
                resolved = _resolve_currency(
                    row_currency,
                    row_region,
                    warnings=currency_warnings,
                )
                # Stamp the resolved value onto the ORM instance so the
                # schema validator (which can't see ``warnings``) sees a
                # populated currency and short-circuits.
                try:
                    i.currency = resolved
                except Exception:
                    pass
        except Exception:
            logger.debug("Currency warning capture skipped", exc_info=True)
        payload = _localize_response_payload(
            CostItemResponse.model_validate(i),
            resolved_locale,
        )
        if lite:
            payload = _slim_list_row(payload)
        return payload

    serialized = [_serialize(i) for i in items]
    response: dict[str, Any] = {
        "items": serialized,
        "total": total,
        "limit": limit,
        "offset": offset,
        "next_cursor": next_cursor,
        "has_more": has_more,
    }
    # ``warnings``: non-fatal data-quality issues the FE renders as a single
    # transient toast (one entry per distinct message - duplicates already
    # collapsed by _resolve_currency). Omitted when empty so clients that
    # don't know about the field see no change in the response shape.
    if currency_warnings:
        response["warnings"] = currency_warnings
    return response


# ── Regions ───────────────────────────────────────────────────────────────


# ── In-memory cache for slow aggregate queries ──────────────────────────────

import time as _time

_region_cache: dict[str, Any] = {"regions": None, "stats": None, "categories": None, "total_active": None, "ts": 0}
# 1-hour TTL on the regions/stats/categories aggregates. Originally 30 s,
# bumped to 5 min, then to 60 min after the BOQ "Add from Database" modal
# was reported as taking 18 seconds to open on a cold backend. With 100 k+
# active cost items the DISTINCT/COUNT scan can take 15-20 s on cold
# SQLite, and the cache is correctly invalidated on import/delete via
# ``_invalidate_cost_cache()``, so a long TTL never risks staleness.
_CACHE_TTL = 3600

# The category tree is much heavier to compute (single GROUP BY across the
# four classification depths against the full active catalog) and rarely
# changes between imports. Cache it longer, per-region, and key the entries
# off a separate timestamp so it doesn't piggy-back on the 30s general TTL.
# Bumped from 5 min to 60 min for the same reason as ``_CACHE_TTL`` above:
# cold tree GROUP BY can hit 80+ seconds on 100 k+ row catalogs, and the
# cache is wiped on import via ``_invalidate_cost_cache()`` so user-visible
# data is always fresh after a CWICR load.
_CATEGORY_TREE_CACHE_TTL = 3600  # 60 minutes
# A tree that includes a caller's own catalogues is cached under that caller.
_OWN_CATEGORY_TREE_CACHE_TTL = 300
_category_tree_cache: dict[str, dict[str, Any]] = {}


# The aggregates cached above are read by everyone, so they are built from
# shared rows only (``cost_scope.shared_scope``). What a caller reads on top of
# that, rows of their own catalogues, is few and is queried live for each
# request under the caller's own scope, then merged in. A private catalogue's
# name, size or categories therefore never enter a cache another user reads.


def _private_rows() -> Any:
    """Rows that belong to a user-owned catalogue (the caller's scope decides which)."""
    from app.modules.costs.models import CostItem

    return CostItem.catalog_id.isnot(None)


async def _private_region_counts(session: Any) -> dict[str, int]:
    """Active rows per region in the catalogues the caller may read."""
    from sqlalchemy import func, select

    from app.modules.costs.models import CostItem

    rows = await session.execute(
        select(CostItem.region, func.count(CostItem.id))
        .where(CostItem.is_active.is_(True))
        .where(CostItem.region.isnot(None))
        .where(CostItem.region != "")
        .where(_private_rows())
        .group_by(CostItem.region)
    )
    return {str(region): int(count) for region, count in rows.all()}


async def _private_row_count(session: Any, region: str | None = None) -> int:
    """Active rows in the catalogues the caller may read, optionally in one region."""
    from sqlalchemy import func, select

    from app.modules.costs.models import CostItem

    stmt = select(func.count(CostItem.id)).where(CostItem.is_active.is_(True)).where(_private_rows())
    if region:
        stmt = stmt.where(CostItem.region == region)
    return int((await session.execute(stmt)).scalar() or 0)


def _invalidate_cost_cache() -> None:
    """Call after import/delete to force refresh on next request.

    Wipes every value slot explicitly, not just the shared ``ts`` timestamp,
    so future cache keys that don't piggy-back on ``ts`` are still cleared.
    """
    for key in list(_region_cache.keys()):
        if key == "ts":
            _region_cache[key] = 0
        else:
            _region_cache[key] = None
    _category_tree_cache.clear()


@router.get("/regions/", response_model=list[str])
async def list_loaded_regions(
    session: SessionDep,
    _user_id: CurrentUserId,
) -> list[str]:
    """List distinct regions that have cost items loaded.

    Signed-in callers only, like its sibling ``/regions/stats/``.
    """
    own = [r for r in await _private_region_counts(session) if not r.startswith("__xlate_")]
    now = _time.monotonic()
    if _region_cache["regions"] is not None and now - _region_cache["ts"] < _CACHE_TTL:
        return sorted({*_region_cache["regions"], *own})

    from sqlalchemy import distinct, select

    from app.modules.costs.models import CostItem

    with cost_scope.shared_scope():
        result = await session.execute(
            select(distinct(CostItem.region))
            .where(CostItem.is_active.is_(True))
            .where(CostItem.region.isnot(None))
            .where(CostItem.region != "")
            # transient language-swap staging regions (an interrupted swap can leave
            # them behind); they are internal and must never show up as a real region
            .where(~CostItem.region.startswith("__xlate_", autoescape=True))
        )
    regions = sorted(row[0] for row in result.all())
    _region_cache["regions"] = regions
    _region_cache["ts"] = now
    return sorted({*regions, *own})


@router.get("/regions/stats/")
async def region_stats(
    session: SessionDep,
    _user_id: CurrentUserId,
) -> list[dict]:
    """Return item count per loaded region. Cached for 30s.

    Signed-in callers only: every screen that shows these counts is behind
    sign-in, and nothing before it asks for them.
    """
    own = await _private_region_counts(session)

    def _with_own(shared: list[dict]) -> list[dict]:
        if not own:
            return shared
        merged = {entry["region"]: int(entry["count"]) for entry in shared}
        for region, count in own.items():
            merged[region] = merged.get(region, 0) + count
        return [{"region": region, "count": count} for region, count in sorted(merged.items(), key=lambda kv: -kv[1])]

    now = _time.monotonic()
    if _region_cache["stats"] is not None and now - _region_cache["ts"] < _CACHE_TTL:
        return _with_own(_region_cache["stats"])

    from sqlalchemy import func, select

    from app.modules.costs.models import CostItem

    with cost_scope.shared_scope():
        result = await session.execute(
            select(CostItem.region, func.count(CostItem.id).label("cnt"))
            .where(CostItem.is_active.is_(True))
            .where(CostItem.region.isnot(None))
            .where(CostItem.region != "")
            .group_by(CostItem.region)
            .order_by(func.count(CostItem.id).desc())
        )
    stats = [{"region": row[0], "count": row[1]} for row in result.all()]
    _region_cache["stats"] = stats
    # The per-region stats above deliberately exclude region-less rows (region
    # IS NULL / ""). The unfiltered search counts ALL active items, so using the
    # sum of per-region counts as the no-region total undercounts by exactly the
    # region-less items. Cache the true grand total (regioned + region-less) so
    # the search fast-path stays accurate without losing the count optimisation.
    with cost_scope.shared_scope():
        region_less = (
            await session.execute(
                select(func.count(CostItem.id))
                .where(CostItem.is_active.is_(True))
                .where((CostItem.region.is_(None)) | (CostItem.region == ""))
            )
        ).scalar_one()
    _region_cache["total_active"] = sum(s["count"] for s in stats) + int(region_less or 0)
    _region_cache["ts"] = now
    return _with_own(stats)


@router.delete(
    "/actions/clear-region/{region}",
    # Wholesale region wipe - admin only. ``costs.delete`` alone would let
    # any editor nuke a whole regional cost database. Keeps parity with
    # ``/actions/clear-database/`` which already requires admin.
    dependencies=[Depends(RequireRole("admin"))],
)
async def clear_region_database(
    region: str,
    session: SessionDep,
    _user_id: CurrentUserId,
) -> dict:
    """Delete all cost items for a specific region.

    E.g. ``DELETE /actions/clear-region/DE_BERLIN`` removes all DE_BERLIN items.
    """
    from sqlalchemy import delete as sql_delete

    from app.modules.costs.models import CostItem

    stmt = sql_delete(CostItem).where(CostItem.region == region)
    result = await session.execute(stmt)
    # The rows the stored market and language described are gone with them.
    await base_state.forget_base_state(session, region, commit=False)
    await session.commit()
    count = result.rowcount  # type: ignore[union-attr]

    logger.info("Cleared region %s: %d items deleted", region, count)
    _invalidate_cost_cache()
    return {"deleted": count, "region": region}


# ── Resource price sheet (make coefficient bases calculable) ─────────────────
#
# CWICR describes each work item through its resource lines (labour / material /
# machine) with a norm quantity each. Coefficient bases (Vietnam Dinh Muc,
# Indonesia AHSP) ship those quantities with NO prices - they are priced
# regionally - so their work items import with a zero rate. These endpoints hold
# one editable unit price per resource per region, seed it from whatever prices a
# base already carries, and re-price every work item from the sheet
# (rate = sum(component.quantity x price)). The same path re-prices a priced base
# after a local price edit, so it is uniform for coded and codeless bases.


def _resource_row(row: Any) -> ResourcePriceRow:
    return ResourcePriceRow.model_validate(row)


@router.get("/resource-prices/{region}/", response_model=ResourcePriceListResponse)
async def list_resource_prices(
    region: str,
    _user_id: CurrentUserId,
    service: ResourcePriceService = Depends(_get_resource_price_service),
    search: str | None = Query(default=None, description="Filter by resource name (substring)."),
    resource_type: str | None = Query(
        default=None,
        description="labor | material | equipment | operator | electricity | other.",
    ),
    only_unpriced: bool = Query(default=False, description="Only rows still at price 0."),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> ResourcePriceListResponse:
    """List the resource price sheet for a region (paginated) with coverage stats.

    The price sheet is what makes a coefficient base estimable: every resource is
    listed with its current local unit price (0 = still needs a price). Priced
    bases come pre-filled; edit any row and re-price.
    """
    rows, total = await service.list_prices(
        region,
        search=search,
        resource_type=resource_type,
        only_unpriced=only_unpriced,
        limit=limit,
        offset=offset,
    )
    stats = await service.region_stats(region)
    return ResourcePriceListResponse(
        region=region,
        total=total,
        limit=limit,
        offset=offset,
        stats=ResourcePriceStats(**stats),
        rows=[_resource_row(r) for r in rows],
    )


@router.get("/resource-prices/{region}/stats/", response_model=ResourcePriceStats)
async def resource_price_stats(
    region: str,
    _user_id: CurrentUserId,
    service: ResourcePriceService = Depends(_get_resource_price_service),
) -> ResourcePriceStats:
    """Coverage of a region's price sheet (how many resources still need a price)."""
    return ResourcePriceStats(**await service.region_stats(region))


@router.post(
    "/resource-prices/{region}/seed/",
    response_model=ResourceSeedResponse,
    dependencies=[Depends(RequirePermission("costs.update"))],
)
async def seed_resource_prices(
    region: str,
    _user_id: CurrentUserId,
    service: ResourcePriceService = Depends(_get_resource_price_service),
) -> ResourceSeedResponse:
    """(Re)build the price sheet for a region from its work items.

    Collects every distinct resource and seeds its observed unit price (0 for a
    coefficient base). Idempotent and safe to re-run: rows a user has edited are
    preserved. Normally runs automatically on region load; this is the manual
    rebuild.
    """
    result = await service.seed_region(region)
    if result.resources == 0:
        raise HTTPException(
            status_code=404,
            detail=(f"No cost items found for region '{region}'. Load the base first, then seed its price sheet."),
        )
    _invalidate_cost_cache()
    return ResourceSeedResponse(**result.as_dict())


@router.put(
    "/resource-prices/{region}/{resource_key:path}",
    response_model=ResourcePriceRow,
    dependencies=[Depends(RequirePermission("costs.update"))],
)
async def set_resource_price(
    region: str,
    resource_key: str,
    body: ResourcePriceSetRequest,
    user_id: CurrentUserId,
    service: ResourcePriceService = Depends(_get_resource_price_service),
) -> ResourcePriceRow:
    """Set one resource's unit price for a region.

    ``resource_key`` is the value from the price-sheet row (a resource code, or a
    ``name:...`` key for codeless bases). Marks the row user-edited so a later
    re-seed leaves it alone. Call the re-price endpoint afterwards to fold the new
    price into the region's work-item rates.
    """
    try:
        row = await service.set_price(
            region,
            resource_key,
            body.unit_price,
            currency=body.currency,
            unit=body.unit,
            resource_name=body.resource_name,
            resource_type=body.resource_type,
            updated_by=_parse_user_uuid(user_id),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _resource_row(row)


@router.post(
    "/resource-prices/{region}/bulk/",
    dependencies=[Depends(RequirePermission("costs.update"))],
)
async def set_resource_prices_bulk(
    region: str,
    body: ResourcePriceBulkRequest,
    user_id: CurrentUserId,
    service: ResourcePriceService = Depends(_get_resource_price_service),
) -> dict:
    """Apply many resource-price edits to a region in one transaction."""
    written = await service.set_prices_bulk(
        region,
        [item.model_dump() for item in body.items],
        updated_by=_parse_user_uuid(user_id),
    )
    return {"region": region, "written": written}


@router.post(
    "/resource-prices/{region}/reprice/",
    response_model=RepriceResponse,
    dependencies=[Depends(RequirePermission("costs.update"))],
)
async def reprice_region_endpoint(
    region: str,
    _user_id: CurrentUserId,
    service: ResourcePriceService = Depends(_get_resource_price_service),
    dry_run: bool = Query(default=False, description="Preview the effect without writing."),
) -> RepriceResponse:
    """Recompute every work item's rate in a region from the price sheet.

    ``rate = sum(component.quantity x sheet_price)``. Each component's unit price
    and cost, and the labour/material/equipment breakdown, are refreshed too so
    the stored rate stays explainable. Use ``dry_run`` to preview coverage before
    committing.
    """
    result = await service.reprice_region(region, dry_run=dry_run)
    if not dry_run:
        _invalidate_cost_cache()
    return RepriceResponse(**result.as_dict())


@router.post(
    "/resource-prices/{region}/impact/",
    response_model=ResourceImpactResponse,
    dependencies=[Depends(RequirePermission("costs.read"))],
)
async def preview_resource_change(
    region: str,
    body: ResourceChangeRequest,
    user_id: CurrentUserId,
    session: SessionDep,
) -> ResourceImpactResponse:
    """Dry run of a resource change: work items, assemblies and bills it touches, with deltas.

    Nothing is written. Bills are listed for information; they follow only when
    their estimator runs price alignment on them.
    """
    from app.dependencies import accessible_project_ids
    from app.modules.costs.resource_impact import ResourceImpactService, ResourceNotFoundError

    # Bill positions are counted only in projects the caller can reach.
    project_ids = await accessible_project_ids(session, user_id, live_only=True)
    try:
        res = await ResourceImpactService(session).preview(
            region,
            body.resource_key,
            new_unit_price=body.new_unit_price,
            new_name=body.new_name,
            user_id=user_id,
            project_ids=project_ids,
            scope_projects=True,
        )
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Resource not found on this price sheet") from exc
    return ResourceImpactResponse(**res.as_dict())


@router.post(
    "/resource-prices/{region}/impact/apply/",
    response_model=ResourceImpactResponse,
    dependencies=[Depends(RequirePermission("costs.update"))],
)
async def apply_resource_change(
    region: str,
    body: ResourceChangeRequest,
    user_id: CurrentUserId,
    session: SessionDep,
) -> ResourceImpactResponse:
    """Apply a previewed resource change to every work item that uses it, in one transaction.

    Refused with 409 when the change has blocking findings or the number of
    work items differs from ``expected_cost_items`` (the preview is stale).
    """
    from app.dependencies import accessible_project_ids
    from app.modules.costs.resource_impact import (
        ResourceChangeRefusedError,
        ResourceImpactService,
        ResourceNotFoundError,
    )

    project_ids = await accessible_project_ids(session, user_id, live_only=True)
    try:
        res = await ResourceImpactService(session).apply(
            region,
            body.resource_key,
            new_unit_price=body.new_unit_price,
            new_name=body.new_name,
            expected_cost_items=body.expected_cost_items,
            expected_old_unit_price=body.expected_old_unit_price,
            expected_new_unit_price=body.expected_new_unit_price,
            user_id=user_id,
            project_ids=project_ids,
            scope_projects=True,
        )
    except ResourceNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Resource not found on this price sheet") from exc
    except ResourceChangeRefusedError as exc:
        raise HTTPException(
            status_code=409,
            detail={"message": str(exc), "code": exc.code, "issues": [i.code for i in exc.issues]},
        ) from exc
    _invalidate_cost_cache()
    return ResourceImpactResponse(**res.as_dict())


@router.post(
    "/base-market/{base_region}/{market_token}",
    # Editor-level, NOT viewer-level: despite the "load" in the name this
    # endpoint rewrites the shared reference catalogue rather than reading it.
    # On one request it overwrites the region's ``ResourcePrice`` rows from the
    # market CSV (deliberately including ``source == 'user'`` edits, so it
    # discards saved price work), reprices every work item's ``rate``, stamps
    # the market ``currency`` onto every ``oe_costs_item`` row in the region,
    # and swaps the work-item text to the market's language. Those rows are
    # global by design - ``oe_costs_item`` is listed in
    # ``app.core.rls_setup._NEVER_POLICY`` precisely so it is never
    # tenant-filtered - so the result is what every tenant on the deployment
    # reads afterwards, not a per-caller view. Switching the pricing basis of a
    # shared catalogue is an administrative act, so it is gated like the
    # reprice endpoints above rather than like a read. Contrast
    # ``/load-cwicr/{db_id}``, which stays viewer-level on purpose.
    dependencies=[Depends(RequirePermission("costs.update"))],
)
async def load_base_market(
    base_region: str,
    market_token: str,
    session: SessionDep,
    _user_id: CurrentUserId,
    service: ResourcePriceService = Depends(_get_resource_price_service),
) -> dict:
    """Load a national base and reprice it into one of its market/language variants.

    A national base ships one home market but can be repriced into any of the 48
    market/language price levels (the base's own resources relabeled and
    repriced). This endpoint is idempotent on the base load and switches the
    active market in place:

    1. Validate ``base_region`` is a known base and ``market_token`` a known market.
    2. ``load_cwicr_region`` ensures the base parquet is loaded (early-returns if
       it already is).
    3. Download + parse that market's catalog CSV from the base's ``markets/`` folder.
    4. Overlay the market prices onto the base's resource price sheet, re-price
       every work item, and stamp the market currency onto the region's cost items.

    Returns the reprice summary plus the now-active market token. 404 on an
    unknown base/market; 502 when the market CSV cannot be downloaded.
    """
    if base_registry.variant_by_region(base_region) is None:
        raise HTTPException(status_code=404, detail=f"Unknown base region '{base_region}'.")
    if not base_registry.is_known_market(market_token):
        raise HTTPException(status_code=404, detail=f"Unknown market '{market_token}'.")

    # Ensure the base parquet is loaded before repricing it (idempotent).
    await load_cwicr_region(base_region, session, retry_home_language=False)

    # Switch the base's work-item TEXT to the market's language before repricing.
    # A national base ships one English parquet plus a translated parquet per app
    # language; the market card picks the language (its ``lang_code``). Text
    # follows the language, price follows the market - the two are orthogonal, so
    # the text swap runs first and the reprice below preserves the translated
    # component names.
    #
    # The language is a promise the card made, so it is checked, not assumed.
    # When a file holds the base in that language and the swap still does not
    # land (download refused, swap raised), the request fails before the
    # reprice: answering "Priced into France" over Turkish text is the silent
    # wrong-language load this used to be. When no file holds it (Turkiye has
    # no English text), the base opens in its own language, which is what the
    # card already says through ``text_lang_code``, never whatever language a
    # previous market happened to leave behind.
    #
    # Both branches are held to the same rule: the language they aim for must
    # land, or nothing is repriced. The fallback branch used to swallow a failed
    # swap and answer 200 with the text still in whatever language was there.
    requested_lang = base_registry.normalize_lang_code(base_registry.market_lang_code(market_token) or "")
    if base_registry.text_source_region(base_region, requested_lang) is not None:
        target_lang: str | None = requested_lang
    else:
        target_lang = base_registry.home_language_code(base_region) or base_registry.home_parquet_text_lang(base_region)

    from app.modules.catalog.router import fetch_market_catalog_rows

    actor = _parse_user_uuid(_user_id)
    # One text swap plus reprice per base at a time, across every worker: two
    # market clicks on the same base interleaved could leave one market's text
    # under the other's prices while each tab reports its own.
    async with _market_lock_or_409(session, base_region):
        before = await base_state.read_base_state(session, base_region)
        # Say a switch is under way before anything moves, and keep saying so if
        # it dies half way: a reader must never be told a market the rows are
        # only partly in.
        await base_state.write_base_state(session, base_region, switching_to=market_token, updated_by=actor)
        try:
            text_lang = await _ensure_region_text_language(base_region, target_lang, session) if target_lang else None
            if target_lang and text_lang != target_lang:
                reason = _LAST_TEXT_SWAP_ERROR.pop(base_region, "")
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=(
                        f"The '{target_lang}' text of '{base_region}' could not be loaded, so "
                        f"'{market_token}' was not applied. {reason}"
                    ).strip(),
                )

            try:
                rows = await fetch_market_catalog_rows(base_region, market_token)
            except RuntimeError as exc:
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        except HTTPException:
            # Nothing was repriced, so the base is still in the market it was in.
            await base_state.write_base_state(
                session,
                base_region,
                switching_to=before.switching_to if before else None,
            )
            raise

        # From here on prices move. A failure leaves ``switching_to`` set on
        # purpose: the region may be half repriced, and the catalogue says so
        # until a switch or a return home completes.
        result = await service.apply_market_catalog(base_region, market_token, rows)
        # Inside the lock, so the Resource Catalog always shows the market the
        # rows were last switched to: a switch or return home queued behind
        # this one cannot write its catalogue before ours lands.
        catalog_out = await _mirror_market_catalog(session, base_region, rows)
        await base_state.write_base_state(
            session, base_region, active_market=market_token, switching_to=None, updated_by=actor
        )
    _invalidate_cost_cache()

    payload = result.as_dict()
    payload["active_market"] = market_token
    # What the text is in now, next to what the card asked for, so the client
    # can say so when they differ instead of implying the market's language.
    payload["text_language"] = text_lang
    payload["text_language_requested"] = requested_lang
    payload["catalog"] = catalog_out
    return payload


@asynccontextmanager
async def _market_lock_or_409(session: AsyncSession | None, base_region: str) -> AsyncIterator[None]:
    """The base's market lock, answering 409 when another switch holds it too long.

    ``BaseBusyError`` is raised only while the lock is being taken, so nothing
    the body raises is turned into a 409.
    """
    try:
        async with base_state.base_market_lock(session, base_region):
            yield
    except base_state.BaseBusyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


async def _mirror_market_catalog(session: AsyncSession, base_region: str, rows: list[dict[str, Any]]) -> dict:
    """Show the market's resources in the Resource Catalog under the base's region.

    The market CSV a switch prices from is the catalogue of that market: the
    base's own resources at the market's prices and in its currency. It used to
    be read for the reprice and dropped, so the Resource Catalog stayed empty
    (or kept the home prices) after a market load. Fail-soft: the reprice has
    committed by now, so a catalogue error is reported beside it, not raised.
    """
    from app.modules.catalog.router import replace_imported_catalog_rows

    try:
        out = await replace_imported_catalog_rows(session, base_region, rows, source="market_import")
        await session.commit()
        return out
    except Exception as exc:  # noqa: BLE001 - the switch itself has already landed
        logger.exception("Mirroring the market catalogue of %s failed (non-fatal)", base_region)
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - the rollback is best effort
            logger.debug("rollback after the failed catalogue mirror also failed", exc_info=True)
        return {"region": base_region, "error": f"The resource catalogue was not updated: {exc.__class__.__name__}."}


@router.post(
    "/base-home/{base_region}",
    # Same gate as the market switch it undoes: it rewrites the shared rows.
    dependencies=[Depends(RequirePermission("costs.update"))],
)
async def restore_base_home_market(
    base_region: str,
    session: SessionDep,
    _user_id: CurrentUserId,
) -> dict:
    """Bring a national base back to its own market, currency and language.

    Once a base had been priced into another market nothing led back: the home
    card only offered "Set as active", and deleting the region to load it
    again would cascade away every match, assembly and usage record that
    points at its items. This puts the rows back in place instead, ids kept:

    1. The base's own parquet is read into a staging region and its text, rate,
       components and breakdown are copied onto the live rows, joined on code.
       Those rows, and rows without components, get the home currency back.
    2. The resource price sheet is rebuilt from the rows in the home currency,
       as a fresh load builds it. Prices edited on the sheet are replaced; the
       answer says how many. A priced recipe the home file does not hold is
       then repriced from that sheet and given the home currency; any that
       cannot be is counted in ``items_left_in_market``.
    3. The text is switched to the base's own language, as a fresh load does.
    4. The Resource Catalog gets the base's own catalogue back (fail-soft).

    The result is what deleting and loading the base again would give, without
    the delete. 404 for an unknown or not-loaded base, 409 when another switch
    of the same base is running, 502 when the base's own file cannot be read,
    and 502 when the price sheet cannot be rebuilt. In that last case the items
    are already home and the sheet is rolled back to what it was, so the base
    stays marked as switching until a second return home finishes the job.
    """
    from sqlalchemy import delete as sql_delete
    from sqlalchemy import func

    from app.modules.costs.models import ResourcePrice

    if not base_registry.is_national_region(base_region) or base_registry.variant_by_region(base_region) is None:
        raise HTTPException(status_code=404, detail=f"'{base_region}' is not a base with markets to return from.")
    loaded = (
        await session.execute(
            select(func.count())
            .select_from(CostItem)
            .where(CostItem.region == base_region, CostItem.is_active.is_(True))
        )
    ).scalar_one()
    if not loaded:
        raise HTTPException(status_code=404, detail=f"'{base_region}' is not loaded.")

    actor = _parse_user_uuid(_user_id)
    home_currency = _resolve_currency(None, base_region)
    async with _market_lock_or_409(session, base_region):
        before = await base_state.read_base_state(session, base_region)
        parquet = await _find_cwicr_file(base_region)
        if not parquet:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=(
                    f"The home file of '{base_region}' could not be found or downloaded, so nothing was changed. "
                    f"{_LAST_DOWNLOAD_ERROR.get(base_region, '')}"
                ).strip(),
            )

        await base_state.write_base_state(
            session, base_region, switching_to=base_state.RESTORING_HOME, updated_by=actor
        )
        import os as _os

        from app.config import get_settings

        target = _os.environ.get("DATABASE_SYNC_URL") or get_settings().database_sync_url
        try:
            restored = await asyncio.to_thread(
                _overlay_region_from_parquet_sync,
                target,
                str(parquet),
                base_region,
                f"__xlate_{base_region}_home",
                _HOME_RESTORE_COLS,
                home_currency,
            )
        except Exception as exc:
            logger.exception("Returning %s to its home market failed", base_region)
            # The overlay is one transaction, so the rows are as they were.
            await base_state.write_base_state(
                session, base_region, switching_to=before.switching_to if before else None
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"'{base_region}' could not be returned to its home market: {exc.__class__.__name__}.",
            ) from exc
        if not restored:
            await base_state.write_base_state(
                session, base_region, switching_to=before.switching_to if before else None
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"No work item of '{base_region}' matched its home file, so nothing was changed.",
            )
        # The rows now hold the home parquet's text; record that before the
        # language switch below so it is not skipped as already done.
        await base_state.write_base_state(
            session, base_region, text_language=base_registry.home_parquet_text_lang(base_region)
        )

        # Rebuild the price sheet the way a fresh load builds it: from the rows
        # just restored. The market switch overwrote every sheet row, so the
        # sheet is replaced rather than merged, and the edits lost are counted.
        discarded = (
            await session.execute(
                select(func.count())
                .select_from(ResourcePrice)
                .where(ResourcePrice.region == base_region, ResourcePrice.source == "user")
            )
        ).scalar_one()
        prices = ResourcePriceService(session)
        try:
            # The delete is not committed on its own: it lands with the seed's
            # commit, so a seed that fails rolls it back and the region is never
            # left without a price sheet.
            await session.execute(sql_delete(ResourcePrice).where(ResourcePrice.region == base_region))
            # Only rows already back in the home currency say what a home price is.
            seed = await prices.seed_region(base_region, currency=home_currency)
            # A priced recipe the home file does not hold still carries the
            # market's prices: reprice it from the home sheet just built, as the
            # switch repriced it from the market's, and give it the home currency.
            repriced_home = await prices.reprice_region(
                base_region, where=CostItem.currency != home_currency, stamp_currency=home_currency
            )
            await session.commit()
        except Exception as exc:
            logger.exception("Rebuilding the price sheet of %s on its return home failed", base_region)
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001 - the rollback is best effort
                logger.debug("rollback after the failed price sheet rebuild also failed", exc_info=True)
            # The work items already hold their home rates, so caches must not
            # keep serving the market ones.
            _invalidate_cost_cache()
            # ``switching_to`` stays on the return home on purpose: the items
            # are home but the sheet still holds the market's prices, and
            # calling that "home" would be the half-done state this marker
            # exists to show. Returning home again finishes it.
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=(
                    f"The work items of '{base_region}' are back on their home prices, but its resource price "
                    f"sheet could not be rebuilt ({exc.__class__.__name__}). Return it home again to finish."
                ),
            ) from exc
        left_in_market = (
            await session.execute(
                select(func.count())
                .select_from(CostItem)
                .where(
                    CostItem.region == base_region,
                    CostItem.is_active.is_(True),
                    CostItem.currency != home_currency,
                )
            )
        ).scalar_one()

        home_lang_out = await _open_in_home_language(base_region, session)
        # Inside the lock, so a switch that queued behind this one cannot land
        # its market catalogue first and then have it overwritten by ours.
        home_catalog = await _restore_home_catalog(session, base_region)
        await base_state.write_base_state(session, base_region, active_market=None, switching_to=None, updated_by=actor)
    _invalidate_cost_cache()

    # The rates moved back, so whatever was built on them should follow, as it
    # does after a reprice. Published after the commits above.
    from app.modules.costs.resource_pricing import _safe_publish

    await _safe_publish(
        "costs.region.repriced",
        {"region": base_region, "items_changed": int(restored) + repriced_home.items_changed},
        source_module="oe_costs",
    )

    payload: dict[str, Any] = {
        "region": base_region,
        "items_restored": int(restored),
        # Items the home file does not hold, repriced from the home sheet.
        "items_repriced_home": repriced_home.items_repriced,
        # Items still in another currency: their recipe has no line the home
        # sheet prices, so nothing could bring them back. Shown to the user.
        "items_left_in_market": int(left_in_market or 0),
        "currency": home_currency,
        "resource_prices": seed.as_dict(),
        "user_prices_discarded": int(discarded or 0),
        "previous_market": before.active_market if before else None,
        **home_lang_out,
    }
    payload["catalog"] = home_catalog
    state = await base_state.read_base_state(session, base_region)
    payload["state"] = state.public() if state else None
    return payload


async def _restore_home_catalog(session: AsyncSession, base_region: str) -> dict:
    """Give the Resource Catalog the base's own catalogue back after a return home.

    Fail-soft like :func:`_mirror_market_catalog`. When the base's catalogue
    cannot be read, the market rows a switch put there are retired (hidden, not
    deleted), so the catalogue shows no other market's prices and every
    assembly component linked to one of them keeps its link.
    """
    from app.modules.catalog.router import fetch_region_catalog_rows, replace_imported_catalog_rows

    try:
        rows = await fetch_region_catalog_rows(base_region)
    except (ValueError, RuntimeError) as exc:
        rows = []
        reason = str(exc)
    else:
        reason = ""
    try:
        out = await replace_imported_catalog_rows(session, base_region, rows, source="github_import")
        await session.commit()
    except Exception as exc:  # noqa: BLE001 - the return home itself has landed
        logger.exception("Restoring the home catalogue of %s failed (non-fatal)", base_region)
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - the rollback is best effort
            logger.debug("rollback after the failed catalogue restore also failed", exc_info=True)
        return {"region": base_region, "error": f"The resource catalogue was not updated: {exc.__class__.__name__}."}
    if reason:
        out["error"] = f"The home resource catalogue could not be read, so its market rows were hidden: {reason}"
    return out


# ── Vector database (LanceDB embedded / Qdrant server) ──────────────────────


@router.get("/vector/status/")
async def get_vector_status() -> dict:
    """Check vector DB status (LanceDB embedded or Qdrant server).

    Deliberately public - the catalogue installer and the BOQ editor both
    read it before the user has a project - and deliberately projected. The
    LanceDB branch of ``vector_status()`` carries ``path``, the absolute
    directory the embedded database lives in, and returning that dict
    verbatim handed a stranger the server's filesystem layout.
    ``/api/system/status`` already projects the same call down to engine plus
    count; this is that shape, widened only by the fields the three callers
    named in ``ImportDatabasePage``, ``ModulesPage`` and ``BOQEditorPage``
    actually read. Anything new that this function starts returning stays out
    of the response until someone adds it here on purpose.
    """
    from app.core.vector import vector_status as vs

    raw = vs()
    projected: dict = {
        "connected": bool(raw.get("connected")),
        "engine": raw.get("engine", "unknown"),
        "cost_collection": raw.get("cost_collection"),
    }
    for key in (
        "backend",
        "error",
        "collections",
        "can_restore_snapshots",
        "can_generate_locally",
        "tables",
    ):
        if key in raw:
            projected[key] = raw[key]
    return projected


@router.get("/vector/download-status/")
async def vector_download_status() -> dict:
    """Embedder load state - used by /modules to poll while a model is being
    pulled from HuggingFace on first vector install.

    Returns the active model name (whichever of ``embedding_model_name`` or
    ``embedding_model_fallback`` successfully loaded), a coarse ``status``
    flag (``ready`` once the singleton is materialised, ``unavailable``
    otherwise - typically while the model is still downloading or after
    both candidates failed to load), and the configured embedding
    dimension.

    Idempotent: if the singleton is already loaded, returns immediately.
    Otherwise touches ``get_embedder()`` which is a no-op after the first
    attempt fails (``_embedder_tried`` short-circuit).
    """
    from app.config import get_settings
    from app.core.vector import active_model_name, get_embedder

    embedder = get_embedder()
    settings = get_settings()
    return {
        "model": active_model_name(),
        "status": "ready" if embedder is not None else "unavailable",
        "dimension": getattr(settings, "embedding_model_dim", 384),
    }


@router.get("/vector/regions/")
async def vector_region_stats() -> list[dict]:
    """Return per-region vector counts from the vector DB.

    Response: ``[{"region": "DE_BERLIN", "count": 55719}, ...]``
    """
    from app.core.vector import vector_status as vs

    status = vs()
    if not status.get("connected"):
        return []

    # LanceDB: query the table directly for per-region counts
    try:
        from app.core.vector import COST_TABLE, _backend, _get_lancedb

        if _backend() != "qdrant":
            db = _get_lancedb()
            if db is None:
                return []
            try:
                tbl = db.open_table(COST_TABLE)
            except Exception:
                logger.debug("LanceDB table %s not found", COST_TABLE)
                return []
            return _lancedb_region_counts(tbl)
        else:
            # For Qdrant, return total count only (per-region requires scroll)
            col = status.get("cost_collection")
            if col and col.get("vectors_count", 0) > 0:
                return [{"region": "all", "count": col["vectors_count"]}]
            return []
    except Exception:
        logger.debug("Vector stats query failed", exc_info=True)
        return []


def _lancedb_region_counts(tbl: Any) -> list[dict[str, Any]]:
    """Per-region row counts of a LanceDB cost table, without its vectors.

    ``tbl.to_pandas()`` would materialise every row WITH its embedding (55k+
    rows x 384+ floats per region pack) just to count a string column. This
    projects the scan to ``region`` alone and counts in Arrow, so peak memory
    is one string column. Output is sorted by region, empty regions dropped.
    """
    import pyarrow.compute as pc

    if "region" not in tbl.schema.names:
        return []
    total = int(tbl.count_rows())
    if total <= 0:
        return []
    regions = tbl.search().select(["region"]).limit(total).to_arrow().column("region")
    counted = pc.value_counts(regions)
    pairs = zip(counted.field("values").to_pylist(), counted.field("counts").to_pylist(), strict=True)
    return [{"region": r, "count": int(c)} for r, c in sorted((r, c) for r, c in pairs if r)]


@router.get("/vector/v3-status/")
async def vector_v3_status(
    db: SessionDep,
    user: OptionalUserPayload,
    country: str = Query(
        "",
        description=(
            "Region or country code (e.g. DE, DE_BERLIN, USA_USD). "
            "Resolves to the per-language v3 collection - "
            "DE_BERLIN → cwicr_de_v3, USA_USD → cwicr_en_v3, etc. "
            "Empty string returns the engine state without a collection probe."
        ),
    ),
    project_id: uuid.UUID | None = Query(
        None,
        description=(
            "Optional project id. When provided, the response includes "
            "``language_mismatch`` describing whether the project's bound "
            "cost catalogue speaks a different language than the project "
            "region - used to surface a 'wrong catalogue' warning on /match-elements."
        ),
    ),
) -> dict[str, Any]:
    """Per-language CWICR v3 collection readiness.

    One probe of the CWICR store, the same one the ranker opens. Does NOT
    trigger reindexing; that lives on /costs.

    ``status_band`` values: ``ready``, ``empty``, ``missing``,
    ``unreadable``, ``disconnected``, ``no_country``. The two that mean "we
    could not look", ``unreadable`` and ``disconnected``, carry ``error``.
    ``unreadable`` means the collection is present but could not be read,
    which is deliberately distinct from ``missing``.

    This docstring deliberately does not say who calls this endpoint. It
    used to name a match-elements banner that reads ``status_band``, and no
    such reader existed. That sentence was repeated to a colleague, believed,
    and turned into work: a check was commissioned against a consumer that
    was never there. A comment naming a consumer carries the authority of
    the source and has no gate behind it, so it cannot go stale loudly. If
    a consumer is ever worth naming here, it needs a test that fails when
    that consumer disappears; without one, the honest thing is to describe
    only what this function does.

    When ``project_id`` is supplied, also returns ``language_mismatch``
    diagnostics so the UI can warn about a cross-language catalogue
    binding (e.g. a US project bound to RU_MOSCOW would surface Russian
    descriptions). The mismatch is detected by resolving both the project
    region and the bound catalogue id through ``language_for``.
    """
    from app.core.match_service.region_language import language_for
    from app.modules.costs.qdrant_adapter import (
        _get_client,
        country_to_collection,
        resolve_cwicr_target,
    )

    # Everything below describes the CWICR v3 store, which is the one the
    # ranker opens. It used to describe the GENERAL vector store instead:
    # engine and connected came from app.core.vector.vector_status() and the
    # collection probe used that store's client, while the collection NAME
    # came from country_to_collection, which is CWICR naming. So the answer
    # was assembled from two different servers. On a default install the
    # ranker reads the embedded store and this endpoint reported on
    # localhost:6333, which means a catalogue that was installed and
    # matching fine could be reported absent, and vice versa.
    #
    # There is no non_qdrant band any more. It existed because the general
    # store can be LanceDB, and it gated the probe so that a LanceDB
    # install never looked at the v3 collections at all. The CWICR store is
    # a Qdrant by construction, server or embedded, so VECTOR_BACKEND says
    # nothing about it and the gate only ever suppressed a real answer.
    target = resolve_cwicr_target()
    payload: dict[str, Any] = {
        "engine": "qdrant" if target.is_server else "qdrant-embedded",
        "connected": False,
        "country": country or "",
        "language": language_for(country) if country else "",
        "collection": "",
        "exists": False,
        "points_count": 0,
        "status_band": "disconnected",
    }

    # Cross-language binding diagnostics - independent of Qdrant probe so
    # the warning fires even when the engine is offline.
    #
    # IDOR gate (Round-7): the diagnostics read MatchProjectSettings for
    # the supplied project. Verify the authenticated caller owns the
    # project (or is admin) before exposing it. Anonymous callers skip
    # the diagnostics entirely - surfacing them anonymously would leak
    # whether arbitrary project UUIDs exist + their bound catalogue.
    if project_id is not None:
        sub = (user or {}).get("sub") if user else None
        if sub:
            try:
                await verify_project_access(project_id, str(sub), db)
            except HTTPException:
                # Caller does not own the project - return the engine
                # status payload WITHOUT the language_mismatch diagnostic
                # so we neither 404 the unrelated probe nor leak the row.
                payload["language_mismatch"] = {
                    "status": "unknown",
                    "project_region": "",
                    "project_language": "",
                    "bound_catalogue": "",
                    "bound_language": "",
                }
            else:
                payload["language_mismatch"] = await _detect_language_mismatch(db, project_id)

    # Preserve the shared client's initialization thread and lifecycle. In
    # particular, embedded Qdrant owns thread-affine SQLite persistence.
    try:
        client = _get_client()
    except Exception as exc:
        logger.warning("CWICR v3 status: store unreachable", exc_info=True)
        payload["error"] = f"CWICR vector store unreachable ({type(exc).__name__})"
        return payload

    def _read_status() -> dict[str, Any]:
        # Reaching the store at all is its own outcome, separate from what the
        # store then says about the collection. Kept ahead of the no_country
        # branch so that band keeps meaning "store is reachable, caller did not
        # name a collection" rather than becoming silent about reachability.
        try:
            names = {c.name for c in client.get_collections().collections}
        except Exception as exc:
            # The reason names the failure class, not the resolved location.
            # This endpoint answers anonymous callers, so the URL or on-disk
            # path of the store is not ours to hand out; the detail goes to the
            # log, where an operator can already see the address anyway.
            logger.warning("CWICR v3 status: store unreachable", exc_info=True)
            payload["status_band"] = "disconnected"
            payload["error"] = f"CWICR vector store unreachable ({type(exc).__name__})"
            return payload

        payload["connected"] = True

        if not country:
            # Store reachable but the caller didn't ask about a specific collection.
            payload["status_band"] = "no_country"
            return payload

        payload["collection"] = country_to_collection(country)

        if payload["collection"] not in names:
            payload["status_band"] = "missing"
            return payload

        payload["exists"] = True

        try:
            col = client.get_collection(payload["collection"])
            # Version-tolerant: ``points_count`` → ``vectors_count``
            # (older qdrant-client) → live count().
            pc_raw = getattr(col, "points_count", None)
            if pc_raw is None:
                pc_raw = getattr(col, "vectors_count", None)
            if pc_raw is None:
                pc_raw = client.count(payload["collection"]).count
            pc = int(pc_raw or 0)
        except Exception as exc:
            # This used to report "ready". A collection we could not read was
            # being described with the one band that means "go ahead", which is
            # a confident answer produced without looking. The caller now gets a
            # third outcome it can tell apart from both present and absent, and
            # a reason, because "we could not look" is not a kind of "no".
            logger.warning("CWICR v3 status: collection found but unreadable", exc_info=True)
            payload["status_band"] = "unreadable"
            payload["error"] = f"collection exists but could not be read ({type(exc).__name__})"
            return payload

        payload["points_count"] = pc
        payload["status_band"] = "ready" if pc > 0 else "empty"
        return payload

    if target.is_server:
        return await asyncio.to_thread(_read_status)
    # Embedded read/init latency remains unchanged: do not broaden the
    # shared local client's threading contract as part of a network fix.
    return _read_status()


async def _detect_language_mismatch(
    db: AsyncSession,
    project_id: uuid.UUID,
) -> dict[str, Any]:
    """Compare the project region's language with the bound catalogue's language.

    Returns a structured payload that the UI can render as either a
    ``ok`` / ``mismatch`` banner. The "mismatch" status fires when the
    bound ``cost_database_id`` resolves to a different ISO-639-1 code
    than the project's region - almost always a sign that
    ``auto_bind_dominant_catalogue`` picked by row count before the
    language-aware fix landed (#236).

    Status values:
        - ``unknown``      - project not found, no region set, or a region
                             that names no single language
        - ``unbound``      - project has no cost_database_id yet
        - ``ok``           - languages match (or both fall back to default)
        - ``mismatch``     - project language ≠ catalogue language
    """
    from sqlalchemy import select  # noqa: PLC0415

    from app.core.match_service.region_language import project_language, resolve_language
    from app.modules.projects.models import MatchProjectSettings, Project

    out: dict[str, Any] = {
        "status": "unknown",
        "project_region": "",
        "project_language": "",
        "bound_catalogue": "",
        "bound_language": "",
    }
    try:
        project = await db.get(Project, project_id)
        if not project or not project.region:
            return out
        out["project_region"] = project.region
        # A region the project states without one language ("Nordics")
        # stays "unknown" rather than being read as English.
        out["project_language"] = project_language(project.region, getattr(project, "country_code", None)) or ""
        if not out["project_language"]:
            return out

        # MatchProjectSettings uses an ``id`` PK with a unique FK on
        # ``project_id``; ``db.get`` cannot be used here.
        result = await db.execute(select(MatchProjectSettings).where(MatchProjectSettings.project_id == project_id))
        settings = result.scalar_one_or_none()
        if not settings or not settings.cost_database_id:
            out["status"] = "unbound"
            return out
        out["bound_catalogue"] = settings.cost_database_id
        # A catalogue id with no known language stays "unknown" rather than
        # being read as English and flagged against every other language.
        out["bound_language"] = resolve_language(settings.cost_database_id) or ""

        if out["project_language"] and out["bound_language"]:
            out["status"] = "ok" if out["project_language"] == out["bound_language"] else "mismatch"
    except Exception:  # pragma: no cover - defensive
        logger.debug("language mismatch probe failed", exc_info=True)
    return out


@router.get("/embedder/status/")
async def embedder_status() -> dict[str, Any]:
    """Free / open-source language model readiness for /match-elements.

    Surfaces enough information for the UI to render a "language model
    required" panel when the optional ``[semantic]`` extra is missing,
    plus reassurance ("MIT, multilingual, 100+ languages, runs locally")
    so users understand it's a one-time install of a free model rather
    than a paid API.

    Returns
    -------
    {
        "installed": bool,            # FlagEmbedding importable?
        "model_loaded": bool,         # encoder initialised in this process?
        "model_name": str,            # configured HF id, e.g. "BAAI/bge-m3"
        "model_id_runtime": str,      # actual HF id used at runtime
                                      # (may differ when int8_mode is True)
        "license": "MIT",
        "open_source": True,
        "homepage": str,
        "languages_supported": int,   # 100+ via BGE-M3
        "size_mb_int8": int,          # ONNX INT8 footprint
        "size_mb_fp32": int,          # full-precision footprint
        "int8_mode": bool,            # current setting
        "pip_command": str,           # one-liner the UI shows in a copy box,
                                      # empty inside a frozen bundle because
                                      # there is no pip there to run it
        "install_hint": str,          # what to do, worded for the install
                                      # this is being read on
        "install_hint_code": str,     # "pip" | "frozen_no_extra" - which case
                                      # install_hint is describing, so a client
                                      # can say it in its own language. Open
                                      # set: fall back to install_hint on any
                                      # value you do not recognise
        "missing_packages": list[str],
        "extra_name": "semantic",     # hint for advanced users
    }

    Always returns 200 - the UI distinguishes states from the payload,
    not from HTTP status, so a missing-extra install can render a clean
    install card instead of an error toast.
    """
    from app.config import get_settings  # noqa: PLC0415
    from app.core.self_upgrade import DESKTOP_NO_EXTRA, repair_hint  # noqa: PLC0415

    s = get_settings()
    model_name = getattr(s, "cwicr_embedding_model", "BAAI/bge-m3")
    int8_mode = bool(getattr(s, "cwicr_embedding_int8", True))
    runtime_id = "gpahal/bge-m3-onnx-int8" if int8_mode else model_name

    missing: list[str] = []
    installed = False
    try:
        import FlagEmbedding  # type: ignore[import-not-found]  # noqa: F401, PLC0415

        installed = True
    except ImportError:
        missing.append("FlagEmbedding")
    try:
        import qdrant_client  # type: ignore[import-not-found]  # noqa: F401, PLC0415
    except ImportError:
        missing.append("qdrant-client")

    # Probe whether the encoder has been initialised in this worker
    # without forcing a load - qdrant_adapter._encoder is a module-level
    # singleton that is None until the first /qdrant-search hits.
    model_loaded = False
    try:
        from app.modules.costs import qdrant_adapter  # noqa: PLC0415

        model_loaded = qdrant_adapter._encoder is not None  # type: ignore[attr-defined]
    except Exception:
        model_loaded = False

    return {
        "installed": installed and not missing,
        "model_loaded": model_loaded,
        "model_name": model_name,
        "model_id_runtime": runtime_id,
        "license": "MIT",
        "open_source": True,
        "homepage": f"https://huggingface.co/{model_name}",
        "languages_supported": 100,
        "size_mb_int8": 700,
        "size_mb_fp32": 2300,
        "int8_mode": int8_mode,
        # This card is about the BGE-M3 stack, whose library is FlagEmbedding,
        # and FlagEmbedding is deliberately outside requirements-desktop.lock.
        # So a bundle reading this really cannot get the encoder, and the empty
        # frozen branch is the point: a copy box is only honest where the thing
        # in it can be run. DESKTOP_NO_EXTRA carries the sentence instead.
        "pip_command": repair_hint("pip install --upgrade openconstructionerp[semantic]", ""),
        "install_hint": repair_hint("Install it with the command above, then restart the backend.", DESKTOP_NO_EXTRA),
        # Which of the two cases this is, said as a value rather than left
        # for the reader to infer from the English prose above. The frontend
        # translates the sentence, and it can only do that if it is told the
        # case; parsing the prose would break on the first reword. It comes
        # off the same repair_hint branch as the command and the prose, so
        # the three cannot disagree: "pip" is impossible next to an empty
        # pip_command, because one call decides all three. Treat it as an
        # open set rather than a closed one - a client that meets a value it
        # does not know falls back to install_hint, which is why that field
        # keeps being sent rather than being replaced by this one.
        "install_hint_code": repair_hint("pip", "frozen_no_extra"),
        "missing_packages": missing,
        "extra_name": "semantic",
    }


@router.get(
    "/qdrant-search/",
    dependencies=[Depends(RequirePermission("costs.read"))],
)
async def qdrant_smoke_search(
    q: str = Query(..., min_length=1, description="Query text - passed verbatim as the CORE query"),
    country: str = Query("DE", description="Region or country code, e.g. DE, DE_BERLIN, USA_USD"),
    limit: int = Query(10, ge=1, le=500),
    is_abstract: bool | None = Query(False, description="Drop aggregator headers (None to leave open)"),
    department_code: str | None = Query(None, description="DIN-276-derived trade bucket (optional)"),
    unit_dim: str | None = Query(None, description="volume / area / length / count (optional)"),
    diag: bool = Query(False, description="Return diagnostics (resolved collection + parquet file name)"),
) -> dict[str, Any]:
    """Smoke endpoint for the new BGE-M3 + Qdrant CWICR pipeline.

    One-shot hybrid search: dense + sparse fused via Qdrant native RRF,
    then parquet lookup attaches the 84-column rate data. Use this to
    verify the new pipeline before wiring it into ``/match-elements``.

    Gated on ``costs.read`` rather than rate-limited. The catalogue browse
    routes beside it are a public product surface and stay open, but this one
    is not a browse: every call runs a BGE-M3 embedding and a hybrid search at
    a caller-chosen limit of up to 500, and it is a smoke probe by its own
    name, with no frontend caller and no QA harness behind it. A rate limit
    would have priced the anonymous compute rather than removed it, and there
    is nobody anonymous who needs this route.

    Example:
        GET /api/v1/costs/qdrant-search/?q=Stahlbetonwand%20C30/37&country=DE
    """

    from app.modules.costs.parquet_lookup import parquet_path_for_country
    from app.modules.costs.qdrant_adapter import (
        country_to_collection,
        lookup_full_rows,
        search,
    )

    filters: dict[str, Any] = {}
    if is_abstract is not None:
        filters["is_abstract"] = is_abstract
    if department_code:
        filters["department_code"] = department_code
    if unit_dim:
        filters["unit_dim"] = unit_dim

    try:
        hits = await search(
            country=country,
            core_query=q,
            filters=filters,
            limit=limit,
        )
    except (ImportError, ModuleNotFoundError) as exc:
        # The optional [semantic] extra (qdrant_client / FlagEmbedding) is
        # not installed. A lazy ``from qdrant_client...`` deep inside
        # search() raised a bare ModuleNotFoundError - never echo the raw
        # "No module named 'qdrant_client'" text to the client (NEW-B-105).
        logger.info("CWICR Qdrant search unavailable (optional extra missing): %s", exc)
        # The CWICR store's encoder is FlagEmbedding, which is deliberately not
        # in requirements-desktop.lock, so a bundle genuinely cannot switch this
        # on and DESKTOP_NO_EXTRA is the truthful wording.
        from app.core.self_upgrade import DESKTOP_NO_EXTRA, repair_hint  # noqa: PLC0415

        raise HTTPException(
            status_code=503,
            detail=(
                "Semantic search is not available on this deployment. "
                + repair_hint(
                    "Install the optional extra: pip install openconstructionerp[semantic]",
                    DESKTOP_NO_EXTRA,
                )
            ),
        ) from exc
    except RuntimeError as exc:
        # Optional [semantic] extra missing or no Qdrant reachable.
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("CWICR Qdrant smoke search failed")
        raise HTTPException(status_code=500, detail="qdrant search failed (see server logs)") from exc

    rate_codes = [h.rate_code for h in hits]
    full_rows = await lookup_full_rows(country=country, rate_codes=rate_codes)
    full_by_code = {str(r.get("rate_code")): r for r in full_rows}

    response_hits = [
        {
            "rate_code": h.rate_code,
            "country": h.country,
            "score": h.score,
            "payload": h.payload,
            "full": full_by_code.get(h.rate_code),
        }
        for h in hits
    ]

    body: dict[str, Any] = {"hits": response_hits, "count": len(response_hits)}
    if diag:
        # The two fields this used to carry were ``str(parquet_root())`` and
        # the absolute path of the resolved file. What the diagnostic is for
        # is knowing WHICH file answered, not where the server keeps it, and
        # the basename says that without handing out the filesystem layout.
        # An unresolvable root needs no field of its own: it surfaces here as
        # an empty ``parquet_file``, and a resolved file that answered nothing
        # surfaces as ``parquet_rows_attached: 0``.
        parquet_file = parquet_path_for_country(country)
        body["diagnostics"] = {
            "collection": country_to_collection(country),
            "parquet_file": parquet_file.name if parquet_file else "",
            "parquet_rows_attached": len(full_rows),
        }
    return body


@router.post(
    "/vector/index/",
    dependencies=[Depends(RequirePermission("costs.create"))],
    # Either ``JSONResponse`` (when the vector backend is unavailable → 503)
    # or a plain ``dict`` (happy path). FastAPI can't auto-derive a single
    # response model from that union, and we want the bare-dict happy-path
    # serialisation untouched - so we opt out of response-model generation.
    response_model=None,
)
async def vectorize_cost_items(
    session: SessionDep,
    _user_id: CurrentUserId,
    region: str | None = Query(default=None, description="Only index items from this region"),
    batch_size: int = Query(default=256, ge=32, le=1024),
) -> JSONResponse | dict:
    """Generate embeddings and index cost items into vector DB.

    Thin HTTP wrapper around :func:`vectorize_region`; the work lives in that
    module-level helper so the partner-pack one-click installer can build the
    vector DB through the same path without going through HTTP.
    """
    return await vectorize_region(session, region=region, batch_size=batch_size)


async def vectorize_region(
    session: AsyncSession,
    *,
    region: str | None = None,
    batch_size: int = 256,
) -> JSONResponse | dict:
    """Embed and index the cost items of one region into the vector DB.

    Uses FastEmbed/ONNX (all-MiniLM-L6-v2, 384d) locally - no API key needed.
    Default backend: LanceDB (embedded, no Docker required).

    Returns ``503 Service Unavailable`` (as a ``JSONResponse``) when the vector
    backend (Qdrant / LanceDB / embedding model) is not reachable or not
    installed. The body keeps the legacy ``{"indexed": 0, "message": ...,
    "error": ...}`` shape so existing clients still parse it. The happy path
    returns a plain ``dict``. Reusable building block shared by the
    ``POST /vector/index/`` route and the partner-pack ``full-install``
    orchestrator (which treats a 503 as graceful degradation, not a failure).
    """
    import asyncio
    import time

    from sqlalchemy import select

    # Quick check: can we even import the vector module?
    try:
        from app.core.vector import encode_texts, get_embedder, vector_index
    except Exception:
        logger.warning("Vector module import failed", exc_info=True)
        return JSONResponse(
            content={
                "indexed": 0,
                "message": "Vector indexing is not available: vector module failed to load.",
            },
            status_code=503,
        )

    # Verify embedding model is loadable (run in thread with short timeout
    # so a slow model download doesn't hang the request indefinitely).
    try:
        embedder = await asyncio.wait_for(asyncio.to_thread(get_embedder), timeout=30)
        if embedder is None:
            # get_embedder() loads sentence-transformers, which the desktop lock
            # resolves through [semantic-encoder]. A bundle without it is damaged
            # rather than lean, so the reader gets the repair wording and not an
            # invitation to add a package the build already carries.
            from app.core.self_upgrade import repair_hint  # noqa: PLC0415

            return JSONResponse(
                content={
                    "indexed": 0,
                    "message": "Vector indexing is not available: no embedding model found. "
                    + repair_hint("Install sentence-transformers (pip install sentence-transformers)."),
                },
                status_code=503,
            )
    except TimeoutError:
        return JSONResponse(
            content={
                "indexed": 0,
                "message": "Vector indexing is not available: embedding model loading "
                "timed out. The model may need to be downloaded first - try again later.",
            },
            status_code=503,
        )
    except Exception:
        logger.warning("Embedding model check failed", exc_info=True)
        return JSONResponse(
            content={
                "indexed": 0,
                "message": "Vector indexing is not available: embedding model failed to load.",
            },
            status_code=503,
        )

    from app.modules.costs.models import CostItem

    start = time.monotonic()

    # Count first so we can report to the caller and bail early.
    from sqlalchemy import func as sa_func

    count_stmt = select(sa_func.count()).select_from(CostItem).where(CostItem.is_active.is_(True))
    if region:
        count_stmt = count_stmt.where(CostItem.region == region)
    total_count = (await session.execute(count_stmt)).scalar() or 0

    if not total_count:
        return {"indexed": 0, "message": "No cost items found to index"}

    logger.info("Vectorizing %d cost items (region=%s)...", total_count, region or "all")

    # Fetch in batches of 5000 to avoid loading 100k+ ORM objects at once.
    # On a 4 GB server with a full national CWICR base the old unbounded
    # .all() peaked at 200-400 MB just for ORM instances.
    _BATCH = 5000
    items_data: list[dict] = []
    for offset in range(0, total_count, _BATCH):
        stmt = select(CostItem).where(CostItem.is_active.is_(True)).order_by(CostItem.id).offset(offset).limit(_BATCH)
        if region:
            stmt = stmt.where(CostItem.region == region)
        result = await session.execute(stmt)
        for item in result.scalars():
            cls = item.classification or {}
            items_data.append(
                {
                    "id": str(item.id),
                    "code": item.code,
                    "description": (item.description or "")[:200],
                    "unit": item.unit or "",
                    "rate": float(item.rate) if item.rate else 0.0,
                    "region": item.region or "",
                    "text": " ".join(
                        p
                        for p in [
                            item.description or "",
                            item.unit or "",
                            cls.get("collection", ""),
                            cls.get("department", ""),
                            cls.get("section", ""),
                        ]
                        if p
                    ),
                }
            )
        await session.flush()

    # Run CPU-heavy embedding in a thread to not block event loop.
    # NOTE: Uses ThreadPoolExecutor (not Process) to avoid pickling issues
    # with global model singletons and LanceDB connections.
    def _vectorize_batch(data: list[dict], bs: int) -> int:
        total = 0
        for i in range(0, len(data), bs):
            batch = data[i : i + bs]
            texts = [d["text"] for d in batch]
            vectors = encode_texts(texts)
            records = [
                {**{k: d[k] for k in ("id", "code", "description", "unit", "rate", "region")}, "vector": vectors[j]}
                for j, d in enumerate(batch)
            ]
            total += vector_index(records)
        return total

    try:
        indexed = await asyncio.to_thread(_vectorize_batch, items_data, batch_size)
    except Exception as exc:
        # Graceful error when vector backend is unavailable:
        # - RuntimeError: no embedding model or LanceDB not installed
        # - ImportError: sentence-transformers / lancedb not installed
        # - Any other error during vectorization
        logger.warning("Vector indexing failed: %s", exc)
        return {
            "indexed": 0,
            "message": f"Vector indexing failed: {exc}",
        }

    duration = round(time.monotonic() - start, 1)
    logger.info("Indexed %d cost items in %.1fs", indexed, duration)

    return {
        "indexed": indexed,
        "region": region or "all",
        "duration_seconds": duration,
    }


# Rows of the pre-built embedding parquet read, and indexed, at one time.
#
# The file carries one 384-float32 embedding per cost item alongside its text
# columns, so for a large region it is tens of thousands of rows and hundreds of
# megabytes once decoded. Reading it whole put all of that in memory before a
# single record reached the vector store, which is the same shape of peak that
# made a cost-base import kill a small server - and this endpoint runs on the
# same machines, often right after that import.
#
# Streaming the file bounds the decoded rows to this many. The reader's own
# buffer is bounded by the parquet row group underneath that, which is a weaker
# guarantee than the batch size but still not the whole file. The value is the
# batch size the indexing loop already used, so what the vector store is handed
# per call is unchanged.
_VECTOR_READ_ROWS = 256

# Cost items read, embedded and indexed in one page of the local fallback below.
#
# The fallback used to take a fixed first slice of the region - ``limit=5000``,
# with the ``total`` and ``has_more`` that came back beside it discarded - and
# report only how many rows it had indexed. For any base larger than that the
# caller was handed a plausible, smaller number and nothing at all to say the
# rest of the catalogue had been left out of the search index. The evidence that
# it had been truncated was in hand and thrown away.
_LOCAL_VECTOR_PAGE_ROWS = 2000

# Ceiling on one local generation pass.
#
# A cap is still right here, unlike on the reads that were merely buffered:
# every row on this path is run through a sentence-transformer inside the
# request, so an uncapped pass is unbounded CPU work on an open connection. It
# is set above every base the platform ships (the largest is ~60K work items)
# precisely so that hitting it is an anomaly and not a routine event - and when
# it is hit the response says so, names the ceiling, and reports how much of the
# catalogue was left unindexed. A cap that is reported is a decision; the same
# cap unreported is a wrong answer.
_LOCAL_VECTOR_MAX_ROWS = 100_000


@router.post(
    "/vector/load-github/{db_id}",
    dependencies=[Depends(RequirePermission("costs.create"))],
)
async def load_vector_from_github(
    db_id: str,
    session: SessionDep,
    _user_id: CurrentUserId,
) -> dict:
    """Download pre-built vector embeddings from GitHub and index into LanceDB.

    Downloads a parquet file with pre-computed 384d embeddings (all-MiniLM-L6-v2)
    for the given region, so users don't need to run the embedding model locally.

    The data repo publishes no ``<region>_vectors.parquet`` today, so in
    practice every call builds the vectors locally from the loaded cost items.
    A server without the optional semantic-search stack answers 503 with code
    ``vector_backend_unavailable``; any other failure answers 500 with code
    ``vector_generation_failed``.
    """
    import time

    from app.core.vector import vector_index

    start = time.monotonic()

    github_path = _GITHUB_CWICR_FILES.get(db_id)
    if not github_path:
        raise HTTPException(404, f"Unknown database ID: {db_id}")

    # Vector parquet is stored alongside the regular parquet in the same repo
    vector_filename = f"{db_id}_vectors.parquet"
    vector_github_path = f"{db_id}/{vector_filename}"
    url = f"{_GITHUB_CWICR_BASE_URL}/{vector_github_path}"

    # Cache locally
    cache_dir = _CWICR_CACHE_DIR / "vectors"
    cache_dir.mkdir(parents=True, exist_ok=True)
    local_path = cache_dir / vector_filename

    # Download if not cached
    github_available = False
    if not local_path.exists() or local_path.stat().st_size < 1000:
        logger.info("Downloading vector data for %s from GitHub: %s", db_id, url)
        try:
            _download_to_file(url, local_path)
            if local_path.exists() and local_path.stat().st_size > 1000:
                github_available = True
        except Exception as exc:
            local_path.unlink(missing_ok=True)
            logger.info("GitHub vectors not available for %s, will generate locally: %s", db_id, exc)
    else:
        github_available = True

    # Fallback: generate vectors locally from cost items in DB
    if not github_available:
        logger.info("Generating vectors locally for %s from cost database", db_id)
        try:
            import asyncio
            from concurrent.futures import ThreadPoolExecutor

            from app.core.vector import encode_texts
            from app.core.vector import vector_index as vi
            from app.modules.costs.repository import CostItemRepository

            repo = CostItemRepository(session)

            # Run embedding generation in a thread to not block event loop
            def _generate_vectors(items_data):
                batch_size = 128
                indexed = 0
                for i in range(0, len(items_data), batch_size):
                    batch = items_data[i : i + batch_size]
                    texts = [f"{it['code']} {it['desc']}" for it in batch]
                    vectors = encode_texts(texts)
                    records = [
                        {
                            "id": it["id"],
                            "vector": vec,
                            "code": it["code"],
                            "description": it["desc"],
                            "unit": it["unit"],
                            "rate": it["rate"],
                            "region": it["region"],
                        }
                        for it, vec in zip(batch, vectors, strict=False)
                    ]
                    if records:
                        indexed += vi(records)
                return indexed

            # Walk the catalogue in pages instead of taking a fixed first slice
            # of it (see ``_LOCAL_VECTOR_PAGE_ROWS``). ``search`` orders by
            # ``(code, id)`` and this loop writes neither, so the offsets stay
            # addressable while it runs; it also returns ``has_more``, which is
            # the fact the old fixed read discarded and the response below now
            # carries. ``search`` returns three values - unpacking it into two
            # names used to raise ValueError on the first call, and the
            # ``except`` below then reported "vector generation failed", naming
            # the embedding model rather than the unpack.
            scanned = 0
            indexed = 0
            total: int | None = None
            more_pending = False
            offset = 0
            # ``None`` means "the whole catalogue". Falling back to it when the
            # named region turns up nothing is what this endpoint has always
            # done, kept here so a db_id that is not a stored region tag still
            # produces a usable index rather than a 400.
            region_filter: str | None = db_id
            loop = asyncio.get_event_loop()
            with ThreadPoolExecutor(max_workers=1) as pool:
                while scanned < _LOCAL_VECTOR_MAX_ROWS:
                    page_rows = min(_LOCAL_VECTOR_PAGE_ROWS, _LOCAL_VECTOR_MAX_ROWS - scanned)
                    items_list, page_total, more_pending = await repo.search(
                        region=region_filter,
                        offset=offset,
                        limit=page_rows,
                        # Count once, on the first page, so the response can say
                        # how much of the catalogue it covered. Counting again
                        # per page would be the same answer at a per-page cost.
                        skip_count=offset > 0,
                    )
                    if not items_list:
                        if region_filter is not None and scanned == 0:
                            region_filter = None
                            continue
                        break
                    if total is None:
                        total = page_total

                    # Prepare data outside the thread (ORM objects can't cross threads)
                    items_data = [
                        {
                            "id": str(ci.id),
                            "code": ci.code or "",
                            "desc": (ci.description or "")[:200],
                            "unit": ci.unit or "",
                            "rate": float(ci.rate) if ci.rate else 0.0,
                            "region": ci.region or db_id,
                        }
                        for ci in items_list
                    ]
                    indexed += await loop.run_in_executor(pool, _generate_vectors, items_data)
                    scanned += len(items_list)
                    offset += len(items_list)
                    if not more_pending:
                        break

            if not scanned:
                raise HTTPException(400, f"No cost items found for '{db_id}'.")

            # Truncated only when the pass stopped ON the ceiling with rows
            # still behind it. A catalogue that ends exactly on the ceiling is
            # complete and must not raise the flag.
            truncated = more_pending and scanned >= _LOCAL_VECTOR_MAX_ROWS
            duration = round(time.monotonic() - start, 1)
            logger.info(
                "Generated %d vectors locally for %s in %.1fs (%d scanned%s)",
                indexed,
                db_id,
                duration,
                scanned,
                f", TRUNCATED at {_LOCAL_VECTOR_MAX_ROWS}" if truncated else "",
            )
            return {
                "indexed": indexed,
                "database": db_id,
                "source": "local",
                "duration_seconds": duration,
                # How much of the catalogue this pass actually walked, next to
                # how much of it there is. ``indexed`` alone cannot separate
                # "the base is this small" from "we stopped early".
                "scanned": scanned,
                "total": total if total is not None else scanned,
                "truncated": truncated,
                "cap": _LOCAL_VECTOR_MAX_ROWS,
                "message": (
                    f"Stopped at the {_LOCAL_VECTOR_MAX_ROWS}-item ceiling after the first {scanned} "
                    f"of {total if total is not None else scanned} cost items. The remainder is NOT in "
                    f"the search index and will not be found by a semantic search."
                    if truncated
                    else f"Indexed {indexed} of {scanned} cost items."
                ),
            }
        except HTTPException:
            raise
        except (ImportError, RuntimeError) as gen_err:
            # What app.core.vector raises for a missing piece: no embedding
            # model, no LanceDB, no Qdrant. That is a server without the
            # optional semantic-search stack, not a crash, so it answers 503
            # with a code the client can act on (issue #555, AR_DUBAI).
            logger.warning("Vector generation unavailable for %s: %s", db_id, gen_err)
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "code": "vector_backend_unavailable",
                    "message": (
                        f"Semantic search vectors for '{db_id}' could not be built on this server: {gen_err}. "
                        "The cost database itself is loaded and usable; install the optional "
                        "semantic-search components to enable vector search."
                    ),
                    "database": db_id,
                },
            ) from gen_err
        except Exception as gen_err:
            logger.exception("Failed to generate vectors for %s", db_id)
            raise HTTPException(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "code": "vector_generation_failed",
                    "message": f"Vector generation failed for '{db_id}': {gen_err}.",
                    "database": db_id,
                },
            ) from gen_err

    logger.info("Loading vector data from %s", local_path)

    # Read parquet: columns = id, vector, code, description, unit, rate, region
    import pyarrow.parquet as pq

    parquet_file = pq.ParquetFile(local_path)
    total = parquet_file.metadata.num_rows

    if total == 0:
        return {"indexed": 0, "database": db_id, "message": "Empty vector file"}

    # Read and index in bounded batches (see ``_VECTOR_READ_ROWS``).
    indexed = 0
    for record_batch in parquet_file.iter_batches(batch_size=_VECTOR_READ_ROWS):
        records = []
        for row in record_batch.to_pylist():
            vec = row.get("vector")
            if vec is None:
                continue
            # Convert numpy array to list if needed
            if hasattr(vec, "tolist"):
                vec = vec.tolist()
            elif isinstance(vec, str):
                import json

                vec = json.loads(vec)

            records.append(
                {
                    "id": str(row.get("id") or ""),
                    "vector": vec,
                    "code": str(row.get("code") or ""),
                    "description": str(row.get("description") or "")[:200],
                    "unit": str(row.get("unit") or ""),
                    "rate": float(row.get("rate") or 0),
                    "region": str(row.get("region") or db_id),
                }
            )

        if not records:
            continue
        try:
            indexed += vector_index(records)
        except Exception as exc:
            # The vector store is optional. An install without it raises
            # "LanceDB not available" from the very first index call, and
            # letting that escape turned a missing optional dependency into an
            # unexplained 500. Report it the way the sibling /vector/index
            # endpoint does - a readable message the caller can act on - and
            # stop rather than failing once per batch for the whole file.
            logger.warning("Vector indexing failed for %s", db_id, exc_info=True)
            return {
                "indexed": indexed,
                "database": db_id,
                "source": "github",
                "message": "Vector indexing failed. The vector store may not be installed; see the server log.",
            }

    duration = round(time.monotonic() - start, 1)
    logger.info("Loaded %d vectors for %s from GitHub in %.1fs", indexed, db_id, duration)

    return {
        "indexed": indexed,
        "database": db_id,
        "source": "github",
        "duration_seconds": duration,
    }


# Mapping db_id to the pre-built 3072d vector snapshot under the CWICR repo,
# built from the same base registry as the parquet map further down so the two
# cannot drift. This was a hand-written table until the data repo moved every
# market under CIS-Russia-GESN-FER-TER/, which left all thirteen of its paths
# naming files that no longer existed, while the parquet map, already derived,
# went on working. Deriving it also reaches the nineteen markets the hand table
# never listed.
#
# The two aliases below are not the same kind of thing, whatever the line they
# used to share said. CA_TORONTO is one market under two names, and both maps
# put it in the same folder as ENG_TORONTO. ZH_CHINA is the China Dinge
# national base, whose own work items are Asia-China-Dinge/ZH_CHINA…parquet at
# 10486 positions, and this hands it the global base's Shanghai snapshot, built
# from a different catalogue of 55719. It arrived with the first national bases
# and the six that followed got nothing, so TR_NATIONAL and the other six
# answer 404 here.
#
# Do not make that symmetric by adding them. No national base has a published
# vector snapshot, which is exactly what github_snapshot_files() leaves out and
# what test_every_downloadable_base_has_a_snapshot_and_no_other_one_does
# guards; a second alias would walk another one past it. Whether ZH_CHINA
# should keep this line or join the other seven is open, because what a
# ZH_CHINA search reads afterwards has not been measured.
_GITHUB_SNAPSHOT_FILES: dict[str, str] = base_registry.github_snapshot_files()
_GITHUB_SNAPSHOT_FILES.setdefault("CA_TORONTO", _GITHUB_SNAPSHOT_FILES["ENG_TORONTO"])
_GITHUB_SNAPSHOT_FILES.setdefault("ZH_CHINA", _GITHUB_SNAPSHOT_FILES["ZH_SHANGHAI"])


@router.post(
    "/vector/restore-snapshot/{db_id}",
    dependencies=[Depends(RequirePermission("costs.create"))],
)
async def restore_qdrant_snapshot(
    db_id: str,
    _user_id: CurrentUserId,
) -> dict:
    """Download a pre-built Qdrant snapshot from GitHub and restore it.

    Downloads 3072d embeddings snapshot (~1.1 GB) and restores into Qdrant.
    Requires Qdrant server running (Docker or binary).
    """
    import asyncio
    import time

    from app.modules.costs.qdrant_adapter import (
        _get_client,
        describe_server_write_mismatch,
        resolve_cwicr_target,
    )

    start = time.monotonic()

    # Refuse BEFORE the download rather than after it. Below, this handler
    # can spend 600 s pulling ~1.1 GB and only then discover it has nowhere
    # to put it that the ranker will read - or worse, push it to a server
    # the ranker never opens and report success. Resolving the target first
    # turns that into one sentence naming both settings, and costs nothing.
    mismatch = describe_server_write_mismatch()
    if mismatch:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, mismatch)

    # Resolved once and held, so that a reader counting the places this
    # handler decides where the CWICR store lives finds exactly one.
    target = resolve_cwicr_target()

    # Every client operation in this handler talks to the CWICR store, which
    # is the one the ranker reads. It used to acquire the GENERAL vector
    # client here, which resolves on a different setting, so the collection
    # was created and later counted on one server while the snapshot was
    # uploaded to another whenever the two differed - an empty collection
    # left behind on the wrong host and a vectors_count read from a
    # collection that never received the data.
    #
    # The availability probe is kept, and moved onto that same store. The
    # old one connected to the general server and called get_collections()
    # on it, which is a real reachability check aimed at the wrong host: it
    # passed while the CWICR target was down and refused while it was fine.
    # It has to stay in some form, because it is what stands between an
    # unreachable server and a 1.1 GB download that can only fail after it
    # finishes. Probing the store the upload actually targets is the whole
    # of the fix; deleting the probe as "redundant" would restore the wait.
    #
    # One property is deliberately not carried over. The old probe built a
    # throwaway client with timeout=2s; this one uses the shared CWICR
    # client and so inherits the qdrant-client default instead. Passing 2s
    # into _get_client would reach the ranker too, where a two-second
    # ceiling on a real search over a large collection is a bug rather than
    # a safeguard. A few extra seconds on a failure path that precedes a
    # 1.1 GB download is not worth a second connection path to maintain.
    try:
        client = _get_client()
        await asyncio.to_thread(client.get_collections)
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"CWICR Qdrant at {target.location} is not reachable: {exc}",
        ) from exc

    snapshot_path = _GITHUB_SNAPSHOT_FILES.get(db_id)
    if not snapshot_path:
        available = ", ".join(sorted(_GITHUB_SNAPSHOT_FILES.keys()))
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Unknown database ID: {db_id}. Available: {available}",
        )

    url = f"{_GITHUB_CWICR_BASE_URL}/{snapshot_path}"

    # Cache locally to avoid re-downloading ~1.1 GB
    cache_dir = Path.home() / ".openestimator" / "cache" / "snapshots"
    cache_dir.mkdir(parents=True, exist_ok=True)
    local_path = cache_dir / f"{db_id}.snapshot"

    # Download if not already cached
    if not local_path.exists() or local_path.stat().st_size < 10_000:
        logger.info(
            "Downloading Qdrant snapshot for %s from GitHub (~1.1 GB): %s",
            db_id,
            url,
        )
        try:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(
                None,
                _download_to_file,
                url,
                local_path,
                600.0,
            )
        except Exception as exc:
            local_path.unlink(missing_ok=True)
            logger.error("Failed to download snapshot for %s: %s", db_id, exc)
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                f"Failed to download snapshot from GitHub: {exc}",
            )

        if not local_path.exists() or local_path.stat().st_size < 10_000:
            local_path.unlink(missing_ok=True)
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                "Downloaded snapshot file is too small or missing. The file may not exist on GitHub yet.",
            )
        logger.info(
            "Snapshot downloaded for %s: %.1f MB",
            db_id,
            local_path.stat().st_size / (1024 * 1024),
        )
    else:
        logger.info(
            "Using cached snapshot for %s: %s (%.1f MB)",
            db_id,
            local_path,
            local_path.stat().st_size / (1024 * 1024),
        )

    # Restore snapshot into Qdrant
    collection_name = f"cwicr_{db_id.lower()}"

    try:
        from qdrant_client.models import Distance, VectorParams

        # Create collection if it does not already exist
        existing = [c.name for c in client.get_collections().collections]
        if collection_name not in existing:
            client.create_collection(
                collection_name,
                vectors_config=VectorParams(size=3072, distance=Distance.COSINE),
            )
            logger.info("Created Qdrant collection: %s", collection_name)

        # recover_snapshot() can only pull from a URI the Qdrant SERVER itself
        # reaches (http://, s3://, or file:// on its own disk). The snapshot
        # we hold lives on the app container instead, so push the raw bytes
        # straight to /collections/{name}/snapshots/upload over multipart.
        from app.modules.costs import qdrant_snapshot_loader

        target_url = _v3_qdrant_url()
        if not target_url:  # nowhere to send the restore request
            # Unreachable in practice: the same resolution refused at the top
            # of this handler, before the download. Kept correct rather than
            # kept stale, and no longer offering QDRANT_URL as a remedy - it
            # is not one, because the ranker never reads it.
            detail = describe_server_write_mismatch() or "Qdrant URL not configured - set CWICR_QDRANT_URL"
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, detail)
        restore_kwargs = {
            "qdrant_url": target_url,
            "collection_name": collection_name,
            "snapshot_path": local_path,
            "timeout_s": 1800,
        }
        restored = await asyncio.to_thread(qdrant_snapshot_loader.restore_snapshot_file, **restore_kwargs)
        if not restored:
            detail = f"Failed to restore Qdrant snapshot for {db_id}. Check Qdrant logs."
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, detail)
        logger.info("Snapshot restored for collection %s", collection_name)
    except Exception as exc:
        logger.error("Failed to restore snapshot for %s: %s", db_id, exc)
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"Failed to restore Qdrant snapshot: {exc}",
        )

    duration = round(time.monotonic() - start, 1)

    # Get collection info after restore. ``CollectionInfo.vectors_count``
    # was removed in newer qdrant-client - read ``points_count`` first and
    # fall back resiliently so a client version bump can't crash this.
    try:
        col_info = client.get_collection(collection_name)
        vectors_count = getattr(col_info, "points_count", None)
        if vectors_count is None:
            vectors_count = getattr(col_info, "vectors_count", None)
        if vectors_count is None:
            try:
                vectors_count = client.count(collection_name).count
            except Exception:
                vectors_count = None
    except Exception:
        vectors_count = None

    logger.info(
        "Qdrant snapshot restore complete for %s: collection=%s, vectors=%s, duration=%.1fs",
        db_id,
        collection_name,
        vectors_count,
        duration,
    )

    return {
        "restored": True,
        "collection": collection_name,
        "database": db_id,
        "vectors_count": vectors_count,
        "source": "github_snapshot",
        "duration_seconds": duration,
    }


# ── v3 BGE-M3 catalogues (UI-facing install flow) ─────────────────────────
#
# `/vector/restore-snapshot/{db_id}` above ships the legacy 3072-dim snapshots
# and writes into per-region collections (`cwicr_de_berlin`, …). The v3 path
# below ships BGE-M3 v3 snapshots and writes into per-language collections
# (`cwicr_de_v3`, …) - the schema the production /match-elements pipeline
# already searches against. Once Phase 5 cleanup retires the 3072 path, the
# legacy endpoint goes away; until then they coexist so existing installs
# don't break.


def _v3_snapshot_cache_path(region: str) -> Path:
    """Local cache path for a v3 snapshot file. One per CWICR region.

    Cache lives under ``~/.openestimator/cache/snapshots-v3/`` so it
    doesn't collide with the 3072-dim cache (``cache/snapshots/``) used
    by the legacy endpoint. Re-using the same file across restores
    avoids re-downloading 400+ MB on retry.
    """
    return Path.home() / ".openestimator" / "cache" / "snapshots-v3" / f"{region}.snapshot"


def _snapshot_error_hint(err: str) -> str | None:
    """Map Qdrant's recover-from-URL error to a user-actionable hint.

    Qdrant 1.18+ on native Windows reliably trips ``os error 5`` on
    ``newest_clocks.json`` (and occasionally other clock/WAL files)
    during snapshot recovery because Windows Defender real-time
    scanning holds a handle on the file Qdrant has just written and
    is trying to ``fsync``. The download succeeds - only the final
    sync fails - so the user sees "could not fetch or restore" with
    no obvious cause. Surface a concrete fix instead of leaving them
    to grep the backend log.
    """
    if not err:
        return None
    low = err.lower()
    if "os error 5" in low or "access is denied" in low:
        return (
            "Windows Defender is locking files in Qdrant's storage folder during "
            "fsync. The download succeeded - only the final disk write was blocked. "
            "Fix: open PowerShell AS ADMINISTRATOR and run:\n"
            '  Add-MpPreference -ExclusionPath "$env:USERPROFILE\\.openestimator"\n'
            "Then click Install again. (No restart needed - Qdrant picks it up "
            "on the next attempt.) GUI alternative: Settings → Update & Security → "
            "Windows Security → Virus & threat protection → Manage settings → "
            "Add or remove exclusions → Folder → pick %USERPROFILE%\\.openestimator."
        )
    if "no space left" in low or "out of space" in low or "disk full" in low:
        return (
            "Disk is full - the BGE-M3 snapshot needs ~1–2 GB free during restore. "
            "Free up space on the drive holding ~/.openestimator and retry."
        )
    if "status - 404" in low or "404 not found" in low:
        return (
            "The DDC catalogue file is missing on HuggingFace. The region may "
            "still be marked 'available' in the registry before DDC publishes. "
            "Check huggingface.co/datasets/DataDrivenConstruction/cwicr-vector-db-bgem3-v3."
        )
    if "timed out" in low or "timeout" in low or "connection refused" in low:
        return (
            "Qdrant timed out fetching the snapshot. Verify outbound HTTPS to "
            "huggingface.co works from the Qdrant host, then retry."
        )
    return None


def _v3_qdrant_url() -> str | None:
    """Resolve the server-mode Qdrant URL for the v3 catalogue path.

    Returns ``None`` when the store this install actually searches is the
    embedded one, so a caller can surface a clear "no server" error.

    This used to fall back to ``settings.qdrant_url`` on the grounds that
    "in single-server dev they point at the same instance and the fallback
    removes one configuration step". They do not point at the same instance
    by default: ``qdrant_url`` is defaulted to ``http://localhost:6333``
    and ``cwicr_qdrant_url`` is not defaulted at all, so the fallback made
    this helper name a server on a fresh install while the ranker opened
    the embedded store. The saved configuration step cost a silent wrong
    answer on the default path, which is why it now resolves through the
    single shared resolution instead.
    """
    from app.modules.costs.qdrant_adapter import resolve_cwicr_target

    target = resolve_cwicr_target()
    return target.location if target.is_server else None


def _demo_mode_enabled() -> bool:
    """True on the public hosted demo (env ``OE_DEMO_MODE``).

    Mirrors the flag exposed by ``GET /api/system/status``. On the demo we
    block catalogue downloads: each DDC v3 snapshot is 400-900 MB and the
    shared demo box has neither the disk nor the single-core CPU budget to
    host them. Self-hosted installs leave ``OE_DEMO_MODE`` unset and keep
    full access to every published catalogue.
    """
    import os

    return os.environ.get("OE_DEMO_MODE", "").lower() in ("1", "true", "yes")


@router.get("/catalogues-v3/")
async def list_v3_catalogues() -> dict:
    """List the 48 CWICR v3 catalogues with install status.

    Frontend powers the `/setup/databases` "Quick install from DDC" grid
    from this endpoint. Each row gets a flag, name, currency, size,
    and a status suitable for picking the right CTA:

    * ``loaded`` - the collection exists on the configured Qdrant server
      and has at least one point. Multiple regions sharing a language
      (USA_USD + GB_LONDON → cwicr_en_v3) all report ``loaded`` because
      the search-time collection is populated; per-region cache state
      is exposed separately as ``snapshot_cached``.
    * ``installing`` - reserved; current implementation runs the install
      synchronously, so the only way to see this state is via the
      transient cache file probe. Kept in the schema so the frontend
      can reuse it once we move to background jobs.
    * ``available`` - DDC has published the v3 snapshot but it's not
      installed on this server. The "Install" CTA is enabled.
    * ``coming_soon`` - registry knows the region but the snapshot
      hasn't shipped yet. CTA is disabled with a "coming soon" hint.
    """
    from app.modules.costs.cwicr_v3_catalogue import CWICR_V3_CATALOGUES, catalogue_positions, total_positions

    qdrant_url = _v3_qdrant_url()

    # Probe Qdrant once for the whole list. A single REST call is much
    # cheaper than per-region collection lookups, especially for the 48
    # cards where most regions share a language collection anyway.
    server_collections: set[str] = set()
    server_reachable = False
    if qdrant_url:
        try:
            from app.modules.costs.qdrant_snapshot_loader import server_collections as _probe

            # The synchronous HTTP probe can wait on an offline server; keep
            # health and other requests responsive while it runs.
            server_collections = set(await asyncio.to_thread(_probe, qdrant_url=qdrant_url, strict=True))
            server_reachable = True
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("v3 catalogues: server probe failed: %s", exc)

    from app.modules.costs import cwicr_unified

    unified_name = cwicr_unified.unified_collection_name()
    unified_regions: set[str] = set()
    if qdrant_url and unified_name in server_collections:
        rest = cwicr_unified.QdrantRest(qdrant_url, timeout_s=30)
        unified_regions = await asyncio.to_thread(cwicr_unified.regions_present, rest, unified_name)

    catalogues: list[dict] = []
    for cat in CWICR_V3_CATALOGUES:
        cache_path = _v3_snapshot_cache_path(cat.region)
        snapshot_cached = cache_path.exists() and cache_path.stat().st_size > 1_000_000
        collection = unified_name if cat.region in unified_regions else cat.collection

        # A national base never lives in a shared language collection, so only
        # its own region in the unified collection says it is loaded.
        if cat.region in unified_regions or (
            cat.collection in server_collections
            and cwicr_unified.collection_layout() != "unified"
            and not base_registry.is_national_region(cat.region)
        ):
            install_status = "loaded"
        elif not cat.available:
            install_status = "coming_soon"
        else:
            install_status = "available"

        catalogues.append(
            {
                "region": cat.region,
                "country_iso": cat.country_iso,
                "city": cat.city,
                "language": cat.language,
                "currency": cat.currency,
                "collection": collection,
                "size_mb": cat.size_mb,
                "positions": catalogue_positions(cat.region)[1],
                "available": cat.available,
                "snapshot_cached": snapshot_cached,
                "install_status": install_status,
            }
        )

    # Sort: loaded → available → coming_soon, then alpha by country_iso
    # within each bucket. The UI can re-sort, but a sensible default
    # surfaces actionable rows at the top.
    _STATUS_ORDER = {"loaded": 0, "available": 1, "installing": 2, "coming_soon": 3}
    catalogues.sort(key=lambda c: (_STATUS_ORDER.get(c["install_status"], 9), c["country_iso"]))

    return {
        "catalogues": catalogues,
        # Distinct positions, each base counted once: all bases, and those loaded here.
        "positions_total": total_positions(),
        "positions_loaded": total_positions(c["region"] for c in catalogues if c["install_status"] == "loaded"),
        # Public-demo flag so the frontend can disable installs and show the
        # "download to self-host" notice. False on every normal install.
        "demo_mode": _demo_mode_enabled(),
        "server": {
            "url": qdrant_url,
            "reachable": server_reachable,
            "total_collections": len(server_collections),
            "v3_collections": sorted(c for c in server_collections if c.endswith("_v3")),
        },
    }


async def _install_v3_region_unified(cat: Any, qdrant_url: str, snapshot_url: str, start: float) -> dict:
    """Install one region into the unified collection, leaving other regions in place."""
    import time

    from app.modules.costs import cwicr_unified
    from app.modules.costs.qdrant_snapshot_loader import SnapshotRestoreError

    try:
        copied = await asyncio.to_thread(
            cwicr_unified.install_region_snapshot,
            qdrant_url=qdrant_url,
            region=cat.region,
            snapshot_url=snapshot_url,
            timeout_s=1500,
        )
    except SnapshotRestoreError as exc:
        hint = _snapshot_error_hint(str(exc))
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            (
                f"Qdrant could not restore the snapshot from {snapshot_url}.\n"
                f"Qdrant said: {exc}" + (f"\nHint: {hint}" if hint else "")
            ),
        ) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, f"Snapshot install failed: {exc}") from exc

    duration = round(time.monotonic() - start, 1)
    collection = cwicr_unified.unified_collection_name()
    logger.info("v3 catalogue install: region=%s collection=%s points=%d", cat.region, collection, copied)
    if copied <= 0:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"Snapshot for {cat.region} restored but held no points. Check Qdrant logs, then retry.",
        )
    return {
        "status": "ok",
        "region": cat.region,
        "collection": collection,
        "snapshot_size_mb": cat.size_mb,
        "duration_seconds": duration,
        "collection_appeared": True,
        "points": copied,
    }


@router.post(
    "/catalogues-v3/{region}/install",
    dependencies=[Depends(RequirePermission("costs.create"))],
)
async def install_v3_catalogue(
    region: str,
    _user_id: CurrentUserId,
) -> dict:
    """Install a DDC v3 BGE-M3 snapshot into Qdrant via recover-from-URL.

    Synchronous: the call returns when the restore completes, which for
    a 400 MB snapshot is typically 5–15 minutes on a decent connection
    (the Qdrant server downloads from HuggingFace and restores inline).
    Returns ``409`` when the catalogue isn't yet published by DDC,
    ``404`` for unknown region ids, ``503`` when no Qdrant server is
    reachable, ``502`` when Qdrant could not fetch or restore the file.

    Implementation note: this endpoint deliberately does NOT use
    Qdrant's multipart ``/snapshots/upload`` because its default
    ``service.max_request_size_mb`` is 32 MB - every v3 BGE-M3 snapshot
    is several times that. The recover-from-URL endpoint
    (``PUT /collections/{name}/snapshots/recover``) has Qdrant download
    the file itself with no body-size ceiling.
    """
    import asyncio
    import time

    from app.modules.costs.cwicr_v3_catalogue import get_catalogue
    from app.modules.costs.qdrant_snapshot_loader import (
        SnapshotRestoreError,
        restore_snapshot_from_url,
        server_collections,
    )

    cat = get_catalogue(region)
    if cat is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Unknown CWICR region: {region}. See GET /catalogues-v3/ for the list.",
        )
    if not cat.available:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"DDC has not yet published the v3 snapshot for {region}. "
            "Track the catalogue in /setup/databases and try again later.",
        )

    # Public demo: block catalogue downloads. Every v3 snapshot is 400-900 MB
    # and the shared demo box (small disk, single core) cannot host them. The
    # demo ships its own small reference cost index; loading additional cost
    # databases is a self-host feature.
    if _demo_mode_enabled():
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Installing cost databases is disabled on the public demo. Each "
            "catalogue is 400+ MB and the demo runs on a small shared box. To "
            "load this region or your own cost data, download and run "
            "OpenConstructionERP on your own machine: pip install openconstructionerp.",
        )

    from app.modules.costs.qdrant_adapter import describe_server_write_mismatch

    qdrant_url = _v3_qdrant_url()
    if not qdrant_url:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            describe_server_write_mismatch()
            or "No Qdrant server configured. Set CWICR_QDRANT_URL and ensure the server "
            "is reachable (docker compose up -d qdrant).",
        )

    start = time.monotonic()

    # Build the public DDC URL the Qdrant server itself will fetch. Two
    # host layouts coexist in the registry:
    #   • Legacy: `<XX>___DDC_CWICR/<region>_workitems_…` lives on
    #     GitHub LFS at _GITHUB_CWICR_BASE_URL.
    #   • Current: `<XX>/<stem>_workitems_…` lives on HuggingFace under
    #     HF_CWICR_BASE_URL. DDC stopped publishing to GitHub LFS in v3
    #     because the LFS bandwidth cap kept getting hit.
    # Detection is on the path shape, not on `cat.region`, so adding new
    # HF rows in cwicr_v3_catalogue.py needs no router changes.
    from app.modules.costs.cwicr_v3_catalogue import HF_CWICR_BASE_URL

    snapshot_url = (
        f"{_GITHUB_CWICR_BASE_URL}/{cat.ddc_path}"
        if "___DDC_CWICR" in cat.ddc_path
        else f"{HF_CWICR_BASE_URL}/{cat.ddc_path}"
    )

    # Restore via the recover-from-URL path. Qdrant's multipart
    # ``snapshots/upload`` endpoint is bounded by
    # ``service.max_request_size_mb`` (default 32 MB) - every BGE-M3 v3
    # snapshot is 400–800 MB and gets rejected with HTTP 500 "An error
    # occurred processing field: snapshot". The recover-from-URL
    # endpoint instead has Qdrant download the file itself with no body
    # size limit, then restore inline. The Qdrant call is synchronous -
    # it returns once the restore finishes (5–15 min on a typical link
    # for 400 MB). We run it in the executor so the event loop stays
    # responsive for other tenants' requests during the wait.
    logger.info(
        "Installing v3 snapshot %s via Qdrant recover-from-URL (~%d MB): %s",
        cat.region,
        cat.size_mb,
        snapshot_url,
    )
    loop = asyncio.get_event_loop()
    from app.modules.costs import cwicr_unified

    if cwicr_unified.writes_unified():
        return await _install_v3_region_unified(cat, qdrant_url, snapshot_url, start)
    try:
        await loop.run_in_executor(
            None,
            lambda: restore_snapshot_from_url(
                qdrant_url=qdrant_url,
                collection_name=cat.collection,
                snapshot_url=snapshot_url,
                # ~25 min budget: HF can be slow to first-byte for cold
                # objects, and the restore step itself is CPU+disk
                # bound on the Qdrant side.
                timeout_s=1500,
            ),
        )
    except SnapshotRestoreError as exc:
        qdrant_err = str(exc)
        hint = _snapshot_error_hint(qdrant_err)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            (
                f"Qdrant could not restore the snapshot from {snapshot_url}.\n"
                f"Qdrant said: {qdrant_err}" + (f"\nHint: {hint}" if hint else "")
            ),
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"Snapshot restore failed: {exc}",
        ) from exc

    # Verify the collection actually registered. Qdrant returns
    # ``result: true`` once the recover RPC finishes, but the
    # ``/collections`` listing is cached briefly so we poll for up to
    # 30s before declaring success. Without this we returned
    # status="ok" while the catalogue stayed listed as "available" in
    # the UI, exactly the "downloads to 100% then nothing happens"
    # symptom.
    appeared = False
    poll_deadline = time.monotonic() + 30.0
    poll_delay = 0.5
    while time.monotonic() < poll_deadline:
        collections_after = await loop.run_in_executor(None, lambda: server_collections(qdrant_url=qdrant_url))
        if cat.collection in collections_after:
            appeared = True
            break
        await asyncio.sleep(poll_delay)
        poll_delay = min(poll_delay * 1.5, 3.0)

    duration = round(time.monotonic() - start, 1)

    logger.info(
        "v3 catalogue install: region=%s collection=%s appeared=%s duration=%.1fs",
        cat.region,
        cat.collection,
        appeared,
        duration,
    )

    if not appeared:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            f"Snapshot recovered but collection {cat.collection!r} did not "
            f"appear on Qdrant after 30s. Check Qdrant server logs and "
            f"disk space, then retry.",
        )

    return {
        "status": "ok",
        "region": cat.region,
        "collection": cat.collection,
        "snapshot_size_mb": cat.size_mb,
        "duration_seconds": duration,
        "collection_appeared": appeared,
    }


# Largest SQL-filtered subset handed to the vector store as an id list. Past
# this the search ranks a wider window and keeps the hits inside the subset.
_VECTOR_PREFILTER_MAX_IDS = 5000
_VECTOR_OVERSAMPLE = 20


def _query_str(value: object) -> str | None:
    """A query parameter's value, or None when the handler is called directly without it."""
    return value if isinstance(value, str) and value else None


@router.get("/vector/search/")
async def semantic_search(
    session: SessionDep,
    _user_id: CurrentUserId,
    q: str = Query(..., min_length=2, max_length=500, description="Natural language query"),
    region: str | None = Query(default=None, description="Filter by region"),
    limit: int = Query(default=25, ge=1, le=500),
    category: str | None = Query(default=None, description="Filter by classification collection"),
    resource_type: str | None = Query(default=None, description="Filter by resource type"),
    classification_path: str | None = Query(default=None, description="Slash-delimited classification prefix"),
    catalog_id: str | None = Query(default=None, description="Filter to one user-owned cost catalog"),
    unit: str | None = Query(default=None, description="Filter by unit"),
    source: str | None = Query(default=None, description="Filter by source"),
    user: CurrentUserPayload = None,  # type: ignore[assignment]
) -> list[dict]:
    """Semantic search using vector similarity.

    Finds cost items whose descriptions are semantically similar
    to the query, even if the exact words don't match.
    E.g. "concrete wall" finds "reinforced partition C30/37".

    Degrades by saying so. When the optional ``[semantic]`` extra is not
    installed, or no embedding model has been fetched, the endpoint answers 503
    with a sentence the caller can show, the way the CWICR search above it
    already does. It used to answer 200 with an empty list, which the grid drew
    as "nothing matched your query": the reader was told their search had no
    results when in truth it had never run. The lexical SQL search
    (``/costs/?q=``) remains the always-available path and the client is
    expected to fall back to it, but a fallback the reader is not told about is
    a different answer wearing the same clothes.

    The raw import text is still never echoed to the caller (NEW-B-105).

    Catalogue, category, classification, unit and source are applied in SQL
    first and only the matching items are ranked (#562). Region is filtered
    inside the vector store as before.
    """
    filters = {
        "category": _query_str(category),
        "resource_type": _query_str(resource_type),
        "classification_path": _query_str(classification_path),
        "unit": _query_str(unit),
        "source": _query_str(source),
    }
    catalog_uuid: uuid.UUID | None = None
    if _query_str(catalog_id):
        try:
            catalog_uuid = uuid.UUID(str(catalog_id))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="catalog_id is not a valid id.") from exc
        payload = user if isinstance(user, dict) else {}
        await CostCatalogService(session).get_owned_catalog(
            catalog_uuid,
            owner_id=_parse_user_uuid(payload.get("sub") or _user_id),
            is_admin=payload.get("role") == "admin",
        )
    region = _query_str(region)
    try:
        from app.core.vector import encode_texts, vector_search

        query_vector = encode_texts([q])[0]
        if catalog_uuid is None and not any(filters.values()):
            hits = vector_search(query_vector, region=region, limit=limit)
            return await cost_scope.visible_hits(session, hits)

        from app.modules.costs.repository import CostItemRepository

        candidates = await CostItemRepository(session).ids_matching(region=region, catalog_id=catalog_uuid, **filters)
        if not candidates:
            return []
        if len(candidates) <= _VECTOR_PREFILTER_MAX_IDS:
            hits = vector_search(query_vector, region=region, limit=limit, ids=candidates)
            return await cost_scope.visible_hits(session, hits)
        wanted = set(candidates)
        # Scope the wide window before truncating, so hidden hits cannot crowd out visible ones.
        wide = vector_search(query_vector, region=region, limit=min(limit * _VECTOR_OVERSAMPLE, 2000))
        wide = await cost_scope.visible_hits(session, wide)
        return [h for h in wide if str(h.get("id")) in wanted][:limit]
    except (ImportError, ModuleNotFoundError, RuntimeError) as exc:
        from app.core.vector import embedder_status

        state = embedder_status()
        logger.info("Semantic search unavailable (%s): %s", state["state"], exc)
        # encode_texts() is the sentence-transformers path, and that one is in
        # requirements-desktop.lock, so the frozen reader is looking at a
        # damaged bundle rather than a lean one. Note this is the opposite
        # constant from the CWICR/Qdrant handler above, which reaches for
        # FlagEmbedding: the two look alike and need different advice.
        from app.core.self_upgrade import repair_hint  # noqa: PLC0415

        raise HTTPException(
            status_code=503,
            detail=(
                "Semantic search is not available on this deployment. "
                + repair_hint("Install the optional extra: pip install openconstructionerp[semantic]")
            ),
            headers={"X-Semantic-State": str(state["state"])},
        ) from exc


# ── Categories (distinct classification.collection values) ───────────────


@router.get("/categories/", response_model=list[str])
async def list_categories(
    session: SessionDep,
    user: CurrentUserPayload,
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
    region: str | None = Query(default=None, description="Filter by region"),
    catalog_id: uuid.UUID | None = Query(default=None, description="Filter to one user-owned cost catalog"),
) -> list[str]:
    """Return distinct classification.collection values. Cached for 30s."""
    cache_key = f"categories_{region or 'all'}"
    now = _time.monotonic()

    from sqlalchemy import distinct, select

    from app.database import engine as _engine
    from app.modules.costs.models import CostItem

    _url = str(_engine.url)
    if "sqlite" in _url:
        collection_expr = json_path_text(CostItem.classification, "$.collection")
    else:
        collection_expr = CostItem.classification["collection"].as_string()

    stmt = (
        select(distinct(collection_expr))
        .where(CostItem.is_active.is_(True))
        .where(collection_expr.isnot(None))
        .where(collection_expr != "")
    )

    if region:
        stmt = stmt.where(CostItem.region == region)

    if catalog_id is not None:
        owner_id = _parse_user_uuid((user or {}).get("sub"))
        is_admin = (user or {}).get("role") == "admin"
        await catalog_service.get_owned_catalog(catalog_id, owner_id=owner_id, is_admin=is_admin)
        stmt = stmt.where(CostItem.catalog_id == catalog_id).order_by(collection_expr)
        return sorted({row[0] for row in (await session.execute(stmt)).all() if row[0]})

    stmt = stmt.order_by(collection_expr)

    # The caller's own catalogues, live; the shared part below is cached.
    own = [row[0] for row in (await session.execute(stmt.where(_private_rows()))).all() if row[0]]
    ts_key = f"{cache_key}:ts"
    if _region_cache.get(cache_key) is not None and now - (_region_cache.get(ts_key) or 0) < _CACHE_TTL:
        return sorted({*_region_cache[cache_key], *own})

    with cost_scope.shared_scope():
        result = await session.execute(stmt)
    cats = [row[0] for row in result.all() if row[0]]
    _region_cache[cache_key] = cats
    _region_cache[ts_key] = now
    return sorted({*cats, *own})


# ── Category tree (4-level classification hierarchy) ─────────────────────


@router.get("/category-tree/", response_model=list[CategoryTreeNode])
async def get_category_tree(
    user: CurrentUserPayload,
    service: CostItemService = Depends(_get_service),
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
    catalog_id: uuid.UUID | None = Query(
        default=None,
        description="Restrict the aggregation to one user-owned cost catalog.",
    ),
    region: str | None = Query(
        default=None,
        description="Restrict the aggregation to a single region (e.g. DE_BERLIN).",
    ),
    depth: int = Query(
        default=4,
        ge=1,
        le=4,
        description=(
            "How many classification levels to return (1..4). The BOQ "
            "'From Database' modal opens with depth=2 to keep the first "
            "paint snappy on cold catalogs; deeper levels are reachable "
            "via the search endpoint's classification_path filter."
        ),
    ),
    parent_path: str | None = Query(
        default=None,
        description=(
            "Optional slash-delimited prefix to scope the aggregation to "
            "a sub-branch (e.g. 'Concrete/Walls'). Lets clients lazily "
            "drill into a node without refetching the whole tree."
        ),
    ),
) -> list[CategoryTreeNode]:
    """Return the classification tree for a region.

    The tree is nested as
    ``collection → department → section → subsection``. NULL / empty
    values at any depth coalesce into the sentinel ``"__unspecified__"``;
    the frontend is expected to localize this label.

    Cached for 5 minutes per (region, depth, parent_path). The cache is
    wiped on any import / delete via ``_invalidate_cost_cache()``, so
    post-import catalogues become visible immediately on the next request.
    """
    # A caller who reads catalogue rows in this scope gets a tree of their own,
    # cached under their id and for a short time only, so a change of role or
    # of ownership is not outlived by it for long. Everyone else shares the
    # cached tree of the shared rows.
    if catalog_id is not None:
        owner_id = _parse_user_uuid((user or {}).get("sub"))
        is_admin = (user or {}).get("role") == "admin"
        await catalog_service.get_owned_catalog(catalog_id, owner_id=owner_id, is_admin=is_admin)
    own = catalog_id is not None or bool(await _private_row_count(service.session, region))
    cache_key = f"tree::{region or '__all__'}::d={depth}::p={parent_path or ''}::c={catalog_id or ''}"
    ttl = _CATEGORY_TREE_CACHE_TTL
    if own:
        cache_key += f"::u={cost_scope.current_caller()}"
        ttl = _OWN_CATEGORY_TREE_CACHE_TTL
    now = _time.monotonic()
    cached = _category_tree_cache.get(cache_key)
    if cached is not None and now - cached.get("ts", 0) < ttl:
        return cached["nodes"]

    if own:
        raw = await service.category_tree(region=region, depth=depth, parent_path=parent_path, catalog_id=catalog_id)
    else:
        with cost_scope.shared_scope():
            raw = await service.category_tree(region=region, depth=depth, parent_path=parent_path)
    nodes = [CategoryTreeNode.model_validate(n) for n in raw]
    _category_tree_cache[cache_key] = {"nodes": nodes, "ts": now}
    return nodes


# ── Available CWICR databases ─────────────────────────────────────────────


@router.get("/available-databases/")
async def list_available_databases() -> list[dict]:
    """List all available CWICR regional databases with their IDs.

    Use these IDs with POST /load-cwicr/{db_id} to import cost data.
    """
    return [
        {"id": db_id, "folder": folder.split("/")[0].replace("___DDC_CWICR", "")}
        for db_id, folder in _GITHUB_CWICR_FILES.items()
    ]


# ── Loaded CWICR databases (with vectorisation status) ────────────────────


@router.get("/loaded-databases/")
async def list_loaded_databases(
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
) -> list[dict]:
    """List CWICR catalogues that are *actually loaded* into the SQL table.

    Returns one entry per region with both the SQL row count and the
    LanceDB vector count, so the Match-panel selector can surface three
    distinct UI states without an extra round-trip:

    * ``count == 0``                              - never happens (the
                                                    catalogue wouldn't be
                                                    listed) but guarded.
    * ``count > 0`` and ``vectorized_count == 0`` - "Catalogue loaded but
                                                    not vectorised yet"
    * ``count > 0`` and ``vectorized_count > 0``  - ready for matching

    Cheap: the SQL count comes from a single ``GROUP BY region`` against
    the indexed ``region`` column; the vector count comes from
    ``vector_count_for_region`` which counts the same ``cost_items`` store
    the ``/vector/index/`` action writes, filtered by the region field, so
    the badge tracks vectorisation progress instead of staying stuck (#170).
    """
    _ = user_id  # auth required via dependency; unused beyond that
    from sqlalchemy import func, select  # noqa: PLC0415

    from app.core.match_service.region_language import language_for  # noqa: PLC0415
    from app.core.vector import vector_count_for_region  # noqa: PLC0415
    from app.modules.costs.models import CostItem  # noqa: PLC0415

    result = await session.execute(
        select(CostItem.region, func.count(CostItem.id).label("cnt"))
        .where(CostItem.is_active.is_(True))
        .where(CostItem.region.isnot(None))
        .where(CostItem.region != "")
        .group_by(CostItem.region)
        .order_by(func.count(CostItem.id).desc())
    )
    out: list[dict] = []
    for region, sql_count in result.all():
        if not region or sql_count <= 0:
            continue
        vectorized = vector_count_for_region(region)
        out.append(
            {
                "id": region,
                "count": int(sql_count),
                "vectorized_count": int(vectorized),
                "ready": vectorized > 0,
                # Lets the /match-elements smart advisor filter by project
                # language without a second round-trip or a frontend mirror
                # of REGION_LANGUAGE.
                "language": language_for(region),
            }
        )
    return out


@router.get("/match-index/", dependencies=[Depends(RequirePermission("costs.list"))])
async def list_match_index(session: SessionDep, user: CurrentUserPayload) -> dict[str, Any]:
    """Imported catalogues and whether each is indexed for CAD-BIM Match.

    Published CWICR catalogues are left out: they ship their own Match index.
    Scoped like ``/catalogs/``: a non-admin sees only catalogues whose rows
    are shared or their own. ``embedder_installed`` and ``indexer_enabled``
    let the page explain up front why the action is unavailable instead of
    failing on click.
    """
    from app.modules.costs import match_index  # noqa: PLC0415

    return {
        "catalogues": await match_index.catalogue_overview(
            session,
            owner_id=_parse_user_uuid((user or {}).get("sub")),
            is_admin=(user or {}).get("role") == "admin",
        ),
        "embedder_installed": match_index.embedder_installed(),
        "indexer_enabled": match_index.indexer_enabled(),
    }


@router.post(
    "/match-index/",
    status_code=202,
    dependencies=[Depends(RequirePermission("costs.create"))],
)
async def request_match_index(
    data: MatchIndexRequest,
    session: SessionDep,
    user: CurrentUserPayload,
) -> dict[str, Any]:
    """Index an imported catalogue for CAD-BIM Match in the background.

    Runs as the ``match_catalogue_indexer`` registry process. Idempotent: a
    catalogue already queued or indexing keeps its job, and a finished one is
    brought up to date (only changed rows are embedded again). Refusals carry
    a ``code`` the page translates, never a raw error.
    """
    from app.modules.costs import match_index  # noqa: PLC0415

    try:
        job = await match_index.request_index(
            session,
            data.region,
            data.language,
            data.country,
            owner_id=_parse_user_uuid((user or {}).get("sub")),
            is_admin=(user or {}).get("role") == "admin",
        )
    except match_index.MatchIndexError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_request", "message": str(exc)}) from exc
    return job.as_dict()


# ── User cost catalogs ─────────────────────────────────────────────────────
#
# A catalog is the user's own named work-and-rate reference book: a
# first-class container with a REQUIRED currency that imported / manually
# created items belong to. Routes are registered BEFORE the ``/{item_id}``
# wildcard below so ``/catalogs/...`` never gets swallowed by it.


def _catalog_response(catalog: Any, item_count: int) -> CostCatalogResponse:
    """Build a CostCatalogResponse with the live item count attached."""
    response = CostCatalogResponse.model_validate(catalog)
    response.item_count = item_count
    return response


@router.post(
    "/catalogs/",
    response_model=CostCatalogResponse,
    status_code=201,
    dependencies=[Depends(RequirePermission("costs.create"))],
)
async def create_cost_catalog(
    data: CostCatalogCreate,
    user_id: CurrentUserId,
    service: CostCatalogService = Depends(_get_catalog_service),
) -> CostCatalogResponse:
    """Create a user-owned cost catalog (name + currency required)."""
    catalog = await service.create_catalog(data, created_by=_parse_user_uuid(user_id), source="manual")
    return _catalog_response(catalog, 0)


@router.get(
    "/catalogs/",
    response_model=list[CostCatalogResponse],
    dependencies=[Depends(RequirePermission("costs.list"))],
)
async def list_cost_catalogs(
    user: CurrentUserPayload,
    service: CostCatalogService = Depends(_get_catalog_service),
) -> list[CostCatalogResponse]:
    """List the caller's own cost catalogs with their active item counts.

    Scoped by ownership (``CostCatalog.created_by``): a non-admin caller
    sees only the catalogs they created; admins see all. This prevents
    cross-tenant disclosure of other users' catalog names / item counts.
    """
    owner_id = _parse_user_uuid((user or {}).get("sub"))
    is_admin = (user or {}).get("role") == "admin"
    catalogs = await service.list_catalogs(owner_id=owner_id, is_admin=is_admin)
    return [_catalog_response(catalog, count) for catalog, count in catalogs]


@router.patch(
    "/catalogs/{catalog_id}",
    response_model=CostCatalogResponse,
    dependencies=[Depends(RequirePermission("costs.update"))],
)
async def update_cost_catalog(
    catalog_id: uuid.UUID,
    data: CostCatalogUpdate,
    user: CurrentUserPayload,
    service: CostCatalogService = Depends(_get_catalog_service),
) -> CostCatalogResponse:
    """Update a catalog's name / description / currency.

    Scoped by ownership (``CostCatalog.created_by``): a non-owner caller
    gets a 404 (existence is not leaked), matching the module convention.
    Admins bypass the ownership check.

    A currency change is rejected (409) while the catalog has items: the
    stored rates are denominated in the old currency and would be silently
    corrupted by a re-label.
    """
    owner_id = _parse_user_uuid((user or {}).get("sub"))
    is_admin = (user or {}).get("role") == "admin"
    await service.get_owned_catalog(catalog_id, owner_id=owner_id, is_admin=is_admin)
    catalog = await service.update_catalog(catalog_id, data)
    return _catalog_response(catalog, await service.count_items(catalog_id))


@router.delete(
    "/catalogs/{catalog_id}",
    dependencies=[Depends(RequirePermission("costs.delete"))],
)
async def delete_cost_catalog(
    catalog_id: uuid.UUID,
    user: CurrentUserPayload,
    mode: str = Query(
        default="keep_items",
        pattern="^(keep_items|delete_items)$",
        description=(
            "keep_items detaches the items (they stay in the global cost table); "
            "delete_items soft-deletes them together with the catalog."
        ),
    ),
    service: CostCatalogService = Depends(_get_catalog_service),
) -> dict[str, Any]:
    """Delete a catalog, either keeping or soft-deleting its items.

    Scoped by ownership (``CostCatalog.created_by``): a non-owner caller
    gets a 404 (existence is not leaked), matching the module convention.
    Admins bypass the ownership check.
    """
    owner_id = _parse_user_uuid((user or {}).get("sub"))
    is_admin = (user or {}).get("role") == "admin"
    await service.get_owned_catalog(catalog_id, owner_id=owner_id, is_admin=is_admin)
    affected = await service.delete_catalog(catalog_id, mode=mode)
    _invalidate_cost_cache()
    return {"deleted": str(catalog_id), "mode": mode, "items_affected": affected}


@router.get(
    "/catalogs/{catalog_id}/export-excel/",
    dependencies=[Depends(RequirePermission("costs.list"))],
)
async def export_cost_catalog_excel(
    catalog_id: uuid.UUID,
    session: SessionDep,
    user: CurrentUserPayload,
    service: CostCatalogService = Depends(_get_catalog_service),
) -> StreamingResponse:
    """Export ONE catalog's items as an Excel file.

    Scoped by ownership (``CostCatalog.created_by``): a non-owner caller
    gets a 404 (existence is not leaked) so this never streams another
    user's rate list. Admins bypass the ownership check.

    Columns: code, description, unit, rate, currency, classification.
    Text cells go through ``_excel_safe`` so user-supplied values can not
    smuggle spreadsheet formulas into the export. Batched fetch keeps
    memory flat for large catalogs.
    """
    from openpyxl import Workbook

    owner_id = _parse_user_uuid((user or {}).get("sub"))
    is_admin = (user or {}).get("role") == "admin"
    catalog = await service.get_owned_catalog(catalog_id, owner_id=owner_id, is_admin=is_admin)

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(title="Catalog")
    ws.append(["Code", "Description", "Unit", "Rate", "Currency", "Classification"])

    batch_size = 1000
    offset = 0
    base_stmt = (
        select(CostItem)
        .where(CostItem.catalog_id == catalog_id, CostItem.is_active.is_(True))
        .order_by(CostItem.code, CostItem.id)
    )
    while True:
        result = await session.execute(base_stmt.offset(offset).limit(batch_size))
        items = result.scalars().all()
        if not items:
            break
        rows: list[list[object]] = []
        for item in items:
            try:
                rate_val: object = float(item.rate)
            except (ValueError, TypeError):
                rate_val = 0
            classification = json.dumps(item.classification, ensure_ascii=False) if item.classification else ""
            rows.append(
                [
                    _excel_safe(item.code),
                    _excel_safe(item.description),
                    _excel_safe(item.unit),
                    rate_val,
                    _excel_safe(item.currency or catalog.currency),
                    _excel_safe(classification),
                ]
            )
        # Serialising the rows into the sheet is pure CPU, so each batch is
        # written in a worker thread while the next query waits on the loop.
        await asyncio.to_thread(_append_rows, ws, rows)
        if len(items) < batch_size:
            break
        offset += batch_size

    output = await asyncio.to_thread(_save_workbook, wb)

    # ASCII slug as the legacy fallback plus RFC 5987 filename* so non-Latin
    # catalog names ("Моя смета 2026") keep their real name in the download.
    slug = _re.sub(r"[^A-Za-z0-9]+", "-", catalog.name).strip("-").lower() or "catalog"
    utf8_name = urllib.parse.quote(f"{catalog.name}.xlsx", safe="")
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": (f"attachment; filename=\"{slug}.xlsx\"; filename*=UTF-8''{utf8_name}")},
    )


# ── Get by ID ─────────────────────────────────────────────────────────────


async def _enforce_item_catalog_ownership(
    item: CostItem,
    user: dict[str, Any] | None,
    catalog_service: CostCatalogService,
) -> None:
    """Reject access to a CostItem bound to a catalog the caller does not own.

    Most ``CostItem`` rows are the intentionally-shared global CWICR
    catalogue (``catalog_id IS NULL``) and stay globally readable/editable
    by anyone holding the relevant ``costs.*`` permission. Rows that DO
    carry a ``catalog_id``, however, belong to a user-owned
    :class:`CostCatalog` (``CostCatalog.created_by``); the catalog-level
    endpoints already lock those to their owner via
    :meth:`CostCatalogService.get_owned_catalog`. This mirrors that gate at
    the item level so the per-item GET/PATCH/DELETE handlers cannot be used
    to read, tamper with, or soft-delete another user's private catalog
    item by guessing its UUID.

    Ownership is masked as a 404 (not 403), matching ``get_owned_catalog``,
    so the response is indistinguishable from a missing catalog and cannot
    be used as a UUID-existence oracle. Admins bypass the check.
    """
    if item.catalog_id is None:
        return
    owner_id = _parse_user_uuid((user or {}).get("sub"))
    is_admin = (user or {}).get("role") == "admin"
    # Raises 404 when the caller is neither the catalog owner nor an admin.
    await catalog_service.get_owned_catalog(item.catalog_id, owner_id=owner_id, is_admin=is_admin)


# The ``:uuid`` convertor is load-bearing, do not drop it back to a bare
# ``{item_id}``. Starlette matches routes in registration order, so an
# unconstrained catch-all here swallows every later single-segment literal
# route in this router - ``/base-catalog`` (registered ~1300 lines below) was
# read as an item id, the UUID parse failed, and the caller got an opaque
# ``400 {"error": "Invalid request"}`` from the path-param sanitiser in
# app.main instead of the catalogue. Constraining the convertor makes the
# literal routes win and turns a genuinely unknown path back into a 404.
@router.get("/{item_id:uuid}")
async def get_cost_item(
    item_id: uuid.UUID,
    user: CostReaderPayloadOptional,
    service: CostItemService = Depends(_get_service),
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
    locale: str | None = Query(
        default=None,
        max_length=10,
        description="Localize CWICR-frozen-German fields (see search endpoint).",
    ),
    accept_language: str | None = Header(default=None, alias="accept-language"),
) -> dict[str, Any]:
    """Get a cost item by ID, with optional locale-specific translation
    of CWICR's frozen-German vocabulary columns (variant_stats,
    classification.category, component units).

    Items in the shared global catalogue (``catalog_id IS NULL``) are
    readable by anyone, matching the public search/autocomplete contract.
    Items bound to a user-owned catalog are scoped to their owner (404 to
    everyone else) so a private catalog's rates can't be read by UUID.
    """
    item = await service.get_cost_item(item_id)
    await _enforce_item_catalog_ownership(item, user, catalog_service)
    response = CostItemResponse.model_validate(item)
    resolved_locale = _resolve_cost_locale(locale, accept_language)
    return _localize_response_payload(response, resolved_locale)


# ── Mass apply preview ──────────────────────────────────────────────────────


class MassApplyPreviewRequest(BaseModel):
    """Request body for ``POST /v1/costs/{id}/apply-preview``.

    ``quantity`` is the length (in the item's own ``unit``, e.g. metres) the
    section is applied to. Accepts a JSON number or numeric string; the
    service coerces it to a non-negative Decimal.
    """

    quantity: Decimal = Field(default=Decimal("1"), ge=0, description="Length quantity in the item's unit.")


@router.post(
    "/{item_id}/apply-preview/",
    response_model=MassApplyPreviewResponse,
    dependencies=[Depends(RequirePermission("costs.read"))],
)
async def preview_mass_apply(
    item_id: uuid.UUID,
    data: MassApplyPreviewRequest,
    user: CostReaderPayloadOptional,
    service: CostItemService = Depends(_get_service),
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
) -> MassApplyPreviewResponse:
    """Preview the effective rate + line total of applying an item to a length.

    Mass-aware: a section priced per tonne / per kg (``mass_basis`` set with
    a positive ``mass_per_unit``) is converted to its effective per-length
    rate (``mass_per_unit * rate / 1000`` for tonnes) and the derived mass is
    returned. A plain per-unit item simply echoes the catalog rate, so the
    same endpoint is safe to call for any item. Read-only; never persists.
    """
    await _enforce_item_catalog_ownership(await service.get_cost_item(item_id), user, catalog_service)
    payload = await service.mass_apply_preview(item_id, data.quantity)
    return MassApplyPreviewResponse.model_validate(payload)


# ── Update ────────────────────────────────────────────────────────────────


@router.patch(
    # Same ``:uuid`` constraint as the read route above, for the same reason.
    "/{item_id:uuid}",
    response_model=CostItemResponse,
    dependencies=[Depends(RequirePermission("costs.update"))],
)
async def update_cost_item(
    item_id: uuid.UUID,
    data: CostItemUpdate,
    user: CurrentUserPayload,
    service: CostItemService = Depends(_get_service),
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
) -> CostItemResponse:
    """Update a cost item.

    Items bound to a user-owned catalog (``catalog_id`` set) are scoped to
    their owner: a non-owner non-admin caller gets a 404 (no write, no
    existence leak) even though they hold ``costs.update``. Global-catalogue
    items (``catalog_id IS NULL``) stay editable by anyone with the
    permission, matching the existing shared-catalogue contract.
    """
    existing = await service.get_cost_item(item_id)
    await _enforce_item_catalog_ownership(existing, user, catalog_service)
    item = await service.update_cost_item(item_id, data)
    return CostItemResponse.model_validate(item)


# ── Delete ────────────────────────────────────────────────────────────────


@router.delete(
    # Same ``:uuid`` constraint as the read route above, for the same reason.
    "/{item_id:uuid}",
    status_code=204,
    dependencies=[Depends(RequirePermission("costs.delete"))],
)
async def delete_cost_item(
    item_id: uuid.UUID,
    user: CurrentUserPayload,
    service: CostItemService = Depends(_get_service),
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
) -> None:
    """Soft-delete a cost item.

    Items bound to a user-owned catalog (``catalog_id`` set) are scoped to
    their owner: a non-owner non-admin caller gets a 404 (no delete, no
    existence leak) even though they hold ``costs.delete``. Global-catalogue
    items (``catalog_id IS NULL``) stay deletable by anyone with the
    permission, matching the existing shared-catalogue contract.
    """
    existing = await service.get_cost_item(item_id)
    await _enforce_item_catalog_ownership(existing, user, catalog_service)
    await service.delete_cost_item(item_id)


# ── Bulk import ───────────────────────────────────────────────────────────


@router.post(
    "/bulk/",
    response_model=list[CostItemResponse],
    status_code=201,
    dependencies=[Depends(RequirePermission("costs.create"))],
)
async def bulk_import_cost_items(
    data: list[CostItemCreate],
    _user_id: CurrentUserId,
    service: CostItemService = Depends(_get_service),
) -> list[CostItemResponse]:
    """Bulk import cost items. Skips duplicates by code."""
    items = await service.bulk_import(data)
    if items:
        _invalidate_cost_cache()
    return [CostItemResponse.model_validate(i) for i in items]


# ── File import (CSV / Excel) ────────────────────────────────────────────

# Column name aliases for flexible matching (all lowercased)
# Header aliases for auto-detecting columns in a user-uploaded catalogue.
# Covers EN, DE and RU so a Russian estimator's Excel (Наименование / Цена /
# Ед.изм / Шифр) maps without a manual step. When auto-detection still misses a
# column (any other language, an unusual header), the import endpoint accepts an
# explicit ``column_map`` from the mapping UI - so import never silently drops a
# column the user needs.
_COST_COLUMN_ALIASES: dict[str, list[str]] = {
    "code": [
        "code",
        "item code",
        "cost code",
        "artikelnummer",
        "art.nr.",
        "item",
        "nr",
        "nr.",
        "no",
        "no.",
        "#",
        "id",
        "position",
        # RU
        "код",
        "шифр",
        "артикул",
        "№",
        "номер",
        "позиция",
        "обоснование",
        # FR / ES / IT / PT / PL / TR
        "réf",
        "référence",
        "código",
        "codice",
        "tariffa",
        "cod.",
        "articolo",
        "codice articolo",
        "numero d'ordine",
        "n. ordine",
        "kod",
        "lp",
        "lp.",
        "poz",
        "partida",
    ],
    "description": [
        "description",
        "beschreibung",
        "desc",
        "text",
        "bezeichnung",
        "item description",
        "name",
        "title",
        # RU
        "наименование",
        "наименование работ",
        "описание",
        "работа",
        "работы",
        "наименование работ и затрат",
        # FR / ES / IT / PT / PL / TR
        "désignation",
        "libellé",
        "descripción",
        "designación",
        "concepto",
        "descrizione",
        "descrizione estesa",
        "descrizione dell'articolo",
        "declaratoria",
        "voce",
        "descrição",
        "opis",
        "nazwa",
        "açıklama",
        "tanım",
    ],
    "unit": [
        "unit",
        "einheit",
        "me",
        "uom",
        "unit of measure",
        "measure",
        # RU
        "ед",
        "ед.",
        "ед.изм",
        "ед. изм.",
        "ед.изм.",
        "единица",
        "единица измерения",
        "изм",
        # FR / ES / IT / PT / PL / TR
        "unité",
        "unidad",
        "ud",
        "unità",
        "um",
        "u.m.",
        "u.m",
        "udm",
        "unità di misura",
        "unita' di misura",
        "unidade",
        "un",
        "jedn",
        "j.m.",
        "birim",
    ],
    "rate": [
        "rate",
        "price",
        "cost",
        "unit rate",
        "unit price",
        "unit cost",
        "ep",
        "einheitspreis",
        "preis",
        "amount",
        "value",
        # RU
        "цена",
        "расценка",
        "стоимость",
        "цена за единицу",
        "цена за ед.",
        "цена за ед",
        "цена ед.",
        "цена/ед",
        "стоимость единицы",
        "стоимость ед.",
        "сметная стоимость",
        "тариф",
        # FR / ES / IT / PT / PL / TR
        "prix",
        "prix unitaire",
        "pu",
        "tarif",
        "coût",
        "precio",
        "precio unitario",
        "importe",
        "coste",
        "prezzo",
        "prezzo unitario",
        "prezzo €",
        "prezzo euro",
        "prezzo (€)",
        "prezzo lordo",
        "importo unitario",
        "costo",
        "importo",
        "preço",
        "custo",
        "cena",
        "stawka",
        "koszt",
        "fiyat",
        "birim fiyat",
        "tutar",
    ],
    "currency": [
        "currency",
        "währung",
        "curr",
        "cur",
        # RU
        "валюта",
        # FR / ES / IT / PT / PL / TR
        "devise",
        "monnaie",
        "moneda",
        "divisa",
        "valuta",
        "moeda",
        "waluta",
        "para birimi",
    ],
    "classification": [
        "classification",
        "din 276",
        "din276",
        "kg",
        "cost group",
        "nrm",
        "masterformat",
        "class",
        "category",
        "group",
        # RU
        "классификация",
        "класс",
        "раздел",
        "гэсн",
        "фер",
        "категория",
        "группа",
    ],
    "resource_type": [
        "resource type",
        "resource_type",
        "resourcetype",
        "cost type",
        "cost_type",
        "costtype",
        "type",
        "kind",
        "typ",
        "kostenart",
        "ressourcentyp",
        "tipo",
        "tipo de recurso",
        "tipo risorsa",
        "type de ressource",
        "тип",
        "тип ресурса",
        "вид ресурса",
    ],
}

# Canonical column keys the importer understands, in display order.
_COST_CANONICAL_COLUMNS: tuple[str, ...] = (
    "code",
    "description",
    "unit",
    "rate",
    "currency",
    "classification",
    "resource_type",
)


def _match_cost_column(header: str) -> str | None:
    """Match a header string to a canonical column name using the alias map.

    Args:
        header: Raw column header text from the uploaded file.

    Returns:
        Canonical column key or None if unrecognised.
    """
    normalised = header.strip().lower()
    for canonical, aliases in _COST_COLUMN_ALIASES.items():
        if normalised in aliases:
            return canonical
    return None


def _resolve_cost_column_map(
    raw_headers: list[Any],
    overrides: dict[str, str] | None = None,
) -> dict[int, str]:
    """Build a {column_index -> canonical_key} map for a header row.

    ``overrides`` (from the mapping UI) maps a canonical key to the exact raw
    header text the user chose; it wins over alias auto-detection so any-language
    columns import correctly. Without an override a column falls back to the
    EN/DE/RU alias map.
    """
    # Normalise overrides to {raw_header_lower -> canonical} for lookup.
    override_by_header: dict[str, str] = {}
    if overrides:
        for canonical, header in overrides.items():
            if canonical in _COST_CANONICAL_COLUMNS and header:
                override_by_header[str(header).strip().lower()] = canonical

    column_map: dict[int, str] = {}
    for idx, hdr in enumerate(raw_headers):
        if hdr is None:
            continue
        key = str(hdr).strip().lower()
        if not key:
            continue
        canonical = override_by_header.get(key) or _match_cost_column(str(hdr))
        if canonical:
            # First column wins for a given canonical key (avoid a later
            # duplicate header silently overwriting the chosen one).
            if canonical not in column_map.values():
                column_map[idx] = canonical
    return column_map


_AMBIGUOUS_DOT_NUMBER = _re.compile(r"[+-]?\d{1,3}\.\d{3}")
_AMBIGUOUS_COMMA_NUMBER = _re.compile(r"[+-]?\d{1,3},\d{3}")
_COMMA_DECIMAL_EVIDENCE = _re.compile(r"\d\.\d{3},\d|\d,\d{1,2}$|\d,\d{4,}$")
_POINT_DECIMAL_EVIDENCE = _re.compile(r"\d,\d{3}\.\d|\d\.\d{1,2}$|\d\.\d{4,}$")


def _is_ambiguous_dot_number(value: Any) -> bool:
    """``"1.234"``: a thousands group in a file that writes a decimal comma, a decimal in one that writes a point."""
    return isinstance(value, str) and _AMBIGUOUS_DOT_NUMBER.fullmatch(_re.sub(r"[^0-9.,+-]", "", value)) is not None


def _rate_dot_convention(rates: Iterator[Any] | Any) -> bool | None:
    """Whether a rate column writes a dot as the thousands separator.

    ``True`` when some cell can only be read with a decimal comma ("1.234,56",
    "12,5"), ``False`` when some can only be read with a decimal point
    ("1,234.56", "12.5"), ``None`` when the column never says: "1.234" then stays
    ambiguous and the import warns about it.
    """
    comma = point = False
    for value in rates:
        if not isinstance(value, str):
            continue
        text = _re.sub(r"[^0-9.,+-]", "", value)
        comma = comma or _COMMA_DECIMAL_EVIDENCE.search(text) is not None
        point = point or _POINT_DECIMAL_EVIDENCE.search(text) is not None
        if comma and point:
            return None
    if comma != point:
        return comma
    return None


def _safe_float(value: Any, default: float = 0.0, *, dot_thousands: bool | None = None) -> float:
    """Parse a value to float, returning *default* on failure.

    Handles strings with comma decimal separators (e.g. "1.234,56" -> 1234.56).
    ``dot_thousands`` is the file's convention (see :func:`_rate_dot_convention`):
    when true a lone "1.234" is one thousand two hundred thirty-four.
    """
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return default
    # Accounting negative: "(1,234.50)" is minus 1234.5, never plus.
    if _re.fullmatch(r"\(.*\d.*\)", text):
        inner = _safe_float(text[1:-1], default=_math.nan, dot_thousands=dot_thousands)
        return default if _math.isnan(inner) else -abs(inner)
    if dot_thousands and _is_ambiguous_dot_number(text):
        return float(_re.sub(r"[^0-9+-]", "", text))
    # The mirror case: a column that writes "1,234.50" reads a lone "1,250" as 1250, not 1.25.
    if dot_thousands is False and _AMBIGUOUS_COMMA_NUMBER.fullmatch(_re.sub(r"[^0-9.,+-]", "", text)):
        return float(_re.sub(r"[^0-9+-]", "", text))
    # Scientific notation ("1E+05") parses directly but would be mangled by
    # the separator stripping below ("1E+05" -> "+05" -> 5), so try the raw
    # string first. Reject non-finite results ("inf", "nan") - those are not
    # rates and must fall through to the default.
    try:
        direct = float(text)
    except (ValueError, TypeError):
        pass
    else:
        if _math.isfinite(direct):
            return direct
    # Strip everything that is not part of the number itself: whitespace
    # thousands separators ("8 500,00" incl. non-breaking/thin spaces),
    # apostrophe thousands ("1'250.00", Swiss), ANY currency symbol or
    # code in any language (₽ € $ £ ₺ ¥ kr zł Kč RUB ...), and percent.
    # Keeping only digits, separators and sign is locale-agnostic, so no
    # currency list to maintain.
    # A unit, year or abbreviation written after the number ("12,5 €/m2",
    # "1 234,56 руб.", "RUB 1,500 (2024)") must not feed digits or a dot into it.
    lead = _re.match(r"[^\d+-]*([+-]?\d(?:[\d\s.,'\u2019\u00a0\u202f]*\d)?)", text)
    if lead and _re.search(r"[^\W_]", text[lead.end() :]):
        text = lead.group(1)
    text = _re.sub(r"[^0-9.,+-]", "", text)
    if not text:
        return default
    # Handle European-style numbers: "1.234,56" -> "1234.56"
    if "," in text and "." in text:
        last_comma = text.rfind(",")
        last_dot = text.rfind(".")
        if last_comma > last_dot:
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        # Comma-only: treat commas as thousands separators ONLY when there
        # are MULTIPLE 3-digit groups ("1,234,567"). A SINGLE comma is
        # always the decimal separator, even with exactly 3 digits after
        # it ("0,500", "12,345") - European 3-decimal rates are far more
        # common in cost files than a lone English thousands group, and
        # inflating a rate 1000x is the worse failure mode. Mixed
        # comma+dot inputs ("1,234.56") are handled by the branch above.
        if text.count(",") > 1 and _re.fullmatch(r"[+-]?\d{1,3}(,\d{3})+", text):
            text = text.replace(",", "")
        else:
            text = text.replace(",", ".")
    elif text.count(".") > 1:
        # Multiple dots can only be thousands groups ("12.345.678").
        text = text.replace(".", "")
    try:
        return float(text)
    except (ValueError, TypeError):
        return default


_MOJIBAKE_MARKS = ("\u00e2\u20ac", "\u00c3\u00a9", "\u00c3\u00bc", "\u00c3\u00b6", "\u00c3\u00a4", "\u00c2\u00b0")


def _repair_mojibake(text: str) -> str:
    """Undo UTF-8 text that was read as Windows-1252 once upstream (an em dash shown as a-circumflex + euro + quote).

    Left unchanged unless the text carries a tell-tale pair and re-decoding is lossless.
    """
    if not any(mark in text for mark in _MOJIBAKE_MARKS):
        return text
    try:
        return text.encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def _cost_csv_encoding(content_bytes: bytes) -> str:
    """The codec to read a price-list CSV with, found without decoding the whole file at once.

    A byte-order mark names UTF-16/32; a file that decodes as UTF-8 from end to end
    (checked chunk by chunk) is UTF-8; anything else is a single-byte code page,
    which the BOQ importer's reader picks from the first 64 KB (Windows-1252, or
    -1250 for Czech/Polish headers).
    """
    import codecs

    from app.modules.boq.importers._encoding import wide_bom_codec
    from app.modules.boq.importers.excel import _decode_csv

    wide = wide_bom_codec(content_bytes)
    if wide is not None:
        return wide
    decoder = codecs.getincrementaldecoder("utf-8-sig")()
    try:
        for start in range(0, len(content_bytes), 1 << 20):
            decoder.decode(content_bytes[start : start + (1 << 20)], final=False)
        decoder.decode(b"", final=True)
        return "utf-8-sig"
    except UnicodeDecodeError:
        pass
    try:
        return _decode_csv(content_bytes[: 1 << 16])[1]
    except UnicodeDecodeError as exc:
        raise ValueError("Unable to decode CSV file -- unsupported encoding") from exc


def _cost_csv_reader(content_bytes: bytes) -> Iterator[list[str]]:
    """Rows of a price-list CSV, decoded and split as the stream is read.

    Excel writes UTF-8 with a mark, UTF-16 for "Unicode text" and the local code
    page for a plain "CSV"; a European file separates fields with ";" and writes a
    decimal comma, which a sniffer working on the first rows alone confuses with a
    delimiter. The delimiter is read from the first 16 KB, a leading ``sep=`` line
    is honoured and skipped.
    """
    from app.modules.boq.importers.excel import _sep_directive, _sniff_delimiter

    encoding = _cost_csv_encoding(content_bytes)
    sample = content_bytes[:20000].decode(encoding, errors="ignore")
    named, sample = _sep_directive(sample)
    delimiter = named or _sniff_delimiter(sample)
    text = io.TextIOWrapper(io.BytesIO(content_bytes), encoding=encoding, errors="replace", newline="")
    rows = csv.reader(text, delimiter=delimiter)
    first = True
    for row in rows:
        if first:
            first = False
            if named and row and row[0].lower().startswith("sep="):
                continue
        yield row


class _CostRows:
    """The data rows of a price-list CSV as a sequence that is read from the bytes each time.

    Nothing is kept: ``for`` walks the file again, so a file of hundreds of
    thousands of rows costs one row of memory, not a list of dicts.
    ``len`` counts once and remembers.
    """

    def __init__(self, content_bytes: bytes, column_map: dict[int, str]) -> None:
        self._content = content_bytes
        self._column_map = column_map
        self._length: int | None = None

    _skip_none = False

    def _data_rows(self) -> Iterator[Any]:
        reader = _cost_csv_reader(self._content)
        next((r for r in reader if any(c.strip() for c in r)), None)  # the header
        yield from reader

    def _cell(self, val: Any) -> Any:
        return val.strip() if isinstance(val, str) else val

    def __iter__(self) -> Iterator[dict[str, Any]]:
        count = 0
        for raw_row in self._data_rows():
            row: dict[str, Any] = {}
            for idx, val in enumerate(raw_row):
                canonical = self._column_map.get(idx)
                if canonical and not (val is None and self._skip_none):
                    row[canonical] = self._cell(val)
            if row:
                count += 1
                yield row
        self._length = count

    def __len__(self) -> int:
        if self._length is None:
            for _ in self:
                pass
        return self._length or 0

    def __bool__(self) -> bool:
        return next(iter(self), None) is not None

    def __getitem__(self, index: int) -> dict[str, Any]:
        import itertools

        if index < 0:
            raise IndexError("negative index")
        try:
            return next(itertools.islice(iter(self), index, None))
        except StopIteration:
            raise IndexError(index) from None


def _parse_cost_rows_from_csv(
    content_bytes: bytes,
    overrides: dict[str, str] | None = None,
) -> tuple[_CostRows, set[str]]:
    """Parse rows from a CSV file for cost import, streaming.

    Returns:
        ``(rows, mapped_keys)`` where ``rows`` is a re-iterable sequence read lazily
        from the bytes and ``mapped_keys`` is the set of canonical column names the
        header row resolved to (auto-detection + overrides), so the caller can
        enforce required-column coverage with a clear error instead of silently
        dropping unmapped columns.
    """
    reader = _cost_csv_reader(content_bytes)
    raw_headers = next((r for r in reader if any(c.strip() for c in r)), None)
    if not raw_headers:
        raise ValueError("CSV file is empty or has no header row")

    column_map = _resolve_cost_column_map(list(raw_headers), overrides)
    return _CostRows(content_bytes, column_map), set(column_map.values())


def _csv_headers_and_sample(content_bytes: bytes, sample: int = 5) -> tuple[list[str], list[list[str]]]:
    """Return (raw_headers, first ``sample`` data rows) for the mapping preview."""
    reader = _cost_csv_reader(content_bytes)
    raw_headers = next((r for r in reader if any(c.strip() for c in r)), None)
    if not raw_headers:
        raise ValueError("CSV file is empty or has no header row")
    rows: list[list[str]] = []
    for raw_row in reader:
        rows.append([str(c) for c in raw_row])
        if len(rows) >= sample:
            break
    return [str(h) for h in raw_headers], rows


class _CostXlsxRows(_CostRows):
    """The data rows of the first sheet of a price-list workbook, read with openpyxl's read-only mode each pass."""

    _skip_none = True

    def _data_rows(self) -> Iterator[Any]:
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(self._content), read_only=True, data_only=True)
        try:
            ws = wb.active
            rows = ws.iter_rows(values_only=True) if ws is not None else iter(())
            next(rows, None)  # the header
            yield from rows
        finally:
            wb.close()

    def _cell(self, val: Any) -> Any:
        return val


def _parse_cost_rows_from_excel(
    content_bytes: bytes,
    overrides: dict[str, str] | None = None,
) -> tuple[_CostRows, set[str]]:
    """Parse rows from an Excel (.xlsx) file for cost import, streaming.

    Returns ``(rows, mapped_keys)`` - see :func:`_parse_cost_rows_from_csv`.
    """
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(content_bytes), read_only=True, data_only=True)
    try:
        ws = wb.active
        if ws is None:
            raise ValueError("Excel file has no worksheets")
        raw_headers = next(ws.iter_rows(values_only=True), None)
    finally:
        wb.close()
    if not raw_headers:
        raise ValueError("Excel file is empty or has no header row")

    column_map = _resolve_cost_column_map(list(raw_headers), overrides)
    return _CostXlsxRows(content_bytes, column_map), set(column_map.values())


def _excel_headers_and_sample(content_bytes: bytes, sample: int = 5) -> tuple[list[str], list[list[str]]]:
    """Return (raw_headers, first ``sample`` data rows) for the mapping preview."""
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(content_bytes), read_only=True, data_only=True)
    ws = wb.active
    if ws is None:
        raise ValueError("Excel file has no worksheets")
    rows_iter = ws.iter_rows(values_only=True)
    raw_headers = next(rows_iter, None)
    if not raw_headers:
        wb.close()
        raise ValueError("Excel file is empty or has no header row")
    rows: list[list[str]] = []
    for raw_row in rows_iter:
        rows.append(["" if c is None else str(c) for c in raw_row])
        if len(rows) >= sample:
            break
    wb.close()
    return ["" if h is None else str(h) for h in raw_headers], rows


def _validate_cost_upload(content: bytes, filename: str) -> bool:
    """Run the size + magic-byte gate on an upload; return True if CSV.

    Shared by preview and import so both reject renamed binaries identically.
    Raises HTTPException on any violation.
    """
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is empty.")
    if len(content) > _MAX_COST_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=(
                f"Uploaded file is too large ({len(content) / (1024 * 1024):.1f} MB > "
                f"{_MAX_COST_UPLOAD_BYTES / (1024 * 1024):.0f} MB limit). Split the catalogue into smaller batches."
            ),
        )
    head = content[:SIGNATURE_BYTES_REQUIRED]
    signature = detect_signature(head)
    is_csv = filename.endswith(".csv")
    if is_csv:
        # A genuine CSV is plain text and carries no magic-byte signature
        # (``detect`` returns None). ANY recognised signature - including
        # "xml" - means the .csv is really a binary / structured container
        # with a renamed extension, so reject it. XML payloads belong on the
        # .xlsx path, not here.
        if signature is not None:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=f"File extension is .csv but the content is a {signature} container. Re-upload as a real CSV.",
            )
        if b"\x00" in head:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="CSV upload contains NUL bytes - likely a binary file with a renamed extension.",
            )
    else:
        try:
            require_signature(head, _ALLOWED_COST_IMPORT_SIGNATURES, filename=filename)
        except FileSignatureMismatch as exc:
            raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)) from exc
        # Zip-bomb gate for OOXML containers: sum the DECLARED uncompressed
        # sizes before openpyxl inflates anything. Legacy OLE .xls is not a
        # zip - BadZipFile falls through and the signature gate above stays
        # the authority for those.
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                infos = zf.infolist()
                if len(infos) > _MAX_COST_ZIP_ENTRIES:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            f"Excel archive contains {len(infos)} entries "
                            f"(> {_MAX_COST_ZIP_ENTRIES} limit) - not a valid workbook."
                        ),
                    )
                total_uncompressed = sum(info.file_size for info in infos)
                if total_uncompressed > _MAX_COST_ZIP_UNCOMPRESSED_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail=(
                            f"Excel archive decompresses to "
                            f"{total_uncompressed / (1024 * 1024):.0f} MB "
                            f"(> {_MAX_COST_ZIP_UNCOMPRESSED_BYTES / (1024 * 1024):.0f} MB limit). "
                            f"Split the catalogue into smaller batches."
                        ),
                    )
        except zipfile.BadZipFile:
            pass
    return is_csv


@router.post(
    "/import/preview/",
    dependencies=[Depends(RequirePermission("costs.create"))],
)
async def preview_cost_file(
    user: CurrentUserPayload,
    file: UploadFile = File(..., description="Excel (.xlsx) or CSV (.csv) file"),
    catalog_id: str | None = Form(
        default=None,
        description="Optional target catalog UUID; echoed back with its name/currency so the import UI can confirm the destination.",
    ),
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
) -> dict[str, Any]:
    """Inspect an uploaded catalogue and return its columns + a suggested mapping.

    The mapping UI calls this first: it shows the file's real headers and a few
    sample rows next to a suggested column->field mapping (auto-detected in
    EN/DE/RU). The user confirms or corrects the mapping, then calls
    ``/import/file/`` with the chosen ``column_map`` so columns in any language
    import correctly instead of being silently dropped.

    ``has_currency_column`` tells the UI whether the file carries its own
    currency values - when it does not, importing into a NEW catalog requires
    an explicit ``catalog_currency``.
    """
    filename = (file.filename or "").lower()
    if not filename.endswith((".xlsx", ".csv", ".xls")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Please upload an Excel (.xlsx) or CSV (.csv) file.",
        )
    content = await file.read(_MAX_COST_UPLOAD_BYTES + 1)
    is_csv = _validate_cost_upload(content, filename)
    try:
        headers, sample = _csv_headers_and_sample(content) if is_csv else _excel_headers_and_sample(content)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Failed to read file: {exc}") from exc
    except Exception as exc:  # noqa: BLE001
        logger.warning("Cost preview parse failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not read the file headers. Check that the first row contains column names.",
        ) from exc

    # Suggested mapping: canonical field -> the raw header we auto-detected.
    detected = _resolve_cost_column_map(headers, None)
    suggested: dict[str, str] = {}
    for idx, canonical in detected.items():
        if canonical not in suggested and idx < len(headers):
            suggested[canonical] = headers[idx]

    # Echo the target catalog (when given) so the UI can confirm the
    # destination + default currency before the user hits import.
    catalog_info: dict[str, str] | None = None
    if catalog_id:
        try:
            catalog_uuid = uuid.UUID(catalog_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"catalog_id is not a valid UUID: {catalog_id!r}",
            ) from exc
        # Ownership gate: echoing a catalog's name/currency must require the
        # caller to own it (or be admin), matching the import endpoint. The
        # unscoped get_catalog used here leaked any catalog's name + currency to
        # any holder of costs.create who guessed its UUID.
        owner_uuid = _parse_user_uuid((user or {}).get("sub"))
        is_admin = (user or {}).get("role") == "admin"
        catalog = await catalog_service.get_owned_catalog(catalog_uuid, owner_id=owner_uuid, is_admin=is_admin)
        catalog_info = {"id": str(catalog.id), "name": catalog.name, "currency": catalog.currency}

    return {
        "headers": headers,
        "sample_rows": sample,
        "suggested_map": suggested,
        "target_fields": list(_COST_CANONICAL_COLUMNS),
        # Import rejects files where the mapping does not cover description
        # AND rate - surface that contract to the mapping UI up front.
        "required_fields": ["description", "rate"],
        "has_currency_column": "currency" in detected.values(),
        "catalog": catalog_info,
    }


# Parsed rows turned into schema objects before they are handed to the service.
#
# The upload is capped at ``_MAX_COST_UPLOAD_BYTES``, which is 100 MB of CSV -
# comfortably over a million rows. Building a ``CostItemCreate`` for every one
# of them before the first insert meant the whole file existed three times over
# at the peak: the parsed row dicts, the schema objects made from them, and the
# ORM instances the service made from those. On a server with 3 GB of RAM the
# kernel kills the process there, and because the kill is a SIGKILL the operator
# sees a server that stopped rather than an import that failed.
#
# Handing the rows over in slices removes the middle one of those three: the
# schema objects now live only as long as the slice. The parsed rows above are
# still whole-file resident - narrowing that changes what the endpoint can
# report, since ``total_rows`` is their count.
_IMPORT_HANDOVER_ROWS = 2000

# What the import promises about a run that does not finish, named so the caller
# reads it off the response instead of inferring it. ``atomic`` means every row
# lands or none does; there is no resume point to report because there is never
# a partial state to resume from.
_IMPORT_DURABILITY = "atomic"


async def _discard_failed_import(
    service: CostItemService,
    catalog_service: CostCatalogService,
    created_catalog_id: uuid.UUID | None,
) -> None:
    """Undo a cost-file import that failed part-way through.

    The staged rows go with the transaction. The request-scoped session rolls it
    back on the way out anyway; doing it here makes the discard a property of
    this endpoint rather than of its caller, and it is what lets the catalog
    cleanup below run in a transaction of its own.

    ``create_catalog`` commits, on the SAME session the import then writes
    through (both service dependencies resolve one ``SessionDep`` per request),
    so a catalog created inline for this upload outlives the rollback that
    removes its rows. That is not merely untidy: the name is taken now, and the
    name-availability gate refuses the next attempt at the same upload with a
    409. So an import that promises all-or-nothing has to remove it. Only a
    catalog this request created is touched - one the caller addressed by
    ``catalog_id`` existed before the upload and is not ours to delete.

    Best effort throughout: a failure while cleaning up must not replace the
    error that caused it, which is the one the caller needs to read.

    Args:
        service: The cost item service, read for the session it holds.
        catalog_service: Used to remove the catalog this request created.
        created_catalog_id: Id of that catalog, or ``None`` when the upload
            targeted an existing one. Passed as an id rather than as the ORM
            instance on purpose - ``rollback`` expires the instance, and
            reading an attribute off it afterwards would need a lazy refresh
            this context cannot perform.
    """
    session = getattr(service, "session", None)
    if session is not None:
        try:
            await session.rollback()
        except Exception:
            logger.exception("Could not roll back a failed cost import")
            return
    if created_catalog_id is None or catalog_service is None:
        return
    try:
        await catalog_service.delete_catalog(created_catalog_id)
    except Exception:
        logger.exception("Could not remove the catalog a failed cost import created")


@router.post(
    "/import/file/",
    dependencies=[Depends(RequirePermission("costs.create"))],
)
async def import_cost_file(
    user: CurrentUserPayload,
    file: UploadFile = File(..., description="Excel (.xlsx) or CSV (.csv) file"),
    column_map: str | None = Form(
        default=None,
        description='Optional JSON mapping of canonical field to raw header, e.g. {"description":"Наименование","rate":"Цена"}.',
    ),
    catalog_id: str | None = Form(
        default=None,
        description="Import into this EXISTING catalog (UUID). Mutually exclusive with catalog_name.",
    ),
    catalog_name: str | None = Form(
        default=None,
        description=(
            "Create a NEW catalog with this name and import into it. Also stamped "
            "as the items' region tag so they are findable as one database."
        ),
    ),
    catalog_currency: str | None = Form(
        default=None,
        description=(
            "ISO 4217 currency of the new catalog. REQUIRED with catalog_name when "
            "the file has no mapped currency column."
        ),
    ),
    service: CostItemService = Depends(_get_service),
    catalog_service: CostCatalogService = Depends(_get_catalog_service),
) -> dict[str, Any]:
    """Import cost items from an Excel or CSV file upload.

    Accepts a multipart file upload. The file must be .xlsx or .csv.

    Expected columns (flexible auto-detection):
    - **Code / Item Code / Nr.** -- unique cost item code (auto-generated when missing)
    - **Description / Beschreibung / Text** -- description (required)
    - **Unit / Einheit / ME** -- unit of measurement
    - **Rate / Price / Cost / EP** -- unit rate or price (required)
    - **Currency / Wahrung** -- currency code (defaults to the catalog currency)
    - **Classification / DIN 276 / KG** -- classification code

    The mapping (auto-detection + user ``column_map``) MUST cover
    ``description`` and ``rate`` - otherwise the import is rejected with
    422 instead of silently importing rows with empty text or zero rates.

    Catalog targeting: pass ``catalog_id`` to import into an existing
    catalog, or ``catalog_name`` (+ ``catalog_currency`` when the file has
    no currency column) to create one inline. Rows without a currency
    inherit the catalog currency; rows carrying a DIFFERENT currency are
    imported as-is and counted in ``mixed_currency_count``.

    Returns:
        Summary with counts of imported, skipped, and error details per row.
    """
    # Validate file extension (advisory - magic-byte gate below is the
    # real check; extensions are attacker-controlled).
    filename = (file.filename or "").lower()
    if not filename.endswith((".xlsx", ".csv", ".xls")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Please upload an Excel (.xlsx) or CSV (.csv) file.",
        )

    # Read file content
    content = await file.read(_MAX_COST_UPLOAD_BYTES + 1)
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    # Size cap + magic-byte gate (shared with the preview endpoint): a renamed
    # binary can't exhaust memory on the openpyxl path or slip past the .csv/.exe
    # vector.
    is_csv_request = _validate_cost_upload(content, filename)

    # An explicit column_map from the mapping UI overrides alias auto-detection,
    # so headers in any language (Russian, French, ...) import instead of being
    # dropped. Tolerate a malformed map by ignoring it rather than 500-ing.
    overrides: dict[str, str] | None = None
    if column_map:
        try:
            parsed_map = json.loads(column_map)
            if isinstance(parsed_map, dict):
                overrides = {str(k): str(v) for k, v in parsed_map.items() if v}
        except (ValueError, TypeError):
            logger.warning("Ignoring malformed column_map on cost import")

    # Parse rows based on file type
    try:
        if filename.endswith(".xlsx") or filename.endswith(".xls"):
            rows, mapped_keys = _parse_cost_rows_from_excel(content, overrides)
        else:
            rows, mapped_keys = _parse_cost_rows_from_csv(content, overrides)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to parse file: {exc}",
        )
    except Exception as exc:
        logger.exception("Unexpected error parsing cost import file: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to parse file. Please check the format and try again.",
        )

    # Required-column gate: silently importing a file whose mapping missed the
    # description or rate column produces rows of empty text / zero prices, so
    # reject with an actionable message instead. Other columns stay optional.
    missing_required = [key for key in ("description", "rate") if key not in mapped_keys]
    if missing_required:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Required column(s) not mapped: {', '.join(missing_required)}. "
                f"Neither auto-detection nor your column mapping covered them. "
                f"Use the import preview to map a file column to each of "
                f"'description' and 'rate', then retry."
            ),
        )

    if not rows:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No data rows found in file. Check that the first row contains column headers.",
        )

    # ── Resolve the target catalog ─────────────────────────────────────────
    #
    # Either an existing catalog (catalog_id) or a new one created inline
    # (catalog_name [+ catalog_currency]). The catalog currency is the
    # default for rows that carry none of their own.
    if catalog_id and catalog_name and catalog_name.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Pass either catalog_id (existing catalog) or catalog_name (new catalog), not both.",
        )

    owner_uuid = _parse_user_uuid((user or {}).get("sub"))
    is_admin = (user or {}).get("role") == "admin"

    catalog: Any = None
    if catalog_id:
        try:
            catalog_uuid = uuid.UUID(catalog_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"catalog_id is not a valid UUID: {catalog_id!r}",
            ) from exc
        # Ownership gate: importing into an EXISTING catalog requires the
        # caller to own it (or be an admin). A non-owner gets a 404 so the
        # catalog's existence is not leaked, matching the module convention.
        catalog = await catalog_service.get_owned_catalog(
            catalog_uuid,
            owner_id=owner_uuid,
            is_admin=is_admin,
        )
    elif catalog_name and catalog_name.strip():
        file_has_currency = "currency" in mapped_keys
        resolved_currency = (catalog_currency or "").strip().upper()
        if not resolved_currency and file_has_currency:
            # Derive the catalog currency from the file: the most common
            # non-empty currency value across the parsed rows.
            counts: dict[str, int] = {}
            for row in rows:
                value = str(row.get("currency", "")).strip().upper()
                if value:
                    counts[value] = counts.get(value, 0) + 1
            if counts:
                resolved_currency = max(counts, key=lambda k: counts[k])
        if not resolved_currency:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "catalog_currency is required when creating a new catalog from a "
                    "file that has no mapped currency column. Pass a 3-letter ISO 4217 "
                    "code (e.g. EUR, USD)."
                ),
            )
        try:
            create_payload = CostCatalogCreate(
                name=catalog_name.strip(),
                currency=resolved_currency,
                description=None,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid catalog_currency {resolved_currency!r}: expected a 3-letter ISO 4217 code.",
            ) from exc
        catalog = await catalog_service.create_catalog(
            create_payload,
            created_by=owner_uuid,
            source="import",
        )

    # A user-supplied catalogue name groups the imported rows under one findable
    # region so the user sees their own catalogue (instead of items vanishing
    # into an unnamed bucket). Sanitised to a short region tag. When importing
    # into an existing catalog, its name plays the same role.
    catalog_region: str | None = None
    if catalog is not None:
        catalog_region = str(catalog.name).strip()[:50] or None
    elif catalog_name and catalog_name.strip():
        catalog_region = catalog_name.strip()[:50]

    # Read the id now, while the instance is live. ``_discard_failed_import``
    # rolls the session back before it gets here, which expires the instance,
    # and ``catalog.id`` after that is a lazy refresh this context cannot run.
    # ``catalog_id`` on the request distinguishes the two cases exactly: it is
    # set only when the caller named an EXISTING catalog, so a value here means
    # this request created the catalog and may therefore remove it again.
    created_catalog_id: uuid.UUID | None = None
    if catalog is not None and not catalog_id:
        created_catalog_id = catalog.id

    # Convert rows to CostItemCreate objects and import via service in bounded
    # slices (see ``_IMPORT_HANDOVER_ROWS``) rather than building the whole file
    # first.
    items_to_import: list[CostItemCreate] = []
    handed_over = 0
    imported_count = 0
    skipped = 0
    errors: list[dict[str, Any]] = []
    auto_code = 1
    # Auto-generated codes are salted with a request-unique prefix: a bare
    # counter restarts at 1 per request, so a second code-less file into the
    # same catalog would dedupe against the first and silently import 0 rows.
    auto_code_salt = uuid.uuid4().hex[:6]
    mixed_currency_count = 0
    rate_parse_failures = 0
    missing_unit_count = 0
    missing_unit_rows: list[str] = []
    # One pass over the rate column settles whether a dot there is a thousands
    # separator; a "1.234" the column cannot settle is imported as written and reported.
    rate_dot_convention = _rate_dot_convention(row.get("rate") for row in rows)
    ambiguous_rates: list[str] = []
    unknown_types: dict[str, int] = {}

    # The import is ATOMIC, and this is where that is decided rather than
    # inherited. Nothing below commits: ``bulk_import`` adds and flushes, and
    # the request-scoped session (``app.dependencies.get_session``) commits once
    # when this endpoint returns and rolls back when it raises. So a failure
    # halfway leaves none of the earlier slices behind - and the caller is told
    # which of the two happened instead of having to guess how far it got.
    #
    # Resumable was the alternative and was rejected. A cost base that is half
    # loaded prices every number downstream of it off an incomplete catalogue -
    # region totals, the resource-sheet seed, the reprice - and nothing on the
    # rows themselves says which part is missing, so the user cannot tell a
    # cheap region from a truncated one. Re-uploading the same file is already
    # safe (duplicate codes are skipped), which is most of what resuming would
    # have bought.
    #
    # ``raise`` in the handler, never ``return``: returning normally after a
    # slice has flushed hands the session back to the dependency, which commits
    # it, and the atomic import quietly becomes the partial one this guards
    # against.
    try:
        for row_idx, row in enumerate(rows, start=2):
            try:
                code = str(row.get("code", "")).strip()
                description = _repair_mojibake(str(row.get("description", "")).strip())

                # Skip rows without both code and description
                if not code and not description:
                    skipped += 1
                    continue

                # Auto-generate code if missing
                if not code:
                    code = f"IMPORT-{auto_code_salt}-{auto_code:04d}"
                auto_code += 1

                # Skip obvious summary rows
                desc_lower = description.lower()
                if desc_lower in (
                    "total",
                    "grand total",
                    "summe",
                    "gesamt",
                    "gesamtsumme",
                    "subtotal",
                    "zwischensumme",
                ):
                    skipped += 1
                    continue

                # A row with no unit still imports (a catalogue line needs one) as ``pcs``,
                # but it is reported so nobody prices it believing the unit was read.
                unit = str(row.get("unit", "")).strip()
                unit_missing = not unit
                if unit_missing:
                    unit = "pcs"
                    if len(missing_unit_rows) < 20:
                        missing_unit_rows.append(code)
                    missing_unit_count += 1

                # Parse rate. NaN sentinel distinguishes "value present but
                # unparseable" from a genuine 0 - _safe_float itself never
                # returns NaN (non-finite direct parses fall to the default).
                raw_rate = row.get("rate")
                if rate_dot_convention is None and _is_ambiguous_dot_number(raw_rate):
                    ambiguous_rates.append(str(raw_rate).strip())
                rate = _safe_float(raw_rate, default=_math.nan, dot_thousands=rate_dot_convention)
                if _math.isnan(rate):
                    if raw_rate is not None and str(raw_rate).strip():
                        rate_parse_failures += 1
                    rate = 0.0
                if rate < 0:
                    raise ValueError(f"Rate {str(raw_rate).strip()!r} is negative; a unit rate must be 0 or more")

                # Parse currency - empty if absent, never country-default. Inside
                # a catalog, an empty row currency inherits the CATALOG currency;
                # a different non-empty currency is kept as-is but counted so the
                # caller can surface a mixed-currency warning.
                currency = str(row.get("currency", "")).strip().upper()
                if catalog is not None:
                    if not currency:
                        currency = catalog.currency
                    elif currency != catalog.currency:
                        mixed_currency_count += 1

                # Build classification
                classification: dict[str, str] = {}
                class_value = str(row.get("classification", "")).strip()
                if class_value:
                    classification["code"] = class_value

                # Resource type: labour / material / equipment from a "type" column.
                # A value that names none is stored as material and reported.
                raw_type = str(row.get("resource_type", "")).strip()
                if raw_type:
                    parsed_type = parse_resource_type(raw_type)
                    if parsed_type is None:
                        unknown_types[raw_type] = unknown_types.get(raw_type, 0) + 1
                        parsed_type = "material"
                    classification["resource_type"] = parsed_type

                items_to_import.append(
                    CostItemCreate(
                        code=code,
                        description=description,
                        unit=unit,
                        rate=rate,
                        currency=currency,
                        source="file_import",
                        classification=classification,
                        region=catalog_region,
                        catalog_id=catalog.id if catalog is not None else None,
                    )
                )

            except Exception as exc:
                errors.append(
                    {
                        "row": row_idx,
                        "error": str(exc),
                        "data": {k: str(v)[:100] for k, v in row.items()},
                    }
                )
                logger.warning("Cost import error at row %d: %s", row_idx, exc)

            # Hand the slice over as soon as it is full, outside the per-row
            # ``except`` so a failure in the import is never mis-recorded as a
            # parse error against whichever row happened to fill the slice.
            if len(items_to_import) >= _IMPORT_HANDOVER_ROWS:
                handed_over += len(items_to_import)
                imported_count += len(await service.bulk_import(items_to_import))
                items_to_import.clear()

        # Bulk import via service (handles duplicate detection). Whatever the loop
        # did not fill a slice with lands here; both counts accumulate across the
        # slices, so the reported totals are the same numbers a single hand-over
        # produced.
        if items_to_import:
            handed_over += len(items_to_import)
            imported_count += len(await service.bulk_import(items_to_import))
            items_to_import.clear()
    except HTTPException:
        # Already a stated outcome, so it keeps its own status and message
        # rather than being restated as a durability failure. Every gate that
        # raises one fires before the first row is staged - but if one ever
        # arrives from further in, the staged rows and the catalog created for
        # them still have to go, so that case is handled rather than assumed
        # away.
        if handed_over:
            await _discard_failed_import(service, catalog_service, created_catalog_id)
        raise
    except Exception as exc:
        logger.exception("Cost file import failed after %d staged rows", handed_over)
        await _discard_failed_import(service, catalog_service, created_catalog_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "message": (
                    "The import failed and was rolled back. No cost items were imported. "
                    "The same file can be uploaded again unchanged."
                ),
                "durability": _IMPORT_DURABILITY,
                "imported": 0,
                "rows_discarded": handed_over,
                "total_rows": len(rows),
                "error": str(exc)[:500],
            },
        ) from exc
    skipped_by_duplicate = handed_over - imported_count

    logger.info(
        "Cost file import complete: imported=%d, skipped=%d (empty) + %d (duplicate), errors=%d",
        imported_count,
        skipped,
        skipped_by_duplicate,
        len(errors),
    )

    if imported_count:
        _invalidate_cost_cache()

    return {
        "imported": imported_count,
        "skipped": skipped + skipped_by_duplicate,
        "errors": errors,
        "total_rows": len(rows),
        # Which durability the run had, stated rather than implied. On this
        # path it is also the proof that the run finished: an import that died
        # part-way never reaches here, and says the same word in its error
        # detail alongside the count of rows it threw away.
        "durability": _IMPORT_DURABILITY,
        "catalog": catalog_region,
        "catalog_id": str(catalog.id) if catalog is not None else None,
        "catalog_currency": catalog.currency if catalog is not None else None,
        # Rows whose own currency differs from the catalog currency. Imported
        # as-is (never silently rewritten) - this is a warning, not a block.
        "mixed_currency_count": mixed_currency_count,
        # Rows whose rate cell held a value that could not be parsed to a
        # number (imported with rate 0). Surfaced as a warning, not a block.
        "rate_parse_failures": rate_parse_failures,
        # Rows with no unit, imported as ``pcs``: the unit was assumed, not read.
        "missing_unit_count": missing_unit_count,
        "warnings": (
            [
                {
                    "code": "missing_unit",
                    "count": missing_unit_count,
                    "examples": missing_unit_rows[:5],
                    "message": "Some rows have no unit and were imported as pcs. Check their units before pricing with them.",
                }
            ]
            if missing_unit_count
            else []
        )
        + (
            [
                {
                    "code": "ambiguous_rate_separator",
                    "count": len(ambiguous_rates),
                    "examples": ambiguous_rates[:5],
                    "message": (
                        "Rates like '1.234' were read as a decimal point; nothing else in the rate column "
                        "shows whether a dot separates thousands. Check them or write the rates with a decimal comma."
                    ),
                }
            ]
            if ambiguous_rates
            else []
        )
        + (
            [
                {
                    "code": "unknown_resource_type",
                    "count": sum(unknown_types.values()),
                    "examples": list(unknown_types)[:5],
                    "message": (
                        "Some type values are not labor, material, equipment, subcontractor or other. "
                        "They were imported as material."
                    ),
                }
            ]
            if unknown_types
            else []
        ),
    }


# ── Load CWICR database from local DDC Toolkit ──────────────────────────────

# GitHub repository info for downloading CWICR parquet files
_GITHUB_CWICR_BASE_URL = "https://github.com/datadrivenconstruction/OpenConstructionEstimate-DDC-CWICR/raw/main"

# Mapping from db_id to the work-item parquet path under the CWICR repo, built
# from the single-source base registry (app.modules.costs.base_registry) so this
# map, the resource-catalog folder map in app.modules.catalog.router and the
# /base-catalog API can never drift. The registry carries the current nested
# layout: the 30 global-CWICR markets live under CIS-Russia-GESN-FER-TER/ and
# each national base under its own folder. CA_TORONTO is the canonical internal
# id for Canada (demo packs, the batimatech-ca partner pack, region_language); it
# shares the EN/Toronto parquet so load-cwicr resolves it instead of 404ing.
_GITHUB_CWICR_FILES: dict[str, str] = base_registry.github_workitems_files()
_GITHUB_CWICR_FILES.setdefault("CA_TORONTO", _GITHUB_CWICR_FILES["ENG_TORONTO"])

# Per-language work-item parquets of the national bases, keyed by the
# ``<region>_<lang>`` pseudo-region (e.g. ``ZH_CHINA_ru``). Kept separate from
# ``_GITHUB_CWICR_FILES`` so these translations are downloadable for a market
# language swap but never surface in the ``/available-databases`` region list.
_GITHUB_CWICR_LANG_FILES: dict[str, str] = base_registry.national_language_workitems_files()

# Which language each loaded national base's text is in, and which market it is
# priced into, live in the database (``app.modules.costs.base_state``), not here:
# a process-local dict was forgotten by a restart and never seen by a second
# worker, so a re-selected market could skip a swap the rows still needed.

# Why the last text swap of a base did not land, for the error a caller shows.
# Set only by the swap that failed, so a stale download error from an unrelated
# earlier attempt is never offered as the reason. Process-local on purpose: it
# is read back by the same request that set it.
_LAST_TEXT_SWAP_ERROR: dict[str, str] = {}


# CostItem columns the language swap rewrites - the text-bearing ones only.
# Deliberately excludes ``rate``/``currency`` (the market reprice owns those),
# ``descriptions`` (the separate multilang map) and the identity columns.
# ``components`` is text AND price: it carries each resource's name and also its
# unit rate and cost as the language file has them. The market reprice that
# follows a swap rewrites those prices again from the sheet.
_TRANSLATED_TEXT_COLS: tuple[str, ...] = ("description", "unit", "classification", "components", "tags")

# What a return to the home market copies back from the base's own parquet: the
# text, plus the rate and its breakdown. ``currency`` is not here because the
# parquet has none (the importer derives it from the region id, which a staging
# region does not carry), so the restore sets it from the base region instead.
_HOME_RESTORE_COLS: tuple[str, ...] = (*_TRANSLATED_TEXT_COLS, "rate", "metadata")

CWICR_SEARCH_PATHS = [
    "../../DDC_Toolkit/pricing/data/excel",
    "../DDC_Toolkit/pricing/data/excel",
    "../../WORLD_COST_BASES",
    "../WORLD_COST_BASES",
    "WORLD_COST_BASES",
    str(Path.home() / "DDC_Toolkit" / "pricing" / "data" / "excel"),
    str(Path.home() / "Desktop" / "CodeProjects" / "DDC_Toolkit" / "pricing" / "data" / "excel"),
    str(Path.home() / "Desktop" / "CodeProjects" / "ERP_26030500" / "WORLD_COST_BASES"),
]

_LOCAL_CWICR_FILE_ALIASES: dict[str, tuple[str, ...]] = {
    # The canonical local export is still named `TR_*`, while the product id
    # must distinguish it from the legacy metro snapshot `TR_ISTANBUL`.
    "TR_NATIONAL": ("TR",),
    # Bare-country national bases: the product id carries a `_NATIONAL` suffix,
    # but the exported parquet keeps the short country prefix. ES_ANDALUCIA and
    # IT_TOSCANA already match their own file names, so they need no alias.
    "BR_NATIONAL": ("BR",),
    "VN_NATIONAL": ("VN",),
    "ID_NATIONAL": ("ID",),
    "GR_NATIONAL": ("GR",),
}

# Local cache directory for downloaded parquet files. The cache is
# persistent: a successfully downloaded regional parquet is kept and reused
# on the next load, so a region survives GitHub being unreachable later
# (fresh offline installs were left with no rates at all when the runtime
# download failed).
_CWICR_CACHE_DIR = home_state_dir_or_legacy(LEGACY_HOME_ROOT, "cache")

# Optional bundled CWICR parquet files inside the installed package. The
# regional workitems parquet files are 25-60 MB each (30 regions, ~1 GB
# total), far beyond any sane wheel budget, so this directory ships empty.
# It exists as a lookup hook: partner packs, installers or operators can
# drop ``{db_id}*.parquet`` files here (or in a source checkout) to make
# regional rates fully offline. The resource *catalog* CSVs are likewise not
# bundled - the catalog module downloads them on demand and caches them.
_BUNDLED_CWICR_DIR = Path(__file__).resolve().parents[2] / "data" / "cwicr"


def _download_to_file(url: str, dest: Path, timeout: float = 120.0) -> None:
    """Stream a URL to a local file with proper SSL trust on every platform.

    Switched away from ``urllib.request.urlretrieve`` because Python's stdlib
    ``ssl`` module on Windows does NOT read the OS certificate store. Every
    HTTPS download to ``raw.githubusercontent.com`` fails with
    ``CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate``
    (issue #104, reporter skolodi v2.6.37 trying to load SP_BARCELONA).

    ``httpx`` is already a project dependency and ships with ``certifi``'s
    Mozilla CA bundle baked in, so verification just works on Windows out of
    the box. Streams in 1 MB chunks so the 1.1 GB Qdrant snapshot doesn't
    blow up memory.
    """
    import httpx

    with httpx.stream(
        "GET",
        url,
        follow_redirects=True,
        timeout=timeout,
        headers={"User-Agent": "openconstructionerp"},
    ) as resp:
        resp.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in resp.iter_bytes(chunk_size=1024 * 1024):
                f.write(chunk)


_LAST_DOWNLOAD_ERROR: dict[str, str] = {}


def _download_cwicr_from_github_sync(db_id: str) -> Path | None:
    """Download a CWICR parquet file from GitHub if available (sync version).

    Downloads to ~/.openestimator/cache/{db_id}.parquet.
    Returns the local path on success, None on failure. The most recent
    failure reason for ``db_id`` lands in ``_LAST_DOWNLOAD_ERROR`` so the
    HTTPException emitted upstream can surface it instead of a generic
    "not found" message.
    """
    github_path = _GITHUB_CWICR_FILES.get(db_id) or _GITHUB_CWICR_LANG_FILES.get(db_id)
    if not github_path:
        _LAST_DOWNLOAD_ERROR[db_id] = (
            f"backend has no GitHub mapping for '{db_id}'. Upgrade with "
            f"`pip install --upgrade openconstructionerp` (≥ v2.6.23 added "
            f"the 19 new regions; older backends know only the original 11)."
        )
        return None

    url = f"{_GITHUB_CWICR_BASE_URL}/{github_path}"
    cache_dir = _CWICR_CACHE_DIR
    cache_dir.mkdir(parents=True, exist_ok=True)
    local_path = cache_dir / f"{db_id}.parquet"

    # ``_find_cwicr_file`` already consulted the cache before calling this
    # helper, so anything still on disk here is a stale or partial leftover
    # (e.g. a stuck 0-byte file from an interrupted fetch). Wipe it before
    # the download so we never serve stale bytes. On success the fresh file
    # STAYS in the cache and is reused by later loads (offline resilience).
    if local_path.exists():
        local_path.unlink(missing_ok=True)

    logger.info("Downloading CWICR %s from GitHub: %s", db_id, url)
    try:
        _download_to_file(url, local_path)
        if local_path.exists() and local_path.stat().st_size > 1000:
            logger.info("Downloaded CWICR %s: %d bytes", db_id, local_path.stat().st_size)
            _LAST_DOWNLOAD_ERROR.pop(db_id, None)
            return local_path
        size = local_path.stat().st_size if local_path.exists() else 0
        logger.warning(
            "Downloaded file too small or missing: %s (%d bytes)",
            local_path,
            size,
        )
        _LAST_DOWNLOAD_ERROR[db_id] = (
            f"GitHub download for '{db_id}' returned {size} bytes (expected ≥ 1 KB). "
            f"URL: {url}. Likely upstream 404 or proxy strip - try re-checking "
            f"https://github.com/datadrivenconstruction/OpenConstructionEstimate-DDC-CWICR "
            f"is reachable from this network."
        )
        local_path.unlink(missing_ok=True)
        return None
    except Exception as exc:
        logger.warning("Failed to download CWICR %s from GitHub: %s", db_id, exc)
        _LAST_DOWNLOAD_ERROR[db_id] = f"GitHub download failed: {exc.__class__.__name__}: {exc}. URL: {url}"
        local_path.unlink(missing_ok=True)
        return None


async def _download_cwicr_from_github(db_id: str) -> Path | None:
    """Async wrapper: runs the sync download in a thread pool to avoid blocking."""
    import asyncio

    return await asyncio.to_thread(_download_cwicr_from_github_sync, db_id)


async def _find_cwicr_file(db_id: str) -> Path | None:
    """Find a CWICR database file by database ID (e.g., DE_BERLIN).

    Lookup order, offline-first so a region only needs the network once:
      1. Local DDC_Toolkit checkout (Parquet > Excel SIMPLE > Excel any).
      2. Persistent local cache (``~/.openestimator/cache/{db_id}.parquet``,
         written by a previous successful GitHub download).
      3. Parquet bundled/dropped into the installed package at
         ``app/data/cwicr`` (empty by default - see ``_BUNDLED_CWICR_DIR``).
      4. GitHub download as the last resort.
    """
    candidate_prefixes = (db_id, *_LOCAL_CWICR_FILE_ALIASES.get(db_id, ()))

    # Priority 1: Parquet files in local DDC_Toolkit / generated base folders
    # (fastest and most reliable)
    for search_path in CWICR_SEARCH_PATHS:
        roots = [Path(search_path), Path(search_path).parent / "parquet"]
        for parquet_path in roots:
            if not parquet_path.exists():
                continue
            matches = [
                f
                for f in parquet_path.iterdir()
                if f.suffix == ".parquet" and any(f.name.startswith(prefix) for prefix in candidate_prefixes)
            ]
            if matches:
                # A region prefix can match more than one parquet in the same
                # folder (e.g. the canonical IT_TOSCANA_workitems_costs_resources
                # base alongside an auxiliary IT_TOSCANA_province_price_variants).
                # Always prefer the canonical work-items base; sort otherwise so
                # the choice is deterministic rather than filesystem-order.
                canonical = [f for f in matches if "workitems_costs_resources" in f.name]
                return canonical[0] if canonical else sorted(matches)[0]

    # Priority 2: Excel SIMPLE
    for search_path in CWICR_SEARCH_PATHS:
        p = Path(search_path)
        if not p.exists():
            continue
        for f in p.iterdir():
            if (
                any(f.name.startswith(prefix) for prefix in candidate_prefixes)
                and "_SIMPLE" in f.name
                and f.suffix == ".xlsx"
            ):
                return f

    # Priority 3: Any Excel
    for search_path in CWICR_SEARCH_PATHS:
        p = Path(search_path)
        if not p.exists():
            continue
        for f in p.iterdir():
            if any(f.name.startswith(prefix) for prefix in candidate_prefixes) and f.suffix == ".xlsx":
                return f

    # Priority 4: Persistent local cache from a previous download. The 1 KB
    # floor skips a stuck 0-byte/partial file (the download helper re-fetches
    # and replaces it in that case).
    cached = _CWICR_CACHE_DIR / f"{db_id}.parquet"
    try:
        if cached.is_file() and cached.stat().st_size > 1000:
            logger.info("Using cached CWICR parquet for %s: %s", db_id, cached)
            return cached
    except OSError:
        logger.warning("Unreadable cached CWICR parquet at %s, ignoring", cached)

    # Priority 5: Parquet shipped inside (or dropped into) the package data dir.
    try:
        if _BUNDLED_CWICR_DIR.is_dir():
            for f in sorted(_BUNDLED_CWICR_DIR.iterdir()):
                if f.name.startswith(db_id) and f.suffix == ".parquet":
                    logger.info("Using bundled CWICR parquet for %s: %s", db_id, f)
                    return f
    except OSError:
        logger.warning("Unreadable bundled CWICR dir at %s, ignoring", _BUNDLED_CWICR_DIR)

    # Priority 6: Download from GitHub (last resort - runs in thread to not
    # block the event loop; the result is cached for the next run)
    downloaded = await _download_cwicr_from_github(db_id)
    if downloaded:
        return downloaded

    return None


@router.get(
    "/base-catalog",
    dependencies=[Depends(RequirePermission("costs.read"))],
)
@router.get(
    # The app runs with redirect_slashes=False, so register both path forms.
    "/base-catalog/",
    dependencies=[Depends(RequirePermission("costs.read"))],
    include_in_schema=False,
)
async def get_base_catalog(
    session: SessionDep,
    markets: ActiveMarkets,
    scope: Literal["all", "profile"] = Query("all", description="'profile' keeps only the company's markets"),
) -> dict:
    """Return the full catalog of loadable CWICR cost bases.

    Enumerates the nine base families and every loadable market variant with its
    work-item ("position") count, currency, language and flag, so the import
    page, database setup and onboarding can all render one consistent, honest
    picker before anything is downloaded. Merges the live loaded counts from
    ``oe_costs_item`` so a base that is already imported shows its real figure
    and a "loaded" badge.
    """
    from sqlalchemy import func

    stmt = select(CostItem.region, func.count()).where(CostItem.is_active.is_(True)).group_by(CostItem.region)
    rows = (await session.execute(stmt)).all()
    loaded_counts = {region: int(count) for region, count in rows if region}
    # Which market and language each base is in, as stored server side, so
    # every screen and every browser shows what the rows hold rather than what
    # one browser remembers clicking.
    states = {region: state.public() for region, state in (await base_state.read_all_base_states(session)).items()}
    return base_registry.public_catalog(loaded_counts, states, markets if scope == "profile" else None)


@router.post(
    # No trailing slash - sibling endpoints (``/vector/load-github/{db_id}``,
    # ``/vector/restore-snapshot/{db_id}``) are also slash-less, and the
    # frontend calls this one without a slash too. Prior version had a stray
    # trailing slash that caused 404 Not Found on every region click.
    "/load-cwicr/{db_id}",
    # Any authenticated user can load a CWICR regional database. The data
    # is public reference content (no confidentiality), and gating it to
    # editor+ would block viewers from completing onboarding. Permission
    # ``costs.read`` (VIEWER level) is used instead of ``costs.create``.
    #
    # Deliberately viewer-level even though the sibling
    # ``/base-market/{base_region}/{market_token}`` is editor-level, so please
    # do not "even these up". This one only ever populates a region that was
    # empty: it early-returns ``already_loaded`` when the region has rows, and
    # only swaps the work-item language when ``imported > 0``. It therefore
    # cannot overwrite established shared state the way the market switch can,
    # and it sits in the first-run path (the onboarding wizard and the database
    # setup page), where raising the gate would lock a viewer out of the very
    # step they are in the middle of.
    dependencies=[Depends(RequirePermission("costs.read"))],
)
async def load_cwicr_database(
    db_id: str,
    session: SessionDep,
    _user_id: CurrentUserId,
) -> dict:
    """Load a CWICR regional database from local DDC Toolkit files.

    Thin HTTP wrapper around :func:`load_cwicr_region`. The actual import work
    lives in that module-level helper so the partner-pack one-click installer
    can run the same load path without going through HTTP.
    """
    return await load_cwicr_region(db_id, session)


# Share of a base's published work-item count below which a region that
# holds rows is treated as an import that was cut off, not a loaded base. The
# registry count is the published figure, not the exact number of rows an
# import keeps, so this leaves room for the few rows an import rejects while
# still catching the realistic cut (a proxy timeout or a restart part-way
# leaves a fraction of the base, not 95 % of it).
_COMPLETE_BASE_SHARE = 0.9


async def region_priced_in_other_currency(db_id: str, session: AsyncSession) -> str | None:
    """The currency a base's work items carry when it is not the base's own.

    A base repriced into another market (``/base-market``) has that market's
    currency stamped onto every work item. Anything that would add the home
    market's data to such a region, rows or a catalogue, would put one base in
    two currencies. Returns ``None`` for an unknown base, an empty region, or a
    region still in its home currency.
    """
    from sqlalchemy import select

    from app.modules.costs.models import CostItem

    variant = base_registry.variant_by_region(db_id)
    if variant is None or not variant.currency:
        return None
    stmt = (
        select(CostItem.currency)
        .where(
            CostItem.region == db_id,
            CostItem.is_active.is_(True),
            CostItem.currency != "",
            CostItem.currency != variant.currency,
        )
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def _stamp_cwicr_price_date(db_id: str, parquet: Path, session: AsyncSession) -> int:
    """Set ``price_as_of`` from the base's ``conversion_date`` where a row has none.

    One date per base, so it lives in the existing date column rather than in
    every row's metadata. Fail-soft: returns the rows dated, 0 on any error.
    """
    import asyncio

    from sqlalchemy import update

    from app.modules.costs import cwicr_variants

    try:
        price_date = await asyncio.to_thread(cwicr_variants.parquet_price_date, parquet)
        if price_date is None:
            return 0
        done = await session.execute(
            update(CostItem)
            .where(CostItem.region == db_id, CostItem.source == "cwicr", CostItem.price_as_of.is_(None))
            .values(price_as_of=price_date)
        )
        await session.commit()
        return max(done.rowcount or 0, 0)
    except Exception:
        logger.exception("Price date stamp failed for %s (non-fatal)", db_id)
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - the rollback is best effort
            logger.debug("rollback after the failed price date stamp also failed", exc_info=True)
        return 0


async def _backfill_variants_on_reload(db_id: str, session: AsyncSession) -> dict[str, Any]:
    """Bring a region imported by an older version up to what an import stores now.

    Loading a region again used to change nothing (``ON CONFLICT DO NOTHING``),
    so a catalog without variants, position facts or resource attributes stayed
    without them. A region with any row at the current data revision is left
    alone without reading the parquet. Never raises: the region is loaded
    either way.
    """
    import asyncio
    import os as _os

    from sqlalchemy import String, func, select

    from app.config import get_settings
    from app.modules.costs import cwicr_variants

    try:
        is_current = (
            await session.execute(
                select(func.count()).select_from(
                    select(CostItem.id)
                    .where(
                        CostItem.region == db_id,
                        CostItem.source == "cwicr",
                        CostItem.metadata_.cast(String).like(f'%"cwicr_rev": {cwicr_variants.CWICR_DATA_REV}%'),
                    )
                    .limit(1)
                    .subquery()
                )
            )
        ).scalar_one()
        if is_current:
            return {}
        # The parquet read below runs for a while on its own connection.
        await session.commit()
        parquet = await _find_cwicr_file(db_id)
        if not parquet or parquet.suffix != ".parquet":
            return {}
        target = _os.environ.get("DATABASE_SYNC_URL") or get_settings().database_sync_url
        result = await asyncio.to_thread(cwicr_variants.backfill_region_variants, target, db_id, parquet, apply=True)
    except Exception:
        logger.exception("Variant backfill failed for %s (non-fatal)", db_id)
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - the rollback is best effort
            logger.debug("rollback after the failed variant backfill also failed", exc_info=True)
        return {"variant_backfill_error": "backfill_failed"}
    if result["rows_changed"]:
        _invalidate_cost_cache()
    return {"variant_backfill": result}


async def _retry_home_language(db_id: str, session: AsyncSession) -> dict[str, Any]:
    """Try the switch to the base's own language again when the last one did not land.

    A fresh load opens a national base in its own language, and when that swap
    fails the base stays in the home parquet's language. Loading it again used
    to answer ``already_loaded`` and never try again. Retried only when the
    stored state says the base is on its home market, no switch is running and
    the text is not (or not known to be) in the base's language. A base with no
    stored state is left alone: it may be priced into a market nobody recorded.
    """
    home_lang = base_registry.home_language_code(db_id)
    if not home_lang:
        return {}

    def _needs_retry(stored: base_state.BaseState | None) -> bool:
        return (
            stored is not None
            and not stored.active_market
            and not stored.switching_to
            and stored.text_language != home_lang
        )

    if not _needs_retry(await base_state.read_base_state(session, db_id)):
        return {}
    async with _market_lock_or_409(session, db_id):
        # Read again under the lock: a switch may have finished while we waited.
        if not _needs_retry(await base_state.read_base_state(session, db_id)):
            return {}
        logger.info("CWICR %s: retrying the switch to its own language (%s)", db_id, home_lang)
        return await _open_in_home_language(db_id, session)


async def load_cwicr_region(
    db_id: str,
    session: AsyncSession,
    *,
    resume_incomplete: bool = False,
    retry_home_language: bool = True,
) -> dict:
    """Load one CWICR regional cost database, one heavy load at a time.

    An import peaks at about +1.2 GB, so it takes the process-wide heavy-load
    slot (app.core.heavy_work) and a second import, or the first-run demo seed,
    waits its turn. A region that already holds rows skips the slot: that call
    only answers ``already_loaded`` and must not queue behind a running import.
    See :func:`_load_cwicr_region_now` for what the load does.
    """
    from sqlalchemy import func, select

    from app.core.heavy_work import heavy_slot
    from app.modules.costs.models import CostItem

    if not resume_incomplete:
        has_rows = (
            await session.execute(
                select(func.count()).select_from(
                    select(CostItem.id)
                    .where(CostItem.region == db_id, CostItem.is_active.is_(True))
                    .limit(1)
                    .subquery()
                )
            )
        ).scalar_one()
        if has_rows:
            return await _load_cwicr_region_now(
                db_id, session, resume_incomplete=resume_incomplete, retry_home_language=retry_home_language
            )
    async with heavy_slot(f"cost database {db_id}"):
        return await _load_cwicr_region_now(
            db_id, session, resume_incomplete=resume_incomplete, retry_home_language=retry_home_language
        )


async def _load_cwicr_region_now(
    db_id: str,
    session: AsyncSession,
    *,
    resume_incomplete: bool = False,
    retry_home_language: bool = True,
) -> dict:
    """Load one CWICR regional cost database into the relational store.

    Optimized: reads Parquet, deduplicates by rate_code (55K unique items
    from 900K total rows), then bulk-inserts into SQLite.
    Typical time: 10-30 seconds.

    For databases not available locally (e.g. UK_GBP, USA_USD), automatically
    downloads from GitHub and caches at ~/.openestimator/cache/.

    Reusable building block shared by the ``POST /load-cwicr/{db_id}`` route and
    the partner-pack ``full-install`` orchestrator. Raises ``HTTPException`` on
    a missing file (404) or an import failure (500); callers that need fail-soft
    behaviour must catch it. Returns the same body dict the route returns.

    A region with more than a handful of rows counts as loaded. That is wrong
    for an import that was cut off (every flush of 5 000 rows commits on its
    own), and a retry then reported a quarter of a base as "already loaded".
    ``resume_incomplete`` lets a caller that retries on the user's behalf, the
    pack installer, ask for better: a region well short of the base's published
    count carries on importing, and the per-flush ``ON CONFLICT DO NOTHING``
    adds only what is missing. A short region that was already repriced into
    another market is not topped up with home-currency rows; it comes back as
    ``status="incomplete"`` for the caller to report. Off by default, so the
    route and the market switch behave exactly as before.

    ``retry_home_language`` lets an ``already_loaded`` answer try the switch to
    a national base's own language again when the last one did not land (see
    :func:`_retry_home_language`). The market switch turns it off: it is about
    to put the text into the market's language anyway.
    """
    import time

    from sqlalchemy import func, select

    start = time.monotonic()

    # Quick check: if this region is already loaded, return immediately
    from app.modules.costs.models import CostItem

    existing_count_stmt = (
        select(func.count()).select_from(CostItem).where(CostItem.region == db_id, CostItem.is_active.is_(True))
    )
    existing_count = (await session.execute(existing_count_stmt)).scalar_one()
    resuming = False
    if existing_count > 10 and resume_incomplete:
        variant = base_registry.variant_by_region(db_id)
        expected = variant.positions if variant else 0
        if expected and existing_count < expected * _COMPLETE_BASE_SHARE:
            foreign = await region_priced_in_other_currency(db_id, session)
            if foreign:
                logger.warning(
                    "CWICR %s holds %d of about %d items and is priced in %s; not topping it up",
                    db_id,
                    existing_count,
                    expected,
                    foreign,
                )
                return {
                    "imported": 0,
                    "region": db_id,
                    "total_items": existing_count,
                    "expected_items": expected,
                    "currency": foreign,
                    "status": "incomplete",
                    "duration_seconds": round(time.monotonic() - start, 1),
                }
            logger.warning(
                "CWICR %s holds %d of about %d items; resuming the interrupted import",
                db_id,
                existing_count,
                expected,
            )
            resuming = True
    if existing_count > 10 and not resuming:
        duration = round(time.monotonic() - start, 1)
        # Count the resource components already persisted for this region so the
        # partner-pack installer reports the embedded resource database on
        # re-activation, not 0. Each work item carries its labour/material/
        # equipment breakdown in the ``components`` JSON array; the true count is
        # the sum of those array lengths, mirroring the fresh-import branch's
        # ``resource_components = sum(len(v) for v in resources_by_code.values())``.
        #
        # Dialect-portable JSON array length: SQLite has ``json_array_length`` and
        # PostgreSQL (where ``components`` is physically JSONB) has
        # ``jsonb_array_length``. Detect the dialect from THIS session's bind, not
        # the global engine, so the PG test lane (global engine still SQLite) does
        # not emit ``json_array_length(jsonb)`` which PG rejects. Same coalesce as
        # the costs repository's "has components" predicate.
        dialect_name = session.bind.dialect.name if session.bind else "sqlite"
        if dialect_name == "sqlite":
            _comp_len = func.coalesce(func.json_array_length(CostItem.components), 0)
        else:
            _comp_len = func.coalesce(func.jsonb_array_length(CostItem.components), 0)
        resource_components_stmt = (
            select(func.coalesce(func.sum(_comp_len), 0))
            .select_from(CostItem)
            .where(CostItem.region == db_id, CostItem.is_active.is_(True))
        )
        resource_components = int((await session.execute(resource_components_stmt)).scalar_one() or 0)
        logger.info(
            "CWICR %s already loaded (%d items, %d resource components), skipping",
            db_id,
            existing_count,
            resource_components,
        )
        already_loaded: dict[str, Any] = {}
        # A base whose items loaded while its price sheet seed failed (the
        # dead-session failure described below, before it was fixed) has
        # resources and no sheet, and nothing else would ever seed it: this
        # branch is what every later load of the region takes. Seed it here.
        # Idempotent, and it never overwrites a price a user edited.
        if resource_components > 0:
            from app.modules.costs.models import ResourcePrice

            sheet_rows = (
                await session.execute(
                    select(func.count()).select_from(ResourcePrice).where(ResourcePrice.region == db_id)
                )
            ).scalar_one()
            if not sheet_rows:
                try:
                    seed = await ResourcePriceService(session).seed_region(db_id)
                    already_loaded["resource_prices"] = seed.as_dict()
                    logger.info("CWICR %s: seeded the missing resource price sheet", db_id)
                except Exception:
                    logger.exception("Resource price seeding failed for %s (non-fatal)", db_id)
                    try:
                        await session.rollback()
                    except Exception:  # noqa: BLE001 - the rollback is best effort
                        logger.debug("rollback after the failed price seed also failed", exc_info=True)
                    already_loaded["resource_prices_error"] = "seed_failed"
        already_loaded.update(await _backfill_variants_on_reload(db_id, session))
        if retry_home_language:
            already_loaded.update(await _retry_home_language(db_id, session))
        return {
            **already_loaded,
            "imported": 0,
            "skipped": existing_count,
            "region": db_id,
            "total_items": existing_count,
            "resource_components": resource_components,
            "status": "already_loaded",
            "message": f"Database '{db_id}' is already loaded with {existing_count:,} items. "
            f"To reload, delete the region first.",
            "duration_seconds": duration,
        }

    # End the read transaction the count above opened BEFORE the long part.
    #
    # Everything from here to the price sheet seed is not work on this session:
    # a download that can take minutes, then an import that runs in a thread on
    # its own sync connection and commits there (a large base takes well over a
    # quarter of an hour). Held open across that, this session sits "idle in
    # transaction" and PostgreSQL terminates it once the engine's
    # ``idle_in_transaction_session_timeout`` runs out. The seed below then fails
    # on the dead connection and the caller's next ``commit`` raises "Can't
    # reconnect until invalid transaction is rolled back", although every item
    # is already in the table. Commit, not rollback: every caller hands in a
    # session with nothing pending, and if one ever did not, committing keeps
    # its work where a rollback would silently discard it.
    await session.commit()

    # A fresh (re)load repopulates the region from its home parquet, so forget
    # any market and language stored for it until the import says what landed.
    await base_state.forget_base_state(session, db_id)

    # Find the file (async - GitHub download runs in thread pool)
    cwicr_path = await _find_cwicr_file(db_id)
    if not cwicr_path:
        # Surface the most-specific download failure so the user knows
        # whether it's a backend version, a network issue, or a 0-byte
        # cache stuck on disk - instead of a generic "not found".
        last_error = _LAST_DOWNLOAD_ERROR.get(db_id)
        detail = f"CWICR database '{db_id}' not found."
        if last_error:
            detail = f"{detail} {last_error}"
        else:
            detail = (
                f"{detail} No local copy was found (DDC_Toolkit checkout, "
                f"{_CWICR_CACHE_DIR / (db_id + '.parquet')}, or bundled package data) "
                f"and the GitHub download did not succeed. Check that this server can "
                f"reach https://github.com/datadrivenconstruction/"
                f"OpenConstructionEstimate-DDC-CWICR, or place the regional parquet "
                f"in the cache directory and retry."
            )
        raise HTTPException(status_code=404, detail=detail)

    logger.info("Loading CWICR from %s", cwicr_path)

    import asyncio

    from app.config import get_settings

    settings = get_settings()
    # The worker loads into PostgreSQL via a short-lived sync SQLAlchemy engine
    # built from ``database_sync_url`` - never a stray local SQLite file.
    # Prefer the live process env: embedded PG (v6 default) sets
    # DATABASE_URL/DATABASE_SYNC_URL there after the Settings cache is built, so
    # the cached pydantic values can be stale/empty (mirrors auto_migrate +
    # seed_demo_v2, which also read os.environ directly).
    import os as _os

    target = _os.environ.get("DATABASE_SYNC_URL") or settings.database_sync_url

    # Run in thread to avoid blocking the event loop during heavy pandas + DB work.
    try:
        result_data = await asyncio.to_thread(_process_and_insert_cwicr, str(cwicr_path), db_id, target)
    except Exception:
        logger.exception("CWICR import failed for %s", db_id)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to import CWICR database '{db_id}'. Check server logs.",
        )
    # Note: a parquet downloaded into ~/.openestimator/cache is deliberately
    # KEPT (persistent cache). Reloading the region - or reinstalling into a
    # fresh database - then works without the network. The download helper
    # replaces stale/partial leftovers before each fresh fetch.

    duration = round(time.monotonic() - start, 1)
    result_data["duration_seconds"] = duration
    result_data["source_file"] = cwicr_path.name
    if result_data.get("imported", 0) > 0:
        result_data["price_dates"] = await _stamp_cwicr_price_date(db_id, cwicr_path, session)
    logger.info(
        "CWICR %s: %d imported, %d skipped in %.1fs",
        db_id,
        result_data.get("imported", 0),
        result_data.get("skipped", 0),
        duration,
    )

    # Seed the resource price sheet from the freshly imported work items. This is
    # what lets a coefficient base (Vietnam Dinh Muc, Indonesia AHSP - norm
    # quantities, no prices) be priced locally: every distinct resource gets an
    # editable row (0 for a coefficient base, the observed price for a priced
    # one). Idempotent and fail-soft: a seeding error must never fail the import
    # (the cost items are already committed), so it is logged and swallowed.
    if result_data.get("imported", 0) > 0:
        try:
            seed = await ResourcePriceService(session).seed_region(db_id)
            result_data["resource_prices"] = seed.as_dict()
        except Exception:
            logger.exception("Resource price seeding failed for %s (non-fatal)", db_id)
            # Leave the session usable for the caller: a failed statement (or a
            # dropped connection) puts it in a state where its next commit
            # raises instead of committing. And say so in the result rather
            # than only in the log, so a caller can report a base without its
            # price sheet instead of reporting it ready.
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001 - the rollback is best effort
                logger.debug("rollback after the failed price seed also failed", exc_info=True)
            result_data["resource_prices_error"] = "seed_failed"

    _invalidate_cost_cache()
    # A new CWICR parquet may have been written alongside the SQL import
    # (or the import itself writes a parquet artefact). Clear the polars
    # LazyFrame + path-resolution lru_caches so the next /qdrant-search
    # call opens the new file rather than reading the old mmap snapshot.
    try:
        from app.modules.costs.parquet_lookup import clear_parquet_caches

        clear_parquet_caches()
    except Exception:
        logger.debug("parquet cache clear failed (non-fatal)", exc_info=True)

    # Schema-level failures (e.g. parquet missing the required ``rate_code``
    # column) must surface as 422 Unprocessable Entity - the file was
    # uploaded fine, the server understood it, but the payload doesn't
    # carry the columns this endpoint needs. The previous silent 200 made
    # the failure invisible to monitoring + client retry logic. The body
    # shape is preserved so existing UIs that read ``error`` still work.
    if result_data.get("error") == "no rate_code column":
        return JSONResponse(content=result_data, status_code=422)

    # A national base's home parquet holds English work-item text, so a freshly
    # loaded base reads in English until a market card swaps the language. Open
    # it in its own language instead (China in Chinese, Brazil in Portuguese).
    # No-op for the global markets and for a base whose language has no parquet.
    # Under the base's market lock, like every other change of its language.
    parquet_lang = base_registry.home_parquet_text_lang(db_id)
    if result_data.get("imported", 0) > 0 and parquet_lang is not None:
        async with _market_lock_or_409(session, db_id):
            # What the import just wrote: the home market, in the parquet's language.
            await base_state.write_base_state(
                session, db_id, text_language=parquet_lang, active_market=None, switching_to=None
            )
            result_data.update(await _open_in_home_language(db_id, session))

    if resuming:
        # ``imported`` counts only the rows this run added; the caller reports
        # the base, so give it the size of the base.
        result_data["resumed"] = True
        result_data["total_items"] = (await session.execute(existing_count_stmt)).scalar_one()

    return result_data


async def _open_in_home_language(db_id: str, session: AsyncSession) -> dict[str, Any]:
    """Switch a freshly loaded national base to its own language and say how it went.

    Returns ``text_language`` (what the rows are in now) beside
    ``text_language_requested`` (the base's own language), so a caller can warn
    when the swap did not land instead of reporting the base ready in a language
    it is not in. Empty for a base with nothing to swap. On failure the rows are
    still in the home parquet's language, which is what ``text_language`` says.
    """
    home_lang = base_registry.home_language_code(db_id)
    if not home_lang:
        return {}
    shown = await _ensure_region_text_language(db_id, home_lang, session)
    if shown == home_lang:
        return {"text_language": shown, "text_language_requested": home_lang}
    return {
        "text_language": base_registry.home_parquet_text_lang(db_id),
        "text_language_requested": home_lang,
        "text_language_error": _LAST_TEXT_SWAP_ERROR.pop(db_id, "") or "The language file could not be applied.",
    }


# Work items handed to PostgreSQL in one go while an import is running.
#
# The COPY inside ``_pg_bulk_insert_cost_rows`` was already chunked, but the
# caller accumulated every row of a region first, so peak memory scaled with
# the region: roughly 55 700 tuples for Berlin, each carrying the serialised
# JSON of its resource breakdown. Flushing as we go bounds that to this many
# rows, which is what lets the import finish on a 3 GB server.
#
# The staging table is ``ON COMMIT DROP`` and the upsert is idempotent on
# (code, region), so every flush is a complete, self-contained transaction and
# an interrupted import resumes instead of restarting.
_INSERT_FLUSH_ROWS = 5000


# How many rejected codes an import result lists. The count is always exact;
# the list is only there so an operator can find the rows.
_FAILED_CODES_REPORTED = 50


# Parquet rows the cost import reads at a time.
#
# The import used to read the whole parquet into one pandas frame. A country
# base is about 900 000 rows, and as object-dtype strings plus the intermediate
# copies that frame peaked at 2 to 8 GiB of resident memory (measured 29.09 on
# 23 bases), far over the ~1.8 GiB the 3 GB server floor leaves for an import.
# Reading a slice at a time bounds the frame to this many rows plus the few a
# work item spills over, whatever the size of the base. Measured on USA_USD
# (900 225 rows, 55 719 items) with the inserter stubbed, the import's peak over
# a warm process went from 2 971 MiB read whole to 441 MiB at 5 000 rows and
# 578 MiB at 20 000, in about the same wall time.
_PARQUET_READ_ROWS = 5_000

# How many reads' worth of rows the import may read ahead for items whose last
# rows sit far down the file (see ``_cwicr_far_rows``). The AR and FR bases
# need about 2 500 rows; the cap keeps a base made of nothing but such items
# from reading itself into memory through the side door.
_CWICR_FAR_ROWS_PER_READ = 10


def _insert_cost_rows_isolating_rejects(sync_url: str, rows: list[tuple], failed_codes: list[str]) -> int:
    """Insert one flush of cost rows, skipping any row PostgreSQL refuses.

    ``_pg_bulk_insert_cost_rows`` loads a flush as one transaction, so one row
    the database cannot store (a NUL character in a description, a value that
    breaks a column type) used to fail its whole flush and with it the whole
    import. On a data error the flush is split in halves and each half retried,
    down to single rows; a single row that still fails is left out and its code
    appended to ``failed_codes``. The rows around it load as before.

    Only data errors are isolated. A connection or server error is not a row's
    fault, so it propagates unchanged and fails the import, rather than being
    retried row by row and reported as every row rejected.

    Returns:
        Number of rows actually inserted.
    """
    import psycopg2

    try:
        return _pg_bulk_insert_cost_rows(sync_url, rows)
    except (psycopg2.DataError, psycopg2.IntegrityError) as exc:
        if len(rows) == 1:
            code = str(rows[0][1])
            logger.warning("CWICR row %s rejected by the database and skipped: %s", code, str(exc).strip())
            failed_codes.append(code)
            return 0
        mid = len(rows) // 2
        return _insert_cost_rows_isolating_rejects(
            sync_url, rows[:mid], failed_codes
        ) + _insert_cost_rows_isolating_rejects(sync_url, rows[mid:], failed_codes)


# How much CSV text one ``COPY`` of cost rows carries before the next one starts.
# A flush used to go over as one buffer, and a row of a large base is mostly
# the JSON of its resources and their variant catalogues, escaped to ASCII: on
# RU_STPETERSBURG 5 000 rows came to about 570 MB of text, held once in the
# rows and once more as CSV, which took that import to about 3 GiB against the
# ~1.8 GiB its floor allows. The staging table takes any number of COPYs in the
# one transaction.
_COPY_CHUNK_CHARS = 8 * 1024 * 1024


def _cost_rows_as_csv(rows: list[tuple], max_chars: int | None = None) -> Iterator[io.StringIO]:
    """Cost rows as CSV for ``COPY``, in buffers of about ``max_chars`` characters, rewound.

    ``max_chars`` defaults to ``_COPY_CHUNK_CHARS``, read at call time.

    ``is_active`` (index 11) is an int flag in the tuple; COPY needs a boolean
    literal. Everything else is already text (the JSON columns carry JSON text,
    streamed verbatim into the ``json`` columns).
    """
    limit = _COPY_CHUNK_CHARS if max_chars is None else max_chars
    buf = io.StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    for row in rows:
        out = list(row)
        out[11] = "true" if row[11] else "false"
        writer.writerow(out)
        if buf.tell() >= limit:
            buf.seek(0)
            yield buf
            buf = io.StringIO()
            writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    if buf.tell():
        buf.seek(0)
        yield buf


def _pg_bulk_insert_cost_rows(sync_url: str, rows: list[tuple]) -> int:
    """Bulk-load CWICR cost rows into PostgreSQL, idempotent on (code, region).

    Uses PostgreSQL's native ``COPY`` into a staging table cloned from the target
    (no indexes), then a single ``INSERT ... SELECT ... ON CONFLICT (code, region)
    DO NOTHING`` into the live table. A 55K-row regional database loads in a few
    seconds, matching the SQLite ``INSERT OR IGNORE`` fast path.

    The previous implementation issued one 1000-row multi-VALUES ``INSERT`` per
    batch. Each statement paid a large SQLAlchemy Core compile (≈16K bind
    parameters) plus a server-side parse of the same, so a single regional import
    took roughly three minutes on embedded PostgreSQL versus ~5 seconds on
    SQLite. The synchronous HTTP request then timed out and the client saw no
    response -- the user-visible "crash" in issue #171. ``COPY`` skips per-row SQL
    parsing entirely and closes that gap.

    Duplicate ``(code, region)`` pairs are silently skipped via the
    ``uq_costs_code_region`` constraint, exactly like the SQLite path. Runs on a
    short-lived sync engine built from ``database_sync_url`` (falling back to the
    live ``DATABASE_SYNC_URL`` env var, which embedded PG wires in after the
    Settings cache is built) so the load always reaches the real cluster.

    Args:
        sync_url: Sync SQLAlchemy URL (e.g. ``postgresql+psycopg2://...``).
        rows: Positional tuples in the SQLite column order
            ``(id, code, description, unit, rate, currency, source,
            classification, tags, components, descriptions, is_active,
            region, metadata)``. The five JSON columns carry pre-serialized JSON
            text and stream straight into the ``json`` columns -- no decode /
            re-encode round-trip.

    Returns:
        Number of rows actually inserted (conflicts excluded).
    """
    import os as _os

    from sqlalchemy import create_engine

    if not rows:
        return 0

    # Embedded PostgreSQL (the v6 default) wires DATABASE_SYNC_URL into the
    # process env *after* the pydantic Settings cache is built, so a caller may
    # hand us an empty/stale sync URL. Fall back to the live env var (the
    # authoritative source, same as auto_migrate_legacy_sqlite + seed_demo_v2)
    # so the bulk load reaches the real embedded cluster instead of raising
    # "Could not parse SQLAlchemy URL from given URL string".
    if not sync_url:
        sync_url = _os.environ.get("DATABASE_SYNC_URL", "")

    table = CostItem.__table__.name  # "oe_costs_item"
    col_list = (
        "id, code, description, unit, rate, currency, source, "
        "classification, tags, components, descriptions, is_active, region, metadata"
    )

    engine = create_engine(sync_url)
    inserted = 0
    raw = engine.raw_connection()
    try:
        cur = raw.cursor()
        # Staging table cloned from the target: same column types and defaults,
        # but no indexes or unique constraint, so COPY is maximally fast.
        # ``INCLUDING DEFAULTS`` lets COPY fill the omitted created_at/updated_at
        # (NOT NULL) columns with now() instead of failing on a null. The temp
        # table is dropped automatically when the transaction commits.
        cur.execute(f"CREATE TEMP TABLE _cwicr_stage (LIKE {table} INCLUDING DEFAULTS) ON COMMIT DROP")  # noqa: S608
        copy_sql = f"COPY _cwicr_stage ({col_list}) FROM STDIN WITH (FORMAT csv)"  # noqa: S608
        for buf in _cost_rows_as_csv(rows):
            cur.copy_expert(copy_sql, buf)
        # One idempotent upsert from staging into the indexed live table. The
        # target's server_default fills created_at/updated_at for the omitted
        # columns; duplicate (code, region) rows are skipped.
        cur.execute(  # noqa: S608
            f"INSERT INTO {table} ({col_list}) "
            f"SELECT {col_list} FROM _cwicr_stage "
            f"ON CONFLICT (code, region) DO NOTHING"
        )
        inserted = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        raw.commit()
    except Exception:
        try:
            raw.rollback()
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        raw.close()
        engine.dispose()
    return inserted


def _swap_region_text_sync(sync_url: str, lang_parquet: str, base_region: str, staging_region: str) -> int:
    """Copy a translated parquet's work-item text onto ``base_region`` in place.

    The national bases ship one English work-item parquet plus a translated
    parquet per app language. To render a base in another language WITHOUT
    deleting its cost items (their ids are referenced by user element->cost
    matches, assemblies and the usage ledger via FK, so a delete+reinsert would
    cascade those away), this:

    1. imports the language parquet into a transient ``staging_region`` with the
       same canonical parquet->rows transform (:func:`_process_and_insert_cwicr`),
    2. copies the translated text columns (:data:`_TRANSLATED_TEXT_COLS`) onto the
       live ``base_region`` rows, joined on ``code`` so every id is preserved, and
    3. drops the staging region.

    The rate is untouched here, but ``components`` arrives with the language
    file's unit rates: the market reprice the caller runs afterwards rewrites
    them from the sheet and keeps each component's (now translated) name. Runs
    in a thread (sync DB work). Idempotent: pre-cleans and drops the staging
    region so a retry starts clean and leaves nothing behind. Returns the number
    of live rows updated.
    """
    return _overlay_region_from_parquet_sync(sync_url, lang_parquet, base_region, staging_region, _TRANSLATED_TEXT_COLS)


def _overlay_region_from_parquet_sync(
    sync_url: str,
    parquet: str,
    base_region: str,
    staging_region: str,
    columns: tuple[str, ...],
    currency: str | None = None,
) -> int:
    """Copy ``columns`` of a parquet's work items onto ``base_region`` in place.

    The parquet is imported into ``staging_region`` with the canonical transform
    (:func:`_process_and_insert_cwicr`), the named columns are copied onto the
    live rows joined on ``code`` so every id is kept, and staging is dropped.
    The language swap copies the text columns; a return to the home market
    copies text, rate and breakdown from the base's own parquet and passes
    ``currency``. That currency is stamped, in the same transaction, onto the
    rows the parquet just gave their home rate, and onto the rows it does not
    hold that have no components: a reprice never moves a rate without a
    recipe, so the market switch only relabelled those and the label is all
    that goes back. A row the parquet does not hold that has components (a
    priced recipe someone added under the region) keeps the market's rate and
    currency here; the caller reprices it from the rebuilt home sheet. Stamping
    the home currency over its market rate would turn 6 GBP into 6 CNY.

    ``columns`` only ever comes from the module's own tuples, never a caller's
    input, so naming them in the SQL is safe. Runs in a thread (sync DB work).
    Idempotent: pre-cleans and drops the staging region so a retry starts clean
    and leaves nothing behind. Returns the number of live rows updated.
    """
    import os as _os

    from sqlalchemy import create_engine, text

    if not sync_url:
        sync_url = _os.environ.get("DATABASE_SYNC_URL", "")

    table = CostItem.__table__.name  # oe_costs_item
    set_clause = ", ".join(f"{c} = s.{c}" for c in columns)

    engine = create_engine(sync_url)
    try:
        # Clear any staging rows a previous interrupted run may have left.
        with engine.begin() as conn:
            conn.execute(text(f"DELETE FROM {table} WHERE region = :r"), {"r": staging_region})  # noqa: S608
        # Reuse the canonical parquet->rows transform, targeting staging. Same
        # dedup-by-rate_code, so staging carries one row per ``code`` exactly like
        # the live region - the join below is 1:1.
        _process_and_insert_cwicr(parquet, staging_region, sync_url)
        # Overlay the columns onto the live region (ids preserved), then drop
        # staging. A single set-based UPDATE ... FROM self-join, one transaction.
        with engine.begin() as conn:
            updated = conn.execute(
                text(  # noqa: S608
                    f"UPDATE {table} AS t SET {set_clause} FROM {table} AS s "
                    f"WHERE t.region = :base AND s.region = :stage AND t.code = s.code"
                ),
                {"base": base_region, "stage": staging_region},
            ).rowcount
            if currency is not None and updated:
                conn.execute(
                    text(  # noqa: S608
                        f"UPDATE {table} AS t SET currency = :currency WHERE t.region = :base AND ("
                        f"EXISTS (SELECT 1 FROM {table} AS s WHERE s.region = :stage AND s.code = t.code) "
                        f"OR COALESCE(t.components::jsonb, '[]'::jsonb) IN ('[]'::jsonb, 'null'::jsonb))"
                    ),
                    {"currency": currency, "base": base_region, "stage": staging_region},
                )
            conn.execute(text(f"DELETE FROM {table} WHERE region = :r"), {"r": staging_region})  # noqa: S608
        return int(updated or 0)
    finally:
        engine.dispose()


async def _ensure_region_text_language(base_region: str, lang_code: str | None, session: AsyncSession) -> str | None:
    """Ensure an already-loaded national base renders its work items in ``lang_code``.

    Swaps the region's text in place (see :func:`_swap_region_text_sync`) from
    the file :func:`~app.modules.costs.base_registry.text_source_region` names:
    the translated parquet, or the home parquet when that is already in the
    language (English for every base but Turkiye, so an English market brings a
    base back from Chinese or French instead of keeping them). Locales served by
    another language's parquet, such as ``es-MX``, are normalized first.

    Returns the language the region is now shown in, or ``None`` when nothing
    was swapped: a non-national base, a language no file holds, or a download or
    swap that failed. ``None`` never means success, so a caller that promised a
    language can tell it was not delivered.

    Which language the rows are in is read from and written to the base's
    stored state (:mod:`app.modules.costs.base_state`), so a restart or another
    worker sees it too. The swap is skipped only when the stored language is
    already the one asked for; an unknown language never skips it. The stored
    language is cleared before the swap starts and set when it lands, so a swap
    cut off half way leaves "unknown" behind rather than a language the rows
    may not be in. The caller holds the base's market lock.
    """
    if not lang_code:
        return None
    lang_code = base_registry.normalize_lang_code(lang_code)
    lang_region = base_registry.text_source_region(base_region, lang_code)
    if lang_region is None:
        return None
    stored = await base_state.read_base_state(session, base_region)
    previous = stored.text_language if stored is not None else None
    if previous == lang_code:
        return lang_code

    _LAST_TEXT_SWAP_ERROR.pop(base_region, None)
    parquet = await _find_cwicr_file(lang_region)
    if not parquet:
        logger.warning(
            "No %s parquet for base %s; keeping current work-item text",
            lang_code,
            base_region,
        )
        _LAST_TEXT_SWAP_ERROR[base_region] = _LAST_DOWNLOAD_ERROR.get(lang_region, "")
        return None

    import asyncio
    import os as _os

    from app.config import get_settings

    target = _os.environ.get("DATABASE_SYNC_URL") or get_settings().database_sync_url
    staging_region = f"__xlate_{base_region}_{lang_code}"
    # Unknown while the swap runs: the swap commits on its own connection, and a
    # process that dies before the line below must not leave the old language
    # claimed over rows that may already be in the new one.
    await base_state.write_base_state(session, base_region, text_language=None)
    try:
        updated = await asyncio.to_thread(_swap_region_text_sync, target, str(parquet), base_region, staging_region)
    except Exception as exc:
        logger.exception("Language swap to %s failed for %s (keeping current text)", lang_code, base_region)
        _LAST_TEXT_SWAP_ERROR[base_region] = f"The text swap failed: {exc.__class__.__name__}."
        # The overlay is one transaction, so the text is what it was.
        await base_state.write_base_state(session, base_region, text_language=previous)
        return None
    if not updated:
        # Nothing joined on code, so no row changed language. Recording the
        # language here would claim a switch that did not happen.
        logger.warning("Language swap to %s matched no rows of %s", lang_code, base_region)
        _LAST_TEXT_SWAP_ERROR[base_region] = f"No work item of '{base_region}' matched the '{lang_code}' file."
        await base_state.write_base_state(session, base_region, text_language=previous)
        return None

    await base_state.write_base_state(session, base_region, text_language=lang_code)
    _invalidate_cost_cache()
    logger.info("Swapped %s work-item text to %s (%d items updated)", base_region, lang_code, updated)
    return lang_code


def _join_work_name_columns(
    orig: pd.Series,  # noqa: F821
    final: pd.Series,  # noqa: F821
    *,
    join: bool = True,
) -> pd.Series:  # noqa: F821
    """Build one display description from the two CWICR work-name columns.

    The two columns mean different things depending on which base produced them,
    and that is why ``join`` has to be decided by the caller rather than inferred
    from the data:

    * The classic CIS parquets split ONE sentence across the columns, a parent
      description in ``rate_original_name`` and the variant that distinguishes it
      in ``rate_final_name`` ("Soil excavation ... with a bucket capacity of:" +
      "15 m3, soil group 1"), both already in the reader's language. Those must be
      concatenated or every variant loses either its context or its specificity.
    * The national bases carry two parallel FULL descriptions of the same item,
      because the translation pipeline rendered each column separately. Joining
      them prints the item twice ("Demolition of the Catalan vault, including
      manual loading Demolition of the vault to the flat arch, including manual
      loading"), so those keep a single copy.

    Divergence between the columns cannot tell the two apart: it is ~100% in both
    cases. Only the base type can, hence ``join`` and
    :func:`~app.modules.costs.base_registry.is_national_region`.

    With ``join=False`` the description is ``final``, falling back to ``orig``
    only where ``final`` is empty. Nothing is discarded from the parquet itself.
    Both inputs must already be NaN-filled, stringified and stripped.
    """
    single = final.where(final != "", orig)
    if not join:
        return single
    joined = (orig + " " + final).str.strip()
    return joined.where((orig != final) & (orig != "") & (final != ""), single)


# The parquet columns the cost import reads, by their lower-cased name. The full
# CWICR parquet has ~85 columns; reading them all doubles memory for no reason.
_CWICR_NEEDED_COLUMNS = frozenset(
    {
        "rate_code",
        "rate_original_name",
        "rate_final_name",
        "rate_unit",
        "total_cost_per_position",
        "collection_name",
        "department_name",
        "section_name",
        "subsection_name",
        "category_type",
        "cost_of_working_hours",
        "total_value_machinery_equipment",
        "total_material_cost_per_position",
        "total_labor_hours_all_personnel",
        "count_total_people_per_unit",
        # Resource columns
        "resource_name",
        "resource_code",
        "resource_unit",
        "resource_quantity",
        "resource_cost",
        "resource_cost_eur",
        "resource_price_per_unit_current",
        "resource_price_per_unit_eur_current",
        "row_type",
        "is_machine",
        "is_material",
        "is_labor",
        # Scope of work
        "work_composition_text",
        "is_scope",
        # Abstract resource / variant columns
        "price_abstract_resource_variable_parts",
        "price_abstract_resource_est_price_all_values",
        "price_abstract_resource_position_count",
        "price_abstract_resource_est_price_min",
        "price_abstract_resource_est_price_max",
        "price_abstract_resource_est_price_mean",
        "price_abstract_resource_est_price_median",
        "price_abstract_resource_unit",
        "price_abstract_resource_group_per_unit",
        "price_abstract_resource_variable_parts_per_unit",
        "price_abstract_resource_est_price_all_values_per_unit",
        "price_abstract_resource_common_start",
        # Position facts and resource attributes (see cwicr_variants.FACT_COLUMNS)
        *FACT_COLUMNS,
    }
)


class _CwicrImportTally:
    """What one cost import has done so far, carried from one set of codes to the next.

    The insert batch lives here rather than per set of codes so the flushes land
    on the same rows as when the whole parquet was one frame: the rows of one
    flush can come from two sets, and a set never forces a short flush.
    """

    def __init__(self, db_file: str, currency: str) -> None:
        self.db_file = db_file
        self.currency = currency
        self.imported = 0
        self.skipped = 0
        self.unique_items = 0
        self.resource_components = 0
        self.variant_catalogs = 0
        self.scope_codes = 0
        # Codes of rows PostgreSQL refused. Kept apart from ``skipped``, which
        # counts rows the transform drops on purpose (no description, no code):
        # those are expected on every base, these are a partial load.
        self.failed_codes: list[str] = []
        self.batch: list[tuple] = []

    def add(self, row: tuple) -> None:
        self.batch.append(row)
        # Hand the rows over in bounded slices instead of building the whole
        # region first. Each flush is its own committed transaction, so peak
        # memory stays flat and a killed import resumes rather than restarts.
        if len(self.batch) >= _INSERT_FLUSH_ROWS:
            self.flush()

    def flush(self) -> None:
        # PostgreSQL: idempotent bulk insert via ON CONFLICT (code, region)
        # DO NOTHING.
        if self.batch:
            self.imported += _insert_cost_rows_isolating_rejects(self.db_file, self.batch, self.failed_codes)
            self.batch.clear()


def _cwicr_int_columns_read_as_float(parquet: Any, columns: list[str]) -> frozenset[str]:
    """Integer columns that pandas reads as floats when it reads the whole file.

    pandas turns an integer column with a missing value into floats, so read as
    one frame such a column is float in every row, while a batch that happens to
    have no missing value would come out as integers and stringify as ``5``
    instead of ``5.0``. Knowing these columns up front lets every batch be
    converted the way the whole file would have been. A column whose pandas
    metadata asks for a nullable integer type stays integer either way, which
    is why the answer comes from converting the column rather than from its
    missing values alone.
    """
    import pandas as pd
    import pyarrow as pa

    out: set[str] = set()
    for name in columns:
        if not pa.types.is_integer(parquet.schema_arrow.field(name).type):
            continue
        column = parquet.read(columns=[name])
        if column.column(0).null_count and pd.api.types.is_float_dtype(column.to_pandas().iloc[:, 0]):
            out.add(name)
    return frozenset(out)


def _cwicr_arrow_frame(table: Any, float_columns: frozenset[str]) -> pd.DataFrame:  # noqa: F821
    """Convert part of a CWICR parquet to pandas as reading the whole file would.

    The conversion is pyarrow's ``Table.to_pandas``, which is what
    ``pd.read_parquet`` calls, with two adjustments so the result does not
    depend on which rows the batch holds: an integer column with a missing value
    somewhere in the file becomes floats (see
    :func:`_cwicr_int_columns_read_as_float`), and a dictionary-encoded column is
    decoded to its plain values, since categories would differ batch to batch.
    Column names are stripped and lower-cased, as the transform expects.
    """
    import pyarrow as pa

    for index, field in enumerate(table.schema):
        column_type = field.type.value_type if pa.types.is_dictionary(field.type) else field.type
        if field.name in float_columns:
            column_type = pa.float64()
        if column_type != field.type:
            table = table.set_column(index, field.name, table.column(index).cast(column_type))
    frame = table.to_pandas()
    frame.columns = [str(c).strip().lower() for c in frame.columns]
    return frame


def _cwicr_unit_keys(rate_codes: pd.Series) -> pd.Series:  # noqa: F821
    """The key that decides which rows of a CWICR parquet must be processed together.

    The transform matches rows to a work item through three differently built
    strings: the resources by the raw code, the scope steps by the stripped
    code, and the stored code itself is stripped and cut to 100 characters. All
    three agree on this key, so rows that one of them could bring together never
    land in different sets.
    """
    return rate_codes.astype(str).str.strip().str.slice(0, 100).str.strip()


def _cwicr_unit_ids(
    parquet: Any, rate_code_column: str, float_columns: frozenset[str], read_rows: int
) -> tuple[Any, Any]:
    """One integer per parquet row naming the set of rows it has to be processed with.

    Reads the ``rate_code`` column alone, in batches. Ids are handed out in the
    order the sets first appear, so a lower id always means an earlier first
    row, which is what lets the import release sets in their original order.
    Returns the ids, and per set the row its last raw code first appears on.

    Rows that share a key (:func:`_cwicr_unit_keys`) share a set. Two more rules
    keep the stream equal to the whole frame:

    * A row without a code belongs to no work item, so it is a set of its own.
      Keyed by its stringified code it would join every other such row in the
      file into one set that stays open until the last of them, and everything
      after the first would wait for it. Under pandas 2 the transform files such
      a row's resources under the word its missing code stringifies to
      (``None``), so when an item is literally coded that way the rows join that
      item instead. pandas 3 keeps the code missing, and nothing is joined.
    * The transform hands its rows over in the order each raw code first
      appears. Two raw codes of one set (``"H"`` and ``" H"``) can open on
      either side of another set's first row, and then that set has to be
      processed in the same frame, or its rows would be handed over after both
      of them instead of between. Such sets are merged.
    """
    import numpy as np
    import pandas as pd
    import pyarrow as pa

    ids: dict[str, int] = {}
    raw_seen: set[str] = set()
    # Per set id: the row it opens on, and the row its last raw code opens on.
    first_row: list[int] = []
    last_open: list[int] = []
    # Rows without a code, and the key their missing code stringifies to.
    null_rows: list[Any] = []
    null_keys: list[Any] = []
    parts: list[Any] = []
    offset = 0
    for record_batch in parquet.iter_batches(batch_size=read_rows, columns=[rate_code_column]):
        codes = _cwicr_arrow_frame(pa.Table.from_batches([record_batch]), float_columns).iloc[:, 0]
        n = len(codes)
        null = codes.isna().to_numpy()
        keys = _cwicr_unit_keys(codes).to_numpy(dtype=object)
        coded = np.flatnonzero(~null)
        local, raws = pd.factorize(codes.astype(str).to_numpy(dtype=object)[coded])
        _, first_of_raw = np.unique(local, return_index=True)
        opens = coded[first_of_raw]
        nulls = np.flatnonzero(null)

        # Walk what can open a set in row order, so ids follow first rows.
        events = sorted(
            [(int(pos), raw) for pos, raw in zip(opens, raws, strict=True)] + [(int(p), None) for p in nulls]
        )
        unit_of_raw: dict[str, int] = {}
        null_ids = np.empty(len(nulls), dtype=np.int64)
        null_index = 0
        for pos, raw in events:
            row = offset + pos
            if raw is None:
                null_ids[null_index] = len(first_row)
                null_index += 1
                first_row.append(row)
                last_open.append(row)
                continue
            key = keys[pos]
            unit = ids.get(key)
            if unit is None:
                unit = ids[key] = len(first_row)
                first_row.append(row)
                last_open.append(row)
            elif raw not in raw_seen:
                last_open[unit] = row
            raw_seen.add(raw)
            unit_of_raw[raw] = unit

        out = np.empty(n, dtype=np.int64)
        out[coded] = np.fromiter((unit_of_raw[r] for r in raws), dtype=np.int64, count=len(raws))[local]
        out[nulls] = null_ids
        if len(nulls):
            null_rows.append(nulls + offset)
            null_keys.append(keys[nulls])
        parts.append(out)
        offset += n
    if not parts:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.int64)
    unit_of_row = np.concatenate(parts)

    for rows, keys in zip(null_rows, null_keys, strict=True):
        for row, key in zip(rows, keys, strict=True):
            if key in ids:
                unit_of_row[row] = ids[key]

    # Merge every set that opens before an earlier set's last raw code does.
    # Sets are in first-row order, so a running maximum of where each one's
    # last raw code opened says whether the next set starts inside it.
    first = np.asarray(first_row, dtype=np.int64)
    reach = np.maximum.accumulate(np.asarray(last_open, dtype=np.int64))
    starts_new = np.ones(len(first), dtype=bool)
    starts_new[1:] = first[1:] > reach[:-1]
    merged = np.cumsum(starts_new) - 1
    # A merged set ends where the next one starts, and the running maximum at
    # its last member is the row its last raw code opens on.
    ends = np.append(np.flatnonzero(starts_new)[1:] - 1, len(first) - 1)
    return merged[unit_of_row], reach[ends]


def _cwicr_far_rows(unit_of_row: Any, unit_opened: Any, read_rows: int) -> Any:
    """Rows to read ahead of the stream, because their set came back to them much later.

    A set is processed once all of its rows are in, and every set that opened
    after it waits for it. So a set whose last rows sit far down the file holds
    everything between its first and last row in memory. The AR and FR CWICR
    bases do this: about 600 items open near row 158 000 and get their last two
    or three rows near row 726 000, which held 570 000 rows, two thirds of the
    base, in one frame.

    Those late rows are few, so they are read on their own first and handed to
    the transform with the rest of their set, and the stream skips them when it
    gets there. A row is read ahead once it lies more than ``read_rows`` rows
    past its set's first row and past the row the set's last raw code opens on,
    so the set's codes still first appear in the stream in their file order.
    Read-ahead is capped at ``_CWICR_FAR_ROWS_PER_READ`` reads' worth of rows by
    raising that distance; whatever stays over it is held as before.

    Returns the file row indices, ascending.
    """
    import numpy as np

    if not len(unit_of_row):
        return np.empty(0, dtype=np.int64)
    rows = np.arange(len(unit_of_row), dtype=np.int64)
    first = np.full(len(unit_opened), len(unit_of_row), dtype=np.int64)
    np.minimum.at(first, unit_of_row, rows)
    distance = np.where(rows > unit_opened[unit_of_row], rows - first[unit_of_row], 0)
    hold = read_rows
    cap = _CWICR_FAR_ROWS_PER_READ * read_rows
    if np.count_nonzero(distance > hold) > cap:
        hold = max(hold, int(np.partition(distance, len(distance) - cap - 1)[len(distance) - cap - 1]))
    return np.flatnonzero(distance > hold)


def _cwicr_take_rows(parquet: Any, columns: list[str], rows: Any, read_rows: int) -> Any:
    """The given rows of ``columns``, in file order, read batch by batch."""
    import numpy as np
    import pyarrow as pa

    parts = []
    if len(rows):
        offset = 0
        for record_batch in parquet.iter_batches(batch_size=read_rows, columns=columns):
            lo, hi = np.searchsorted(rows, [offset, offset + record_batch.num_rows])
            if hi > lo:
                parts.append(record_batch.take(pa.array(rows[lo:hi] - offset)))
            offset += record_batch.num_rows
            if hi == len(rows):
                break
    if parts:
        return pa.Table.from_batches(parts)
    return parquet.schema_arrow.empty_table().select(columns)


def _process_and_insert_cwicr(parquet_path: str, db_id: str, db_file: str) -> dict[str, Any]:
    """Process a CWICR parquet and insert it into PostgreSQL. Runs in a thread.

    The parquet is read in batches of ``_PARQUET_READ_ROWS`` rows, never as one
    frame: read whole, a country base peaked at 2 to 8 GiB of resident memory,
    far over what a 3 GB server leaves for an import.

    A work item (rate code) spans several rows, its resources, scope steps and
    variant slots, and those rows are not always next to each other: the CWICR
    bases come back to a code up to ~100 rows later, a national base up to
    ~28 000 rows later. So a first pass over the ``rate_code`` column alone
    records where each code's last row is, and a code is processed only once
    every one of its rows has been read. Codes are released in the order they
    first appear, so the rows reach the database in the same order and in the
    same flushes as when the whole file was one frame, and the transform
    (:func:`_import_cwicr_codes`) sees each code exactly as it did then. The
    few rows a code comes back to much later are read ahead
    (:func:`_cwicr_far_rows`), so such a code does not hold every row between.

    The rows go to ``_pg_bulk_insert_cost_rows`` (PostgreSQL ``COPY`` into a
    staging table + ``INSERT ... ON CONFLICT (code, region) DO NOTHING``) every
    ``_INSERT_FLUSH_ROWS`` rows. Each flush commits on its own, so an import that
    dies part way keeps the flushes before it and a rerun adds only what is
    missing. ``db_file`` carries the sync SQLAlchemy URL
    (``postgresql+psycopg2://...``) of the target cluster.
    """
    import pyarrow.parquet as pq

    # Closed on the way out: an open handle on Windows keeps the cached
    # parquet from being replaced by the next download.
    with pq.ParquetFile(parquet_path) as parquet:
        return _stream_cwicr_parquet(parquet, parquet_path, db_id, db_file)


def _stream_cwicr_parquet(parquet: Any, parquet_path: str, db_id: str, db_file: str) -> dict[str, Any]:
    """The body of :func:`_process_and_insert_cwicr`, over an open parquet."""
    import logging
    import time

    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc

    _log = logging.getLogger("cwicr_import")
    start = time.monotonic()

    total_rows = parquet.metadata.num_rows
    _orig_by_lower = {n.strip().lower(): n for n in parquet.schema_arrow.names}
    if "rate_code" not in _orig_by_lower:
        return {"imported": 0, "skipped": 0, "total_rows": total_rows, "error": "no rate_code column"}
    _use_cols = [_orig_by_lower[k] for k in _CWICR_NEEDED_COLUMNS if k in _orig_by_lower]

    read_rows = max(1, int(_PARQUET_READ_ROWS))
    float_columns = _cwicr_int_columns_read_as_float(parquet, _use_cols)
    unit_of_row, unit_opened = _cwicr_unit_ids(parquet, _orig_by_lower["rate_code"], float_columns, read_rows)
    # Rows read ahead of the stream (see :func:`_cwicr_far_rows`), and their set ids.
    far_rows = _cwicr_far_rows(unit_of_row, unit_opened, read_rows)
    far_table = _cwicr_take_rows(parquet, _use_cols, far_rows, read_rows)
    far_units = unit_of_row[far_rows]
    # Row index of the last row of every set the stream itself reads; a set is
    # complete once the import has read past it.
    in_stream = np.ones(len(unit_of_row), dtype=bool)
    in_stream[far_rows] = False
    unit_last = np.full(int(unit_of_row.max()) + 1 if len(unit_of_row) else 0, -1, dtype=np.int64)
    np.maximum.at(unit_last, unit_of_row[in_stream], np.flatnonzero(in_stream))
    del in_stream

    # CWICR parquet carries no currency column - every rate is denominated in
    # the region's local currency. Resolve it ONCE from ``db_id`` (constant for
    # the whole import) so each row persists its true ISO currency instead of
    # the empty string that read-side fallbacks then had to paper over.
    tally = _CwicrImportTally(db_file, _resolve_currency(None, db_id))

    # Rows read but not processed yet: the batches they came in, and their set ids.
    pending: list[Any] = []
    pending_units: list[Any] = []
    rows_read = 0
    for record_batch in parquet.iter_batches(batch_size=read_rows, columns=_use_cols):
        if not record_batch.num_rows:
            continue
        n = record_batch.num_rows
        batch_units = unit_of_row[rows_read : rows_read + n]
        lo, hi = np.searchsorted(far_rows, [rows_read, rows_read + n])
        if hi > lo:
            # These rows were read ahead and travel with their set's frame.
            keep = np.ones(n, dtype=bool)
            keep[far_rows[lo:hi] - rows_read] = False
            record_batch = record_batch.filter(pa.array(keep))
            batch_units = batch_units[keep]
        rows_read += n
        if record_batch.num_rows:
            pending.append(record_batch)
            pending_units.append(batch_units)
        if not pending_units:
            continue

        units = pending_units[0] if len(pending_units) == 1 else np.concatenate(pending_units)
        # Release every set that first appeared before the earliest set still
        # waiting for rows. Those are complete, and nothing that comes later
        # can belong in front of them.
        waiting = units[unit_last[units] >= rows_read]
        ready = units < waiting.min() if waiting.size else np.ones(len(units), dtype=bool)
        if not ready.any():
            continue
        table = pa.Table.from_batches(pending)
        if ready.all():
            pending, pending_units = [], []
        else:
            mask = pa.array(ready)
            pending = table.filter(pc.invert(mask)).to_batches()
            pending_units = [units[~ready]]
            table = table.filter(mask)
        if far_units.size:
            # Every set below the earliest one still waiting has had its first
            # row read, so its read-ahead rows belong in this frame. They go at
            # the end: the set's raw codes all opened before them, so no code's
            # first appearance moves, and its own rows stay in file order.
            bound = waiting.min() if waiting.size else units.max() + 1
            joins = far_units < bound
            if joins.any():
                table = pa.concat_tables([table, far_table.filter(pa.array(joins))])
                far_table = far_table.filter(pa.array(~joins))
                far_units = far_units[~joins]
        _import_cwicr_codes(_cwicr_arrow_frame(table, float_columns), db_id, tally)
        del table

    if rows_read != len(unit_of_row) or pending or far_units.size:
        # The first pass and this one disagree about the file, or a set never
        # completed. Either way the rows above are not the whole base.
        raise RuntimeError(
            f"CWICR parquet {parquet_path} changed while it was imported "
            f"({len(unit_of_row)} rows indexed, {rows_read} read)"
        )
    if not total_rows:
        # An empty base still reports what the transform makes of no rows.
        _import_cwicr_codes(
            _cwicr_arrow_frame(parquet.schema_arrow.empty_table().select(_use_cols), float_columns), db_id, tally
        )
    # Whatever the last set did not fill a flush with lands here.
    tally.flush()

    elapsed = round(time.monotonic() - start, 1)
    _log.info(
        "Grouped %d unique items from %d rows; %d per-component variant catalogs, "
        "scope_of_work for %d rate_codes, %d resource components",
        tally.unique_items,
        total_rows,
        tally.variant_catalogs,
        tally.scope_codes,
        tally.resource_components,
    )
    _log.info(
        "CWICR %s: %d imported, %d skipped, %d rejected by the database in %.1fs",
        db_id,
        tally.imported,
        tally.skipped,
        len(tally.failed_codes),
        elapsed,
    )

    return {
        "imported": tally.imported,
        "skipped": tally.skipped,
        "failed": len(tally.failed_codes),
        "failed_codes": tally.failed_codes[:_FAILED_CODES_REPORTED],
        "total_rows": total_rows,
        "unique_items": tally.unique_items,
        # Total resource components carried by the imported work items. Each
        # CWICR work item (rate_code) bundles a labour/material/equipment
        # breakdown in its ``components`` array; surfacing the aggregate count
        # lets the partner-pack installer report the embedded resource database
        # it just loaded alongside the work catalog.
        "resource_components": tally.resource_components,
        "database": db_id,
    }


# Labour resources carry the same opaque code in every regional CWICR base
# (two letters, six letters, four letters, underscore separated), while the
# row_type text, the unit and the is_labor flag are translated or left unset in
# many of them (DE_BERLIN, CS_PRAGUE, IT_ROME, ...). Materials, machines and
# abstract resources never use this shape.
_CWICR_LABOR_CODE_RE = r"^[A-Z]{2}_[A-Z]{6}_[A-Z]{4}$"


def _cwicr_resource_types(res_df: pd.DataFrame, labor_units: set[str]) -> pd.Series:  # noqa: F821
    """Classify CWICR resource rows into labor / material / equipment / ... .

    Language independent: the translated ``row_type`` text is only a fallback
    for bases that carry no ``is_abstract`` flag.
    """

    import pandas as pd

    def _flag(name: str) -> pd.Series:
        if name in res_df.columns:
            return res_df[name].fillna(False).astype(bool)
        return pd.Series(False, index=res_df.index)

    row_type = (
        res_df["row_type"].fillna("").astype(str) if "row_type" in res_df.columns else pd.Series("", index=res_df.index)
    )
    is_mach = _flag("is_machine")
    is_mat = _flag("is_material")
    is_abstract = _flag("is_abstract") | (row_type == "Abstract resource")
    labor_unit = res_df["_unit"].str.lower().isin(labor_units)
    is_labor = _flag("is_labor") | res_df["_code"].astype(str).str.match(_CWICR_LABOR_CODE_RE)
    operator_code = res_df["_code"].astype(str).str.match(OPERATOR_CODE_RE.pattern)

    ctype = pd.Series("other", index=res_df.index, dtype=object)
    ctype = ctype.mask(is_abstract, "material")
    ctype = ctype.mask(is_mat & ~labor_unit, "material")
    ctype = ctype.mask(is_mat & labor_unit, "labor")
    ctype = ctype.mask(is_mach, "equipment")
    # The operator of a machine: the German row_type word, or in any language
    # the operator code shape on a machine row.
    ctype = ctype.mask(is_mach & ((row_type == "Machinist") | operator_code), "operator")
    ctype = ctype.mask(is_mach & (row_type == "Electricity"), "electricity")
    # Explicit labour marks win over material/abstract: a labour line is never
    # a material, whatever the source flagged. Machines stay equipment.
    return ctype.mask(is_labor & ~is_mach, "labor")


def _import_cwicr_codes(df: pd.DataFrame, db_id: str, tally: _CwicrImportTally) -> None:  # noqa: F821
    """Turn the parquet rows of a set of complete work items into cost rows.

    ``df`` holds every row of each work item it touches, in file order, so the
    vectorized pandas below (no iterrows over the full set) gives each item what
    it gave when the whole file was one frame. The rows go into ``tally``, which
    flushes them; the per-item indexes built here are dropped on return.
    """
    import json as _json
    import math

    import pandas as pd

    # 2. Vectorized processing - use groupby.first() instead of iterrows
    if "rate_original_name" in df.columns and "rate_final_name" in df.columns:
        df["_desc"] = _join_work_name_columns(
            df["rate_original_name"].fillna("").astype(str).str.strip(),
            df["rate_final_name"].fillna("").astype(str).str.strip(),
            join=not base_registry.is_national_region(db_id),
        )
    elif "rate_original_name" in df.columns:
        df["_desc"] = df["rate_original_name"].fillna("").astype(str)
    else:
        df["_desc"] = ""

    # Aggregate: take first row's values per rate_code (vectorized, no iteration)
    agg_cols = {}
    for col in [
        "_desc",
        "rate_unit",
        "total_cost_per_position",
        "collection_name",
        "department_name",
        "section_name",
        "subsection_name",
        "category_type",
        "cost_of_working_hours",
        "total_value_machinery_equipment",
        "total_material_cost_per_position",
        "total_labor_hours_all_personnel",
        "count_total_people_per_unit",
    ]:
        if col in df.columns:
            agg_cols[col] = "first"

    # Abstract-resource rows carry per-variant price options; preserve them so the UI can offer a picker.
    # Column names follow the actual CWICR parquet schema (variable_parts / est_price_all_values),
    # not the legacy aliases. position_count is a single per-rate_code total, not per-variant.
    _ABSTRACT_COLS = (
        "row_type",
        "price_abstract_resource_variable_parts",
        "price_abstract_resource_est_price_all_values",
        "price_abstract_resource_position_count",
        "price_abstract_resource_est_price_min",
        "price_abstract_resource_est_price_max",
        "price_abstract_resource_est_price_mean",
        "price_abstract_resource_est_price_median",
        "price_abstract_resource_unit",
        "price_abstract_resource_group_per_unit",
        "price_abstract_resource_variable_parts_per_unit",
        "price_abstract_resource_est_price_all_values_per_unit",
        "price_abstract_resource_common_start",
    )
    for col in _ABSTRACT_COLS:
        if col in df.columns:
            agg_cols[col] = "first"

    grouped = df.groupby("rate_code", sort=False).agg(agg_cols)
    tally.unique_items += len(grouped)

    # 3. Build insert tuples (vectorized - no Python loop over rows)
    def _safe_float(v: object) -> float:
        if v is None:
            return 0.0
        try:
            f = float(v)  # type: ignore[arg-type]
            return 0.0 if math.isnan(f) else f
        except (ValueError, TypeError):
            return 0.0

    def _safe_str(v: object) -> str:
        if v is None or (isinstance(v, float) and pd.isna(v)):
            return ""
        return str(v).strip()

    # 4. Pre-build resource components per rate_code using vectorized pandas
    # Filter out empty rows, then group resources by rate_code
    _LABOR_UNITS = {"hrs", "h", "person-hour", "person-hours", "man-hours"}

    # Handle column name variants across different CWICR regional databases:
    # Most databases use: resource_cost, resource_price_per_unit_current
    # ENG_TORONTO uses:   resource_cost_eur, resource_price_per_unit_eur_current
    _cost_col = "resource_cost" if "resource_cost" in df.columns else "resource_cost_eur"
    _price_col = (
        "resource_price_per_unit_current"
        if "resource_price_per_unit_current" in df.columns
        else "resource_price_per_unit_eur_current"
    )

    res_cols = [
        "rate_code",
        "resource_name",
        "resource_code",
        "resource_unit",
        "resource_quantity",
        _price_col,
        _cost_col,
        "row_type",
        "is_machine",
        "is_material",
        "is_labor",
    ]
    available_res_cols = [c for c in res_cols if c in df.columns]

    # ── Per-component variants index (from Abstract resource rows) ──
    # Indexed by (rate_code, resource_code) so the variant catalog is stamped
    # onto the matching component below.
    abstract_variants_by_pair = build_component_variant_catalogs(df)
    tally.variant_catalogs += len(abstract_variants_by_pair)
    # Labour hours by trade, people per day, mass, MasterFormat; machine class
    # and operator grade per resource line.
    facts_by_code, classification_by_code = position_facts(df)
    attributes_by_pair = resource_attributes(df)

    # ── Scope-of-work index ──
    # ``work_composition_text`` carries the ordered steps describing HOW a
    # position is performed (e.g. "Установка телескопических стоек." /
    # "Bodenbearbeitung nach Maß." / "Préparation du sol."). The companion
    # ``is_scope`` flag is set in EN/RU exports but stays False in DE/FR
    # exports, so we don't gate on it - instead we treat any row with a
    # non-empty ``work_composition_text`` AND an empty ``resource_name`` as
    # a scope step. Verified universal across all 16 cached regional
    # parquets (168 120 scope rows in each, 0 overlaps with resource rows).
    scope_by_code: dict[str, list[str]] = {}
    if "work_composition_text" in df.columns:
        wct_str = df["work_composition_text"].fillna("").astype(str)
        rname_str = df["resource_name"].fillna("").astype(str) if "resource_name" in df.columns else None
        scope_mask = wct_str.str.len() > 0
        if rname_str is not None:
            scope_mask = scope_mask & (rname_str.str.len() == 0)
        scope_sub = df[scope_mask][["rate_code", "work_composition_text"]]
        for _, r in scope_sub.iterrows():
            rc = _safe_str(r.get("rate_code", ""))
            text = _safe_str(r.get("work_composition_text", ""))
            if not rc or not text or text == "nan":
                continue
            scope_by_code.setdefault(rc, []).append(text[:500])
    tally.scope_codes += len(scope_by_code)

    resources_by_code: dict[str, list[dict]] = {}
    if "resource_name" in df.columns and _cost_col in df.columns:
        # Filter rows that have resource data (non-empty name, non-zero cost)
        res_df = df[
            available_res_cols
            + (
                ["price_abstract_resource_variable_parts"]
                if "price_abstract_resource_variable_parts" in df.columns
                else []
            )
        ].copy()
        res_df = res_df[res_df["resource_name"].fillna("").str.len() > 0]
        if _cost_col in res_df.columns:
            # A row is a genuine resource component when it carries EITHER a
            # cost OR a norm quantity. Coefficient bases (Vietnam Dinh Muc,
            # Indonesia AHSP) publish the full labour / material / machine
            # breakdown with norm quantities but no prices (priced regionally),
            # so gating on cost alone dropped every one of their resources.
            # Keeping rows that carry a quantity fixes that; priced bases are
            # unaffected (their resource rows already carry a cost) beyond also
            # retaining a few legitimately unpriced-but-quantified lines.
            _keep = res_df[_cost_col].fillna(0).astype(float).abs() > 0.001
            if "resource_quantity" in res_df.columns:
                _keep = _keep | (pd.to_numeric(res_df["resource_quantity"], errors="coerce").fillna(0.0).abs() > 1e-9)
            # Abstract-resource rows are variant slots the user picks from - keep
            # them even when both cost and quantity are zero. Without this
            # carve-out KAME-LI-MENE-KAPU and similar amortisation / option rows
            # get silently dropped and the user loses one of their variant picks.
            if "price_abstract_resource_variable_parts" in res_df.columns:
                _keep = _keep | (res_df["price_abstract_resource_variable_parts"].fillna("").astype(str).str.len() > 0)
            res_df = res_df[_keep]
        if "row_type" in res_df.columns:
            res_df = res_df[res_df["row_type"].fillna("") != "Scope of work"]

        # FULLY VECTORIZED: build component dicts via column operations, then
        # group by rate_code once using a dict accumulator. This replaces the
        # previous iterrows() loop which was O(N) Python interpreter overhead
        # (~5min for 900K rows → now ~5s).
        if len(res_df) > 0:
            # Normalize types
            res_df["_rc"] = res_df["rate_code"].astype(str)
            res_df["_name"] = res_df["resource_name"].fillna("").astype(str).str.slice(0, 200)
            res_df["_code"] = (
                res_df["resource_code"].fillna("").astype(str).str.slice(0, 50)
                if "resource_code" in res_df.columns
                else ""
            )
            res_df["_unit"] = (
                res_df["resource_unit"].fillna("").astype(str).str.slice(0, 20)
                if "resource_unit" in res_df.columns
                else ""
            )
            res_df["_qty"] = (
                pd.to_numeric(res_df["resource_quantity"], errors="coerce").fillna(0.0).round(4)
                if "resource_quantity" in res_df.columns
                else 0.0
            )
            res_df["_rate"] = (
                pd.to_numeric(res_df[_price_col], errors="coerce").fillna(0.0).round(2)
                if _price_col in res_df.columns
                else 0.0
            )
            res_df["_cost_v"] = pd.to_numeric(res_df[_cost_col], errors="coerce").fillna(0.0).round(2)

            # Compute ctype vectorized
            ctype_arr = _cwicr_resource_types(res_df, _LABOR_UNITS)
            res_df["_type"] = ctype_arr

            # Build records via zip over numpy arrays - much faster than iterrows
            rc_arr = res_df["_rc"].to_numpy()
            name_arr = res_df["_name"].to_numpy()
            code_arr = res_df["_code"].to_numpy()
            unit_arr = res_df["_unit"].to_numpy()
            qty_arr = res_df["_qty"].to_numpy()
            rate_arr = res_df["_rate"].to_numpy()
            cost_arr = res_df["_cost_v"].to_numpy()
            type_arr = res_df["_type"].to_numpy()

            # strict=True surfaces array length drift immediately instead of
            # silently truncating component rows mid-import - important for a
            # cost-data pipeline where a missing column would otherwise corrupt
            # the assembly composition without leaving any audit trail.
            for rc, nm, cd, un, qt, rt, cs, tp in zip(
                rc_arr,
                name_arr,
                code_arr,
                unit_arr,
                qty_arr,
                rate_arr,
                cost_arr,
                type_arr,
                strict=True,
            ):
                comps = resources_by_code.get(rc)
                if comps is None:
                    comps = []
                    resources_by_code[rc] = comps
                comp: dict[str, Any] = {
                    "name": nm,
                    "code": cd,
                    "unit": un,
                    "quantity": float(qt),
                    "unit_rate": float(rt),
                    "cost": float(cs),
                    "type": tp,
                }
                # Stamp per-component variant catalog if this resource is one
                # of the abstract-resource (variant) slots for this rate.
                v_data = abstract_variants_by_pair.get((rc, cd))
                if v_data is not None:
                    comp["available_variants"] = v_data["variants"]
                    comp["available_variant_stats"] = v_data["variant_stats"]
                stamp_resource_attributes(comp, attributes_by_pair.get((rc, cd)))
                comps.append(comp)

    # The raw rows are no longer needed; only ``grouped`` and the per-code
    # indexes above survive into the row building below.
    del df
    tally.resource_components += sum(len(v) for v in resources_by_code.values())
    resolved_currency = tally.currency

    for rate_code, row in grouped.iterrows():
        desc = _safe_str(row.get("_desc", ""))
        if len(desc) < 3:
            desc = _safe_str(row.get("subsection_name", ""))
        if len(desc) < 3:
            tally.skipped += 1
            continue

        code = _safe_str(rate_code)[:100]
        if not code:
            tally.skipped += 1
            continue

        unit = _safe_str(row.get("rate_unit", "m2"))[:20] or "m2"
        rate = round(_safe_float(row.get("total_cost_per_position", 0)), 2)

        classification: dict[str, str] = {}
        for key in ("collection_name", "department_name", "section_name", "subsection_name"):
            val = _safe_str(row.get(key, ""))
            if val:
                classification[key.replace("_name", "")] = val
        cat = _safe_str(row.get("category_type", ""))
        if cat:
            classification["category"] = cat
        classification.update(classification_by_code.get(str(rate_code), {}))

        metadata: dict[str, Any] = {}
        for mkey, col in [
            ("labor_cost", "cost_of_working_hours"),
            ("equipment_cost", "total_value_machinery_equipment"),
            ("material_cost", "total_material_cost_per_position"),
            ("labor_hours", "total_labor_hours_all_personnel"),
            ("workers_per_unit", "count_total_people_per_unit"),
        ]:
            v = _safe_float(row.get(col, 0))
            if v > 0:
                metadata[mkey] = round(v, 2)

        # ── Scope of work - ordered steps describing HOW the position is
        # performed (e.g. "Установка телескопических стоек."). Sourced from
        # rows flagged ``is_scope=True`` and pre-indexed above.
        steps = scope_by_code.get(code)
        if steps:
            metadata["scope_of_work"] = steps

        built_variants = build_position_variants(row)
        if built_variants is not None:
            metadata["variants"], metadata["variant_stats"] = built_variants
        metadata.update(facts_by_code.get(str(rate_code), {}))
        metadata["cwicr_rev"] = CWICR_DATA_REV

        # Get full resource components for this rate_code
        components = resources_by_code.get(code, [])

        tally.add(
            (
                str(uuid.uuid4()),
                code,
                desc[:500],
                unit,
                str(rate),
                resolved_currency,
                "cwicr",
                _json.dumps(classification),
                "[]",
                _json.dumps(components),
                "{}",
                1,
                db_id,
                _json.dumps(metadata),
            )
        )


def _build_cwicr_items(df: pd.DataFrame, db_id: str) -> list[dict[str, Any]]:  # noqa: F821
    """Legacy - kept for reference but no longer called."""
    import math

    import pandas as pd_local

    # Normalize column names
    df = df.copy()
    df.columns = [str(c).strip().lower() for c in df.columns]

    def _safe(val: object) -> float:
        if val is None:
            return 0.0
        try:
            f = float(val)  # type: ignore[arg-type]
            return 0.0 if math.isnan(f) else f
        except (ValueError, TypeError):
            return 0.0

    def _str(val: object) -> str:
        if val is None or (isinstance(val, float) and pd_local.isna(val)):
            return ""
        return str(val).strip()

    # Build description column
    if "rate_original_name" in df.columns and "rate_final_name" in df.columns:
        df.loc[:, "_full_desc"] = _join_work_name_columns(
            df["rate_original_name"].fillna("").astype(str).str.strip(),
            df["rate_final_name"].fillna("").astype(str).str.strip(),
            join=not base_registry.is_national_region(db_id),
        )

    if "rate_code" not in df.columns:
        return []

    grouped = df.groupby("rate_code", sort=False)
    total_rows = len(df)
    logger.info("Grouped into %d unique rate_codes from %d rows", len(grouped), total_rows)

    result_items: list[dict[str, Any]] = []
    item_count = 0

    for rate_code, group in grouped:
        first = group.iloc[0]

        desc = _str(first.get("_full_desc", "")) if "_full_desc" in first.index else ""
        if len(desc) < 3:
            desc = _str(first.get("rate_original_name", ""))
        if len(desc) < 3:
            desc = _str(first.get("subsection_name", ""))
        if len(desc) < 3:
            continue

        code = _str(rate_code)[:100] or f"CWICR-{db_id}-{item_count:06d}"
        unit = _str(first.get("rate_unit", "m2"))[:20] or "m2"
        rate = _safe(first.get("total_cost_per_position", 0))

        classification: dict[str, str] = {}
        for key in ("collection_name", "department_name", "section_name", "subsection_name"):
            val = _str(first.get(key, ""))
            if val:
                classification[key.replace("_name", "")] = val
        cat_type = _str(first.get("category_type", ""))
        if cat_type:
            classification["category"] = cat_type

        # Extract summary metadata from first row only (skip per-row component iteration for speed)
        labor_total = _safe(first.get("cost_of_working_hours", 0))
        equipment_total = _safe(first.get("total_value_machinery_equipment", 0))
        material_total = _safe(first.get("total_material_cost_per_position", 0))
        labor_hours = _safe(first.get("total_labor_hours_all_personnel", 0))

        metadata: dict[str, Any] = {}
        if labor_total > 0:
            metadata["labor_cost"] = round(labor_total, 2)
        if equipment_total > 0:
            metadata["equipment_cost"] = round(equipment_total, 2)
        if material_total > 0:
            metadata["material_cost"] = round(material_total, 2)
        if labor_hours > 0:
            metadata["labor_hours"] = round(labor_hours, 2)
        workers = _safe(first.get("count_total_people_per_unit", 0))
        if workers > 0:
            metadata["workers_per_unit"] = round(workers, 1)

        result_items.append(
            {
                "code": code,
                "description": desc[:500],
                "unit": unit,
                "rate": str(round(rate, 2)),
                # CWICR parquets don't carry a currency column - every rate
                # is denominated in the region's local currency. Resolve
                # via the central region map so the picker shows the right
                # ISO code (e.g. RU_STPETERSBURG → RUB, not USD fallback).
                "currency": _resolve_currency(None, db_id),
                "source": "cwicr",
                "classification": classification,
                "tags": [],
                "components": [],
                "descriptions": {},
                "is_active": True,
                "region": db_id,
                "metadata": metadata,
            }
        )
        item_count += 1

    return result_items

    # Old processing code removed - now handled by _build_cwicr_items() + batch insert above
    pass  # unreachable - function returns above


async def _bulk_insert_costs(session: AsyncSession, items: list[dict]) -> int:
    """Async wrapper: runs the PostgreSQL bulk insert in a worker thread.

    Routes to the ON CONFLICT DO NOTHING bulk helper on a short-lived sync
    engine so the heavy load never blocks the async session pool.
    """
    import asyncio

    from app.config import get_settings

    settings = get_settings()

    # PostgreSQL: build positional rows matching the CWICR column order and run
    # the idempotent ON CONFLICT (code, region) DO NOTHING bulk insert.
    import json as _json

    rows: list[tuple] = [
        (
            str(uuid.uuid4()),
            item["code"],
            item["description"][:500],
            item["unit"][:20],
            item["rate"],
            # Resolve the region currency when the item has none, so PG rows
            # never land with an empty currency (matches the SQLite path).
            item.get("currency") or _resolve_currency(None, item.get("region", "")),
            item.get("source", "cwicr"),
            _json.dumps(item.get("classification", {})),
            "[]",
            "[]",
            "{}",
            1,
            item.get("region", ""),
            _json.dumps(item.get("metadata", {})),
        )
        for item in items
    ]
    return await asyncio.to_thread(_pg_bulk_insert_cost_rows, settings.database_sync_url, rows)


# ── Delete CWICR database ───────────────────────────────────────────────────


@router.delete(
    "/actions/clear-database/",
    dependencies=[Depends(RequireRole("admin"))],
)
async def clear_cost_database(
    session: SessionDep,
    _user_id: CurrentUserId,
    source: str = Query(
        default="",
        description="Filter by source (e.g. 'cwicr'). Empty = delete ALL.",
    ),
) -> dict:
    """Delete cost items. Optionally filter by source."""
    from sqlalchemy import delete as sql_delete

    from app.modules.costs.models import CostItem

    if source:
        stmt = sql_delete(CostItem).where(CostItem.source == source)
    else:
        stmt = sql_delete(CostItem)

    result = await session.execute(stmt)
    if source in ("", "cwicr"):
        # Every loaded base was CWICR rows, so no stored market or language
        # describes anything any more.
        from app.modules.costs.models import CostBaseState

        await session.execute(sql_delete(CostBaseState))
    await session.commit()
    count = result.rowcount  # type: ignore[union-attr]

    _invalidate_cost_cache()
    return {"deleted": count, "source_filter": source or "all"}


# ── Export cost database as Excel ────────────────────────────────────────────


def _append_rows(ws: Any, rows: list[list[object]]) -> None:
    """Append plain rows to a write-only sheet. Pure, so it runs in a worker thread."""
    for row in rows:
        ws.append(row)


def _save_workbook(wb: Any) -> io.BytesIO:
    """Save a workbook into a rewound buffer. Pure, so it runs in a worker thread."""
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def _excel_safe(value: object) -> object:
    """Neutralize spreadsheet formula injection in exported text cells.

    Imported catalogues are user-supplied, so a cell starting with ``=``,
    ``+``, ``-``, ``@``, tab or CR would execute as a formula (or DDE
    payload) when another user opens the export in Excel/LibreOffice.
    Prefixing with an apostrophe makes Excel render it as literal text.
    """
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


@router.get(
    "/actions/export-excel/",
    dependencies=[Depends(RequirePermission("costs.list"))],
)
async def export_cost_database(
    session: SessionDep,
    _user_id: CurrentUserId,
) -> StreamingResponse:
    """Export all cost items as Excel file.

    Uses openpyxl write_only mode and batched DB fetching (1000 rows)
    to keep memory usage constant regardless of dataset size.
    """
    from openpyxl import Workbook
    from sqlalchemy import select

    from app.modules.costs.models import CostItem

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(title="Cost Database")

    # Header row
    ws.append(["Code", "Description", "Unit", "Rate", "Currency", "Source", "Region"])

    # Fetch in batches to avoid loading 50K+ rows into memory at once
    batch_size = 1000
    offset = 0
    base_stmt = select(CostItem).where(CostItem.is_active.is_(True)).order_by(CostItem.code, CostItem.id)

    while True:
        result = await session.execute(base_stmt.offset(offset).limit(batch_size))
        items = result.scalars().all()
        if not items:
            break

        rows: list[list[object]] = []
        for item in items:
            try:
                rate_val = float(item.rate)
            except (ValueError, TypeError):
                rate_val = 0
            rows.append(
                [
                    _excel_safe(item.code),
                    _excel_safe(item.description),
                    _excel_safe(item.unit),
                    rate_val,
                    _excel_safe(item.currency),
                    _excel_safe(item.source),
                    _excel_safe(getattr(item, "region", "")),
                ]
            )
        # The whole active cost database can run to tens of thousands of rows;
        # writing them into the sheet is pure CPU and goes to a worker thread.
        await asyncio.to_thread(_append_rows, ws, rows)

        if len(items) < batch_size:
            break
        offset += batch_size

    output = await asyncio.to_thread(_save_workbook, wb)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="cost_database.xlsx"'},
    )


# ── BIM-element cost suggestions ─────────────────────────────────────────────


@router.post(
    "/suggest-for-element/",
    response_model=list[CostSuggestion],
    dependencies=[Depends(RequirePermission("costs.read"))],
)
async def suggest_costs_for_element(
    request: SuggestCostsForElementRequest,
    _user_id: CurrentUserId,
    service: CostItemService = Depends(_get_service),
) -> list[CostSuggestion]:
    """Rank cost items that match a BIM element (body-only variant).

    The frontend already has the element loaded in the viewer, so the
    cheapest path is to pass the fields inline and avoid a second DB
    round-trip.  Returns at most ``request.limit`` suggestions sorted by
    relevance score (0..1).
    """
    return await service.suggest_for_bim_element(
        element_type=request.element_type,
        name=request.name,
        discipline=request.discipline,
        properties=request.properties,
        quantities=request.quantities,
        classification=request.classification,
        limit=request.limit,
        region=request.region,
    )


@router.post(
    "/suggest-for-element/{bim_element_id}/",
    response_model=list[CostSuggestion],
    dependencies=[Depends(RequirePermission("costs.read"))],
)
async def suggest_costs_for_element_by_id(
    bim_element_id: uuid.UUID,
    session: SessionDep,
    _user_id: CurrentUserId,
    limit: int = Query(default=5, ge=1, le=50),
    region: str | None = Query(default=None),
    service: CostItemService = Depends(_get_service),
) -> list[CostSuggestion]:
    """Convenience: load a ``BIMElement`` by ID and rank cost suggestions.

    Raises 404 if the element does not exist.  Classification is pulled
    from ``element.metadata_['classification']`` when present (BIM elements
    do not have a dedicated classification column).
    """
    # Local import to avoid a hard dependency loop between costs and bim_hub.
    from app.modules.bim_hub.service import BIMHubService

    bim_service = BIMHubService(session)
    try:
        element = await bim_service.get_element(bim_element_id)
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        logger.exception("suggest_costs_for_element_by_id: failed to load element")
        raise HTTPException(status_code=500, detail="Failed to load BIM element") from exc

    from app.modules.bim_hub.router import _verify_model_access

    await _verify_model_access(bim_service, element.model_id, str(_user_id))

    # BIMElement has no `classification` column; pull from metadata if present.
    classification: dict[str, str] | None = None
    meta = getattr(element, "metadata_", None)
    if isinstance(meta, dict):
        candidate = meta.get("classification")
        if isinstance(candidate, dict):
            classification = {k: str(v) for k, v in candidate.items() if isinstance(v, (str, int))}

    # Quantities may contain non-float entries in practice; coerce safely.
    quantities_raw = getattr(element, "quantities", None) or {}
    quantities: dict[str, float] = {}
    if isinstance(quantities_raw, dict):
        for key, val in quantities_raw.items():
            try:
                quantities[str(key)] = float(val)
            except (TypeError, ValueError):
                continue

    return await service.suggest_for_bim_element(
        element_type=getattr(element, "element_type", None),
        name=getattr(element, "name", None),
        discipline=getattr(element, "discipline", None),
        properties=getattr(element, "properties", None),
        quantities=quantities,
        classification=classification,
        limit=limit,
        region=region,
    )


# ── CWICR Matcher (T12) ───────────────────────────────────────────────────


@router.post("/match/", response_model=list[MatchResult])
async def match_cwicr(
    request: CwicrMatchRequest,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
) -> list[MatchResult]:
    """Rank CWICR cost items for a free-form BOQ description.

    The endpoint is read-only against the cost database and is therefore
    public (matches the existing autocomplete + search endpoints). The
    optional ``mode`` selector chooses between ``lexical`` (always
    available), ``semantic`` (requires the ``[semantic]`` extra), and
    ``hybrid`` (blends both, falls back to lexical when deps absent).
    """
    _ = user_id  # accept anonymous - matches /autocomplete + /search
    return await match_cwicr_items(
        session,
        request.query,
        unit=request.unit,
        lang=request.lang,
        top_k=request.top_k,
        mode=request.mode,
        region=request.region,
    )


@router.post("/match-from-position/", response_model=list[MatchResult])
async def match_cwicr_from_position(
    request: CwicrMatchFromPositionRequest,
    session: SessionDep,
    user_id: CurrentUserId = None,  # type: ignore[assignment]
) -> list[MatchResult]:
    """Resolve a Position by id and run the CWICR matcher on its description.

    Returns 404 if the position does not exist.  Empty list is returned
    (200) when the position has no description - that's the BOQ editor's
    "scroll past empty rows" UX path.
    """
    _ = user_id
    try:
        return await match_cwicr_for_position(
            session,
            request.position_id,
            top_k=request.top_k,
            mode=request.mode,
            lang=request.lang,
            region=request.region,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


# ── Cost Intelligence (v3.12.0 - Stream B) ────────────────────────────────


@router.get("/regional-adjust/", response_model=RegionalAdjustResponse)
async def regional_adjust(
    session: SessionDep,
    user: OptionalUserPayload,
    region: str = Query(..., min_length=2, max_length=64, description="Region code, e.g. DE_BERLIN"),
    category: str = Query(..., min_length=2, max_length=64, description="Category key"),
    # Round-7: ``Decimal`` for money - FastAPI parses the query string
    # without going through ``float``. The response model serialises
    # the values back out as strings so JS clients keep exact precision.
    base_rate: Decimal = Query(..., ge=0, description="Unit rate in the catalogue's currency"),
    subcategory: str | None = Query(
        default=None,
        max_length=64,
        description="Optional finer slice - falls back to the whole-category row when absent.",
    ),
) -> RegionalAdjustResponse:
    """Preview the same rate in a different region.

    Regional city cost index lookup - multiplies ``base_rate`` by
    the most recent ``factor`` on file for ``(region, category)``.
    When no factor exists, returns a 1:1 passthrough so the frontend
    can render the row without branching on null.

    Read-only and public (parity with autocomplete / search). The
    estimator is expected to confirm before applying the adjusted rate
    onto a BOQ position - no auto-apply.
    """
    _ = user  # accept anonymous
    svc = RegionalIndexService(session)
    adjusted, factor, source, effective = await svc.adjust(region, category, base_rate, subcategory=subcategory)
    return RegionalAdjustResponse(
        region=region.strip().upper(),
        category=category.strip().lower(),
        base_rate=base_rate,
        factor_applied=factor,
        adjusted_rate=adjusted,
        source=source,
        effective_date=effective,
    )


@router.get(
    "/regional-indices/",
    response_model=list[RegionalIndexResponse],
)
async def list_regional_indices(
    session: SessionDep,
    user: OptionalUserPayload,
    region: str = Query(..., min_length=2, max_length=64),
) -> list[RegionalIndexResponse]:
    """List every cost-index row for ``region``.

    Used by the Regional Adjust panel to populate the category picker
    and show historical effective dates. Ordered by category then
    effective_date desc so the freshest entries surface first.
    """
    _ = user
    svc = RegionalIndexService(session)
    rows = await svc.list_for_region(region)
    return [RegionalIndexResponse.model_validate(row) for row in rows]


@router.post("/certainty/batch/", response_model=list[CertaintyBadge])
async def get_cost_item_certainty_batch(
    body: CertaintyBatchRequest,
    session: SessionDep,
    user: OptionalUserPayload,
) -> list[CertaintyBadge]:
    """Return certainty badges for many cost items in a single round-trip.

    The list view renders one badge per visible row; fetching them
    individually fires N HTTP requests per page (one per row), which is
    a per-keystroke N+1 against the usage ledger. This endpoint folds
    the whole visible page into two grouped queries - ``count(*)`` and
    ``max(used_at)`` keyed by ``cost_item_id`` - then classifies each
    band in Python, so the page costs one request regardless of row
    count.

    Unknown ids are silently dropped (the badge is decorative - a
    missing row simply renders nothing on the client). Duplicate ids in
    the request collapse to one result. Public, mirroring the
    single-item endpoint.
    """
    _ = user

    # De-duplicate while preserving the caller's order so the response is
    # deterministic; cap at the request schema's max_length (validated on
    # ``ids``) so a hostile payload can't fan out into an unbounded IN().
    seen: set[uuid.UUID] = set()
    ordered_ids: list[uuid.UUID] = []
    for raw in body.ids:
        if raw not in seen:
            seen.add(raw)
            ordered_ids.append(raw)
    if not ordered_ids:
        return []

    from datetime import UTC, datetime

    from sqlalchemy import func

    from app.modules.costs.intelligence import (
        NEVER_USED_AGE_DAYS,
        classify_certainty,
    )
    from app.modules.costs.models import CostItemUsage
    from app.modules.costs.service import price_freshness

    # Only items that actually exist get a badge - resolve their ``source``,
    # price date and rate in one pass so the band carries the correct
    # provenance label and the price-freshness merge below has its inputs.
    item_rows = await session.execute(
        select(CostItem.id, CostItem.source, CostItem.price_as_of, CostItem.rate).where(CostItem.id.in_(ordered_ids))
    )
    source_by_id: dict[uuid.UUID, str] = {}
    price_info_by_id: dict[uuid.UUID, tuple[object, object]] = {}
    for row in item_rows.all():
        source_by_id[row[0]] = row[1] or "manual"
        price_info_by_id[row[0]] = (row[2], row[3])

    # Two grouped aggregates over the usage ledger - frequency + last use -
    # instead of one query per id. The composite index on
    # ``(cost_item_id, used_at)`` covers both.
    usage_rows = await session.execute(
        select(
            CostItemUsage.cost_item_id,
            func.count(CostItemUsage.id).label("freq"),
            func.max(CostItemUsage.used_at).label("last_used"),
        )
        .where(CostItemUsage.cost_item_id.in_(ordered_ids))
        .group_by(CostItemUsage.cost_item_id)
    )
    usage_by_id: dict[uuid.UUID, tuple[int, datetime | None]] = {
        row[0]: (int(row[1] or 0), row[2]) for row in usage_rows.all()
    }

    now = datetime.now(UTC)
    out: list[CertaintyBadge] = []
    for item_id in ordered_ids:
        if item_id not in source_by_id:
            continue
        frequency, last_used = usage_by_id.get(item_id, (0, None))
        if last_used is None:
            age_days = NEVER_USED_AGE_DAYS
            last_used_iso: datetime | None = None
        else:
            # SQLite returns naive datetimes; normalise to UTC-aware so the
            # diff matches the single-item endpoint's behaviour.
            if last_used.tzinfo is None:
                last_used = last_used.replace(tzinfo=UTC)
            age_days = max(0, int((now - last_used).total_seconds() // 86400))
            last_used_iso = last_used
        price_as_of, rate = price_info_by_id.get(item_id, (None, None))
        badge_data: dict[str, object] = {
            "cost_item_id": item_id,
            "frequency": frequency,
            "age_days": age_days,
            "source": source_by_id[item_id],
            "confidence_badge": classify_certainty(frequency, age_days),
            "last_used_at": last_used_iso,
        }
        # Same freshness merge as the single-item endpoint so the list badge
        # and the drill-down badge agree on the re-price-due state.
        badge_data.update(price_freshness(price_as_of, rate))
        out.append(CertaintyBadge.model_validate(badge_data))
    return out


@router.post("/usage-counts/")
async def get_cost_item_usage_counts(
    body: UsageCountsRequest,
    session: SessionDep,
    user: OptionalUserPayload,
) -> dict[str, int]:
    """Return ``{cost_item_id: usage_count}`` for the requested ids.

    Powers the Cost Database "used in N estimates" indicator. One grouped
    ``count(*)`` over the usage ledger keyed by ``cost_item_id`` resolves
    the whole visible page in a single round-trip - never one request per
    row. Ids with zero recorded uses are omitted from the response (the
    client treats a missing id as count 0), so the payload only carries
    the rows that actually have usage. Public, mirroring the certainty
    batch endpoint.
    """
    # De-duplicate, preserving order; the schema already caps ``ids`` length
    # so the grouped IN() can't fan out unboundedly.
    seen: set[uuid.UUID] = set()
    ordered_ids: list[uuid.UUID] = []
    for raw in body.ids:
        if raw not in seen:
            seen.add(raw)
            ordered_ids.append(raw)
    # The ledger is keyed by item id and carries no owner; count only for the
    # items this caller may read.
    readable = await cost_scope.visible_ids(session, ordered_ids)
    ordered_ids = [item_id for item_id in ordered_ids if str(item_id) in readable]
    # Uses count only in the caller's live projects, never another tenant's.
    projects = await accessible_project_ids(session, (user or {}).get("sub"), live_only=True)
    if not ordered_ids or (projects is not None and not projects):
        return {}

    from sqlalchemy import func, true

    from app.modules.costs.models import CostItemUsage

    rows = await session.execute(
        select(
            CostItemUsage.cost_item_id,
            func.count(CostItemUsage.id).label("cnt"),
        )
        .where(CostItemUsage.cost_item_id.in_(ordered_ids))
        .where(CostItemUsage.project_id.in_(projects) if projects is not None else true())
        .group_by(CostItemUsage.cost_item_id)
    )
    # Only non-zero rows survive the GROUP BY; emit them as string keys so
    # the JSON object matches the frontend's ``Record<string, number>``.
    return {str(row[0]): int(row[1] or 0) for row in rows.all()}


@router.post("/usage-stats/")
async def get_cost_item_usage_stats(
    body: UsageCountsRequest,
    session: SessionDep,
    user: OptionalUserPayload,
) -> dict[str, dict[str, object]]:
    """Return ``{cost_item_id: {boq_lines, rate_count, min, avg, max, currency}}``.

    How many BOQ lines applied each visible rate and the spread of the unit
    rates they applied it at, in the item's currency, as exact decimal
    strings. One grouped query per page; ids never applied are omitted.
    Readable items only, and only uses in the caller's live projects: the
    prices another company applied are its own business.
    """
    ordered_ids = list(dict.fromkeys(body.ids))
    readable = await cost_scope.visible_ids(session, ordered_ids)
    ordered_ids = [item_id for item_id in ordered_ids if str(item_id) in readable]
    projects = await accessible_project_ids(session, (user or {}).get("sub"), live_only=True)
    return await applied_rate_stats(session, ordered_ids, projects)


@router.get("/{item_id}/certainty/", response_model=CertaintyBadge)
async def get_cost_item_certainty(
    item_id: uuid.UUID,
    session: SessionDep,
    user: OptionalUserPayload,
) -> CertaintyBadge:
    """Return the green / yellow / red certainty badge for one cost item.

    Aggregates the usage ledger into:

    * ``frequency`` - total recorded uses across all projects.
    * ``age_days`` - days since the most recent use (``999999`` when
      the item has never been used).
    * ``confidence_badge`` - bucketed band per the rules documented on
      ``schemas.CertaintyBadge``.

    Returns 404 when ``item_id`` does not exist in ``oe_costs_item``.
    """
    _ = user
    svc = CostCertaintyService(session)
    try:
        data = await svc.compute(item_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return CertaintyBadge.model_validate(data)


@router.post(
    "/{item_id}/record-usage/",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(RequirePermission("costs.read"))],
)
async def record_cost_item_usage(
    item_id: uuid.UUID,
    body: RecordUsageRequest,
    session: SessionDep,
    user: CurrentUserPayload,
) -> dict[str, object]:
    """Append one row to the usage ledger.

    Called from the BOQ apply-rate path so the next user of the same
    rate sees an up-to-date certainty badge. Body intentionally small:
    the timestamp is server-stamped, the cost-item id rides on the
    URL.

    Returns the new usage row's id + the refreshed certainty band so
    the frontend can update its badge cache in one round-trip.

    Authenticated only. The usage ledger feeds the shared, cross-tenant
    certainty badge (``CostCertaintyService.compute`` counts every row for
    an item with no tenant scoping), so an anonymous writer could forge a
    rate's "proven" status and inflate any project's frequency. We require
    a usable subject and verify project access for EVERY caller.
    """
    # Verify cost item exists so we can give a precise 404 rather than
    # letting the FK CASCADE constraint do it at commit time.
    item_check = await session.execute(select(CostItem).where(CostItem.id == item_id).limit(1))
    if item_check.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"CostItem {item_id} not found",
        )

    recorder = CostUsageRecorder(session)
    sub = (user or {}).get("sub")
    if not sub:
        # Authenticated route, but defend against a token without a subject.
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        used_by = uuid.UUID(str(sub))
    except (TypeError, ValueError) as exc:
        # A non-UUID subject (e.g. malformed token) cannot be attributed or
        # access-checked, so it must not be allowed to write the shared ledger.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        ) from exc

    # IDOR guard: verify the caller can see the target project before we
    # record a usage row attributed to it. Without this check any user could
    # attribute apply-events to any project UUID they happen to know and bump
    # the item's shared certainty frequency. verify_project_access raises 404
    # for both missing and inaccessible projects.
    await verify_project_access(body.project_id, str(used_by), session)

    row = await recorder.record(
        item_id,
        project_id=body.project_id,
        unit_rate_at_use=body.unit_rate_at_use,
        currency_at_use=body.currency_at_use,
        context=body.context,
        used_by=used_by,
    )
    await session.commit()

    certainty = await CostCertaintyService(session).compute(item_id)
    return {
        "id": str(row.id),
        "cost_item_id": str(item_id),
        "used_at": row.used_at.isoformat() if row.used_at else None,
        "currency_at_use": row.currency_at_use,
        "certainty": CertaintyBadge.model_validate(certainty).model_dump(mode="json"),
    }


# ── Cost benchmarks: own-portfolio distribution (Phase 2) ──────────────────


@router.post(
    "/benchmark/",
    response_model=BenchmarkResponse,
    dependencies=[Depends(RequirePermission("costs.read"))],
)
async def cost_benchmark_portfolio(
    body: BenchmarkRequest,
    session: SessionDep,
    user: CurrentUserPayload,
) -> BenchmarkResponse:
    """Benchmark a chosen metric against the tenant's OWN real projects.

    The default ``metric`` is ``cost_per_m2``: each of the caller's projects
    contributes its BOQ grand total divided by its recorded gross floor area.
    ``overrun_pct`` (priced scope over approved budget) and ``recovery_rate``
    (recovered share of chargeable cost) benchmark the same projects on two
    dimensionless ratios, giving a firm regional context for its own overrun and
    recovery when paired with the ``region`` filter. The endpoint returns the
    min / p25 / median / p75 / max of the distribution plus, when a value is
    supplied, where it sits within it.

    Industry reference ranges are NOT returned here; the client owns the
    richer static benchmark table and computes the industry percentile
    locally. This endpoint adds only the tenant-specific portfolio the
    client cannot compute, keeping it thin.

    Degrades gracefully: when the caller has no project with both a cost
    and an area, ``own_portfolio`` and ``percentile_vs_own`` are null and
    the response is still 200 so the client falls back to industry-only.
    """
    sub = (user or {}).get("sub")
    if not sub:
        # Authenticated route, but defend against a token without a subject.
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    owner_id = uuid.UUID(str(sub))
    is_admin = (user or {}).get("role") == "admin"

    result = await CostBenchmarkService(session).portfolio_distribution(
        owner_id=owner_id,
        is_admin=is_admin,
        building_type=body.building_type,
        region=body.region,
        currency=body.currency,
        cost_per_m2=body.cost_per_m2,
        metric=body.metric,
    )
    return BenchmarkResponse.model_validate(result)
