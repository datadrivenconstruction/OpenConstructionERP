# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Match Elements orchestrator service - Phase A core wiring.

The service stitches together the source adapters and matchers behind
a single API surface the router calls. Stateless: every method takes
the AsyncSession explicitly so tests can pass a transactional session.

Implemented:
    create_session, get_session, update_session
    rebuild_groups, list_groups, get_group_detail
    run_match (vector / resources / llm, pre-selects high-confidence
        top candidates for one-click confirm - never auto-commits)
    confirm, bulk_confirm
    split_group, merge_groups, skip_group
    apply_to_boq (writes BOQ positions + scaled resource sub-rows)
    no_match (custom / tbd / rfq - rfq creates a real draft RFQ)
    list_templates, lookup_templates, delete_template

Sources: bim, dwg, text, boq, image/photo, pdf.
Matchers: vector (dense+sparse fuse), resources (fuzzy catalogue), llm
    (AI re-rank over the vector shortlist; degrades to vector when no
    AI key is configured). The legacy "lexical" literal is rejected with
    a clear error - sparse matching is fused into the vector matcher.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import defaultdict
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.boq_target import BOQTargetRefused, require_project_boq
from app.core.classification_registry import (
    CLASSIFICATION_STANDARD_LABELS,
    KNOWN_CLASSIFICATION_STANDARDS,
    classification_order,
)
from app.core.currency_registry import money_quantum
from app.core.i18n import get_locale
from app.core.json_merge import merge_metadata
from app.core.match_service import catalogue_scope
from app.core.match_service.boosts import prior_pick
from app.core.match_service.config import (
    CONFIDENCE_HIGH_THRESHOLD,
    CONFIDENCE_MEDIUM_THRESHOLD,
    DEFAULT_AUTO_CONFIRM_THRESHOLD,
)
from app.core.match_service.envelope import (
    ElementEnvelope,
    MatchCandidate,
    confidence_band_for,
)
from app.core.validation.messages import translate
from app.modules.match_elements import ifc_labels, schemas, signature
from app.modules.match_elements.matchers.llm import LLMMatcher
from app.modules.match_elements.matchers.resources import ResourcesMatcher

# LexicalMatcher was removed in v3 - sparse matching is handled natively
# inside the Qdrant ranker (BAAI/bge-m3 sparse vector + RRF fusion). The
# "lexical" method literal is still accepted by the API for back-compat
# with stored MatchSession rows, but ``_matcher("lexical")`` raises
# NotImplementedError so callers get a clean error and switch to
# method="vector" (which already carries the fused sparse signal).
from app.modules.match_elements.matchers.vector import VectorMatcher
from app.modules.match_elements.models import (
    MatchGroup,
    MatchSearchLog,
    MatchSession,
    MatchTemplate,
)
from app.modules.match_elements.sources.base import SourceElement
from app.modules.match_elements.sources.bim_adapter import BIMSourceAdapter
from app.modules.match_elements.sources.boq_adapter import BoqAdapter
from app.modules.match_elements.sources.design_adapter import DesignSourceAdapter
from app.modules.match_elements.sources.dwg_adapter import DwgAdapter
from app.modules.match_elements.sources.image_adapter import ImageSourceAdapter
from app.modules.match_elements.sources.pdf_adapter import PdfAdapter
from app.modules.match_elements.sources.text_adapter import TextAdapter

logger = logging.getLogger(__name__)


# ── Helpers ──────────────────────────────────────────────────────────────


def _session_catalogue_region(row: MatchSession) -> str | None:
    """The CWICR v3 catalogue the user picked for the session, if any."""
    region = (row.metadata_ or {}).get("catalogue_region")
    if isinstance(region, str) and region.strip():
        return region.strip()
    return None


def _to_session_read(row: MatchSession) -> schemas.SessionRead:
    # Catalogue id is either a legacy CostDatabase UUID (stored on the
    # ``catalogue_id`` column) or a CWICR v3 region string like
    # ``"DE_BERLIN"`` (stashed in ``metadata_["catalogue_region"]`` -
    # the column itself is typed UUID and rejects region strings).
    # Surface whichever is set so the wizard's "Catalogue" pill on
    # subsequent reads matches what the user picked.
    cat_id: str | None = None
    if row.catalogue_id is not None:
        cat_id = str(row.catalogue_id)
    else:
        cat_id = _session_catalogue_region(row)
    return schemas.SessionRead(
        id=row.id,
        project_id=row.project_id,
        bim_model_id=row.bim_model_id,
        source=row.source,  # type: ignore[arg-type]
        name=row.name,
        group_by=list(row.group_by or []),
        filters=dict(row.filters or {}),
        excluded_categories=list(row.excluded_categories or []),
        auto_confirm_threshold=_to_decimal(row.auto_confirm_threshold, DEFAULT_AUTO_CONFIRM_THRESHOLD),
        use_net_quantities=row.use_net_quantities,
        catalogue_id=cat_id,
        is_archived=bool(getattr(row, "is_archived", False) or False),
        construction_stage=getattr(row, "construction_stage", None) or None,
        last_active_at=getattr(row, "last_active_at", None),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _ifc_class_from_group_key(group_key: str) -> str | None:
    """Pull the ``ifc_class:`` segment out of a composite group key."""
    for chunk in (group_key or "").split("|"):
        if ":" in chunk:
            k, _, v = chunk.partition(":")
            if k.strip() == "ifc_class":
                return v.strip()
    return None


def _human_group_label(
    group_key: str,
    sample_attrs: dict[str, Any] | None,
) -> str:
    """Render a group_key into a human-readable single-line label.

    ``"ifc_class:IfcWallStandardCase|material:Concrete C30/37|level:L01"``
    becomes ``"Wall · Concrete C30/37 · L01"``.

    The IFC class segment is replaced with its english label from
    :mod:`ifc_labels`; other segments pass their value through unchanged
    (catalogues already store these in the user's working language).
    """
    parts: list[str] = []
    seen: set[str] = set()
    for chunk in (group_key or "").split("|"):
        if ":" not in chunk:
            continue
        key, _, val = chunk.partition(":")
        key = key.strip()
        val = (val or "").strip()
        if not val or val.lower() in {"none", "null"}:
            continue
        if key in seen:
            continue
        seen.add(key)
        if key in ("ifc_class", "category", "element_type"):
            parts.append(ifc_labels.lookup(val).en_label)
        elif key in ("type_name", "name"):
            # Skip type_name when it duplicates the ifc_class label.
            if parts and parts[-1].lower() == val.lower():
                continue
            parts.append(val)
        else:
            parts.append(val)
    if not parts and isinstance(sample_attrs, dict):
        # Last-ditch: build from element name if the group_key was empty.
        nm = sample_attrs.get("name") or sample_attrs.get("type_name")
        if nm:
            parts.append(str(nm))
    return " · ".join(parts) if parts else (group_key or "Unnamed group")


# ─── Classification-standard preference ──────────────────────────────────
#
# The country-to-standard table, the macro-region aliases and the
# city-suffix handling all live in :mod:`app.core.classification_registry`
# now. They used to live here, in three tables that the catalogue loop
# then partly overwrote, which is how ``PL`` and ``PL_WARSAW`` came to
# answer with two different standards for one country.

_CLASSIFICATION_STANDARD_LABELS = CLASSIFICATION_STANDARD_LABELS
_KNOWN_CLASSIFICATION_STANDARDS = KNOWN_CLASSIFICATION_STANDARDS


def _resolve_classification_order(
    project_std: str | None,
    project_region: str | None,
) -> tuple[str, ...]:
    """Pick the classification-standard preference for a project.

    Thin wrapper over :func:`app.core.classification_registry.classification_order`
    kept because the section-path renderer and several tests call it by
    name. Resolution order is the registry's: an explicit
    ``project.classification_standard`` the product renders, else the
    standard the project's country reads, else the registry default with
    the fall-through logged.

    Args:
        project_std: ``project.classification_standard``, possibly empty.
        project_region: ``project.region``, possibly empty.

    Returns:
        Standards ordered most-preferred first, covering every standard
        the product renders so a section path still resolves when the
        first choice is not populated on a CostItem.
    """
    return classification_order(project_std, project_region)


def _aggregate_quantities(elements: list[SourceElement]) -> dict[str, float]:
    """Sum element quantities into one rolled-up dict for the group."""
    out: dict[str, float] = defaultdict(float)
    for e in elements:
        for k, v in e.quantities.items():
            try:
                out[k] += float(v)
            except (TypeError, ValueError):
                continue
    return dict(out)


# Fallback unit per IFC class when explicit quantities are missing. Used
# when the BIM extractor could not derive volume/area/length (e.g. an IFC
# file without proper Qto_* property sets, or an early-design RVT model
# where the only quantity is the count). Without this fallback every
# such group defaults to "pcs" and the matcher then picks count-priced
# catalogue rows for elements that should be priced by area or volume.
#
# Values follow industry pricing convention:
#   m3  - bulk concrete / earthworks elements priced by volume
#   m2  - surface elements priced by area (slabs, roofs, coverings)
#   m   - linear elements priced by length (beams, columns, pipes)
#   pcs - discrete elements priced per unit (doors, windows, furniture)
#
# A class missing from the table returns None so the caller can keep its
# own default. Stem matching ("IfcWallStandardCase" → "IfcWall") keeps
# the table compact.
_IFC_NATURAL_UNIT: dict[str, str] = {
    "IfcWall": "m3",
    "IfcSlab": "m2",
    "IfcRoof": "m2",
    "IfcCovering": "m2",
    "IfcCeiling": "m2",
    "IfcCurtainWall": "m2",
    "IfcSpace": "m2",
    "IfcBeam": "m",
    "IfcColumn": "m",
    "IfcMember": "m",
    "IfcPlate": "m2",
    "IfcFooting": "m3",
    "IfcPile": "m",
    "IfcRamp": "m2",
    "IfcRailing": "m",
    "IfcStair": "pcs",
    "IfcStairFlight": "m2",
    "IfcDoor": "pcs",
    "IfcWindow": "pcs",
    "IfcOpeningElement": "pcs",
    "IfcFurniture": "pcs",
    "IfcFurnishingElement": "pcs",
    "IfcReinforcingBar": "kg",
    "IfcPipeSegment": "m",
    "IfcDuctSegment": "m",
    "IfcCableSegment": "m",
    "IfcCableCarrierSegment": "m",
    "IfcChimney": "pcs",
}


def _ifc_natural_unit(ifc_class: str | None) -> str | None:
    """Return the typical pricing unit for an IFC class, or None if unknown.

    Falls back to a stem match - ``IfcWallStandardCase`` → ``IfcWall`` -
    so subtype variants resolve without a table entry each.
    """
    if not ifc_class:
        return None
    cls = str(ifc_class)
    if cls in _IFC_NATURAL_UNIT:
        return _IFC_NATURAL_UNIT[cls]
    # Stem fallback: strip common suffixes once.
    for suffix in ("StandardCase", "ElementedCase", "BaseQuantities", "Type"):
        if cls.endswith(suffix):
            base = cls[: -len(suffix)]
            if base in _IFC_NATURAL_UNIT:
                return _IFC_NATURAL_UNIT[base]
    return None


def _pick_unit(quantities: dict[str, float], *, ifc_class: str | None = None) -> str:
    """Auto-pick the natural unit for a group by dimensional specificity.

    Construction estimating prices the most specific dimension first:
    a wall is volume (concrete), a slab is area (formwork+rebar), a pipe
    is length (LM), a door is count. Whichever dimension is non-zero
    wins in that order. Sorting by numeric value would always favour
    count (integers ≫ m³ values for multi-element groups) and route
    every wall group to a per-piece rate.

    When no dimension carries a positive value (a common case for IFC
    files exported without ``Qto_*`` property sets), falls back to the
    IFC class's natural pricing unit via :func:`_ifc_natural_unit`. This
    lets IfcWall groups land on m³-priced catalogue rows even when the
    file only carries element counts.
    """
    for unit, key in (
        ("m3", "volume_m3"),
        ("m2", "area_m2"),
        ("m", "length_m"),
        ("kg", "mass_kg"),
        ("pcs", "count"),
    ):
        v = quantities.get(key, 0.0) or 0.0
        try:
            if float(v) > 0:
                # Don't trust ``count`` when the class is normally priced
                # by surface or volume - the dimension-less default would
                # land on per-piece rates instead of per-m².
                if unit == "pcs":
                    fallback = _ifc_natural_unit(ifc_class)
                    if fallback and fallback != "pcs":
                        return fallback
                return unit
        except (TypeError, ValueError):
            continue
    return _ifc_natural_unit(ifc_class) or "pcs"


def _quantity_for_unit(quantities: dict[str, float], unit: str) -> float:
    return {
        "m3": quantities.get("volume_m3", 0.0),
        "m2": quantities.get("area_m2", 0.0),
        "m": quantities.get("length_m", 0.0),
        "kg": quantities.get("mass_kg", 0.0),
        "t": (quantities.get("mass_kg", 0.0) or 0.0) / 1000.0,
        "pcs": quantities.get("count", 0.0),
    }.get(unit, quantities.get("count", 0.0))


def _canonical_unit(unit: str | None) -> str:
    from app.core.match_service.boosts.unit import _normalise_unit  # noqa: PLC0415

    return _normalise_unit_cross_locale(unit) or _normalise_unit(unit or "")


# Canonical unit -> (aggregated quantity key, divisor). Units outside this map
# (h, lsum, ...) have no geometric quantity a group could supply.
_UNIT_QUANTITY_SOURCE: dict[str, tuple[str, float]] = {
    "m3": ("volume_m3", 1.0),
    "m2": ("area_m2", 1.0),
    "m": ("length_m", 1.0),
    "lm": ("length_m", 1.0),
    "kg": ("mass_kg", 1.0),
    "t": ("mass_kg", 1000.0),
    "pcs": ("count", 1.0),
}


def _group_quantity_in(quantities: dict[str, Any] | None, unit: str | None) -> float | None:
    """The group's quantity measured in ``unit``, or None when it has none.

    ``unit`` may carry a catalogue multiplier ("100 m3"); the quantity is in
    the base unit. None means the group cannot honestly be priced in it.
    """
    _, base = _split_unit_multiplier(unit)
    src = _UNIT_QUANTITY_SOURCE.get(_canonical_unit(base))
    if src is None:
        return None
    try:
        v = float((quantities or {}).get(src[0]) or 0.0) / src[1]
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def _best_quantifiable_candidate(methods: Any, quantities: dict[str, Any] | None) -> uuid.UUID | None:
    """Highest-scored candidate across matcher runs whose unit the group can supply.

    Falls back to the overall top candidate when none fits, so apply can
    report the mismatch rather than the group losing its suggestion.
    """
    fitting: tuple[float, uuid.UUID] | None = None
    top: tuple[float, uuid.UUID] | None = None
    if not isinstance(methods, dict):
        return None
    for cands in methods.values():
        if not isinstance(cands, list):
            continue
        for c in cands:
            if not isinstance(c, dict) or not c.get("id"):
                continue
            try:
                cid = uuid.UUID(str(c["id"]))
                score = float(c.get("score") or 0.0)
            except (TypeError, ValueError):
                continue
            if top is None or score > top[0]:
                top = (score, cid)
            if _group_quantity_in(quantities, str(c.get("unit") or "")) is not None and (
                fitting is None or score > fitting[0]
            ):
                fitting = (score, cid)
    best = fitting or top
    return best[1] if best else None


def _member_count(members: list[SourceElement]) -> int:
    """Elements behind a group; a source element may stand for many (``_count``)."""
    return sum(int(m.attributes.get("_count") or 1) for m in members) if members else 0


def _members_meta(members: list[SourceElement]) -> dict[str, Any]:
    meta = members[0].attributes.get("_group_meta") if members else None
    return dict(meta) if isinstance(meta, dict) else {}


def _element_refs(g: Any) -> list[str]:
    """Model element ids a group stands for: the source's element keys when it names them."""
    meta = g.metadata_ if isinstance(g.metadata_, dict) else {}
    keys = meta.get("element_keys")
    if isinstance(keys, list):
        return [str(k) for k in keys]
    return [str(e) for e in (g.element_ids or [])]


def _provenance(sess: Any, g: Any, ci: Any) -> dict[str, Any]:
    """Where a BOQ line came from, independent of the source kind.

    ``type_key`` / ``layer_function`` come from the group's metadata when a
    source adapter sets them; an adapter's own ``metadata["provenance"]`` dict
    is merged in so a new source adds keys without a schema change.
    """
    meta = g.metadata_ if isinstance(g.metadata_, dict) else {}
    out: dict[str, Any] = {
        "source": str(getattr(sess, "source", "") or ""),
        "session_id": str(sess.id),
        "group_key": g.group_key,
        "type_key": meta.get("type_key"),
        "layer_function": meta.get("layer_function"),
        "element_ids": _element_refs(g),
        "cost_item_code": (str(ci.code) if ci is not None and ci.code else None),
        "confidence": g.confidence or "",
        "confirmed_by": str(g.confirmed_by) if g.confirmed_by else "auto",
    }
    for k in ("design_revision_id", "design_revision_number", "bim_model_id", "function_guessed", "quantity_notes"):
        if meta.get(k) is not None:
            out[k] = meta[k]
    extra = meta.get("provenance")
    if isinstance(extra, dict):
        out.update({k: v for k, v in extra.items() if out.get(k) is None})
    return out


def _resources_from_components(components: Any, mult: float, currency: str) -> list[dict[str, Any]]:
    """BOQ ``metadata.resources`` rows (per-unit norms) from catalogue components.

    Component quantities are per catalogue unit; a "100 m3" row divides them
    by 100 so ``sum(quantity * unit_rate)`` is the rate per position unit.
    """
    from app.modules.boq.service import BOQService  # noqa: PLC0415

    rows: list[dict[str, Any]] = []
    if not isinstance(components, list):
        return rows
    div = Decimal(str(mult)) if mult and mult > 0 else Decimal("1")
    for comp in components:
        if not isinstance(comp, dict):
            continue
        qty = _decimal_or_zero(comp.get("quantity", comp.get("factor", 0))) / div
        rate = _decimal_or_zero(comp.get("unit_rate", comp.get("rate", 0)))
        raw_type = str(comp.get("type") or "other").strip().lower()
        rtype = BOQService._normalize_resource_category(raw_type)
        if rtype == "other":
            rtype = raw_type or "other"
        rows.append(
            {
                "name": str(comp.get("name") or comp.get("description") or comp.get("code") or ""),
                "code": str(comp.get("code") or ""),
                "type": rtype,
                "unit": str(comp.get("unit") or ""),
                "quantity": float(qty),
                "unit_rate": float(rate),
                "total": float((qty * rate).quantize(_Q4, rounding=ROUND_HALF_UP)),
                "currency": str(comp.get("currency") or currency or ""),
            }
        )
    return rows


# Per-request safety caps. These protect the request thread on
# pathologically large sessions (10k+ groups). The frontend just
# repeats the action to progress through the full set; status counters
# update each call so the user sees forward motion.
_BULK_BATCH_LIMIT = 1000
_APPLY_BATCH_LIMIT = 1000

# Prior-pick learning loop: how many times the team must have picked the
# same code for a signature before a search-log pick (as opposed to a
# saved template) is trusted enough to re-pin a repeat. Guards against a
# single misclick dominating future matches.
_PRIOR_PICK_MIN_HISTORY = 2


def _split_unit_multiplier(unit: str | None) -> tuple[float, str]:
    """Decompose a catalogue unit string into (multiplier, base_unit).

    Several CWICR locales encode a quantity multiplier in the unit
    column - ``"100 м3"``, ``"10 шт"``, ``"1000 кг"`` - meaning the
    rate is per N of the base unit. To compute a per-base-unit rate
    we peel off the leading numeric token. ``"m3"`` returns
    ``(1.0, "m3")`` so callers can treat both forms uniformly.
    """
    if not unit:
        return 1.0, ""
    s = unit.strip()
    if not s:
        return 1.0, s
    parts = s.split(None, 1)
    if len(parts) == 2:
        try:
            mult = float(parts[0].replace(",", "."))
            if mult > 0:
                return mult, parts[1].strip()
        except ValueError:
            pass
    return 1.0, s


# Cross-locale unit aliases. CWICR ships in 24 languages, so the unit
# column carries Cyrillic (м3, шт, т), Bulgarian (брой, бр), German
# (Stück, Stk), French (pcs, ml), Spanish (ud, m), etc. Without this
# map the dimensional gate in apply_to_boq mis-classifies cyrillic
# units as "no dimension" and lets pcs×volume mismatches through.
_UNIT_LOCALE_MAP: dict[str, str] = {
    # Russian / Bulgarian Cyrillic
    "м": "m",
    "м.": "m",
    "м2": "m2",
    "м²": "m2",
    "м3": "m3",
    "м³": "m3",
    "пог.м": "m",
    "пог. м": "m",
    "п.м": "m",
    "пм": "m",
    "т": "t",
    "кг": "kg",
    "г": "kg",
    "шт": "pcs",
    "шт.": "pcs",
    "штук": "pcs",
    "брой": "pcs",
    "броя": "pcs",
    "бр": "pcs",
    "бр.": "pcs",
    "стык": "pcs",
    "комплект": "lsum",
    "компл": "lsum",
    "компл.": "lsum",
    "комплектен": "lsum",
    "свързване": "pcs",  # connection
    # German
    "stk": "pcs",
    "stk.": "pcs",
    "stück": "pcs",
    "st": "pcs",
    "tn": "t",
    "tonne": "t",
    # French / Spanish / Italian
    "ud": "pcs",
    "ud.": "pcs",
    "u": "pcs",
    "uni": "pcs",
    "ml": "m",
    "lm": "m",
    # English variants
    "ea": "pcs",
    "each": "pcs",
    "no": "pcs",
    "no.": "pcs",
    "nr": "pcs",
    "lf": "m",  # linear foot - close enough for dim
    "sf": "m2",
    "sq.ft": "m2",
    "sqft": "m2",
    "cy": "m3",
    "cuyd": "m3",
    "lsum": "lsum",
    "ls": "lsum",
}


def _normalise_unit_cross_locale(unit: str | None) -> str:
    """Normalise a catalogue unit to the matcher's canonical code.

    Pre-folds Cyrillic / Bulgarian / German / Spanish / French short
    forms onto the same canonical set as the boost helper expects
    (``m``, ``m2``, ``m3``, ``kg``, ``pcs``, ``lsum``, ``t``).
    """
    if not unit:
        return ""
    cleaned = unit.strip().lower()
    cleaned = cleaned.replace("²", "2").replace("³", "3").replace("^", "")
    if cleaned in _UNIT_LOCALE_MAP:
        return _UNIT_LOCALE_MAP[cleaned]
    return cleaned


async def _record_pick_to_search_log(
    db: AsyncSession,
    *,
    project_id: uuid.UUID | str | None,
    session_id: uuid.UUID,
    group_id: uuid.UUID | None,
    picked_rate_code: str | None,
    picked_rank: int | None,
    picked_at: datetime,
) -> None:
    """Backfill ``picked_rank`` / ``picked_rate_code`` / ``picked_at``
    on the most recent ``oe_match_elements_search_log`` row for the
    given session+group pair.

    Implements the MAPPING_PROCESS.md §10 user-feedback loop. Without
    this hook the spec's classifier-quality alerts cannot fire because
    "user_picked_rank > 4 for >20% of requests" is unobservable.

    The match-search-log table is append-only by design, and matchers
    can run multiple times per group (re-run with different filters).
    The hook updates the latest row only - the historical ones stay
    immutable so the analytics audit trail of "what was suggested at
    the time of this confirmation" survives. If no log row exists
    (older sessions, unit-test fixtures, log INSERT failed) the hook
    is a no-op - match confirmation must never fail because of an
    analytics-only side effect.
    """
    if session_id is None:
        return

    stmt = select(MatchSearchLog).where(
        MatchSearchLog.session_id == session_id,
    )
    if group_id is not None:
        stmt = stmt.where(MatchSearchLog.group_id == group_id)
    stmt = stmt.order_by(MatchSearchLog.created_at.desc()).limit(1)

    try:
        log_row = (await db.execute(stmt)).scalar_one_or_none()
    except Exception as exc:
        logger.debug("search_log: pick lookup failed (%s)", exc)
        return

    if log_row is None:
        # Older sessions confirmed before v2934 landed have no log row.
        # Nothing to backfill - mute and move on.
        return

    log_row.picked_rate_code = picked_rate_code or None
    log_row.picked_rank = picked_rank
    log_row.picked_at = picked_at


def _derive_picked_rank_and_code(
    methods: dict[str, Any] | None,
    *,
    chosen_method: str | None,
    chosen_candidate_id: uuid.UUID | None,
) -> tuple[int | None, str | None]:
    """Find the 1-based rank of ``chosen_candidate_id`` within
    ``methods[chosen_method]``, plus the matching ``rate_code``.

    Returns ``(None, None)`` when the candidate isn't found in the
    stored method list - happens for manual overrides where the user
    typed a rate that wasn't suggested. The ``picked_rate_code`` field
    on the search_log stays NULL in that case so analytics can
    distinguish "picked from suggestions" vs "manual override".
    """
    if not methods or not chosen_method or chosen_candidate_id is None:
        return None, None

    cand_list = methods.get(chosen_method) or []
    if not isinstance(cand_list, list):
        return None, None

    target = str(chosen_candidate_id)
    for idx, raw in enumerate(cand_list, start=1):
        if not isinstance(raw, dict):
            continue
        if str(raw.get("id") or "") == target:
            code = raw.get("code")
            return idx, (str(code) if code else None)
    return None, None


def _coerce_cost_item_uuid(value: str | None) -> uuid.UUID | None:
    """Parse a candidate id into a ``CostItem`` UUID, or ``None`` on failure.

    The vector ranker stamps ``MatchCandidate.id`` with the catalogue
    rate code (a non-UUID string such as ``"01.02.003"``) while the
    resources matcher and the prior-pick short-circuit stamp a real
    ``CostItem.id``. Pre-selecting the top candidate must only write a
    ``chosen_candidate_id`` when the id is a genuine row id - a rate code
    can never resolve, and blindly calling ``uuid.UUID`` on one would
    raise and abort the whole match run. Returning ``None`` leaves the
    group as a plain suggestion the user confirms by hand instead.
    """
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _candidate_from_cost_item(item: Any, code: str) -> MatchCandidate:
    """Build a high-confidence candidate from a confirmed catalogue row.

    Used by the exact-repeat short-circuit: when the team already
    confirmed this exact element signature to a live ``CostItem``, we
    pre-fill that rate instead of running a fresh vector search. The id is
    the real ``CostItem.id`` so the downstream pre-select links the BOQ
    position to the row, and the rate/currency travel verbatim so nothing
    is fabricated. The group still lands as ``suggested`` - a human
    confirms it, per the human-in-the-loop rule.
    """
    return MatchCandidate(
        id=str(item.id),
        code=str(item.code or code),
        description=str(item.description or ""),
        unit=str(item.unit or ""),
        unit_rate=_to_decimal(item.rate, 0.0),
        currency=str(item.currency or ""),
        score=1.0,
        vector_score=0.0,
        boosts_applied={prior_pick.BOOST_KEY: 1.0},
        confidence_band="high",
        reasoning="Previously confirmed for this element signature (exact repeat).",
        region_code=str(item.region or ""),
        source="prior_pick",
        classification=dict(item.classification or {}),
    )


def _envelope_from_group(
    group_key: str,
    elements: list[SourceElement],
    quantities: dict[str, float],
    source: str = "bim",
    *,
    construction_stage: str | None = None,
    project_currency: str = "",
    project_region: str = "",
) -> ElementEnvelope:
    """Build an ElementEnvelope representative of the whole group.

    Composition order (mirrors the eval-harness BIM extractor at
    ``app.core.match_service.extractors.bim``):

        ``"<category>, <type_name>, <material>, thickness <x>m, fire <r>, U=<u>"``

    Each segment is included only when present, so a sparse group
    (just a name) still produces a useful envelope and a dense one
    (RVT family with full Pset) carries every dimensioning hint into
    the embedder. The previous implementation joined every attribute
    value into one string - that pollutes the embedding with GUIDs and
    layer names and caps recall. This composition is selective.
    """
    if not elements:
        raise ValueError("Cannot build envelope for empty group")
    sample = elements[0]
    attrs: dict[str, Any] = sample.attributes or {}

    def _attr(*keys: str) -> str | None:
        for k in keys:
            v = attrs.get(k)
            if v is None:
                continue
            s = str(v).strip()
            if s and s.lower() not in {"none", "null", "undefined", ""}:
                return s
        return None

    def _num(*keys: str) -> float | None:
        for k in keys:
            v = attrs.get(k)
            if v is None:
                continue
            try:
                return float(v)
            except (TypeError, ValueError):
                continue
        return None

    parts: list[str] = []
    # 1. Human category (translated IFC label) - anchors the embedding.
    # ``ifc_labels.lookup`` aliases a raw RVT OST category ("Walls") to
    # its canonical IFC class meta, so an RVT group inherits the right
    # label + din276 / masterformat / nrm hints. Genuine IFC and non-BIM
    # placeholder categories are unaffected.
    ifc_meta = ifc_labels.lookup(sample.category)
    category_label = ifc_meta.en_label
    # For free-text / BoQ sources the category is a placeholder
    # ("Text" / generic IFC fallback) and carries no signal - skip it
    # so the embedding query is dominated by the actual ``raw_text`` /
    # description rather than a noise word.
    if source not in {"text", "boq"}:
        parts.append(category_label)
    # 2. Type / family name - usually the most discriminating signal.
    # For text / boq sources the ``raw_text`` / ``description`` IS the
    # user query - include it verbatim so vector search sees the line
    # the user actually wrote ("Concrete C30/37 wall, 240mm") instead
    # of a collapsed group label.
    raw_text = _attr("raw_text", "description")
    if source in {"text", "boq"} and raw_text:
        parts.append(raw_text)
    # ``type_name`` carries the discriminating RVT family/type
    # ("Exterior - Brick on Mtl. Stud" / "Generic 150mm"). Prefer a real
    # family/type over the bare category word: the BIM adapter already
    # surfaces the RVT ``family`` as ``type_name``, but we also probe
    # ``family`` here so a group keyed straight off the family attribute
    # still feeds it into the dense query. Never let it collapse to the
    # category label (that adds no signal beyond ``category_label`` above).
    type_name = _attr("type_name", "family", "Family", "Type", "name")
    if type_name and type_name != category_label:
        parts.append(type_name)
    # 3. Material.
    material = _attr("material", "Material", "primary_material")
    if material:
        parts.append(material)
    # 4. Geometry hints - thickness/diameter/etc.
    thickness_mm = _num("thickness_mm", "Thickness", "thickness")
    if thickness_mm:
        # Accept both raw mm (240) and m (0.24) - normalise to mm.
        if thickness_mm < 5:
            thickness_mm = thickness_mm * 1000.0
        parts.append(f"thickness {int(round(thickness_mm))}mm")
    diameter_mm = _num("diameter_mm", "Diameter", "diameter")
    if diameter_mm:
        if diameter_mm < 5:
            diameter_mm = diameter_mm * 1000.0
        parts.append(f"DN{int(round(diameter_mm))}")
    # 5. Performance hints.
    fire = _attr("fire_rating", "FireRating")
    if fire:
        parts.append(f"fire {fire}")
    u_val = _num("u_value", "U", "ThermalTransmittance")
    if u_val:
        parts.append(f"U={u_val:.2f}")
    is_external_raw = _attr("is_external", "IsExternal")
    if is_external_raw and is_external_raw.lower() in {"true", "1", "yes"}:
        parts.append("external")
    load_bearing_raw = _attr("load_bearing", "LoadBearing")
    if load_bearing_raw and load_bearing_raw.lower() in {"true", "1", "yes"}:
        parts.append("load-bearing")

    description = ", ".join(parts)[:1000]
    unit = _pick_unit(quantities, ifc_class=sample.category)
    unit_hint_map = {"m3": "m3", "m2": "m2", "m": "m", "kg": "kg", "pcs": "pcs"}

    # Only forward small primitive properties - the matcher uses these
    # for boost lookups, not for embedding text.
    ranking_props: dict[str, Any] = {
        k: v
        for k, v in attrs.items()
        if isinstance(v, (str, int, float, bool))
        and len(str(v)) < 80
        and k not in ("name", "guid", "global_id", "stable_id")
    }
    # Pre-classification hint for the trade-aware vector pre-filter.
    # The ranker reads any standard the project's catalogue is keyed by
    # (DIN 276 / MasterFormat / NRM) and uses it as a soft filter. Each
    # standard is emitted independently so a US project hitting a
    # MasterFormat-classified catalogue still narrows to the right
    # division even though the same envelope's DIN 276 hint is irrelevant
    # for that catalogue. Empty hints are not emitted, so the
    # ``classifier_hint`` dict is sparse.
    classifier_hint_parts: dict[str, str] = {}
    if ifc_meta.din276_hint:
        classifier_hint_parts["din276"] = ifc_meta.din276_hint
    if ifc_meta.masterformat_hint:
        classifier_hint_parts["masterformat"] = ifc_meta.masterformat_hint
    if ifc_meta.nrm_hint:
        classifier_hint_parts["nrm"] = ifc_meta.nrm_hint
    classifier_hint: dict[str, str] | None = classifier_hint_parts or None

    # ── v3 ProjectItem-equivalent structured fields ──────────────────
    # Populated when the upstream BIM extractor knows the value.
    # The query builder downstream routes these to either Qdrant
    # ``hard_filters`` or ``soft_boosts`` per MAPPING_PROCESS.md §4.2.1.
    nominal_size_mm: int | None = None
    if thickness_mm:
        nominal_size_mm = int(round(thickness_mm))
    elif diameter_mm:
        nominal_size_mm = int(round(diameter_mm))

    # Forward ``ifc_class`` only when it's an actual IFC class - BIM
    # extractors set ``sample.category="IfcWall"`` / ``IfcSlab`` (and the
    # adapter now crosswalks an RVT OST category into a canonical
    # ``IfcXxx`` stored in ``attributes["ifc_class"]``), but BoQ / text /
    # image adapters synthesise placeholders (``"BoQ"``, ``"Text"``) that
    # aren't valid IFC identifiers. Promoting those to the v3 SearchPlan's
    # ``ifc_class`` hard filter eliminates every Qdrant hit (CWICR rates
    # carry empty / IfcCovering / etc. for non-BIM rows) and collapses the
    # search to the metadata-only fallback (score ≈ 0.0002). An explicit
    # ``Ifc`` prefix (case-insensitive) is the cheapest, most defensive
    # check - callers who know the IFC class for a BoQ row can put it in
    # ``attributes["ifc_class"]`` (the BoqAdapter forwards that key
    # verbatim). Reading the normalized attribute first is what lets RVT
    # groups now forward a real IFC class.
    raw_cat = (sample.category or "").strip()
    attr_ifc_class = _attr("ifc_class", "IfcClass")
    forwarded_ifc_class: str | None = None
    if attr_ifc_class and attr_ifc_class.lower().startswith("ifc"):
        forwarded_ifc_class = attr_ifc_class
    elif raw_cat.lower().startswith("ifc"):
        forwarded_ifc_class = raw_cat

    # Material bucket for the x1.3 soft boost. Prefer an explicit material
    # property. When an RVT model carries the material inside the family
    # name instead ("Exterior - Brick on Mtl. Stud"), fall back to the
    # type/family string so a confident bucket ("brick") still fires. The
    # bucketiser is conservative (returns ``None`` when unsure), so this
    # never invents a material - it only recovers one the property layer
    # missed. The type-name fallback is scoped to non-IFC (RVT) inputs
    # so a genuine IFC envelope's ``material_class`` stays exactly as
    # before (IFC elements always carry their material as a property).
    material_class = _normalise_material_class(material)
    if material_class is None and not raw_cat.lower().startswith("ifc"):
        material_class = _normalise_material_class(type_name)

    return ElementEnvelope(
        source=source,
        category=category_label.lower(),
        description=description,
        properties=ranking_props,
        quantities=quantities,
        unit_hint=unit_hint_map.get(unit),
        classifier_hint=classifier_hint,
        ifc_class=forwarded_ifc_class,
        ifc_predefined_type=_attr("ifc_predefined_type", "PredefinedType"),
        # The RVT OST category drives the x1.5 ``ost_category`` soft
        # boost. The BIM adapter records it under both ``ost_category``
        # and ``revit_category`` for any non-IFC (RVT) source, so it
        # fires for RVT models that previously had no OST hint at all.
        ost_category=_attr("ost_category", "revit_category", "Category", "OST_Category"),
        material_class=material_class,
        nominal_size_mm=nominal_size_mm,
        is_external=_parse_tri_bool(is_external_raw),
        is_loadbearing=_parse_tri_bool(load_bearing_raw),
        is_structural=_parse_tri_bool(_attr("is_structural", "StructuralUsage")),
        # v3-P10b: stage comes from the session (user-picked dropdown);
        # not derivable from BIM attributes alone. Forwarded as a hard
        # filter via SearchPlan when set.
        construction_stage_hint=construction_stage or None,
        # MAPPING_PROCESS.md §4.1.5 - when the upstream BoQ extractor
        # populated ``attributes["exact_code"]`` from the row's ``Code``
        # column, forward it so the ranker can short-circuit Qdrant.
        # Forwarded for any source (BoQ, manual override, future API
        # ingestors) - the BoQ adapter is the primary producer today.
        exact_code=_attr("exact_code", "rate_code", "code"),
        # Project-context pass-through for currency-aware candidate
        # filtering (lexical) and locale-aware Qdrant collection picking
        # (vector). Empty strings = no preference.
        project_currency=(project_currency or "").strip().upper(),
        project_region=(project_region or "").strip().upper(),
    )


# ── Helpers for v3 envelope fields ───────────────────────────────────────


def _parse_tri_bool(raw: str | None) -> bool | None:
    """Parse a free-form Pset boolean into ``True`` / ``False`` / ``None``.

    Returns ``None`` when the raw is missing or unrecognised so the
    caller can leave the envelope field unset rather than asserting a
    polarity that didn't come from the source.
    """
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if s in {"true", "1", "yes", "y", "on", "bearing"}:
        return True
    if s in {"false", "0", "no", "n", "off", "non-bearing", "nonbearing"}:
        return False
    return None


# Material bucket markers - coarse keywords across the languages we
# ship a CWICR catalogue for. Order: English, German/Dutch/Nordic,
# Romance (FR/ES/IT/PT), Slavic (RU/PL/CZ), MENA (Arabic/Turkish),
# CJK (Chinese/Japanese/Korean), Indian (Hindi). Keeping all 30
# language families covered means the soft material-class boost
# fires for any catalogue we can plausibly load.
#
# The matcher is a substring check on the lowercased input - adding
# a word here is non-destructive (won't shadow another bucket because
# the iteration is ordered: first match wins). When in doubt about
# whether a marker belongs to one bucket vs another, prefer leaving
# it out - a missed boost beats a wrong boost.
_MATERIAL_BUCKETS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "concrete",
        (
            # English / Latin
            "concrete",
            "c30/",
            "c25/",
            "c40/",
            "c20/",
            "c35/",
            # German / Dutch / Nordic
            "beton",
            "stahlbeton",
            "betong",
            # Romance
            "béton",
            "calcestruzzo",
            "hormigón",
            "concreto",
            "betón",
            # Slavic
            "бетон",
            "betonu",
            "betonová",
            # CJK
            "混凝土",
            "钢筋混凝土",
            "コンクリート",
            "鉄筋コンクリート",
            "콘크리트",
            # MENA / Indic
            "خرسانة",
            "خرسانه",
            "beton ",  # Turkish "beton" (intentional trailing space)
            "कंक्रीट",
            # Vietnamese / Indonesian / Thai
            "bê tông",
            "beton ",
            "คอนกรีต",
        ),
    ),
    (
        "steel",
        (
            "steel",
            "stahl",
            "acero",
            "aço",
            "acciaio",
            "acier",
            "сталь",
            "stal",
            "ocel",
            "rebar",
            "iron",
            "eisen",
            "fer ",
            # Steel grades - European, US, Indian, Brazilian, Japanese, Chinese
            "s235",
            "s355",
            "s275",
            "s420",
            "s460",
            "grade 40",
            "grade 60",
            "grade 75",
            "fe415",
            "fe500",
            "fe550",  # Indian
            "ca-50",
            "ca-25",  # Brazilian
            "sd295",
            "sd345",
            "sd390",
            "sd490",  # Japanese
            "hrb335",
            "hrb400",
            "hrb500",  # Chinese GB
            # CJK
            "钢",
            "钢筋",
            "鋼",
            "鉄筋",
            "강",
            "철근",
            # MENA
            "فولاذ",
            "حديد",
        ),
    ),
    (
        "wood",
        (
            "wood",
            "timber",
            "lumber",
            "plywood",
            "holz",
            "hout",
            "trä",
            "madera",
            "madeira",
            "legno",
            "bois",
            "дерев",
            "древ",
            "drewno",
            "dřevo",
            # CJK
            "木材",
            "木",
            "木造",
            "목재",
            "목조",
            # MENA / Indic
            "خشب",
            "लकड़ी",
        ),
    ),
    (
        "masonry",
        (
            "brick",
            "block",
            "masonry",
            "ziegel",
            "mauer",
            "mauerwerk",
            "ladrillo",
            "tijolo",
            "mattone",
            "brique",
            "кирпич",
            "блок",
            "cegła",
            # CJK
            "砖",
            "煉瓦",
            "벽돌",
            "조적",
            # MENA / Indic
            "طوب",
            "ईंट",
        ),
    ),
    (
        "glass",
        (
            "glass",
            "glazing",
            "glas",
            "verre",
            "vidrio",
            "vidro",
            "vetro",
            "стекл",
            "szkło",
            "sklo",
            # CJK
            "玻璃",
            "ガラス",
            "유리",
            # MENA / Indic
            "زجاج",
            "कांच",
        ),
    ),
    (
        "aluminum",
        (
            "aluminum",
            "aluminium",
            "alu",
            "aluminio",
            "alumínio",
            "alluminio",
            "алюмин",
            # CJK
            "铝",
            "アルミニウム",
            "アルミ",
            "알루미늄",
            # MENA / Indic
            "ألومنيوم",
            "एल्यूमीनियम",
        ),
    ),
    (
        "ceramic",
        (
            "ceramic",
            "tile",
            "porcelain",
            "fliese",
            "kachel",
            "tegel",
            "azulejo",
            "azulejos",
            "carrelage",
            "piastrella",
            "плитка",
            "керам",
            # CJK
            "瓷砖",
            "陶瓷",
            "タイル",
            "타일",
            "도자기",
            # MENA / Indic
            "بلاط",
            "टाइल",
        ),
    ),
    (
        "plaster",
        (
            "plaster",
            "drywall",
            "gypsum",
            "putz",
            "stuck",
            "gips",
            "yeso",
            "gesso",
            "plâtre",
            "штукат",
            "гипс",
            "tynk",
            "omítka",
            # CJK
            "石膏",
            "灰泥",
            "プラスター",
            "石膏ボード",
            # MENA / Indic
            "جص",
            "प्लास्टर",
        ),
    ),
    (
        "insulation",
        (
            "insulation",
            "foam",
            "wool",
            "dämm",
            "isolier",
            "isolatie",
            "aislamiento",
            "isolamento",
            "isolation",
            "теплоизол",
            "утепл",
            "izolac",
            "polystyr",
            "mineral",
            "minera",
            # CJK
            "保温",
            "断熱",
            "단열",
            # MENA / Indic
            "عزل",
            "इन्सुलेशन",
        ),
    ),
)


def _normalise_material_class(raw: str | None) -> str | None:
    """Collapse a free-form material string onto a coarse v3 bucket.

    Returns one of the keys in :data:`_MATERIAL_BUCKETS` or ``None``
    when no bucket fits. The buckets are intentionally narrow - when
    the source's text looks like ``"Concrete C30/37"`` we're confident
    enough to call it ``"concrete"`` and feed the soft boost; when it
    says ``"Generic 200mm"`` we'd rather not guess.
    """
    if not raw:
        return None
    needle = raw.strip().lower()
    if not needle:
        return None
    for bucket, markers in _MATERIAL_BUCKETS:
        for marker in markers:
            if marker in needle:
                return bucket
    return None


def _to_decimal(s: str | None, default: float = 0.0) -> float:
    if s is None:
        return default
    try:
        return float(Decimal(str(s)))
    except (InvalidOperation, TypeError, ValueError):
        return default


# v3 §10 - write-boundary quantum for persisted Position money fields.
# Mirrors boq.service: per-line storage stays at 4dp so the q×r identity
# is preserved and aggregate drift cannot compound across thousands of
# lines. Aggregate read boundaries snap to 2dp separately.
_Q4 = Decimal("0.0001")


def _decimal_or_zero(value: object) -> Decimal:
    """Coerce a catalogue value to an exact ``Decimal``, falling back to 0.

    Used at the BOQ write boundary so monetary rates never round-trip
    through a lossy float before being stringified into ``Position``.
    Non-finite / unparseable input collapses to ``Decimal('0')``.
    """
    if value is None:
        return Decimal("0")
    try:
        d = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")
    return d if d.is_finite() else Decimal("0")


# ── Service ──────────────────────────────────────────────────────────────


class MatchElementsService:
    """Orchestrator. One singleton per process; statelessly forwards work
    to per-request adapter/matcher instances bound to the AsyncSession."""

    # ── Adapter / matcher factories ──────────────────────────────────

    def _adapter(
        self,
        source: str,
        db: AsyncSession,
        match_session: MatchSession | None = None,
    ):
        if source == "bim":
            return BIMSourceAdapter(db)
        if source == "dwg":
            return DwgAdapter(db)
        if source == "text":
            return TextAdapter(db, match_session)
        if source == "boq":
            return BoqAdapter(db, match_session)
        if source in ("image", "photo"):
            # ``photo`` is the public synonym for a single uploaded image;
            # both route to the same vision-LLM adapter.
            return ImageSourceAdapter(db, match_session)
        if source == "pdf":
            return PdfAdapter(db, match_session)
        if source == "design":
            return DesignSourceAdapter(db, match_session)
        raise ValueError(
            f"Source '{source}' is not a recognised match-elements source "
            "(expected one of: bim, dwg, text, boq, image, photo, pdf, design)."
        )

    def _matcher(
        self,
        name: str,
        db: AsyncSession,
        *,
        user_id: uuid.UUID | None = None,
        llm_model: str | None = None,
    ):
        if name == "vector":
            return VectorMatcher(db)
        if name == "lexical":
            # Keyword fallback for installs without a vector index: whole words over the cost database.
            from app.modules.match_elements.matchers.keyword import KeywordMatcher  # noqa: PLC0415

            return KeywordMatcher(db)
        if name == "resources":
            return ResourcesMatcher(db)
        if name == "llm":
            # AI-assisted re-rank over a vector-prefiltered shortlist.
            # Scoped to the requesting user's own AI key (bring-your-own-AI).
            # Degrades to the vector matcher (with a logged note) when no
            # AI provider key is configured - never raises NotImplemented.
            return LLMMatcher(db, user_id=user_id, model_override=llm_model)
        raise ValueError(f"Unknown matcher: {name}")

    # ── Sessions ──────────────────────────────────────────────────────

    async def create_session(
        self,
        db: AsyncSession,
        spec: schemas.SessionCreate,
        created_by: uuid.UUID | None = None,
    ) -> schemas.SessionRead:
        if spec.source == "design" and spec.design_revision_id is not None:
            from app.modules.design.models import DesignRevision

            rev = await db.get(DesignRevision, spec.design_revision_id)
            if rev is None or rev.project_id != spec.project_id:
                from fastapi import HTTPException

                raise HTTPException(status_code=404, detail="design_revision_not_found")
        # Auto-bind a CWICR catalogue to project match settings if none
        # is bound yet - without this the vector matcher short-circuits
        # with status="no_catalog_selected" and the user sees zero hits
        # despite having installed catalogue data.
        try:
            from app.modules.projects.service import (  # noqa: PLC0415
                auto_bind_dominant_catalogue,
            )

            await auto_bind_dominant_catalogue(db, spec.project_id)
        except Exception as exc:  # noqa: BLE001 - best-effort
            logger.info(
                "match_elements: auto-bind catalogue skipped for %s: %s",
                spec.project_id,
                exc,
            )

        # Default group-by - source-aware:
        #
        # * BIM / DWG / image: ``["ifc_class", "type_name"]`` produces
        #   stable, estimable groups across BIM authors (rows that share
        #   IfcClass + family name nearly always carry the same rate).
        # * text / boq: each free-form line / row is semantically its
        #   own thing - collapsing them under one ``ifc_class:Text``
        #   bucket would discard every distinct query and run vector
        #   search on the meaningless rolled-up label, returning zero
        #   useful matches. Group by ``raw_text`` / ``description``
        #   instead so the matcher sees per-row signal.
        if spec.group_by:
            group_by = list(spec.group_by)
        elif spec.source == "text":
            group_by = ["raw_text"]
        elif spec.source == "boq":
            group_by = ["description"]
        elif spec.source == "design":
            group_by = ["type_key", "layer_function"]
        else:
            group_by = ["ifc_class", "type_name"]
        # Sane subtractive default: voids/annotations/grids hidden by
        # default. Caller can pass [] to keep them visible (e.g. a QA
        # session debugging an opening deduction).
        if spec.excluded_categories is None and spec.source != "design":
            excluded = list(ifc_labels.DEFAULT_EXCLUDED_CATEGORIES)
        elif spec.excluded_categories is None:
            excluded = []
        else:
            excluded = list(spec.excluded_categories)

        # MAPPING_PROCESS.md §4.1.5/§4.1.6 - text/BoQ sources persist
        # their input data into ``metadata_`` so the session-scoped
        # adapter (TextAdapter / BoqAdapter) can read it later. We
        # silently ignore the fields when ``source`` doesn't match so a
        # mistakenly-attached payload doesn't pollute a BIM session.
        metadata: dict[str, Any] = {}
        if spec.source == "text" and spec.text_inputs:
            metadata["text_inputs"] = list(spec.text_inputs)
        elif spec.source == "boq" and spec.boq_rows:
            metadata["boq_rows"] = list(spec.boq_rows)
        elif spec.source == "pdf" and spec.pdf_rows:
            # §4.1.x - line items extracted from a tender PDF at
            # session-creation time. Read back by :class:`PdfAdapter`.
            metadata["pdf_rows"] = list(spec.pdf_rows)
        elif spec.source in ("image", "photo") and spec.image:
            # MAPPING_PROCESS.md §3.1/§4.1.4 - single uploaded photo or
            # drawing snapshot. Persist as ``{"path"|"data_b64", "mime",
            # "filename"?, "image_id"?}``; the ImageSourceAdapter reads
            # this back on iter_elements.
            metadata["image"] = dict(spec.image)
        elif spec.source == "design" and spec.design_revision_id:
            metadata["design_revision_id"] = str(spec.design_revision_id)

        # ``catalogue_id`` can arrive as either a legacy CostDatabase UUID
        # (older callers / tests) or a CWICR v3 region string from the
        # wizard's catalogues-v3 picker (e.g. ``"DE_BERLIN"``). The DB
        # column is typed UUID, so route the region string into metadata
        # and leave the column null. ``_to_session_read`` reads both.
        catalogue_uuid: uuid.UUID | None = None
        if spec.catalogue_id:
            try:
                catalogue_uuid = uuid.UUID(spec.catalogue_id)
            except (ValueError, TypeError):
                metadata["catalogue_region"] = spec.catalogue_id

        now = datetime.now(UTC)
        row = MatchSession(
            project_id=spec.project_id,
            bim_model_id=spec.bim_model_id,
            source=spec.source,
            name=spec.name,
            group_by=group_by,
            filters=dict(spec.filters),
            excluded_categories=excluded,
            auto_confirm_threshold=str(spec.auto_confirm_threshold),
            use_net_quantities=spec.use_net_quantities,
            catalogue_id=catalogue_uuid,
            construction_stage=spec.construction_stage,
            created_by=created_by,
            last_active_at=now,
            metadata_=metadata,
        )
        db.add(row)
        await db.flush()
        await db.refresh(row)
        return _to_session_read(row)

    async def get_session(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
    ) -> schemas.SessionRead:
        row = await db.get(MatchSession, session_id)
        if row is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=translate("errors.session_not_found", locale=get_locale()))
        return _to_session_read(row)

    async def update_session(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        patch: schemas.SessionUpdate,
    ) -> schemas.SessionRead:
        row = await db.get(MatchSession, session_id)
        if row is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=translate("errors.session_not_found", locale=get_locale()))
        # Track whether the patch changed anything that affects grouping -
        # group_by, scope filters, excluded categories, BIM model binding,
        # or net/gross. If yes, regroup at the end so the chip-bar feels
        # interactive ("click → table re-groups") instead of "click → save
        # silently, refresh manually".
        regroup = False
        if patch.name is not None:
            row.name = patch.name
        if patch.bim_model_id is not None:
            row.bim_model_id = patch.bim_model_id
            regroup = True
        if patch.group_by is not None:
            row.group_by = list(patch.group_by)
            regroup = True
        if patch.filters is not None:
            row.filters = dict(patch.filters)
            regroup = True
        if patch.excluded_categories is not None:
            row.excluded_categories = list(patch.excluded_categories)
            regroup = True
        if patch.auto_confirm_threshold is not None:
            row.auto_confirm_threshold = str(patch.auto_confirm_threshold)
        if patch.use_net_quantities is not None:
            row.use_net_quantities = patch.use_net_quantities
            regroup = True
        if patch.catalogue_id is not None:
            # Same UUID-or-region routing as create_session - see comment
            # there. Empty string clears the binding (both UUID + region).
            md = dict(row.metadata_ or {})
            md.pop("catalogue_region", None)
            if not patch.catalogue_id:
                row.catalogue_id = None
            else:
                try:
                    row.catalogue_id = uuid.UUID(patch.catalogue_id)
                except (ValueError, TypeError):
                    row.catalogue_id = None
                    md["catalogue_region"] = patch.catalogue_id
            row.metadata_ = md
        if patch.is_archived is not None:
            row.is_archived = patch.is_archived
        # v3-P10b: stage flips don't trigger regroup - they only affect
        # the SearchPlan hard filter at run-match time, not the
        # element grouping itself. Use ``model_fields_set`` so the user
        # can explicitly clear the pin with ``{"construction_stage": null}``;
        # plain ``is not None`` would treat that as "unchanged".
        if "construction_stage" in patch.model_fields_set:
            row.construction_stage = patch.construction_stage
        row.last_active_at = datetime.now(UTC)
        await db.flush()
        if regroup:
            await self.rebuild_groups(db, session_id)
        await db.refresh(row)
        return _to_session_read(row)

    async def touch_session(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
    ) -> None:
        """Bump ``last_active_at`` so the resume picker reflects activity."""
        row = await db.get(MatchSession, session_id)
        if row is None:
            return
        row.last_active_at = datetime.now(UTC)
        await db.flush()

    async def list_sessions(
        self,
        db: AsyncSession,
        project_id: uuid.UUID,
        *,
        include_archived: bool = False,
        limit: int = 50,
    ) -> list[schemas.SessionSummary]:
        """Compact list for the resume picker.

        Returns sessions ordered by ``last_active_at`` desc with
        per-session aggregate stats (group_count, confirmed, applied,
        total_value) so the picker can show "Boylston Crossing - RVT
        - 24 confirmed · €312k applied" without N+1 round-trips.
        """
        stmt = select(MatchSession).where(
            MatchSession.project_id == project_id,
        )
        if not include_archived:
            stmt = stmt.where(MatchSession.is_archived.is_(False))
        stmt = stmt.order_by(
            MatchSession.last_active_at.desc().nullslast(),
            MatchSession.created_at.desc(),
        ).limit(limit)
        sessions = (await db.execute(stmt)).scalars().all()
        if not sessions:
            return []

        sids = [s.id for s in sessions]
        # Group counts by status for every session in one query.
        stat_stmt = (
            select(MatchGroup.session_id, MatchGroup.status, func.count(MatchGroup.id))
            .where(MatchGroup.session_id.in_(sids))
            .group_by(MatchGroup.session_id, MatchGroup.status)
        )
        per_session: dict[uuid.UUID, dict[str, int]] = {sid: {} for sid in sids}
        for sid, status, n in (await db.execute(stat_stmt)).all():
            per_session.setdefault(sid, {})[status] = int(n)

        # Applied total value - sum applied groups' chosen unit_rate × qty
        # across linked CostItems. We pull the CostItem rate once per
        # candidate id.
        from app.modules.boq.service import _project_fx_map
        from app.modules.costs.models import CostItem
        from app.modules.projects.models import Project

        applied_stmt = (
            select(MatchGroup.session_id, MatchGroup.chosen_candidate_id, MatchGroup.quantities, MatchGroup.chosen_unit)
            .where(MatchGroup.session_id.in_(sids))
            .where(MatchGroup.status == "applied")
        )
        applied_rows = (await db.execute(applied_stmt)).all()
        cost_ids = list({r[1] for r in applied_rows if r[1] is not None})
        cost_lookup: dict[uuid.UUID, tuple[float, str, str]] = {}
        if cost_ids:
            ci_stmt = select(CostItem.id, CostItem.rate, CostItem.currency, CostItem.unit).where(
                CostItem.id.in_(cost_ids)
            )
            for cid, rate, ccy, cat_unit in (await db.execute(ci_stmt)).all():
                # Don't paper over a missing currency - leave it empty
                # so the rollup downstream can either pick the dominant
                # currency from siblings or surface the gap explicitly.
                # Hard-defaulting to EUR mis-stamps non-EUR rates (e.g.
                # a BRL rate row with NULL currency would become EUR).
                # Carry the catalogue unit too so the per-row total below can
                # mirror apply_to_boq (multiplier strip + dimensional gate).
                cost_lookup[cid] = (_to_decimal(rate, 0.0), (ccy or "").upper(), cat_unit or "")

        # Universality: stamp the session_summary.currency with the
        # project's currency, NOT the first matched candidate's currency.
        # A USD project that happens to have an applied row pointing at
        # an EUR-stamped CostItem must NOT show "1.9 B EUR" in the
        # session picker - that's confusing and wrong. We fetch project
        # currency once and convert per-row via FX before summing so the
        # total shown to the user is in the currency the operator sees
        # everywhere else (BOQ totals, dashboards, exports).
        proj = await db.get(Project, project_id)
        project_ccy = ""
        fx_map: dict[str, float] = {}
        if proj is not None:
            project_ccy = (getattr(proj, "currency", "") or "").strip().upper()
            try:
                fx_map = _project_fx_map(proj) or {}
            except Exception:  # noqa: BLE001 - defensive, fx is optional
                fx_map = {}

        def _convert(amount: Decimal, src_ccy: str) -> tuple[Decimal, bool]:
            """Return (amount_in_project_ccy, ok). ``ok`` is False when FX
            is missing - caller drops the row rather than stamping a
            misleading project-currency label on a foreign amount.

            v3 §10 - money flows through ``Decimal`` end-to-end so cents
            never drift through float intermediates (mirrors the rollup in
            ``apply_to_boq``)."""
            if not amount:
                return Decimal("0"), True
            if not project_ccy:
                # No project currency known - pass through raw amount;
                # caller stamps with row's own currency.
                return amount, True
            if not src_ccy or src_ccy == project_ccy:
                return amount, True
            factor = fx_map.get(src_ccy)
            if factor is None:
                # No FX rate - refuse to silently mis-label.
                return Decimal("0"), False
            try:
                factor_dec = Decimal(str(factor))
            except (InvalidOperation, TypeError, ValueError):
                return Decimal("0"), False
            if not factor_dec.is_finite() or factor_dec <= 0:
                return Decimal("0"), False
            return amount * factor_dec, True

        # Same dimensional helpers apply_to_boq uses, so the resume-picker total
        # mirrors what applying actually books (multiplier strip + dim gate).
        from app.core.match_service.boosts.unit import (
            _DIMENSION_GROUP,
            _normalise_unit,
        )

        totals: dict[uuid.UUID, tuple[Decimal, str | None]] = dict.fromkeys(sids, (Decimal("0"), None))
        for sid, cid, qty_raw, unit in applied_rows:
            if cid is None or cid not in cost_lookup:
                continue
            rate, ccy, cat_unit = cost_lookup[cid]
            # Mirror apply_to_boq so the resume-picker total matches what
            # applying actually books. Two corrections the raw rate*qty missed:
            #   1. Divide out any quantity multiplier the catalogue encodes in
            #      its unit string ("100 м3" -> per-m3 rate), else a CWICR row
            #      overstates the total by that factor (commonly 100x/1000x).
            #   2. Zero the rate when the catalogue dimension and the group's
            #      unit dimension disagree (an m2 rate on a length qty is
            #      meaningless and apply_to_boq drops it to 0).
            env_unit = unit or ""
            cat_mult, cat_base_unit = _split_unit_multiplier(cat_unit or env_unit)
            mult_dec = Decimal(str(cat_mult))
            unit_rate = (Decimal(str(rate)) / mult_dec) if mult_dec > 0 else Decimal(str(rate))
            env_dim = _DIMENSION_GROUP.get(_normalise_unit_cross_locale(env_unit) or _normalise_unit(env_unit), "")
            cand_dim = _DIMENSION_GROUP.get(
                _normalise_unit_cross_locale(cat_base_unit) or _normalise_unit(cat_base_unit), ""
            )
            if env_dim and cand_dim and env_dim != cand_dim:
                unit_rate = Decimal("0")
            qty = _quantity_for_unit(qty_raw or {}, unit or "pcs")
            row_total, ok = _convert(unit_rate * Decimal(str(qty)), ccy)
            if not ok:
                # Drop rows we can't FX-convert into the project
                # currency. The session is still shown - just with a
                # smaller (or zero) total - which is honest.
                continue
            cur, prev_ccy = totals.get(sid, (Decimal("0"), None))
            # When project currency is known, every row converts into
            # it, so the stamp is unambiguous. When it isn't, we fall
            # back to whichever currency the first applied row carried
            # (legacy behaviour for projects without project.currency).
            stamp = project_ccy or prev_ccy or ccy or None
            totals[sid] = (cur + row_total, stamp)

        out: list[schemas.SessionSummary] = []
        for s in sessions:
            counts = per_session.get(s.id, {})
            tot, ccy = totals.get(s.id, (Decimal("0"), None))
            out.append(
                schemas.SessionSummary(
                    id=s.id,
                    project_id=s.project_id,
                    bim_model_id=s.bim_model_id,
                    name=s.name,
                    source=s.source,  # type: ignore[arg-type]
                    last_active_at=s.last_active_at,
                    created_at=s.created_at,
                    is_archived=bool(s.is_archived or False),
                    group_count=sum(counts.values()),
                    confirmed_count=counts.get("confirmed", 0),
                    applied_count=counts.get("applied", 0),
                    total_value=tot.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                    currency=ccy,
                )
            )
        return out

    # ── Group rebuild (reads source, groups, persists) ───────────────

    async def rebuild_groups(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
    ) -> int:
        """Re-read source elements, recompute groups, replace existing
        unmatched/suggested groups. Confirmed and applied groups are kept
        and re-keyed to the latest membership where possible."""
        sess = await db.get(MatchSession, session_id)
        if sess is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=translate("errors.session_not_found", locale=get_locale()))

        adapter = self._adapter(sess.source, db, sess)
        elements = await adapter.iter_elements(
            project_id=sess.project_id,
            bim_model_id=sess.bim_model_id,
            filters=sess.filters or None,
            excluded_categories=sess.excluded_categories or None,
            use_net_quantities=sess.use_net_quantities,
        )

        group_by = list(sess.group_by or [])
        # Group elements by composite key.
        bucket: dict[str, list[SourceElement]] = defaultdict(list)
        for elem in elements:
            # A source may name its group itself (design: type_key + layer slot).
            key = elem.attributes.get("_group_key") or signature.derive_group_key(group_by, elem.attributes)
            bucket[key].append(elem)

        # Wipe current rows that aren't in confirmed/applied state.
        await db.execute(
            delete(MatchGroup).where(
                MatchGroup.session_id == session_id,
                MatchGroup.status.in_(["unmatched", "suggested", "skipped"]),
            )
        )

        # Existing confirmed/applied groups - preserve, only refresh
        # element_ids/quantities so they track BIM re-imports. The
        # unmatched/suggested rows were just deleted above, so this
        # query naturally scopes to the survivor set (typically a
        # small minority of total groups even on huge sessions).
        existing = (
            (
                await db.execute(
                    select(MatchGroup).where(
                        MatchGroup.session_id == session_id,
                        MatchGroup.status.in_(["confirmed", "overridden", "applied", "tbd"]),
                    )
                )
            )
            .scalars()
            .all()
        )
        existing_keys = {row.group_key: row for row in existing}

        for key, members in bucket.items():
            qty = _aggregate_quantities(members)
            sample_values = members[0].attributes if members else {}
            label, sig = signature.normalize_signature(group_by, sample_values)
            existing_row = existing_keys.get(key)
            count = _member_count(members)
            group_meta = _members_meta(members)
            if existing_row is not None:
                existing_row.element_ids = [m.id for m in members]
                existing_row.element_count = count
                if group_meta:
                    existing_row.metadata_ = merge_metadata(existing_row.metadata_, group_meta)
                existing_row.quantities = qty
                existing_row.signature = sig
                # Refresh chosen_unit when geometry catches up. A group
                # first seen with only count (CV/photo source pre-OCR)
                # would otherwise stay locked on `pcs` even after a
                # later BIM enrichment populates volume/area - and that
                # routes the group through the wrong dimensional gate
                # in apply_to_boq.
                if not existing_row.chosen_unit:
                    existing_row.chosen_unit = _pick_unit(
                        qty,
                        ifc_class=_ifc_class_from_group_key(key),
                    )
                continue
            row = MatchGroup(
                session_id=session_id,
                group_key=key,
                signature=sig,
                element_ids=[m.id for m in members],
                element_count=count,
                quantities=qty,
                chosen_unit=_pick_unit(qty, ifc_class=_ifc_class_from_group_key(key)),
                methods={},
                status="unmatched",
                metadata_=group_meta,
            )
            db.add(row)
        await db.flush()
        return len(bucket)

    async def list_groups(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        status: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> schemas.GroupListResponse:
        # Auto-rebuild if no groups yet (first hit on a fresh session).
        n = (
            await db.execute(select(func.count(MatchGroup.id)).where(MatchGroup.session_id == session_id))
        ).scalar_one()
        if n == 0:
            await self.rebuild_groups(db, session_id)

        stmt = select(MatchGroup).where(MatchGroup.session_id == session_id)
        if status:
            stmt = stmt.where(MatchGroup.status == status)
        total_stmt = select(func.count()).select_from(stmt.subquery())
        total = (await db.execute(total_stmt)).scalar_one()

        stmt = stmt.order_by(MatchGroup.element_count.desc()).offset(offset).limit(limit)
        rows = (await db.execute(stmt)).scalars().all()

        # Status counter for the summary bar.
        summary_stmt = (
            select(MatchGroup.status, func.count(MatchGroup.id))
            .where(MatchGroup.session_id == session_id)
            .group_by(MatchGroup.status)
        )
        summary = {row[0]: int(row[1]) for row in (await db.execute(summary_stmt)).all()}

        # Bulk-load element names for the up-to-3 sample-name preview per
        # group. One IN-query for the whole page beats N queries; the
        # mapping below picks the first three available names per group.
        # BIM is the only source that has element rows; for boq/text/etc.
        # adapters the lookup yields no hits and ``sample_names`` falls
        # through as []. Any failure is swallowed - the count-table is
        # the load-bearing piece, not the names.
        names_by_id: dict[str, str] = {}
        try:
            sample_ids: list[str] = []
            for r in rows:
                for eid in (r.element_ids or [])[:3]:
                    if eid:
                        sample_ids.append(str(eid))
            if sample_ids:
                from app.modules.bim_hub.models import BIMElement

                name_stmt = select(BIMElement.id, BIMElement.name).where(
                    BIMElement.id.in_(sample_ids),
                )
                for elem_id, elem_name in (await db.execute(name_stmt)).all():
                    if elem_name:
                        names_by_id[str(elem_id)] = elem_name
        except Exception:  # noqa: BLE001
            names_by_id = {}

        groups: list[schemas.GroupSummary] = []
        for r in rows:
            ifc_class = _ifc_class_from_group_key(r.group_key)
            meta = ifc_labels.lookup(ifc_class) if ifc_class else ifc_labels.lookup(None)
            qty = dict(r.quantities or {})
            unit = r.chosen_unit or _pick_unit(qty, ifc_class=ifc_class)
            primary = _quantity_for_unit(qty, unit)

            # Gross/net pair - only meaningful for area/volume units.
            gross_q = net_q = None
            opening_warning = False
            if unit == "m3":
                gross_q = qty.get("gross_volume_m3")
                net_q = qty.get("net_volume_m3")
            elif unit == "m2":
                gross_q = qty.get("gross_area_m2")
                net_q = qty.get("net_area_m2")
            if gross_q is not None and net_q is not None and gross_q > 0:
                # Catch the RVT IFC export bug - host has openings but
                # gross == net suggests the deduction never happened.
                opening_warning = abs(gross_q - net_q) < 0.01

            # Top-1 suggestion for the row preview (vector preferred, then lexical).
            top: MatchCandidate | None = None
            methods = r.methods or {}
            for mname in ("vector", "lexical", "resources", "llm"):
                lst = methods.get(mname) or []
                if lst:
                    try:
                        top = MatchCandidate(**lst[0])
                        break
                    except Exception:  # noqa: BLE001
                        continue

            confidence_band: str = "none"
            if r.confidence:
                confidence_band = confidence_band_for(_to_decimal(r.confidence, 0.0))

            groups.append(
                schemas.GroupSummary(
                    id=r.id,
                    group_key=r.group_key,
                    display_label=_human_group_label(r.group_key, None),
                    trade=meta.trade,  # type: ignore[arg-type]
                    is_subtractive=meta.is_subtractive,
                    signature=r.signature,
                    element_count=r.element_count,
                    quantities=qty,
                    chosen_unit=unit,
                    primary_quantity=float(primary or 0.0),
                    gross_quantity=gross_q,
                    net_quantity=net_q,
                    opening_warning=opening_warning,
                    chosen_method=r.chosen_method,
                    confidence=r.confidence,
                    confidence_band=confidence_band,  # type: ignore[arg-type]
                    status=r.status,  # type: ignore[arg-type]
                    boq_position_id=r.boq_position_id,
                    suggested_code=top.code if top else None,
                    suggested_description=top.description if top else None,
                    suggested_unit_rate=top.unit_rate if top else None,
                    suggested_currency=top.currency if top else None,
                    sample_names=[
                        names_by_id[str(eid)] for eid in (r.element_ids or [])[:3] if str(eid) in names_by_id
                    ],
                )
            )
        return schemas.GroupListResponse(
            session_id=session_id,
            total=int(total),
            groups=groups,
            summary=summary,
            confidence_high_threshold=CONFIDENCE_HIGH_THRESHOLD,
            confidence_medium_threshold=CONFIDENCE_MEDIUM_THRESHOLD,
        )

    async def get_group_detail(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        group_key: str,
    ) -> schemas.GroupDetail:
        stmt = select(MatchGroup).where(
            MatchGroup.session_id == session_id,
            MatchGroup.group_key == group_key,
        )
        row = (await db.execute(stmt)).scalar_one_or_none()
        if row is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=translate("errors.group_not_found", locale=get_locale()))
        # Deserialize methods JSON into MatchCandidate lists.
        methods_typed: dict[str, list[MatchCandidate]] = {}
        for name, raw_list in (row.methods or {}).items():
            methods_typed[name] = [MatchCandidate(**item) for item in (raw_list or [])]
        ifc_class = _ifc_class_from_group_key(row.group_key)
        meta = ifc_labels.lookup(ifc_class) if ifc_class else ifc_labels.lookup(None)
        qty = dict(row.quantities or {})
        unit = row.chosen_unit or _pick_unit(qty, ifc_class=ifc_class)
        gross_q = net_q = None
        opening_warning = False
        if unit == "m3":
            gross_q = qty.get("gross_volume_m3")
            net_q = qty.get("net_volume_m3")
        elif unit == "m2":
            gross_q = qty.get("gross_area_m2")
            net_q = qty.get("net_area_m2")
        if gross_q is not None and net_q is not None and gross_q > 0:
            opening_warning = abs(gross_q - net_q) < 0.01

        confidence_band: str = "none"
        if row.confidence:
            confidence_band = confidence_band_for(_to_decimal(row.confidence, 0.0))

        return schemas.GroupDetail(
            id=row.id,
            session_id=row.session_id,
            group_key=row.group_key,
            display_label=_human_group_label(row.group_key, None),
            trade=meta.trade,  # type: ignore[arg-type]
            is_subtractive=meta.is_subtractive,
            signature=row.signature,
            element_ids=list(row.element_ids or []),
            element_count=row.element_count,
            quantities=qty,
            chosen_unit=unit,
            gross_quantity=gross_q,
            net_quantity=net_q,
            opening_warning=opening_warning,
            methods=methods_typed,
            chosen_candidate_id=row.chosen_candidate_id,
            chosen_method=row.chosen_method,
            confidence=row.confidence,
            confidence_band=confidence_band,  # type: ignore[arg-type]
            status=row.status,  # type: ignore[arg-type]
            boq_position_id=row.boq_position_id,
            confirmed_by=row.confirmed_by,
            confirmed_at=row.confirmed_at,
            notes=row.notes,
        )

    # ── Run match ─────────────────────────────────────────────────────

    # In-memory progress store, keyed by session_id. Deliberately NOT
    # a DB column: the run-match request holds an open transaction for
    # the full match duration (30s-3min on big BIM models), and on
    # SQLite (the dev / single-VPS backend) any concurrent write to
    # ``MatchSession`` would contend for the global write lock,
    # deadlocking the server against the collab-lock sweeper and
    # Qdrant writers. A module-level dict is process-local - same as
    # the existing rate-limit + tenant caches - which is fine for the
    # single-worker dev deploy and the typical 1-worker uvicorn prod
    # install. Multi-worker deploys would degrade to "no progress
    # poll" gracefully (FE falls back to its legacy spinner); a
    # follow-up could move this to Redis with the same key shape.
    _progress: dict[str, dict[str, Any]] = {}

    @classmethod
    def _write_progress(
        cls,
        session_id: uuid.UUID,
        *,
        stage: str,
        stage_idx: int,
        groups_done: int = 0,
        groups_total: int = 0,
        started_at: str | None = None,
        status: str = "running",
        error: str | None = None,
    ) -> None:
        """Update the in-memory progress snapshot for the session.

        Stages mirror the runner's loop boundaries:

        * ``init``      - session loaded, project context fetched
        * ``elements``  - source adapter iterating BIM/Excel/text rows
        * ``ranking``   - per-group vector search + boost + rerank
        * ``save``      - flushing ranked suggestions to DB
        * ``done``      - finished cleanly
        * ``error``     - exception bubbled out of the runner

        ``groups_done`` / ``groups_total`` populate the per-stage
        counter rendered in the FE timeline.
        """
        key = str(session_id)
        progress = dict(cls._progress.get(key) or {})
        progress.update(
            {
                "stage": stage,
                "stage_idx": stage_idx,
                "total_stages": 5,  # init, elements, ranking, save, done
                "groups_done": groups_done,
                "groups_total": groups_total,
                "status": status,
                "updated_at": datetime.now(UTC).isoformat(),
            }
        )
        if started_at is not None:
            progress["started_at"] = started_at
        if error is not None:
            progress["error"] = error
        cls._progress[key] = progress

    async def get_progress(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
    ) -> dict[str, Any]:
        """Read the latest progress snapshot for a match session.

        Reads from the in-memory ``_progress`` dict - see
        :meth:`_write_progress` for the design rationale (SQLite
        write-lock contention vs. the long-running match transaction).
        Returns a stable shape even when no match has ever been
        kicked off so the FE can render a neutral "idle" state
        without an endpoint shape fork.

        Auth still flows through ``_assert_session_access`` in the
        router so a poll for someone else's session returns 404.
        ``db`` is kept on the signature for symmetry with the rest of
        the service even though the body doesn't touch it.
        """
        del db  # see docstring - kept for signature symmetry
        progress = dict(self._progress.get(str(session_id)) or {})
        return {
            "stage": progress.get("stage", "idle"),
            "stage_idx": int(progress.get("stage_idx") or 0),
            "total_stages": int(progress.get("total_stages") or 5),
            "groups_done": int(progress.get("groups_done") or 0),
            "groups_total": int(progress.get("groups_total") or 0),
            "status": progress.get("status", "idle"),
            "started_at": progress.get("started_at"),
            "updated_at": progress.get("updated_at"),
            "error": progress.get("error"),
        }

    async def _prior_pick_contexts(
        self,
        db: AsyncSession,
        *,
        project_id: uuid.UUID,
        owner_id: uuid.UUID | None,
        signatures: list[str],
    ) -> tuple[dict[str, prior_pick.PriorPickContext], dict[str, Any]]:
        """Resolve the prior-pick signal for a batch of group signatures.

        Reads the two persisted signals the match learning loop leaves
        behind and packages them per signature:

        * the template library (``MatchTemplate`` - an explicit "save this
          mapping" confirmation, owner-scoped exactly like the /templates
          read paths), resolved to the live :class:`CostItem` so an exact
          repeat can be pre-filled verbatim, and
        * the search-log pick history (``MatchSearchLog.picked_rate_code``
          joined back to the group signature - the code the team keeps
          choosing for this kind of work).

        Returns ``(contexts, winners)`` keyed by signature. ``winners``
        maps a signature to its resolved template :class:`CostItem` when
        one is active, so the caller can short-circuit the vector fan-out
        for a deterministic repeat. Never raises - any read failure yields
        empty maps and matching degrades to the normal vector path.
        """
        sigs = sorted({s for s in signatures if s})
        if not sigs:
            return {}, {}

        from app.modules.costs.models import CostItem  # noqa: PLC0415

        # 1. Template library (explicit confirmations), owner-scoped.
        try:
            lookup = await self.lookup_templates(db, owner_id=owner_id, signatures=sigs)
            templates = lookup.matches
        except Exception as exc:  # noqa: BLE001 - never block matching
            logger.debug("prior_pick: template lookup skipped: %s", exc)
            templates = {}

        # Resolve each template's CostItem in one round-trip (active only -
        # a deleted/deactivated row must not resurrect a stale rate).
        position_by_sig: dict[str, uuid.UUID] = {
            sig: tmpl.cwicr_position_id for sig, tmpl in templates.items() if tmpl.cwicr_position_id
        }
        cost_by_id: dict[uuid.UUID, Any] = {}
        if position_by_sig:
            try:
                ci_stmt = select(CostItem).where(
                    CostItem.id.in_(set(position_by_sig.values())),
                    CostItem.is_active.is_(True),
                )
                ci_rows = (await db.execute(ci_stmt)).scalars().all()
                cost_by_id = {c.id: c for c in ci_rows}
            except Exception as exc:  # noqa: BLE001
                logger.debug("prior_pick: cost-item resolve skipped: %s", exc)

        # 2. Search-log pick history, joined to the group signature and
        # scoped to this project (a team shares its project's match
        # history). A confirm saves a template by default, so this is the
        # fallback signal for confirmations that opted out of the library;
        # we count picks per code and only trust a code the team chose more
        # than once, so a single misclick never hard-pins a repeat.
        picks_by_sig: dict[str, dict[str, int]] = {}
        try:
            pick_rows = (
                await db.execute(
                    select(MatchGroup.signature, MatchSearchLog.picked_rate_code)
                    .join(MatchSearchLog, MatchSearchLog.group_id == MatchGroup.id)
                    .where(
                        MatchSearchLog.project_id == project_id,
                        MatchGroup.signature.in_(sigs),
                        MatchSearchLog.picked_rate_code.is_not(None),
                    )
                )
            ).all()
            for sig, code in pick_rows:
                if sig and code:
                    bucket = picks_by_sig.setdefault(sig, {})
                    bucket[str(code)] = bucket.get(str(code), 0) + 1
        except Exception as exc:  # noqa: BLE001
            logger.debug("prior_pick: pick-history read skipped: %s", exc)

        contexts: dict[str, prior_pick.PriorPickContext] = {}
        winners: dict[str, Any] = {}
        for sig in sigs:
            strong: set[str] = set()
            exact_code: str | None = None
            tmpl = templates.get(sig)
            if tmpl is not None:
                item = cost_by_id.get(position_by_sig.get(sig))  # type: ignore[arg-type]
                if item is not None:
                    strong.add(str(item.id))
                    if item.code:
                        strong.add(str(item.code))
                        exact_code = str(item.code)
                    winners[sig] = item
            weak = {code for code, count in (picks_by_sig.get(sig) or {}).items() if count >= _PRIOR_PICK_MIN_HISTORY}
            weak.discard(exact_code or "")
            weak -= strong
            ctx = prior_pick.PriorPickContext(
                strong=frozenset(strong),
                weak=frozenset(weak),
                exact_code=exact_code,
            )
            if not ctx.is_empty:
                contexts[sig] = ctx
        return contexts, winners

    async def run_match(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        spec: schemas.RunMatchRequest,
        user_id: uuid.UUID | None = None,
    ) -> list[schemas.GroupSummary]:
        sess = await db.get(MatchSession, session_id)
        if sess is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=translate("errors.session_not_found", locale=get_locale()))

        # Stamp the initial progress snapshot before any work begins -
        # the wizard's MatchProgressCard polls /progress every ~800ms and
        # needs an authoritative "stage 1 / 5 - Loading" row to render
        # the timeline even while we're still doing the project-context
        # fetch. Wrapped in a flush so the next poll sees the change.
        import time as _time  # noqa: PLC0415 - local import keeps top-of-file clean

        run_started = _time.perf_counter()
        started_iso = datetime.now(UTC).isoformat()
        self._write_progress(
            session_id,
            stage="init",
            stage_idx=1,
            started_at=started_iso,
            status="running",
        )

        # Load project context once so envelopes/matchers can scope
        # candidate search by the project's expected currency and region
        # without per-group lookups. Failure here is non-fatal - empty
        # strings mean "no preference" and matchers fall back to the
        # global oe_cost_items table.
        from app.modules.projects.models import Project  # noqa: PLC0415

        proj = await db.get(Project, sess.project_id)
        project_currency = ""
        project_region = ""
        if proj is not None:
            project_currency = (getattr(proj, "currency", "") or "").strip().upper()
            project_region = (getattr(proj, "region", "") or "").strip().upper()

        threshold = _to_decimal(sess.auto_confirm_threshold, DEFAULT_AUTO_CONFIRM_THRESHOLD)

        # Auto-bind catalogue late: existing sessions created before this
        # check landed don't trigger the create_session path again, so we
        # repeat the bind here. Idempotent - no-op when already bound.
        # A catalogue the user picked in the wizard is the binding for this
        # run; auto-bind only answers for sessions left on "Auto". The pick
        # used to be stored on the session and never read, so the run
        # searched whatever auto-bind chose and the picker did nothing.
        picked_catalogue_id = _session_catalogue_region(sess)
        bound_catalogue_id: str | None = None
        if spec.method == "vector":
            if picked_catalogue_id:
                bound_catalogue_id = picked_catalogue_id
            else:
                try:
                    from app.modules.projects.service import (  # noqa: PLC0415
                        auto_bind_dominant_catalogue,
                    )

                    bound_catalogue_id = await auto_bind_dominant_catalogue(
                        db,
                        sess.project_id,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.info(
                        "match_elements: late auto-bind skipped for %s: %s",
                        sess.project_id,
                        exc,
                    )

            # Stale-binding short-circuit: when ``auto_bind`` returns
            # ``None`` (no catalogue has rows in the active DB) or the
            # bound catalogue has 0 active rows, ranking every group
            # against an empty catalogue burns ~6 s per group on Qdrant
            # round-trips before returning [] candidates. Surface the
            # state via progress + a structured log line and skip the
            # ranker loop entirely so the FE can show a clear CTA.
            from app.modules.costs.models import CostItem  # noqa: PLC0415

            rows_in_bound = 0
            if bound_catalogue_id:
                try:
                    rows_in_bound = (
                        await db.execute(
                            select(func.count(CostItem.id))
                            .where(CostItem.is_active.is_(True))
                            .where(CostItem.region == bound_catalogue_id)
                        )
                    ).scalar() or 0
                except Exception:
                    rows_in_bound = 0
            # Probe both SQL and Qdrant. The bound catalogue is usable
            # if EITHER has data: SQL-only is the legacy CWICR install
            # path; Qdrant-only is the new v3 snapshot path (language
            # fallback bindings like ``US`` for an ASIA_PAC project have
            # 0 SQL rows but populated Qdrant collections).
            from app.core.match_service.ranker_qdrant import (  # noqa: PLC0415
                resolve_catalog_status_for,
            )

            try:
                _cat_status, _sql_cnt, _vec_cnt = await resolve_catalog_status_for(
                    db,
                    bound_catalogue_id,
                    caller_id=user_id,
                )
            except Exception:  # noqa: BLE001
                _cat_status, _sql_cnt, _vec_cnt = "ok", rows_in_bound, 1
            if not bound_catalogue_id or (rows_in_bound == 0 and _vec_cnt == 0):
                logger.warning(
                    "match_elements.run_match: bound catalogue has no "
                    "data - session=%s project=%s catalogue=%r "
                    "sql=%d vec=%d",
                    session_id,
                    sess.project_id,
                    bound_catalogue_id,
                    rows_in_bound,
                    _vec_cnt,
                )
                self._write_progress(
                    session_id,
                    stage="done",
                    stage_idx=5,
                    groups_done=0,
                    groups_total=0,
                    started_at=started_iso,
                    status="done",
                    error=f"no_catalogue_rows:{bound_catalogue_id or 'none'}",
                )
                total_ms = int((_time.perf_counter() - run_started) * 1000)
                logger.info(
                    "match_elements.run_match: session=%s method=%s "
                    "elements=0 groups_total=0 groups_with_candidates=0 "
                    "candidates=0 catalogue=%r status=no_catalogue_rows "
                    "total_ms=%d",
                    session_id,
                    spec.method,
                    bound_catalogue_id,
                    total_ms,
                )
                return []

            if _vec_cnt == 0:
                logger.warning(
                    "match_elements.run_match: bound catalogue has no "
                    "vectors - session=%s project=%s catalogue=%r "
                    "sql=%d vec=0",
                    session_id,
                    sess.project_id,
                    bound_catalogue_id,
                    _sql_cnt,
                )
                self._write_progress(
                    session_id,
                    stage="done",
                    stage_idx=5,
                    groups_done=0,
                    groups_total=0,
                    started_at=started_iso,
                    status="done",
                    error=f"catalog_not_vectorized:{bound_catalogue_id}",
                )
                total_ms = int((_time.perf_counter() - run_started) * 1000)
                logger.info(
                    "match_elements.run_match: session=%s method=%s "
                    "elements=0 groups_total=0 groups_with_candidates=0 "
                    "candidates=0 catalogue=%r status=catalog_not_vectorized "
                    "total_ms=%d",
                    session_id,
                    spec.method,
                    bound_catalogue_id,
                    total_ms,
                )
                return []

        matcher = self._matcher(
            spec.method,
            db,
            user_id=user_id,
            llm_model=spec.llm_model,
        )

        # Stage 2: loading source elements (BIM / Excel rows / text /
        # photo). For BIM models this is the per-element fetch + join
        # that can run a few seconds on a 50k-element model.
        self._write_progress(
            session_id,
            stage="elements",
            stage_idx=2,
            started_at=started_iso,
        )

        # Re-read source so we can compose envelopes per group.
        adapter = self._adapter(sess.source, db, sess)
        all_elements = await adapter.iter_elements(
            project_id=sess.project_id,
            bim_model_id=sess.bim_model_id,
            filters=sess.filters or None,
            excluded_categories=sess.excluded_categories or None,
            use_net_quantities=sess.use_net_quantities,
        )
        by_id = {e.id: e for e in all_elements}

        # Auto-rebuild groups on first run for this session - same guard
        # ``list_groups`` uses. Without this, the wizard's "create →
        # immediately run match" path returns an empty result list
        # because ``create_session`` doesn't seed any :class:`MatchGroup`
        # rows: it persists the session metadata, then the FE fires
        # ``POST /sessions/{id}/match`` straight away, the SELECT below
        # finds zero rows, and the for-loop never executes. Symptom is
        # exactly what users report - "matching is fast but produces
        # nothing" / "matching does nothing on TOP / Any stage". Mirrors
        # ``list_groups``' behaviour at L1502-1508 so the two entry
        # points are now consistent. Idempotent on subsequent runs
        # because rebuild_groups preserves confirmed/applied rows and
        # only re-derives unmatched/suggested ones.
        existing_group_count = (
            await db.execute(select(func.count(MatchGroup.id)).where(MatchGroup.session_id == session_id))
        ).scalar_one()
        if existing_group_count == 0:
            await self.rebuild_groups(db, session_id)

        target_keys = spec.group_keys
        stmt = select(MatchGroup).where(MatchGroup.session_id == session_id)
        if target_keys:
            stmt = stmt.where(MatchGroup.group_key.in_(target_keys))
        else:
            stmt = (
                stmt.where(MatchGroup.status.in_(["unmatched", "suggested"]))
                .order_by(MatchGroup.element_count.desc())
                .limit(spec.max_groups)
            )
        rows = (await db.execute(stmt)).scalars().all()

        # Prior-pick learning loop: resolve, once for the whole batch, the
        # codes the team already confirmed for these group signatures
        # (template library + search-log picks). A live confirmed mapping
        # lets us short-circuit the vector fan-out for a deterministic
        # repeat; a softer history nudge is bound for the ranker's
        # prior-pick boost and used to re-pin the returned candidates. Only
        # the vector method reads CWICR CostItems (resources/llm run a
        # different candidate universe), so gate on it. Best-effort: an
        # empty map means "no history" and matching runs exactly as before.
        prior_contexts: dict[str, prior_pick.PriorPickContext] = {}
        prior_winners: dict[str, Any] = {}
        if spec.method == "vector":
            try:
                prior_contexts, prior_winners = await self._prior_pick_contexts(
                    db,
                    project_id=sess.project_id,
                    owner_id=user_id,
                    signatures=[grow.signature for grow in rows if grow.signature],
                )
            except Exception as exc:  # noqa: BLE001 - never block matching
                logger.debug("run_match: prior-pick resolve skipped: %s", exc)

        # Stage 3: per-group ranking. The for-loop below dominates wall
        # time on real matches - each iteration runs one Qdrant vector
        # search + sparse fusion + region/unit boost + (sometimes) BGE
        # cross-encoder rerank. Counter updates every group so the FE
        # bar advances visibly even on small (5-10 group) sessions.
        groups_total = len(rows)
        self._write_progress(
            session_id,
            stage="ranking",
            stage_idx=3,
            groups_done=0,
            groups_total=groups_total,
            started_at=started_iso,
        )

        out: list[schemas.GroupSummary] = []
        total_candidates = 0
        groups_with_candidates = 0
        # Throttle the per-group progress flush: at >50 groups, writing
        # JSON + flushing every iteration adds measurable overhead on
        # SQLite (the dev/VPS backend). The 4-group cadence keeps the FE
        # bar moving at ~25fps-equivalent while halving the write
        # amplification on big sessions.
        flush_every = 1 if groups_total <= 20 else 4
        for idx, grow in enumerate(rows):
            members = [by_id[eid] for eid in (grow.element_ids or []) if eid in by_id]
            if not members:
                continue
            try:
                envelope = _envelope_from_group(
                    grow.group_key,
                    members,
                    grow.quantities or {},
                    # A design group is a BIM element type to the matcher.
                    source=("bim" if sess.source == "design" else sess.source or "bim"),
                    construction_stage=getattr(sess, "construction_stage", None),
                    project_currency=project_currency,
                    project_region=project_region,
                )
            except ValueError as exc:
                # ValueError from envelope construction means the source
                # type wasn't in :data:`SourceType` (Literal narrows to a
                # closed set), or a structured field violated its
                # constraint. Either way, skipping is safer than crashing
                # the whole match run - but log so we notice if it
                # regresses.
                logger.warning(
                    "run_match: skip group %s - envelope build failed: %s",
                    grow.group_key,
                    exc,
                )
                continue
            prior_ctx = prior_contexts.get(grow.signature or "")
            prior_winner = prior_winners.get(grow.signature or "")
            if prior_ctx is not None and prior_winner is not None and prior_ctx.exact_code:
                # Deterministic exact-repeat short-circuit, ahead of the
                # vector fan-out: the team already confirmed this exact
                # signature to a live catalogue row, so pre-fill that code
                # instead of paying a fresh Qdrant round-trip. The group
                # still lands "suggested" - a human confirms it below.
                candidates = [_candidate_from_cost_item(prior_winner, prior_ctx.exact_code)]
            else:
                # Bind any softer prior signal so the ranker's prior_pick
                # boost lifts a previously-picked code before the
                # confidence band is derived, then re-pin the result as a
                # backstop against a large cosine gap swamping the nudge.
                token = prior_pick.bind(prior_ctx) if prior_ctx is not None else None
                scope_token = catalogue_scope.bind(picked_catalogue_id) if picked_catalogue_id else None
                caller_token = catalogue_scope.bind_caller(user_id)
                try:
                    candidates = await matcher.rank(
                        envelope=envelope,
                        project_id=sess.project_id,
                        catalogue_id=sess.catalogue_id,
                        top_k=spec.top_k,
                    )
                except Exception as exc:  # noqa: BLE001 - log + degrade per group
                    logger.warning(
                        "Matcher %s failed for group %s: %s",
                        spec.method,
                        grow.group_key,
                        exc,
                    )
                    candidates = []
                finally:
                    catalogue_scope.reset_caller(caller_token)
                    if scope_token is not None:
                        catalogue_scope.reset(scope_token)
                    if token is not None:
                        prior_pick.reset(token)
                if prior_ctx is not None and candidates:
                    candidates = prior_pick.pin_candidates(candidates, prior_ctx)

            total_candidates += len(candidates)
            if candidates:
                groups_with_candidates += 1

            # Persist per-method results.
            methods = dict(grow.methods or {})
            methods[spec.method] = [c.model_dump() for c in candidates]
            grow.methods = methods

            # Human-in-the-loop (CLAUDE.md #7): the matcher proposes,
            # the user confirms. A high-confidence top candidate is
            # pre-selected and flagged so the user can bulk-confirm the
            # whole batch in one click (POST /bulk-confirm with this
            # threshold), but the group stays "suggested" until a person
            # acts. We never set status="confirmed" or write a rate onto
            # a BOQ position here - apply_to_boq only reads CONFIRMED
            # groups, so nothing reaches the BOQ without an explicit
            # confirm. ``threshold`` only decides what gets pre-selected.
            if candidates and grow.status in ("unmatched", "suggested"):
                top = candidates[0]
                grow.confidence = f"{top.score:.4f}"
                grow.status = "suggested"
                if top.score >= threshold:
                    # Pre-select the top candidate so one-click bulk
                    # confirm has a CostItem to read the rate from. This
                    # is a suggestion, not a commitment: confirmed_by /
                    # confirmed_at stay empty until the user confirms.
                    # Only a real row id pre-selects - the vector ranker
                    # stamps the rate code on ``id`` (see
                    # ``_coerce_cost_item_uuid``), and now that the
                    # prior-pick boost can lift a code over the threshold
                    # this guard keeps a non-UUID id from aborting the run.
                    grow.chosen_candidate_id = _coerce_cost_item_uuid(top.id)
                    grow.chosen_method = "auto"

            ifc_class = _ifc_class_from_group_key(grow.group_key)
            meta = ifc_labels.lookup(ifc_class) if ifc_class else ifc_labels.lookup(None)
            unit = grow.chosen_unit or _pick_unit(grow.quantities or {}, ifc_class=ifc_class)
            primary = _quantity_for_unit(grow.quantities or {}, unit)
            top = candidates[0] if candidates else None
            confidence_band = "none"
            if grow.confidence:
                confidence_band = confidence_band_for(_to_decimal(grow.confidence, 0.0))
            out.append(
                schemas.GroupSummary(
                    id=grow.id,
                    group_key=grow.group_key,
                    display_label=_human_group_label(grow.group_key, None),
                    trade=meta.trade,  # type: ignore[arg-type]
                    is_subtractive=meta.is_subtractive,
                    signature=grow.signature,
                    element_count=grow.element_count,
                    quantities=dict(grow.quantities or {}),
                    chosen_unit=unit,
                    primary_quantity=float(primary or 0.0),
                    chosen_method=grow.chosen_method,
                    confidence=grow.confidence,
                    confidence_band=confidence_band,  # type: ignore[arg-type]
                    status=grow.status,  # type: ignore[arg-type]
                    boq_position_id=grow.boq_position_id,
                    suggested_code=top.code if top else None,
                    suggested_description=top.description if top else None,
                    suggested_unit_rate=top.unit_rate if top else None,
                    suggested_currency=top.currency if top else None,
                    sample_names=[m.name for m in members[:3] if m.name],
                )
            )

            # In-memory only counter update - we deliberately avoid
            # ``await db.flush()`` here. On SQLite, flushing per group
            # holds the write lock open across the next group's read
            # of MatchGroup, which deadlocks against the BIM hub's
            # Qdrant + DB writes happening concurrently. The progress
            # poll reads the session row via a separate transaction
            # so the in-memory mutation isn't visible until the final
            # flush below - but the per-stage transitions (init →
            # elements → ranking → save → done) already give the FE
            # enough signal at the boundaries that matter. The
            # counter inside ranking advances atomically with the
            # stage flip to ``save``.
            if (idx + 1) % flush_every == 0 or idx == groups_total - 1:
                self._write_progress(
                    session_id,
                    stage="ranking",
                    stage_idx=3,
                    groups_done=idx + 1,
                    groups_total=groups_total,
                    started_at=started_iso,
                )

        # Stage 4: persisting results (auto-confirms, signature
        # backfills, session activity bump). The bulk of the DB writes
        # already happened in the per-group iterations above; this
        # stage usually flashes by in < 200ms.
        self._write_progress(
            session_id,
            stage="save",
            stage_idx=4,
            groups_done=groups_total,
            groups_total=groups_total,
            started_at=started_iso,
        )
        # Bump session activity so the resume picker picks this run up.
        if rows:
            sess.last_active_at = datetime.now(UTC)
        await db.flush()

        # Stage 5: terminal - the FE polling card watches for this to
        # fade out and reveal the results pane.
        self._write_progress(
            session_id,
            stage="done",
            stage_idx=5,
            groups_done=groups_total,
            groups_total=groups_total,
            started_at=started_iso,
            status="done",
        )
        # One observable log line per match run - element_count is the
        # source-side fanout, candidate_count is what came back from the
        # ranker stack across all groups, hits_groups tracks how many of
        # those groups got *any* candidate (a 15-group run that returns
        # 0 for every group is the "no matching happens at all"
        # symptom). total_ms is wall-clock - slow runs jump out
        # immediately when grepping logs.
        total_ms = int((_time.perf_counter() - run_started) * 1000)
        logger.info(
            "match_elements.run_match: session=%s method=%s elements=%d "
            "groups_total=%d groups_with_candidates=%d candidates=%d "
            "stage=%s total_ms=%d",
            session_id,
            spec.method,
            len(all_elements),
            groups_total,
            groups_with_candidates,
            total_candidates,
            getattr(sess, "construction_stage", None) or "(none)",
            total_ms,
        )
        return out

    # ── Confirm ───────────────────────────────────────────────────────

    async def confirm(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        spec: schemas.ConfirmMatchRequest,
        confirmed_by: uuid.UUID | None,
    ) -> schemas.GroupDetail:
        stmt = select(MatchGroup).where(
            MatchGroup.session_id == session_id,
            MatchGroup.group_key == spec.group_key,
        )
        row = (await db.execute(stmt)).scalar_one_or_none()
        if row is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=translate("errors.group_not_found", locale=get_locale()))
        # candidate_id is now properly nullable both in the schema and the
        # FK column. None means "manual override / no library row" - the
        # group is still recorded as confirmed and the apply step writes
        # a custom Position with whatever description the user chose.
        cid = spec.candidate_id
        row.chosen_candidate_id = cid
        row.chosen_method = spec.method
        row.confidence = f"{spec.confidence:.4f}" if spec.confidence is not None else row.confidence
        row.status = "confirmed"
        row.confirmed_by = confirmed_by
        confirmed_at = datetime.now(UTC)
        row.confirmed_at = confirmed_at
        if spec.signature_fields_override is not None:
            row.signature_fields = list(spec.signature_fields_override)

        # MAPPING_PROCESS.md §10 - backfill the user-feedback columns on
        # the matching search_log row so the §10 alerts can fire
        # ("user_picked_rank > 4 for >20% of requests" → re-train).
        # Best-effort: never fail the confirm because of an analytics
        # side-effect.
        try:
            picked_rank, picked_code_from_methods = _derive_picked_rank_and_code(
                row.methods,
                chosen_method=spec.method,
                chosen_candidate_id=cid,
            )
            await _record_pick_to_search_log(
                db,
                project_id=None,  # session→project derivable via JOIN if needed
                session_id=session_id,
                group_id=row.id,
                picked_rate_code=picked_code_from_methods,
                picked_rank=picked_rank,
                picked_at=confirmed_at,
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("confirm: search_log backfill skipped: %s", exc)

        # Cross-project library - write a template row when requested.
        # Only meaningful when we have a real cost-item id to link to.
        if spec.save_to_template_library and row.signature and cid is not None:
            # The unique constraint is (tenant_id, signature) and tenant_id
            # is always NULL here, so at most one template row can exist per
            # signature. We must therefore reuse an existing row rather than
            # insert a per-user duplicate (which would hit the constraint).
            # A fresh row is stamped with the confirming user (created_by);
            # a pre-existing row keeps its original owner and we only bump
            # its counters. The read paths filter by created_by, so a user
            # never sees a row another user owns.
            existing = (
                await db.execute(
                    select(MatchTemplate).where(
                        MatchTemplate.signature == row.signature,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                sess = await db.get(MatchSession, session_id)
                # Ownership is carried by created_by, not tenant_id. The
                # tenant_id column never partitions data in this app (it
                # is the empty-string non-mechanism), so the library is
                # scoped by the confirming user instead - that is what the
                # /templates and /templates/lookup read paths filter on.
                tmpl = MatchTemplate(
                    tenant_id=None,
                    signature=row.signature,
                    label=row.group_key,
                    cwicr_position_id=cid,
                    source_fields=list(row.signature_fields or (sess.group_by if sess else []) or []),
                    use_count=1,
                    last_used_at=datetime.now(UTC),
                    created_by=confirmed_by,
                )
                db.add(tmpl)
            else:
                existing.use_count = int(existing.use_count or 0) + 1
                existing.last_used_at = datetime.now(UTC)

        # Bump session activity so the resume picker reflects the work.
        sess = await db.get(MatchSession, session_id)
        if sess is not None:
            sess.last_active_at = datetime.now(UTC)

        await db.flush()
        return await self.get_group_detail(db, session_id, spec.group_key)

    async def bulk_confirm(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        spec: schemas.BulkConfirmRequest,
        confirmed_by: uuid.UUID | None,
    ) -> int:
        # Decide which groups to confirm with a lightweight scan (id +
        # confidence only). Below-threshold groups are skipped in the loop
        # below; capping the heavy fetch with a static element_count ordering
        # let high-element-count below-threshold groups permanently occupy the
        # batch and starve confirmable groups ranked past the cap. confidence is
        # a String column, so the numeric threshold is applied here in Python.
        # Then we load only the chosen rows (bounded by the batch limit) for the
        # confirm writes, preserving the per-call cap that protects the request
        # thread on a 10k-group session (the frontend repeats to progress).
        pick_stmt = select(MatchGroup.id, MatchGroup.confidence, MatchGroup.metadata_).where(
            MatchGroup.session_id == session_id,
            MatchGroup.status == "suggested",
        )
        if spec.group_keys:
            pick_stmt = pick_stmt.where(MatchGroup.group_key.in_(spec.group_keys))
        pick_stmt = pick_stmt.order_by(MatchGroup.element_count.desc())

        chosen_ids: list[uuid.UUID] = []
        for gid, gconf, gmeta in (await db.execute(pick_stmt)).all():
            # A guessed layer function is never confirmed without a person.
            if isinstance(gmeta, dict) and gmeta.get("needs_review"):
                continue
            if _to_decimal(gconf, 0.0) >= spec.threshold:
                chosen_ids.append(gid)
                if len(chosen_ids) >= _BULK_BATCH_LIMIT:
                    break
        if not chosen_ids:
            await db.flush()
            return 0
        rows = (await db.execute(select(MatchGroup).where(MatchGroup.id.in_(chosen_ids)))).scalars().all()

        n = 0
        for r in rows:
            conf = _to_decimal(r.confidence, 0.0)
            if conf < spec.threshold:
                continue
            # Pick the top candidate from the best matcher run so the
            # apply step has a CostItem to read the rate from.
            # Prefer a candidate priced in a unit the group can measure.
            if r.chosen_candidate_id is None:
                best_id = _best_quantifiable_candidate(r.methods, r.quantities)
                if best_id is not None:
                    r.chosen_candidate_id = best_id
            r.status = "confirmed"
            r.chosen_method = r.chosen_method or "auto"
            r.confirmed_by = confirmed_by
            r.confirmed_at = datetime.now(UTC)
            n += 1
        await db.flush()
        return n

    # ── Attributes / categories (drives the chip-bars) ────────────────

    async def list_attribute_keys(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
    ) -> list[schemas.AttributeKey]:
        sess = await db.get(MatchSession, session_id)
        if sess is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=translate("errors.session_not_found", locale=get_locale()))
        adapter = self._adapter(sess.source, db, sess)
        keys = await adapter.list_attribute_keys(sess.project_id, sess.bim_model_id)
        return [schemas.AttributeKey(key=k, sample_values=[]) for k in keys]

    async def list_categories(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
    ) -> list[schemas.CategoryCount]:
        sess = await db.get(MatchSession, session_id)
        if sess is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=translate("errors.session_not_found", locale=get_locale()))
        adapter = self._adapter(sess.source, db, sess)
        cats = await adapter.list_categories(sess.project_id, sess.bim_model_id)
        out: list[schemas.CategoryCount] = []
        for c, n in cats:
            meta = ifc_labels.lookup(c)
            out.append(
                schemas.CategoryCount(
                    category=c,
                    display_label=meta.en_label,
                    trade=meta.trade,  # type: ignore[arg-type]
                    is_subtractive=meta.is_subtractive,
                    count=n,
                )
            )
        return out

    # ── Templates ─────────────────────────────────────────────────────

    async def _is_admin(self, db: AsyncSession, user_id: uuid.UUID | None) -> bool:
        """Return True when ``user_id`` resolves to an active admin user.

        Mirrors the admin bypass in ``verify_project_access`` so the
        template library follows the same ownership-plus-admin policy used
        everywhere else. Never raises: a lookup failure is treated as
        "not an admin" so the caller still gets their own rows.
        """
        if user_id is None:
            return False
        try:
            from app.modules.users.repository import UserRepository

            user = await UserRepository(db).get_by_id(user_id)
        except Exception:  # noqa: BLE001 - defensive, fall back to non-admin
            logger.exception("Admin-role lookup failed during template access check")
            return False
        return user is not None and getattr(user, "role", "") == "admin"

    async def list_templates(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID | None,
    ) -> list[schemas.TemplateRead]:
        """List the caller's own templates (admins see all).

        The cross-project library is scoped by ``created_by`` - the real
        ownership column - so an estimator only sees the mappings they
        confirmed, never another user's. Admins bypass the filter to keep
        the library administrable. ``owner_id=None`` is treated as an
        anonymous caller and returns nothing rather than the whole table.
        """
        stmt = select(MatchTemplate)
        if not await self._is_admin(db, owner_id):
            # Non-admins (and anonymous callers) only ever see their own
            # rows. An anonymous caller (owner_id is None) matches no row
            # because created_by is never None for templates written
            # through the confirm path.
            stmt = stmt.where(MatchTemplate.created_by == owner_id)
        stmt = stmt.order_by(MatchTemplate.use_count.desc()).limit(500)
        rows = (await db.execute(stmt)).scalars().all()
        return [schemas.TemplateRead.model_validate(r) for r in rows]

    async def lookup_templates(
        self,
        db: AsyncSession,
        owner_id: uuid.UUID | None,
        signatures: list[str],
    ) -> schemas.TemplateLookupResponse:
        """Bulk signature lookup scoped to the caller's own templates.

        Same ownership policy as ``list_templates``: only the caller's
        ``created_by`` rows are returned (admins see all), so the
        "previously matched" hint can never surface another user's
        confidential cost mapping.
        """
        if not signatures:
            return schemas.TemplateLookupResponse(matches={})
        stmt = select(MatchTemplate).where(
            MatchTemplate.signature.in_(signatures),
        )
        if not await self._is_admin(db, owner_id):
            stmt = stmt.where(MatchTemplate.created_by == owner_id)
        rows = (await db.execute(stmt)).scalars().all()
        return schemas.TemplateLookupResponse(
            matches={r.signature: schemas.TemplateRead.model_validate(r) for r in rows},
        )

    async def delete_template(
        self,
        db: AsyncSession,
        template_id: uuid.UUID,
        owner_id: uuid.UUID | None = None,
    ) -> None:
        """Delete one template the caller owns (admins may delete any).

        Scoped by ``created_by`` for the same reason the read paths are:
        without it any user could delete another user's library row by
        guessing its id. The DELETE simply no-ops when the row is not the
        caller's, which keeps the 204 response shape and avoids leaking
        whether the id exists.
        """
        stmt = delete(MatchTemplate).where(MatchTemplate.id == template_id)
        if not await self._is_admin(db, owner_id):
            stmt = stmt.where(MatchTemplate.created_by == owner_id)
        await db.execute(stmt)

    # ── Group operations (split / merge / skip) ──────────────────────

    async def _source_elements_by_id(
        self,
        db: AsyncSession,
        sess: MatchSession,
    ) -> dict[str, SourceElement]:
        """Load the session's source elements keyed by element id.

        Used by split/merge to recompute a group's rolled-up quantities
        and representative signature from the live source after its
        membership changes. Mirrors the element fetch in ``run_match`` -
        same adapter, same scope filters - so a split/merge sees exactly
        the rows the rest of the pipeline does.
        """
        adapter = self._adapter(sess.source, db, sess)
        elements = await adapter.iter_elements(
            project_id=sess.project_id,
            bim_model_id=sess.bim_model_id,
            filters=sess.filters or None,
            excluded_categories=sess.excluded_categories or None,
            use_net_quantities=sess.use_net_quantities,
        )
        return {e.id: e for e in elements}

    def _reaggregate_group(
        self,
        row: MatchGroup,
        element_ids: list[str],
        by_id: dict[str, SourceElement],
        group_by: list[str],
    ) -> None:
        """Recompute a group's membership-derived fields in place.

        Sets ``element_ids`` / ``element_count`` / ``quantities`` /
        ``signature`` and refreshes ``chosen_unit`` from the new
        membership. The caller is responsible for flushing. Elements not
        present in ``by_id`` (e.g. a stale id from a previous import)
        still count toward ``element_ids`` but contribute no quantities -
        consistent with how ``run_match`` skips unknown ids.
        """
        members = [by_id[eid] for eid in element_ids if eid in by_id]
        row.element_ids = list(element_ids)
        row.element_count = len(element_ids)
        qty = _aggregate_quantities(members)
        row.quantities = qty
        sample_values = members[0].attributes if members else {}
        _label, sig = signature.normalize_signature(group_by, sample_values)
        row.signature = sig
        row.chosen_unit = _pick_unit(qty, ifc_class=_ifc_class_from_group_key(row.group_key))

    async def split_group(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        group_key: str,
        spec: schemas.GroupSplitRequest,
    ) -> schemas.GroupDetail:
        """Split a subset of elements out of a group into a new group.

        The elements in ``spec.element_ids`` move into a brand-new group
        keyed ``spec.new_group_key`` (status ``unmatched`` - a fresh
        group needs its own match). The remaining elements stay in the
        original group, whose rolled-up quantities, element count and
        signature are recomputed so the session totals stay consistent.

        The original group keeps its chosen match and status when it
        still has members; only its aggregates shrink. Splitting out
        *every* element is rejected - that would leave an empty husk and
        is better expressed as a rename.
        """
        from fastapi import HTTPException

        sess = await db.get(MatchSession, session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail=translate("errors.session_not_found", locale=get_locale()))

        src = (
            await db.execute(
                select(MatchGroup).where(
                    MatchGroup.session_id == session_id,
                    MatchGroup.group_key == group_key,
                )
            )
        ).scalar_one_or_none()
        if src is None:
            raise HTTPException(status_code=404, detail=translate("errors.group_not_found", locale=get_locale()))

        new_key = (spec.new_group_key or "").strip()
        if not new_key:
            raise HTTPException(status_code=422, detail="new_group_key must not be blank.")
        if new_key == group_key:
            raise HTTPException(status_code=422, detail="new_group_key must differ from the source group key.")

        current_ids = list(src.element_ids or [])
        move_ids = [str(e) for e in (spec.element_ids or [])]
        move_set = set(move_ids)
        # Every id to move must currently belong to the source group.
        unknown = move_set - set(current_ids)
        if unknown:
            raise HTTPException(
                status_code=422,
                detail=f"{len(unknown)} element id(s) are not in group '{group_key}'.",
            )
        if not move_set:
            raise HTTPException(status_code=422, detail="element_ids must list at least one element to split out.")
        remaining_ids = [eid for eid in current_ids if eid not in move_set]
        if not remaining_ids:
            raise HTTPException(
                status_code=422,
                detail="Cannot split out every element - that would empty the source group. Rename it instead.",
            )

        # A target with new_key must not already exist (the UNIQUE
        # (session_id, group_key) constraint would otherwise blow up on
        # flush; surface a clean 409 instead).
        existing_target = (
            await db.execute(
                select(func.count(MatchGroup.id)).where(
                    MatchGroup.session_id == session_id,
                    MatchGroup.group_key == new_key,
                )
            )
        ).scalar_one()
        if existing_target:
            raise HTTPException(status_code=409, detail=f"A group keyed '{new_key}' already exists in this session.")

        by_id = await self._source_elements_by_id(db, sess)
        group_by = list(sess.group_by or [])

        # New group for the split-out subset.
        new_members = [by_id[eid] for eid in move_ids if eid in by_id]
        new_qty = _aggregate_quantities(new_members)
        new_sample = new_members[0].attributes if new_members else {}
        _new_label, new_sig = signature.normalize_signature(group_by, new_sample)
        new_group = MatchGroup(
            session_id=session_id,
            group_key=new_key,
            signature=new_sig,
            element_ids=list(move_ids),
            element_count=len(move_ids),
            quantities=new_qty,
            chosen_unit=_pick_unit(new_qty, ifc_class=_ifc_class_from_group_key(new_key)),
            methods={},
            status="unmatched",
        )
        db.add(new_group)

        # Shrink the source group to its remaining members.
        self._reaggregate_group(src, remaining_ids, by_id, group_by)
        await db.flush()
        return await self.get_group_detail(db, session_id, new_key)

    async def merge_groups(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        group_key: str,
        spec: schemas.GroupMergeRequest,
    ) -> schemas.GroupDetail:
        """Merge one or more other groups into the target group.

        All elements from ``spec.other_group_key`` (a single key or a
        comma-separated list) are re-pointed into the target ``group_key``;
        the source groups are then deleted. The target's rolled-up
        quantities, element count and signature are recomputed from the
        combined membership so the session totals stay consistent.

        ``spec.new_group_key`` optionally renames the merged result - when
        omitted the target keeps its own key. The target's chosen match /
        status are preserved (merging more elements into an already-matched
        group does not unmatch it; the user can re-run match if the larger
        group warrants a different rate).
        """
        from fastapi import HTTPException

        sess = await db.get(MatchSession, session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail=translate("errors.session_not_found", locale=get_locale()))

        target = (
            await db.execute(
                select(MatchGroup).where(
                    MatchGroup.session_id == session_id,
                    MatchGroup.group_key == group_key,
                )
            )
        ).scalar_one_or_none()
        if target is None:
            raise HTTPException(status_code=404, detail=translate("errors.group_not_found", locale=get_locale()))

        # Accept either a single other-group key or a comma-separated list
        # so the UI can fold several small groups into one in a single call.
        other_keys = [k.strip() for k in (spec.other_group_key or "").split(",") if k.strip()]
        if not other_keys:
            raise HTTPException(status_code=422, detail="other_group_key must name at least one group to merge.")
        if group_key in other_keys:
            raise HTTPException(status_code=422, detail="A group cannot be merged into itself.")

        others = list(
            (
                await db.execute(
                    select(MatchGroup).where(
                        MatchGroup.session_id == session_id,
                        MatchGroup.group_key.in_(other_keys),
                    )
                )
            )
            .scalars()
            .all()
        )
        found_keys = {g.group_key for g in others}
        missing = [k for k in other_keys if k not in found_keys]
        if missing:
            raise HTTPException(
                status_code=404,
                detail=f"Group(s) not found in this session: {', '.join(missing)}.",
            )

        new_key = (spec.new_group_key or "").strip() or group_key
        # When renaming to a key that is neither the target's nor one of
        # the soon-to-be-deleted others, it must be free.
        if new_key != group_key and new_key not in found_keys:
            clash = (
                await db.execute(
                    select(func.count(MatchGroup.id)).where(
                        MatchGroup.session_id == session_id,
                        MatchGroup.group_key == new_key,
                    )
                )
            ).scalar_one()
            if clash:
                raise HTTPException(
                    status_code=409,
                    detail=f"A group keyed '{new_key}' already exists in this session.",
                )

        # Union element ids, target first, de-duplicated while preserving
        # order so re-aggregation is deterministic.
        merged_ids: list[str] = list(target.element_ids or [])
        seen = set(merged_ids)
        for other in others:
            for eid in other.element_ids or []:
                if eid not in seen:
                    seen.add(eid)
                    merged_ids.append(eid)

        by_id = await self._source_elements_by_id(db, sess)
        group_by = list(sess.group_by or [])

        # Delete the merged-away source groups BEFORE renaming/flushing so
        # a rename onto a freed key cannot collide with a row pending
        # deletion under the UNIQUE (session_id, group_key) constraint.
        for other in others:
            await db.delete(other)
        await db.flush()

        if new_key != target.group_key:
            target.group_key = new_key
        self._reaggregate_group(target, merged_ids, by_id, group_by)
        await db.flush()
        return await self.get_group_detail(db, session_id, target.group_key)

    async def skip_group(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        group_key: str,
    ) -> schemas.GroupDetail:
        stmt = select(MatchGroup).where(
            MatchGroup.session_id == session_id,
            MatchGroup.group_key == group_key,
        )
        row = (await db.execute(stmt)).scalar_one_or_none()
        if row is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=translate("errors.group_not_found", locale=get_locale()))
        row.status = "skipped"
        await db.flush()
        return await self.get_group_detail(db, session_id, group_key)

    async def apply_to_boq(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        spec: schemas.ApplyToBoqRequest,
        applied_by: uuid.UUID | None,
    ) -> schemas.ApplyToBoqResponse:
        """Apply confirmed groups to a project's BOQ.

        Phase A.9 implementation. For each confirmed group:
            * Looks up the chosen CWICR position (or resources entry).
            * Creates one BOQ Position with description, unit, qty, rate.
            * Stores ``cad_element_ids`` so the BOQ row links back to BIM.
            * Auto-loads CWICR ``components`` as resource sub-rows when
              the CWICR position carries them, scaling each component
              quantity by ``factor × parent_quantity``. Components without
              a factor field default to factor=1.0.

        The target bill is ``spec.target_boq_id`` when the caller names one
        (``design_options`` does, to keep an option's lines in its own bill),
        the project's single unlocked bill when it holds exactly one, and a
        freshly created bill when it holds none at all. A project holding
        several is refused rather than guessed at, on the dry run too.

        Raises:
            HTTPException: 404 when the named bill does not exist or belongs
                to another project, 409 when the project cannot say which of
                its bills this apply belongs in.
        """
        from fastapi import HTTPException

        from app.modules.boq.models import BOQ, Position
        from app.modules.boq.service import (
            _derived_unit_rate_str,
            _has_contributing_resources,
            _project_fx_map,
            _stamp_resource_breakdown,
        )
        from app.modules.costs.models import CostItem
        from app.modules.projects.models import Project

        sess = await db.get(MatchSession, session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail=translate("errors.session_not_found", locale=get_locale()))
        project = await db.get(Project, sess.project_id)
        # Base currency selection (no EUR hardcode):
        #   1. project.currency if set (operator's choice).
        #   2. Currency stamped on the project's region row in
        #      `_REGION_CURRENCY` (e.g. RU_STPETERSBURG → RUB).
        #   3. Empty string - downstream knows to pick the dominant
        #      applied-rate currency rather than mis-stamping a default.
        # Defaulting to EUR for non-Eurozone projects (BR, RU, JP, …)
        # was the source of the BRL totals showing "€" headers in v2.8.x.
        base_currency = ""
        if project and getattr(project, "currency", None):
            base_currency = str(project.currency).upper()
        if not base_currency and project is not None:
            from app.modules.costs.router import _REGION_CURRENCY  # noqa: PLC0415

            project_region = (getattr(project, "region", "") or "").strip().upper()
            base_currency = _REGION_CURRENCY.get(project_region, "")
        fx_map = _project_fx_map(project)

        # ── 1. Resolve target BOQ ────────────────────────────────────
        # An explicit ``target_boq_id`` decides. Without one the project's
        # unlocked bills decide, and the shared rule in ``core.boq_target``
        # says how: no bill at all means this apply creates the one it needs
        # (unchanged - that is a deliberate answer, not a guess), one bill is
        # the answer, and several is a question. It used to be answered by
        # "the oldest bill in the project", which on a project holding two
        # wrote priced positions into whichever happened to be created first,
        # and which ignored the lock, so an approved estimate could receive
        # them. The refusal fires on a dry run too: a preview that cannot
        # reveal the ambiguity promises a destination the apply won't honour.
        #
        # The cross-tenant guard survives the move: a ``target_boq_id`` on
        # another tenant's project comes back as ``boq_project_mismatch`` and
        # is answered 404, not 409, so we don't leak whether it exists.
        try:
            target_boq = await require_project_boq(
                db,
                sess.project_id,
                spec.target_boq_id,
                writable=True,
                allow_missing=True,
            )
        except BOQTargetRefused as exc:
            if exc.reason in ("boq_not_found", "boq_project_mismatch"):
                raise HTTPException(
                    status_code=404,
                    detail=translate("errors.boq_not_found", locale=get_locale()),
                ) from exc
            raise HTTPException(status_code=409, detail=exc.detail) from exc

        boq_id = target_boq.id if target_boq is not None else None
        if boq_id is None and not spec.dry_run:
            # Name the new BOQ after the project + source so a
            # workspace with N projects doesn't end up with N
            # rows literally named "BOQ from BIM matches".
            project_label = getattr(project, "name", None) or f"Project {str(sess.project_id)[:8]}"
            new_boq = BOQ(
                project_id=sess.project_id,
                name=f"{project_label} - {sess.source.upper()}",
                description=(
                    f"Auto-created by Match Elements module (session {str(sess.id)[:8]}, source={sess.source})"
                ),
                status="draft",
            )
            db.add(new_boq)
            await db.flush()
            boq_id = new_boq.id

        # ── 2. Load confirmed groups + their candidates ──────────────
        stmt = select(MatchGroup).where(
            MatchGroup.session_id == session_id,
            MatchGroup.status == "confirmed",
        )
        if spec.group_keys:
            stmt = stmt.where(MatchGroup.group_key.in_(spec.group_keys))
        # Cap per-call apply size so a 10k-group session doesn't block.
        # Largest groups (by element_count) go first so the user sees
        # the highest-impact lines write to the BOQ first.
        stmt = stmt.order_by(MatchGroup.element_count.desc()).limit(_APPLY_BATCH_LIMIT)
        groups = (await db.execute(stmt)).scalars().all()

        # Pre-load all candidate CostItems in one shot.
        cost_ids = [g.chosen_candidate_id for g in groups if g.chosen_candidate_id]
        cost_items: dict[uuid.UUID, CostItem] = {}
        if cost_ids:
            ci_stmt = select(CostItem).where(CostItem.id.in_(cost_ids))
            for ci in (await db.execute(ci_stmt)).scalars().all():
                cost_items[ci.id] = ci

        positions_preview: list[schemas.ApplyPositionPreview] = []
        skipped: list[schemas.ApplySkippedGroup] = []
        positions_created = 0

        # Track ordinal counter for new positions.
        max_ord = 0
        if boq_id is not None and not spec.dry_run:
            from sqlalchemy import func as sa_func

            existing_positions = (
                await db.execute(select(sa_func.count(Position.id)).where(Position.boq_id == boq_id))
            ).scalar_one()
            max_ord = int(existing_positions or 0)

        from app.core.match_service.boosts.unit import (
            _DIMENSION_GROUP,
            _normalise_unit,
        )

        for g in groups:
            unit = g.chosen_unit or "pcs"
            qty = _quantity_for_unit(g.quantities or {}, unit)
            ci = cost_items.get(g.chosen_candidate_id) if g.chosen_candidate_id else None

            # ── Custom (no-catalogue-match) line ─────────────────────────
            # When the estimator chose "Create custom position" for a group
            # that no catalogue rate fit, the typed description / unit / rate
            # live in metadata_["custom_position"]. If they did not also save
            # it to their catalogue (ci is None) we build the Position
            # straight from that spec - this is the line the old stub
            # silently dropped. The dimensional gate is intentionally skipped
            # here: the estimator already decided the unit and rate.
            custom_spec = None
            meta = g.metadata_ if isinstance(g.metadata_, dict) else {}
            if ci is None and isinstance(meta.get("custom_position"), dict):
                custom_spec = meta["custom_position"]
            if custom_spec is not None:
                position_unit = str(custom_spec.get("unit") or unit or "pcs")
                description = str(custom_spec.get("description") or g.group_key)
                unit_rate = _decimal_or_zero(custom_spec.get("rate"))
                currency = base_currency
                classification = {}
                section_path = ["Custom"]
                resource_previews = []
                positions_preview.append(
                    schemas.ApplyPositionPreview(
                        group_key=g.group_key,
                        section_path=section_path,
                        description=description,
                        unit=position_unit,
                        quantity=qty,
                        unit_rate=unit_rate,
                        currency=currency,
                        resources=resource_previews,
                    )
                )
                if not spec.dry_run and boq_id is not None:
                    max_ord += 1
                    ordinal = f"{max_ord:04d}"
                    metadata: dict[str, Any] = {
                        "match_session_id": str(session_id),
                        "match_group_key": g.group_key,
                        "match_signature": g.signature or "",
                        "match_method": "custom",
                        "match_confidence": g.confidence or "",
                        "custom_position": True,
                        "currency": currency,
                    }
                    metadata["provenance"] = _provenance(sess, g, None)
                    pos = Position(
                        boq_id=boq_id,
                        parent_id=None,
                        ordinal=ordinal,
                        description=description,
                        unit=position_unit,
                        quantity=f"{qty:.4f}",
                        unit_rate=f"{unit_rate.quantize(_Q4, rounding=ROUND_HALF_UP)}",
                        total=f"{(Decimal(str(qty)) * unit_rate).quantize(_Q4, rounding=ROUND_HALF_UP)}",
                        classification={},
                        source="manual",
                        confidence=g.confidence or "",
                        cad_element_ids=_element_refs(g),
                        # Issue #347: the match session is scoped to a single BIM
                        # model, so bind the position to it. The picker then
                        # resolves against the right model in multi-model
                        # projects instead of the project's first-ready one.
                        cad_model_id=(str(sess.bim_model_id) if sess.bim_model_id else None),
                        validation_status="pending",
                        metadata_=metadata,
                        sort_order=max_ord,
                    )
                    db.add(pos)
                    await db.flush()
                    g.boq_position_id = pos.id
                    g.status = "applied"
                    positions_created += 1
                continue

            description = ci.description if ci else g.group_key
            # CWICR catalogues sometimes encode a multiplier into the
            # unit string ("100 м3 @ 5,311,861.57 EUR" → 53,118.62
            # EUR/m3). Strip the leading numeric so qty × rate stays
            # dimensionally honest.
            raw_unit = (ci.unit if ci else unit) or unit
            mult, position_unit = _split_unit_multiplier(raw_unit)
            if ci is not None:
                # Measure the group in the matched item's unit (an m2 item on a
                # wall group takes its area). A group with no quantity in that
                # unit goes back to review instead of becoming a zero-rate line.
                item_qty = _group_quantity_in(g.quantities, position_unit)
                if item_qty is None:
                    skipped.append(
                        schemas.ApplySkippedGroup(group_key=g.group_key, reason=f"unit_mismatch:{position_unit}")
                    )
                    if not spec.dry_run:
                        g.status = "suggested"
                    continue
                qty = item_qty
            # v3 §10 - keep the rate as Decimal from the catalogue value so
            # the stored Position.unit_rate / .total never round-trip
            # through a lossy float (mirrors boq.service._compute_total).
            raw_rate = _decimal_or_zero(ci.rate) if ci else Decimal("0")
            mult_dec = Decimal(str(mult))
            unit_rate = (raw_rate / mult_dec) if mult_dec > 0 else raw_rate

            # Dimensional gate: if the catalog row is priced in m³ but
            # the group quantity is `pcs`, the line total is meaningless.
            # Zero the rate rather than apply it - the row still appears
            # in the BOQ preview so the estimator can see the mismatch
            # and pick a different match manually. We fold cyrillic /
            # german / spanish units onto the canonical set first so the
            # gate fires for catalogues that don't use latin codes.
            env_unit_canon = _normalise_unit_cross_locale(unit) or _normalise_unit(unit)
            cand_unit_canon = _normalise_unit_cross_locale(position_unit) or _normalise_unit(position_unit)
            env_dim = _DIMENSION_GROUP.get(env_unit_canon, "")
            cand_dim = _DIMENSION_GROUP.get(cand_unit_canon, "")
            if ci is None and env_dim and cand_dim and env_dim != cand_dim:
                unit_rate = Decimal("0")

            currency = (ci.currency if ci else base_currency) or base_currency
            resources = _resources_from_components(ci.components, mult, currency) if ci else []
            if _has_contributing_resources(resources):
                # The BOQ derives a resourced line's rate from its rows; store
                # that same figure so the line does not change on first edit.
                unit_rate = Decimal(_derived_unit_rate_str(resources, {}, qty, fx_map, currency))
            classification = ci.classification if ci else {}
            section_path = []
            if isinstance(classification, dict):
                # Pick classification-standard preference universally -
                # explicit project.classification_standard wins, else
                # fall back to the region-preferred standard so US/UK/
                # LATAM projects get the right taxonomy without per-
                # project setup. Helper covers all known regions.
                preferred_order = _resolve_classification_order(
                    getattr(project, "classification_standard", None),
                    getattr(project, "region", None),
                )
                for std in preferred_order:
                    code = classification.get(std)
                    if code:
                        section_path.append(f"{_CLASSIFICATION_STANDARD_LABELS[std]} {code}")
                        break

            # Build resource previews from CostItem.components when present.
            resource_previews = [
                schemas.ApplyResourcePreview(
                    description=r["name"],
                    factor=r["quantity"],
                    quantity=r["quantity"] * qty,
                    unit=r["unit"],
                    unit_rate=Decimal(str(r["unit_rate"])),
                )
                for r in resources
            ]

            positions_preview.append(
                schemas.ApplyPositionPreview(
                    group_key=g.group_key,
                    section_path=section_path or ["Unclassified"],
                    description=description,
                    unit=position_unit,
                    quantity=qty,
                    unit_rate=unit_rate,
                    currency=currency,
                    resources=resource_previews,
                )
            )

            # ── 3. Commit (when not dry_run) ─────────────────────────
            if not spec.dry_run and boq_id is not None:
                max_ord += 1
                ordinal = f"{max_ord:04d}"
                metadata: dict[str, Any] = {
                    "match_session_id": str(session_id),
                    "match_group_key": g.group_key,
                    "match_signature": g.signature or "",
                    "match_method": g.chosen_method or "manual",
                    "match_confidence": g.confidence or "",
                    "currency": currency,
                }
                if ci:
                    metadata["cost_item_id"] = str(ci.id)
                    metadata["cost_item_code"] = str(ci.code or "")
                    # A regional price-list voce keeps saying which list it is from.
                    from app.modules.boq.price_list_carry import carry_block

                    carry_block(metadata, ci)
                if resources:
                    metadata["resources"] = resources
                    _stamp_resource_breakdown(metadata)
                metadata["provenance"] = _provenance(sess, g, ci)
                # What the model said last; a later revision tells an override by it.
                metadata["model_quantity"] = f"{qty:.4f}"

                pos = Position(
                    boq_id=boq_id,
                    parent_id=None,
                    ordinal=ordinal,
                    description=description,
                    unit=position_unit,
                    quantity=f"{qty:.4f}",
                    unit_rate=f"{unit_rate.quantize(_Q4, rounding=ROUND_HALF_UP)}",
                    total=f"{(Decimal(str(qty)) * unit_rate).quantize(_Q4, rounding=ROUND_HALF_UP)}",
                    classification=classification if isinstance(classification, dict) else {},
                    source="cad_import",
                    confidence=g.confidence or "",
                    cad_element_ids=_element_refs(g),
                    # Issue #347: bind the position to the match session's model
                    # so the BIM quantity picker resolves against it.
                    cad_model_id=(str(sess.bim_model_id) if sess.bim_model_id else None),
                    validation_status="pending",
                    metadata_=metadata,
                    sort_order=max_ord,
                )
                db.add(pos)
                await db.flush()
                g.boq_position_id = pos.id
                g.status = "applied"
                positions_created += 1

        # Bump session activity so the resume picker reflects the apply.
        if not spec.dry_run and positions_created:
            sess.last_active_at = datetime.now(UTC)

        # Roll up grand total in the project's base currency, applying
        # Project.fx_rates to each line so a multi-currency project
        # (USD project that pulled CWICR rates priced in EUR) reports
        # a meaningful headline number rather than apples-and-oranges.
        # Lines whose CostItem.currency matches base_currency pass through
        # untouched. Resource sub-rows are likewise summed in base via
        # _resource_total_in_base so the position breakdown stays
        # consistent with the headline.
        # v3 §10 - money rollup uses Decimal end-to-end so cents never
        # drift through float intermediates. p.unit_rate / p.line_total
        # / grand_total are all Decimal on the schema; p.quantity stays
        # float (measurement, not money).
        # A line without a usable rate keeps its own amount and stays out of the total.
        grand_total: Decimal = Decimal("0")
        for p in positions_preview:
            qty_dec = Decimal(str(p.quantity))
            line: Decimal = qty_dec * p.unit_rate
            line_currency = (p.currency or base_currency).upper()
            if line_currency != base_currency:
                try:
                    fx = Decimal(str((fx_map or {}).get(line_currency)))
                except InvalidOperation:
                    fx = Decimal("0")
                if not (fx.is_finite() and fx > 0):
                    p.line_total = line.quantize(money_quantum(line_currency), rounding=ROUND_HALF_UP)
                    continue
                line = line * fx
            p.line_total = line.quantize(money_quantum(base_currency), rounding=ROUND_HALF_UP)
            grand_total += p.line_total
        currency: str | None = base_currency

        await db.flush()
        # In dry_run mode positions_created stays at 0 (nothing was
        # written). Surface the would-be count so the UI can render
        # "47 positions will be created" accurately.
        reported_positions_created = positions_created if not spec.dry_run else len(positions_preview)
        return schemas.ApplyToBoqResponse(
            dry_run=spec.dry_run,
            boq_id=boq_id,
            positions_created=reported_positions_created,
            positions=positions_preview,
            skipped=skipped,
            grand_total=grand_total,
            currency=currency,
        )

    # ── Auto-estimate: group -> match -> confirm -> apply in one call ──

    _auto_running: set[str] = set()
    _AUTO_MATCH_BATCH = 50

    @classmethod
    def _write_auto_progress(cls, session_id: uuid.UUID, **fields: Any) -> None:
        key = f"{session_id}:auto"
        progress = dict(cls._progress.get(key) or {})
        progress.update(fields)
        progress["updated_at"] = datetime.now(UTC).isoformat()
        cls._progress[key] = progress

    async def get_auto_estimate_progress(self, session_id: uuid.UUID) -> dict[str, Any]:
        """Progress of the auto-estimate job, kept apart from the per-run match
        progress (each match batch marks that one ``done``)."""
        progress = dict(self._progress.get(f"{session_id}:auto") or {})
        if progress.get("status") == "running" and str(session_id) not in self._auto_running:
            # The run ended without writing its outcome (cancelled task): not "estimating" forever.
            progress.update(status="error", stage="error", error="auto_estimate_interrupted")
        return {
            "status": progress.get("status", "idle"),
            "stage": progress.get("stage", "idle"),
            "done": int(progress.get("done") or 0),
            "total": int(progress.get("total") or 0),
            "started_at": progress.get("started_at"),
            "updated_at": progress.get("updated_at"),
            "error": progress.get("error"),
        }

    async def auto_estimate(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        spec: schemas.AutoEstimateRequest,
        user_id: uuid.UUID | None,
    ) -> schemas.AutoEstimateResponse:
        """Group, match, confirm above the threshold and apply, batch by batch.

        Groups below the threshold stay ``suggested`` for review. Each batch is
        committed so a long run never holds one transaction and the progress
        poll sees real counts. One run per session at a time (409 otherwise).
        """
        from fastapi import HTTPException

        sess = await db.get(MatchSession, session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail=translate("errors.session_not_found", locale=get_locale()))
        key = str(session_id)
        if key in self._auto_running:
            raise HTTPException(status_code=409, detail="auto_estimate_running")
        self._auto_running.add(key)
        self._write_auto_progress(
            session_id, status="running", stage="init", done=0, total=0, error=None,
            started_at=datetime.now(UTC).isoformat(),
        )  # fmt: skip
        try:
            result = await self._run_auto_estimate(db, sess, spec, user_id)
        except (Exception, asyncio.CancelledError) as exc:  # a cancelled run must not stay "running"
            self._write_auto_progress(
                session_id, status="error", stage="error", error=(str(exc) or type(exc).__name__)[:300]
            )
            raise
        finally:
            self._auto_running.discard(key)
        self._write_auto_progress(session_id, status="done", stage="done", error=result.error)
        return result

    async def _run_auto_estimate(
        self,
        db: AsyncSession,
        sess: MatchSession,
        spec: schemas.AutoEstimateRequest,
        user_id: uuid.UUID | None,
    ) -> schemas.AutoEstimateResponse:
        session_id = sess.id
        threshold = (
            spec.threshold
            if spec.threshold is not None
            else float(_to_decimal(sess.auto_confirm_threshold, DEFAULT_AUTO_CONFIRM_THRESHOLD))
        )
        # Refuse an ambiguous target bill before minutes of matching.
        await self.apply_to_boq(
            db,
            session_id,
            schemas.ApplyToBoqRequest(
                dry_run=True, target_boq_id=spec.target_boq_id, group_keys=["__auto_estimate_probe__"]
            ),
            user_id,
        )

        count = (
            await db.execute(select(func.count(MatchGroup.id)).where(MatchGroup.session_id == session_id))
        ).scalar_one()
        if count == 0:
            await self.rebuild_groups(db, session_id)
            await db.commit()

        # ── match: snapshot the unmatched keys once, drive by explicit batches
        keys = list(
            (
                await db.execute(
                    select(MatchGroup.group_key)
                    .where(MatchGroup.session_id == session_id, MatchGroup.status == "unmatched")
                    .order_by(MatchGroup.element_count.desc())
                )
            ).scalars()
        )
        error: str | None = None
        self._write_auto_progress(session_id, stage="match", done=0, total=len(keys))
        for i in range(0, len(keys), self._AUTO_MATCH_BATCH):
            batch = keys[i : i + self._AUTO_MATCH_BATCH]
            await self.run_match(
                db,
                session_id,
                schemas.RunMatchRequest(method=spec.method, group_keys=batch, max_groups=200, top_k=spec.top_k),
                user_id=user_id,
            )
            await db.commit()
            run_err = str((self._progress.get(str(session_id)) or {}).get("error") or "")
            if run_err.startswith(("no_catalogue_rows", "catalog_not_vectorized")):
                error = run_err
                break
            self._write_auto_progress(session_id, done=i + len(batch))

        # ── confirm: repeat the capped bulk confirm until nothing is left
        confirmed = 0
        if error is None:
            self._write_auto_progress(session_id, stage="confirm", done=0, total=0)
            while True:
                n = await self.bulk_confirm(db, session_id, schemas.BulkConfirmRequest(threshold=threshold), None)
                await db.commit()
                confirmed += n
                self._write_auto_progress(session_id, done=confirmed)
                if n == 0:
                    break

        # ── apply: each call drains up to the apply cap; skipped groups leave
        # ``confirmed`` (back to review), so the loop always shrinks the set.
        boq_id = spec.target_boq_id
        positions_created = 0
        grand_total = Decimal("0")
        currency: str | None = None
        skipped: list[schemas.ApplySkippedGroup] = []
        if error is None:
            self._write_auto_progress(session_id, stage="apply", done=0, total=confirmed)
            while True:
                out = await self.apply_to_boq(db, session_id, schemas.ApplyToBoqRequest(target_boq_id=boq_id), user_id)
                await db.commit()
                boq_id = out.boq_id or boq_id
                currency = out.currency or currency
                positions_created += out.positions_created
                grand_total += out.grand_total
                skipped.extend(out.skipped)
                self._write_auto_progress(session_id, done=positions_created)
                if out.positions_created == 0 and not out.skipped:
                    break

        # ── summary
        rows = (
            await db.execute(
                select(MatchGroup.status, MatchGroup.element_count, MatchGroup.chosen_candidate_id).where(
                    MatchGroup.session_id == session_id
                )
            )
        ).all()
        total_groups = len(rows)
        elements_total = sum(int(r[1] or 0) for r in rows)
        elements_applied = sum(int(r[1] or 0) for r in rows if r[0] == "applied")
        applied = sum(1 for r in rows if r[0] == "applied")
        matched = sum(1 for r in rows if r[0] != "unmatched")
        review = sum(1 for r in rows if r[0] in ("unmatched", "suggested", "confirmed", "tbd"))
        resource_totals = await self._session_resource_totals(db, session_id, boq_id)
        return schemas.AutoEstimateResponse(
            boq_id=boq_id,
            groups_total=total_groups,
            groups_matched=matched,
            groups_confirmed=confirmed,
            groups_applied=applied,
            groups_needing_review=review,
            positions_created=positions_created,
            coverage_pct=round(100.0 * elements_applied / elements_total, 1) if elements_total else 0.0,
            currency=currency,
            grand_total=grand_total,
            resource_totals=resource_totals,
            skipped=skipped,
            error=error,
        )

    async def _session_resource_totals(
        self, db: AsyncSession, session_id: uuid.UUID, boq_id: uuid.UUID | None
    ) -> dict[str, float]:
        """Money per resource type over the BOQ lines this session wrote."""
        from app.modules.boq.models import Position  # noqa: PLC0415

        if boq_id is None:
            return {}
        totals: dict[str, Decimal] = {}
        positions = (await db.execute(select(Position).where(Position.boq_id == boq_id))).scalars().all()
        for pos in positions:
            meta = pos.metadata_ if isinstance(pos.metadata_, dict) else {}
            if meta.get("match_session_id") != str(session_id):
                continue
            qty = _decimal_or_zero(pos.quantity)
            for r in meta.get("resources") or []:
                if not isinstance(r, dict):
                    continue
                line = _decimal_or_zero(r.get("quantity")) * _decimal_or_zero(r.get("unit_rate")) * qty
                rtype = str(r.get("type") or "other")
                totals[rtype] = totals.get(rtype, Decimal("0")) + line
        return {k: float(v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) for k, v in totals.items()}

    async def no_match(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        spec: schemas.NoMatchRequest,
    ) -> schemas.GroupDetail:
        stmt = select(MatchGroup).where(
            MatchGroup.session_id == session_id,
            MatchGroup.group_key == spec.group_key,
        )
        row = (await db.execute(stmt)).scalar_one_or_none()
        if row is None:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=translate("errors.group_not_found", locale=get_locale()))
        if spec.action == "tbd":
            row.status = "tbd"
            row.notes = "Pending - no good catalogue match"
        elif spec.action == "custom":
            await self._apply_custom_position(db, session_id, row, spec)
        elif spec.action == "rfq":
            await self._raise_rfq_for_group(db, session_id, row, spec)
        await db.flush()
        return await self.get_group_detail(db, session_id, spec.group_key)

    async def _apply_custom_position(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        row: MatchGroup,
        spec: schemas.NoMatchRequest,
    ) -> None:
        """Turn a "no catalogue match" group into a real custom BOQ line.

        This used to be a stub that only parked the group as ``tbd`` with a
        note - the line the estimator typed (description / unit / rate) never
        reached the bill of quantities. Now the custom spec is persisted on
        the group and the group is marked ``confirmed`` with
        ``chosen_method="custom"`` so the standard ``apply_to_boq`` pass picks
        it up and writes a Position priced at the user's rate. ``apply_to_boq``
        reads ``metadata_["custom_position"]`` when there is no
        ``chosen_candidate_id``.

        When ``save_to_my_catalogue`` is set we also persist the line as a
        reusable :class:`CostItem` (``source="custom"``, scoped to the
        project's region) and link the group to it via
        ``chosen_candidate_id`` so future projects in the same region can
        match against it. Catalogue persistence is best-effort: if it fails,
        the project-only custom line still applies and the note says why.
        """
        # Normalise the typed inputs. An empty description is allowed but we
        # fall back to the human group label so the BOQ row is never blank.
        description = (spec.custom_description or "").strip() or (
            _human_group_label(row.group_key, None) or row.group_key
        )
        unit = (spec.custom_unit or row.chosen_unit or "pcs").strip() or "pcs"
        rate = spec.custom_rate if spec.custom_rate is not None else Decimal("0")

        # Persist the custom spec so apply_to_boq can rebuild the line.
        custom_payload = {
            "description": description,
            "unit": unit,
            "rate": str(rate),
        }
        row.chosen_unit = unit
        row.chosen_method = "custom"
        # A custom line is, by definition, the estimator's own decision -
        # full confidence so it isn't filtered out of confident-only views.
        row.confidence = "1.0000"
        row.confirmed_at = datetime.now(UTC)
        row.status = "confirmed"

        saved_to_catalogue = False
        catalogue_code: str | None = None
        if spec.save_to_my_catalogue:
            try:
                cost_item = await self._save_custom_cost_item(
                    db,
                    session_id,
                    description=description,
                    unit=unit,
                    rate=rate,
                )
            except Exception as exc:  # noqa: BLE001 - catalogue write is optional
                logger.warning(
                    "match_elements.custom: catalogue save failed for group %s: %s",
                    row.group_key,
                    exc,
                )
                cost_item = None
            if cost_item is not None:
                saved_to_catalogue = True
                catalogue_code = cost_item.code
                # Link the group to the catalogue row so apply uses the
                # CostItem path (and the group reads as a normal match).
                row.chosen_candidate_id = cost_item.id

        row.metadata_ = {
            **(row.metadata_ or {}),
            "custom_position": custom_payload,
            "custom_saved_to_catalogue": saved_to_catalogue,
        }
        if catalogue_code:
            row.metadata_["custom_catalogue_code"] = catalogue_code

        note = f"Custom: {description} @ {rate} {unit}"
        if saved_to_catalogue:
            note += f" (saved to catalogue as {catalogue_code})"
        row.notes = note

    async def _save_custom_cost_item(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        *,
        description: str,
        unit: str,
        rate: Decimal,
    ):
        """Persist a custom estimator rate as a reusable CostItem.

        The item is region-scoped (the ``oe_costs_item`` unique key is
        ``(code, region)``) and tagged ``source="custom"`` so it shows up in
        the catalogue browser under the user's own rates rather than mixed
        into CWICR. The code is a stable, collision-resistant slug derived
        from the description so re-saving the same line updates the rate
        instead of creating duplicates.
        """
        import hashlib

        from app.modules.costs.models import CostItem  # noqa: PLC0415
        from app.modules.projects.models import Project  # noqa: PLC0415

        sess = await db.get(MatchSession, session_id)
        project = await db.get(Project, sess.project_id) if sess else None
        region = (getattr(project, "region", "") or "").strip() or None

        # Currency: project currency, else region default, else empty (the
        # apply step folds blanks onto the project base currency).
        currency = ""
        if project and getattr(project, "currency", None):
            currency = str(project.currency).upper()
        if not currency and region:
            try:
                from app.modules.costs.router import _REGION_CURRENCY  # noqa: PLC0415

                currency = _REGION_CURRENCY.get(region.upper(), "")
            except Exception:  # noqa: BLE001 - best-effort
                currency = ""

        slug = hashlib.sha1(description.lower().strip().encode("utf-8")).hexdigest()[:10]
        code = f"CUSTOM-{slug}"

        # Upsert by (code, region): re-saving the same description in the
        # same region refreshes the rate rather than violating the unique key.
        from app.core import cost_scope  # noqa: PLC0415

        # The unique key is installation-wide, so look at every row; a code
        # held by a catalogue row is someone's own and is never refreshed here.
        with cost_scope.system_scope():
            existing = (
                await db.execute(select(CostItem).where(CostItem.code == code, CostItem.region == region))
            ).scalar_one_or_none()
        if existing is not None and existing.catalog_id is not None:
            from fastapi import HTTPException  # noqa: PLC0415

            raise HTTPException(status_code=409, detail=f"Cost item with code '{code}' already exists")
        if existing is not None:
            existing.description = description
            existing.unit = unit
            existing.rate = str(rate)
            if currency:
                existing.currency = currency
            existing.is_active = True
            existing.metadata_ = {
                **(existing.metadata_ or {}),
                "custom_source": "match_elements",
                "last_session_id": str(session_id),
            }
            await db.flush()
            return existing

        item = CostItem(
            code=code,
            description=description,
            unit=unit,
            rate=str(rate),
            currency=currency,
            source="custom",
            classification={},
            components=[],
            tags=["custom", "match-elements"],
            region=region,
            is_active=True,
            metadata_={
                "custom_source": "match_elements",
                "last_session_id": str(session_id),
            },
        )
        db.add(item)
        await db.flush()
        return item

    async def _raise_rfq_for_group(
        self,
        db: AsyncSession,
        session_id: uuid.UUID,
        row: MatchGroup,
        spec: schemas.NoMatchRequest,
    ) -> None:
        """Create a draft RFQ for a group the estimator wants to tender.

        Wires the ``no_match`` "rfq" action into the ``rfq_bidding``
        module: a draft :class:`RFQ` is created for the session's
        project, scoped to this group's work, with the picked suppliers
        as ``issued_to_contacts``. The group is flagged ``tbd`` (its rate
        comes from the awarded bid later, not from CWICR) and the real
        RFQ number is written into ``notes`` plus the rfq id into
        ``metadata_`` so the UI can deep-link to it.

        The whole thing is best-effort: if the ``rfq_bidding`` module is
        unavailable or RFQ creation fails, the group is still flagged
        ``tbd`` and ``notes`` states honestly that no RFQ was created and
        why - never a misleading "integration pending" placeholder.
        """
        from app.modules.projects.models import Project  # noqa: PLC0415

        sess = await db.get(MatchSession, session_id)
        project = await db.get(Project, sess.project_id) if sess else None

        # Currency for the RFQ - project currency, else region default,
        # else a safe ISO fallback (the RFQ schema validates the shape).
        currency = ""
        if project and getattr(project, "currency", None):
            currency = str(project.currency).upper()
        if not currency and project is not None:
            try:
                from app.modules.costs.router import _REGION_CURRENCY  # noqa: PLC0415

                region = (getattr(project, "region", "") or "").strip().upper()
                currency = _REGION_CURRENCY.get(region, "")
            except Exception:  # noqa: BLE001 - best-effort
                currency = ""
        if len(currency) != 3:
            currency = "USD"

        label = _human_group_label(row.group_key, None) or row.group_key
        suppliers = [str(s) for s in (spec.rfq_supplier_ids or [])]

        from fastapi import HTTPException  # noqa: PLC0415

        try:
            from app.modules.rfq_bidding.schemas import RFQCreate  # noqa: PLC0415
            from app.modules.rfq_bidding.service import RFQService  # noqa: PLC0415

            rfq_service = RFQService(db)
            rfq = await rfq_service.create_rfq(
                RFQCreate(
                    project_id=sess.project_id,
                    title=f"RFQ - {label}"[:500],
                    description=(
                        f"Auto-created from Match Elements (session {str(session_id)[:8]}). "
                        f"No catalogue rate matched this group; tendering to suppliers."
                    ),
                    scope_of_work=label,
                    currency_code=currency,
                    status="draft",
                    issued_to_contacts=suppliers,
                    metadata={
                        "match_session_id": str(session_id),
                        "match_group_key": row.group_key,
                    },
                ),
                user_id=str(row.confirmed_by) if row.confirmed_by else None,
            )
        except HTTPException:  # a refused supplier is the caller's to correct, not a missing module
            raise
        except Exception as exc:  # noqa: BLE001 - RFQ module is optional
            logger.warning(
                "match_elements.no_match: RFQ creation failed for group %s: %s",
                row.group_key,
                exc,
            )
            row.status = "tbd"
            row.notes = "Flagged for RFQ - RFQ could not be created automatically (procurement module unavailable)."
            return

        row.status = "tbd"
        supplier_note = f" to {len(suppliers)} supplier(s)" if suppliers else ""
        row.notes = f"Tendered via RFQ {rfq.rfq_number}{supplier_note}."
        row.metadata_ = {
            **(row.metadata_ or {}),
            "rfq_id": str(rfq.id),
            "rfq_number": rfq.rfq_number,
        }


_service_singleton: MatchElementsService | None = None


def get_service() -> MatchElementsService:
    global _service_singleton
    if _service_singleton is None:
        _service_singleton = MatchElementsService()
    return _service_singleton
