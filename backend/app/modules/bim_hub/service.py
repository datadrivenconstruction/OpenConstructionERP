# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""BIM Hub service​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠ - business logic for BIM data management.

Stateless service layer. Handles:
- BIM model CRUD
- Element bulk import (for CAD pipeline results)
- BOQ link management
- Quantity map rules application
- Model diff calculation (compare elements by stable_id + geometry_hash)
"""

import asyncio
import json
import logging
import re
import shutil
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import IO, Any, NamedTuple

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload, selectinload

from app.core.boq_target import BOQTargetRefused, require_project_boq
from app.core.events import event_bus
from app.core.i18n import get_locale
from app.core.validation.messages import translate
from app.modules.bim_hub import file_storage as bim_file_storage
from app.modules.bim_hub.dataframe_store import sidecar_state
from app.modules.bim_hub.glb_cache import convert_dae_once
from app.modules.bim_hub.link_quantity import link_quantity
from app.modules.bim_hub.models import (
    BIMElement,
    BIMElementGroup,
    BIMFederation,
    BIMFederationModel,
    BIMModel,
    BIMModelDiff,
    BIMQuantityMap,
    BOQElementLink,
)
from app.modules.bim_hub.repository import (
    BIMElementRepository,
    BIMFederationRepository,
    BIMModelDiffRepository,
    BIMModelRepository,
    BIMQuantityMapRepository,
    BOQElementLinkRepository,
)
from app.modules.bim_hub.rule_operators import condition_matches, condition_of
from app.modules.bim_hub.rule_properties import (
    fill_missing_properties,
    missing_keys,
    rule_property_keys,
    with_properties,
)
from app.modules.bim_hub.schemas import (
    BIMElementCreate,
    BIMElementGroupCreate,
    BIMElementGroupResponse,
    BIMElementGroupUpdate,
    BIMModelCreate,
    BIMModelSchemaResponse,
    BIMModelUpdate,
    BIMQuantityMapCreate,
    BIMQuantityMapUpdate,
    BOQElementLinkCreate,
    FederationCreate,
    FederationDiffResponse,
    FederationFullResponse,
    FederationHealthResponse,
    FederationMemberHealth,
    FederationModelAdd,
    FederationModelResponse,
    FederationResponse,
    FederationSnapshot,
    FederationSnapshotMember,
    FederationSnapshotMemberDelta,
    FederationTypeTreeClass,
    FederationTypeTreeMember,
    FederationTypeTreeResponse,
    FederationUpdate,
    QuantityMapApplyRequest,
    QuantityMapApplyResult,
    QuantityRulePreviewMatch,
    QuantityRulePreviewRequest,
    QuantityRulePreviewResult,
    QuantityRulePreviewSkip,
    RequirementBrief,
)
from app.modules.bim_hub.smart_views import SmartViewRuleError, _resolve_field, validate_rule_tree
from app.modules.bim_hub.smart_views import evaluate as evaluate_rule_tree
from app.modules.boq.models import BOQ, Position

logger = logging.getLogger(__name__)

# How many matched and skipped elements "Test this rule" sends back. The counts
# and the total always cover every element; only the listed rows are capped.
PREVIEW_SAMPLE_LIMIT = 200


class _RuleOutcome(NamedTuple):
    """A rule's quantity for one matched element, or the reason it has none."""

    raw: Decimal | None = None
    adjusted: Decimal | None = None
    skip_reason: str | None = None
    detail: str | None = None


def _pct(part: int, whole: int) -> float:
    """Share of ``part`` in ``whole`` as a percentage with one decimal; an empty whole counts as complete."""
    return round(100.0 * part / whole, 1) if whole else 100.0


@lru_cache(maxsize=1024)
def _glob_regex(pattern: str) -> re.Pattern[str]:
    parts = (".*" if ch == "*" else "." if ch == "?" else re.escape(ch) for ch in pattern.lower())
    return re.compile("".join(parts), re.DOTALL)


# Import states after which a model has its elements; the same set the BOQ
# change review takes a version as usable at.
USABLE_MODEL_STATUSES = frozenset({"ready", "complete", "completed", "done", "active"})


def next_model_version(version: str | None) -> str:
    """The version label of the upload that follows *version*.

    A trailing number counts up ("1" -> "2", "v3" -> "v4"); a label without
    one starts the numbering at 2.
    """
    text = (version or "").strip()
    match = re.search(r"(\d+)$", text)
    if match is None:
        return "2"
    return (text[: match.start()] + str(int(match.group(1)) + 1))[-20:]


def rule_element_group_id(rule: Any) -> uuid.UUID | None:
    """The saved element group or Smart View a quantity rule takes its elements from.

    A saved rule keeps it in ``metadata.element_group_id`` (no column, no
    migration); an unsaved draft in the editor sends ``element_group_id``.
    ``None`` when the rule selects by its filters alone.
    """
    raw = getattr(rule, "element_group_id", None)
    if raw is None:
        meta = getattr(rule, "metadata_", None)
        raw = meta.get("element_group_id") if isinstance(meta, dict) else None
    if raw is None or raw == "":
        return None
    try:
        return raw if isinstance(raw, uuid.UUID) else uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


def _glob_match(text: str, pattern: str) -> bool:
    """Case-insensitive match where only ``*`` and ``?`` are wildcards.

    The rules editor offers just these two, and the sandbox
    (``ruleSandbox.ts`` ``wildcardToRegExp``) reads brackets literally. So did
    nothing here: ``fnmatch`` took ``[30 cm]`` in a value picked from the model
    ("Muro [30 cm]") as a character class, and the value stopped matching
    itself. ``*`` runs across line breaks, so "riga*" finds a multi-line comment.
    Surrounding whitespace is ignored on both sides, as property search does,
    so a value exported with a trailing space still matches what was picked.
    """
    return _glob_regex(pattern.strip()).fullmatch(text.strip().lower()) is not None


# Free disk required before baking a tileset, as a multiple of the source GLB.
# Tiles come out around 1.07x the monolith, so this is mostly headroom: a bake
# must not be the write that fills the volume, and the instance still needs room
# to work afterwards. Deliberately generous - declining costs a slower load,
# while running the disk to zero costs the whole instance.
_TILESET_DISK_SAFETY_FACTOR = 4
_logger_events = logging.getLogger(__name__ + ".events")


async def _safe_publish(
    name: str,
    data: dict[str, Any],
    source_module: str = "oe_bim_hub",
) -> None:
    """Publish event safely - ignores MissingGreenlet errors with SQLite async."""
    try:
        event_bus.publish_detached(name, data, source_module=source_module)
    except Exception:
        _logger_events.debug("Event publish skipped (SQLite async): %s", name)


def _humanise_ifc_class(ifc_class: str) -> str:
    """Best-effort human label for an IfcClass string.

    ``"IfcWall"`` → ``"Wall"``, ``"IfcDuctSegment"`` → ``"Duct Segment"``.
    Anything that does not look like an IfcXxx class name is returned
    verbatim. The display_name is intentionally NOT i18n'd here: the
    federation type tree is a developer-facing surface that maps a
    canonical IFC class to a fallback label; the FE is free to translate
    by class id (``ifc_class``) later without re-fetching.
    """
    if not ifc_class:
        return "Unclassified"
    raw = ifc_class[3:] if ifc_class.startswith("Ifc") else ifc_class
    if not raw:
        return ifc_class
    # Insert space before each interior capital: "DuctSegment" → "Duct Segment".
    out_chars: list[str] = []
    for idx, ch in enumerate(raw):
        if idx > 0 and ch.isupper() and not raw[idx - 1].isupper():
            out_chars.append(" ")
        out_chars.append(ch)
    return "".join(out_chars)


# ── Federation health helpers (v7.x) ────────────────────────────────────────
#
# Pure, side-effect-free classification so the logic is unit-testable
# without a DB. ``BIMModel`` rows are passed in already-resolved.

# A ready, non-empty member is "stale" when its last update lags the
# freshest member of the federation by more than this many days. Tuned to
# a fortnight: a coordination set that re-uploads one discipline but not
# the others within two weeks is the classic stale-member scenario.
FEDERATION_STALENESS_THRESHOLD_DAYS = 14

# Statuses we treat as a successful conversion. Anything else that is not
# an explicit failure is treated as still-processing.
_READY_MODEL_STATUSES = frozenset({"ready", "complete", "completed", "done"})
_FAILED_MODEL_STATUSES = frozenset({"failed", "error", "errored"})


def _classify_federation_member(
    *,
    member_id: uuid.UUID,
    bim_model_id: uuid.UUID,
    discipline: str,
    model: BIMModel | None,
    newest_update: datetime | None,
) -> FederationMemberHealth:
    """Classify a single federation member into a health state.

    Pure function - takes the already-resolved ``BIMModel`` (or ``None``
    when the link dangles) and the federation's freshest update time, and
    returns the member's health report. The ordering of checks is the
    severity ladder: missing > failed > processing > empty > stale > ready.
    """
    if model is None:
        return FederationMemberHealth(
            member_id=member_id,
            bim_model_id=bim_model_id,
            model_name=f"model-{str(bim_model_id)[:8]}",
            discipline=discipline,
            state="missing",
            model_status=None,
            element_count=0,
            last_updated=None,
            staleness_days=None,
            warnings=["model_deleted"],
        )

    status_norm = (model.status or "").strip().lower()
    last_updated = model.updated_at
    staleness_days: int | None = None
    if last_updated is not None and newest_update is not None:
        staleness_days = max(0, (newest_update - last_updated).days)

    if status_norm in _FAILED_MODEL_STATUSES:
        return FederationMemberHealth(
            member_id=member_id,
            bim_model_id=bim_model_id,
            model_name=model.name,
            discipline=discipline,
            state="failed",
            model_status=model.status,
            element_count=model.element_count,
            last_updated=last_updated,
            staleness_days=staleness_days,
            warnings=["conversion_failed"],
        )

    if status_norm not in _READY_MODEL_STATUSES:
        return FederationMemberHealth(
            member_id=member_id,
            bim_model_id=bim_model_id,
            model_name=model.name,
            discipline=discipline,
            state="processing",
            model_status=model.status,
            element_count=model.element_count,
            last_updated=last_updated,
            staleness_days=staleness_days,
            warnings=["still_processing"],
        )

    if model.element_count <= 0:
        return FederationMemberHealth(
            member_id=member_id,
            bim_model_id=bim_model_id,
            model_name=model.name,
            discipline=discipline,
            state="empty",
            model_status=model.status,
            element_count=0,
            last_updated=last_updated,
            staleness_days=staleness_days,
            warnings=["no_elements"],
        )

    if staleness_days is not None and staleness_days > FEDERATION_STALENESS_THRESHOLD_DAYS:
        return FederationMemberHealth(
            member_id=member_id,
            bim_model_id=bim_model_id,
            model_name=model.name,
            discipline=discipline,
            state="stale",
            model_status=model.status,
            element_count=model.element_count,
            last_updated=last_updated,
            staleness_days=staleness_days,
            warnings=["stale_relative_to_set"],
        )

    return FederationMemberHealth(
        member_id=member_id,
        bim_model_id=bim_model_id,
        model_name=model.name,
        discipline=discipline,
        state="ready",
        model_status=model.status,
        element_count=model.element_count,
        last_updated=last_updated,
        staleness_days=staleness_days,
        warnings=[],
    )


# Severity ladder for the federation's headline state - the worst member
# wins. Index 0 is best.
_HEALTH_SEVERITY_ORDER: list[str] = [
    "ready",
    "stale",
    "empty",
    "processing",
    "failed",
    "missing",
]


def _aggregate_federation_health(
    federation_id: uuid.UUID,
    members: list[FederationMemberHealth],
    spread_days: int | None,
) -> FederationHealthResponse:
    """Roll member reports up into a federation-level health summary.

    Pure function so the aggregation (counts, score, worst-state) is
    testable without touching the DB.
    """
    counts: dict[str, int] = dict.fromkeys(_HEALTH_SEVERITY_ORDER, 0)
    for m in members:
        counts[m.state] = counts.get(m.state, 0) + 1
    total = len(members)
    ready = counts.get("ready", 0)
    score = round(ready / total, 2) if total else 0.0
    # Worst (= highest-severity) state present is the headline; an empty
    # member set has no worst state, so it reports ``no_members``.
    overall: str = "no_members" if total == 0 else "ready"
    for state in reversed(_HEALTH_SEVERITY_ORDER):
        if counts.get(state, 0) > 0:
            overall = state
            break
    return FederationHealthResponse(
        federation_id=federation_id,
        member_count=total,
        ready_count=ready,
        processing_count=counts.get("processing", 0),
        failed_count=counts.get("failed", 0),
        stale_count=counts.get("stale", 0),
        missing_count=counts.get("missing", 0),
        empty_count=counts.get("empty", 0),
        total_elements=sum(m.element_count for m in members),
        overall_state=overall,  # type: ignore[arg-type]
        score=score,
        spread_days=spread_days,
        members=members,
    )


def diff_federation_snapshots(
    federation_id: uuid.UUID,
    old: FederationSnapshot,
    new: FederationSnapshot,
) -> FederationDiffResponse:
    """Pure three-way diff between two federation snapshots.

    Bucketing is by ``bim_model_id``:

    * present only in ``new`` -> ``added``
    * present only in ``old`` -> ``removed``
    * present in both, element_count differs -> ``changed``
    * present in both, element_count identical -> ``unchanged``

    Side-effect free and DB-free so it can be unit-tested directly.
    """
    old_by_id = {m.bim_model_id: m for m in old.members}
    new_by_id = {m.bim_model_id: m for m in new.members}

    added = [m for mid, m in new_by_id.items() if mid not in old_by_id]
    removed = [m for mid, m in old_by_id.items() if mid not in new_by_id]

    changed: list[FederationSnapshotMemberDelta] = []
    unchanged: list[FederationSnapshotMember] = []
    for mid, new_m in new_by_id.items():
        old_m = old_by_id.get(mid)
        if old_m is None:
            continue
        if new_m.element_count != old_m.element_count:
            changed.append(
                FederationSnapshotMemberDelta(
                    bim_model_id=mid,
                    model_name=new_m.model_name,
                    discipline=new_m.discipline,
                    element_count_delta=new_m.element_count - old_m.element_count,
                    old_element_count=old_m.element_count,
                    new_element_count=new_m.element_count,
                )
            )
        else:
            unchanged.append(new_m)

    # Stable ordering for deterministic UI + snapshot tests.
    added.sort(key=lambda m: (m.discipline, m.model_name))
    removed.sort(key=lambda m: (m.discipline, m.model_name))
    changed.sort(key=lambda d: (-abs(d.element_count_delta), d.model_name))
    unchanged.sort(key=lambda m: (m.discipline, m.model_name))

    total_drift = new.total_elements - old.total_elements

    return FederationDiffResponse(
        federation_id=federation_id,
        old_captured_at=old.captured_at,
        new_captured_at=new.captured_at,
        added=added,
        removed=removed,
        changed=changed,
        unchanged=unchanged,
        total_element_drift=total_drift,
    )


def _safe_float(value: Any) -> float | None:
    """Coerce a Position string/Decimal/None money or quantity to float.

    Position.quantity / unit_rate / total are stored as strings to avoid
    SQLite REAL precision loss. Aggregation endpoints surface them as JSON
    floats for the viewer - ``None`` stays ``None``, empty stays ``None``.
    """
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError, InvalidOperation):
        return None


# ── Canonical unit normalisation (E-XMOD-020) ───────────────────────────────
#
# The BIM→BOQ picker and CAD QTO importer historically wrote the
# superscript Unicode units ``m²`` / ``m³`` straight onto the new
# ``Position.unit``. Downstream validation rules (RateVsBenchmark,
# MeasurementConsistency, CPWD, Sekisan, …) key their allow-lists on the
# ASCII tokens ``m2`` / ``m3`` ONLY, so a BIM-sourced volume position
# silently escaped the unrealistic-rate / consistency guards. We fix this
# authoritatively at the *write boundary* of this module: every
# ``Position.unit`` this service persists is normalised to a single
# canonical ASCII token. (The validation rule file is owned by another
# pass and must NOT be edited - normalising here makes both sides agree.)
_SUPERSCRIPT_UNIT_MAP = {
    "²": "2",  # SUPERSCRIPT TWO  (m²)
    "³": "3",  # SUPERSCRIPT THREE (m³)
}


def normalize_unit_token(raw: Any) -> str:
    """Fold a unit string to its canonical ASCII form.

    ``m³`` → ``m3``, ``m²`` → ``m2``, ``M3`` → ``m3``. Whitespace is
    trimmed and the token is lower-cased so ``"M2"``/``"m²"``/``" m2 "``
    all collapse to ``"m2"``. Empty / ``None`` → ``""`` (caller decides
    the fallback - we never invent a unit here). Unknown units pass
    through lower-cased and superscript-folded; rejecting a real-world
    unit would be worse UX than letting the estimator edit post-import.
    """
    if raw is None:
        return ""
    text = str(raw).strip()
    if not text:
        return ""
    for sup, ascii_digit in _SUPERSCRIPT_UNIT_MAP.items():
        text = text.replace(sup, ascii_digit)
    text = text.lower()
    # BUG-D-TKC-NEW-02 - German / European BOQ conventions abbreviate
    # count units WITH a trailing period: "Stk.", "St.", "Stck.", "Pos.".
    # Folding the trailing period(s)/whitespace here (the single unit
    # write/compare boundary) makes "Stk." collapse to "stk" so it hits
    # the same _COUNT_UNITS branch as "Stk" / "Stück" instead of falling
    # through to the "unknown unit → untouched" branch. No real unit
    # token legitimately ends in '.', so this is safe for geometric
    # units (m2/m3/lfm) too.
    text = text.rstrip(". \t")
    return text


# Units that denote a *count of discrete items* (not a geometric
# dimension). Linking BIM geometry to a count position must NOT
# overwrite the estimator's hand-entered piece count with a volume /
# area / weight - see E-XMOD-003.
_COUNT_UNITS: frozenset[str] = frozenset(
    {
        "pcs",
        "pc",
        "nr",
        "no",
        "nos",
        "ea",
        "each",
        "unit",
        "units",
        "item",
        "items",
        # German / DIN / GAEB count units. ``normalize_unit_token`` now
        # strips a trailing period so "Stk." → "stk"; the dotted spellings
        # are kept here too as belt-and-braces (D-TKC-NEW-02).
        "st",
        "st.",
        "stk",
        "stk.",
        "stck",
        "stck.",
        "stück",
        "stück.",
        "stueck",
        "stueck.",
        "u",
        "lsum",
        "ls",
        "psch",
        "pausch",
        "pa",
        "ens",
        "set",
        "sets",
        "kpl",
        # Chinese count units, for the same reason as the German ones above.
        # A GB/T 50500 bill counts discrete things in words, and the two
        # seeded Chinese demo projects already carry 64 rows priced this way,
        # 30 of them 项. Without them a Chinese count row
        # linked to BIM geometry fell through to the "unknown unit" branch and
        # had its hand-entered piece count overwritten by an area or a volume,
        # which is exactly what E-XMOD-003 forbids. Glosses: 项 a lump-sum
        # work item, 台 a machine or equipment set, 套 a set or system, 樘 a
        # door or window leaf, 个 a generic piece, 块 a slab or panel, 根 a
        # long single piece such as a pile or a bar, 组 a group, 座 a
        # standing structure such as a tank or a substation, 只 a piece for
        # fittings, 片 a sheet.
        "项",
        "台",
        "套",
        "樘",
        "个",
        "块",
        "根",
        "组",
        "座",
        "只",
        "片",
        # 件 is the platform's own Chinese for "pcs" - the zh locale renders the
        # canonical pcs that way, and the cost matcher folds 件 to pcs - but it
        # was missing here, so a 件 row took the unknown-unit branch while the
        # 个 row beside it took the count branch. 棵, one planted tree in
        # landscape works, joins it on the same 1:1 footing.
        #
        # Deliberately NOT in this set: 副, a pair or matched set of hardware,
        # and 处, one location where a detail recurs. Both are real bill units,
        # but the branch below rewrites the quantity to the number of linked
        # elements, and neither counts one-to-one with an element: three
        # waterproofing 处 can link fifteen elements, and five 副 of leaves link
        # ten. Membership would overwrite a correct hand-entered figure, which
        # is the corruption E-XMOD-003 exists to prevent arriving by a different
        # door. Both stay in the cost matcher's alias table, where folding to
        # pcs only picks a dimension family and converts no quantity.
        "件",
        "棵",
    }
)


# Sentinel key used by ``list_elements_with_links`` to signal that a
# BIM-model validation report exists. Routers can detect "report ran but
# element passed" vs "no report at all" by checking this key's presence.
_VALIDATION_REPORT_SENTINEL: uuid.UUID = uuid.UUID(int=0)


def _fold_progress_onto_elements(
    elements: list[BIMElement],
    latest_pct_by_position: dict[uuid.UUID, float],
) -> dict[uuid.UUID, float]:
    """Fold per-position progress percentages onto their linked elements.

    For each element we look at every linked BOQ position
    (``element.boq_links``), pick the MAX of the latest percentages we
    know about, and key it by the element id. Elements with no linked
    position - or whose positions all lack a recorded percentage - are
    omitted entirely so the caller can treat "absent" as "no data"
    (neutral grey in the BIM "By progress" overlay).

    Pure / deterministic: no DB access, no I/O. The ``boq_links`` must
    already be loaded on each element (the listing query eager-loads
    them via ``selectinload``).
    """
    out: dict[uuid.UUID, float] = {}
    if not latest_pct_by_position:
        return out
    for elem in elements:
        best: float | None = None
        for lnk in elem.boq_links or []:
            pct = latest_pct_by_position.get(lnk.boq_position_id)
            if pct is None:
                continue
            if best is None or pct > best:
                best = pct
        if best is not None:
            out[elem.id] = best
    return out


def _fold_progress_date_onto_elements(
    elements: list[BIMElement],
    latest_pct_by_position: dict[uuid.UUID, float],
    date_by_position: dict[uuid.UUID, str | None],
) -> dict[uuid.UUID, str]:
    """Fold the recorded-date of each element's *headline* progress entry.

    Mirrors :func:`_fold_progress_onto_elements`: for each element we pick
    the linked BOQ position with the MAX latest percentage (the headline the
    overlay colours by) and emit that position's recorded date keyed by the
    element id. Elements with no linked progress - or whose winning position
    has no recorded date - are omitted, so the caller treats "absent" as
    "no date to show".

    Pure / deterministic: no DB access, no I/O. ``date_by_position`` values
    are already ISO-8601 strings (or ``None``); the winning position is
    decided by its pct so the date shown always belongs to the same entry
    as the displayed percentage.
    """
    out: dict[uuid.UUID, str] = {}
    if not latest_pct_by_position:
        return out
    for elem in elements:
        best_pct: float | None = None
        best_date: str | None = None
        for lnk in elem.boq_links or []:
            pct = latest_pct_by_position.get(lnk.boq_position_id)
            if pct is None:
                continue
            if best_pct is None or pct > best_pct:
                best_pct = pct
                best_date = date_by_position.get(lnk.boq_position_id)
        if best_pct is not None and best_date:
            out[elem.id] = best_date
    return out


#: Activities named individually in a model's ``link_relink`` metadata.
LOST_ACTIVITY_CAP = 200


async def _strip_orphaned_bim_links(
    session: AsyncSession,
    deleted_element_ids: list[str],
    project_id: uuid.UUID | None,
    remap: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Strip ``deleted_element_ids`` from every JSON-array link site.

    When ``remap`` (old element id -> new element id) is given, a deleted id
    that has a replacement is swapped in place instead of dropped. The result
    counts the distinct referenced ids that were ``rematched`` vs ``lost``;
    ``lost_activity_ids`` lists (capped at ``LOST_ACTIVITY_CAP``) the activities that lost a link.

    Three cross-module link types denormalise BIM element ids into JSON
    array columns instead of FK tables (Task.bim_element_ids,
    Activity.bim_element_ids, Requirement.metadata_["bim_element_ids"]).
    The FK-based link types (BOQElementLink, DocumentBIMLink) clean
    themselves up via ``ondelete='CASCADE'``; the JSON ones do not, so
    deleted element ids would otherwise leak forever and confuse the
    BIM viewer's "linked tasks/activities/requirements" panel as well
    as any reverse-query helper.

    Runs INLINE on the caller's session - must NOT open a new session.
    The previous implementation lived in an event subscriber that
    opened ``async_session_factory()``, but under SQLite write-lock
    contention (the upstream service is mid-transaction) the new
    session deadlocked.  Sharing the active session means the cleanup
    runs inside the same transaction so a failure rolls back atomically
    with the upstream delete, and there is no lock contention.

    The actual filter happens in Python because neither SQLite nor
    PostgreSQL share a portable JSON-array-contains/remove operator
    we can use for cross-dialect bulk updates.  ``project_id`` scopes
    the candidate set so the scan stays bounded.
    """
    stats: dict[str, Any] = {"rematched": 0, "lost": 0, "lost_activity_ids": [], "lost_activity_count": 0}
    if not deleted_element_ids:
        return stats

    targets: set[str] = {str(eid) for eid in deleted_element_ids if eid}
    if not targets:
        return stats
    remap = remap or {}
    seen_rematched: set[str] = set()
    seen_lost: set[str] = set()

    def _rewrite(ids: list) -> list:
        out: list = []
        for x in ids:
            key = str(x)
            if key not in targets:
                out.append(x)
            elif key in remap:
                seen_rematched.add(key)
                if remap[key] not in out:
                    out.append(remap[key])
            else:
                seen_lost.add(key)
        return out

    # Defer imports so this helper can be loaded by the bim_hub module
    # without dragging tasks/schedule/requirements into the import graph
    # at module level (the loader auto-imports modules in dependency order
    # and bim_hub's manifest doesn't list these as hard dependencies).
    from app.modules.requirements.models import Requirement, RequirementSet
    from app.modules.schedule.models import Activity, Schedule
    from app.modules.tasks.models import Task

    # ── Tasks ──────────────────────────────────────────────────────────
    try:
        task_stmt = select(Task)
        if project_id is not None:
            task_stmt = task_stmt.where(Task.project_id == project_id)
        task_rows = (await session.execute(task_stmt)).scalars().all()
        cleaned_tasks = 0
        for task in task_rows:
            ids = task.bim_element_ids or []
            if not isinstance(ids, list):
                continue
            kept = _rewrite(ids)
            if kept != list(ids):
                task.bim_element_ids = kept
                cleaned_tasks += 1
        if cleaned_tasks:
            logger.info(
                "Orphan cleanup: stripped %d element id(s) from %d task(s)",
                len(targets),
                cleaned_tasks,
            )
    except Exception:  # noqa: BLE001 - best-effort, never break upstream
        logger.warning(
            "Orphan cleanup failed for tasks (project=%s)",
            project_id,
            exc_info=True,
        )

    # ── Activities ─────────────────────────────────────────────────────
    try:
        act_stmt = select(Activity).where(Activity.bim_element_ids.isnot(None))
        if project_id is not None:
            act_stmt = act_stmt.join(Schedule, Activity.schedule_id == Schedule.id).where(
                Schedule.project_id == project_id
            )
        act_rows = (await session.execute(act_stmt)).scalars().all()
        cleaned_activities = 0
        lost_activities: list[str] = []
        for activity in act_rows:
            ids = activity.bim_element_ids
            if not isinstance(ids, list):
                continue
            kept = _rewrite(ids)
            if kept != list(ids):
                activity.bim_element_ids = kept
                cleaned_activities += 1
                if any(str(x) in targets and str(x) not in remap for x in ids):
                    lost_activities.append(str(activity.id))
        stats["lost_activity_count"] = len(lost_activities)
        stats["lost_activity_ids"] = lost_activities[:LOST_ACTIVITY_CAP]
        if cleaned_activities:
            logger.info(
                "Orphan cleanup: stripped %d element id(s) from %d activity(s)",
                len(targets),
                cleaned_activities,
            )
    except Exception:  # noqa: BLE001
        logger.warning(
            "Orphan cleanup failed for activities (project=%s)",
            project_id,
            exc_info=True,
        )

    # ── Requirements ───────────────────────────────────────────────────
    try:
        req_stmt = select(Requirement)
        if project_id is not None:
            req_stmt = req_stmt.join(RequirementSet, Requirement.requirement_set_id == RequirementSet.id).where(
                RequirementSet.project_id == project_id
            )
        req_rows = (await session.execute(req_stmt)).scalars().all()
        cleaned_reqs = 0
        for req in req_rows:
            meta = dict(req.metadata_ or {})
            ids = meta.get("bim_element_ids")
            if not isinstance(ids, list):
                continue
            kept = _rewrite(ids)
            if kept != list(ids):
                meta["bim_element_ids"] = kept
                req.metadata_ = meta
                cleaned_reqs += 1
        if cleaned_reqs:
            logger.info(
                "Orphan cleanup: stripped %d element id(s) from %d requirement(s)",
                len(targets),
                cleaned_reqs,
            )
    except Exception:  # noqa: BLE001
        logger.warning(
            "Orphan cleanup failed for requirements (project=%s)",
            project_id,
            exc_info=True,
        )

    await session.flush()
    stats["rematched"] = len(seen_rematched)
    stats["lost"] = len(seen_lost)
    return stats


async def rematch_links_between_models(
    session: AsyncSession, old_model_id: uuid.UUID, new_model_id: uuid.UUID, project_id: uuid.UUID | None
) -> dict[str, Any]:
    """Move 4D/task/requirement links from one model version to the next by element identity.

    Identity is ``element_key`` for a design revision, else the stable id / IFC GlobalId.
    """
    from app.modules.schedule.element_identity import identity_key, identity_map

    new = await identity_map(session, new_model_id)
    old = (
        await session.execute(
            select(BIMElement.id, BIMElement.stable_id, BIMElement.properties).where(
                BIMElement.model_id == old_model_id
            )
        )
    ).all()
    remap = {str(i): new[k] for i, sid, props in old if (k := identity_key(sid, props)) in new}
    stats = await _strip_orphaned_bim_links(session, [str(i) for i, _, _ in old], project_id, remap=remap)
    if stats["rematched"] or stats["lost"]:
        model = await session.get(BIMModel, new_model_id)
        if model is not None:
            model.metadata_ = {**(model.metadata_ or {}), "link_relink": dict(stats)}
            await session.flush()
    return stats


# On-disk directory for BIM geometry files (original.{ext}, geometry.dae,
# dataframe.xlsx, …). The ACTIVE blob root follows the unified resolver
# (:func:`app.core.storage.resolve_data_dir`, which honours OE_DATA_DIR /
# DATA_DIR / OE_CLI_DATA_DIR before the package-relative default) so this can
# never disagree with where the storage backend actually writes. Computed at
# call time, not import time, so a destructive cleanup always reflects the
# live environment.
def _bim_data_dir() -> Path:
    from app.core.storage import resolve_data_dir

    return resolve_data_dir() / "bim"


#: Rows one XLSX element export may hold: the workbook is built in memory (3 GB server budget).
XLSX_EXPORT_MAX_ROWS = 50_000


def _element_matches_filters(element: Any, filters: dict) -> bool:
    """Return True if ``element`` passes every set filter. Each filter value
    may be a single string or a list; an empty / missing filter is ignored.
    Used by the BOQ export to mirror the viewer's storey / type / discipline
    filtering server-side."""
    for field in ("storey", "element_type", "discipline"):
        want = filters.get(field)
        if not want:
            continue
        value = getattr(element, field, None)
        if isinstance(want, (list, tuple, set)):
            if value not in want:
                return False
        elif value != want:
            return False
    return True


#: Quantity-rule sources to the keys the converter paths store the same quantity under.
_QUANTITY_SOURCE_ALIASES: dict[str, tuple[str, ...]] = {
    "area_m2": ("Area", "area", "Net Area", "Gross Area"),
    "volume_m3": ("Volume", "volume", "Net Volume", "Gross Volume"),
    "length_m": ("Length", "length"),
    "weight_kg": ("Weight", "weight"),
}


class BIMHubService:
    """Business logic for BIM Hub operations."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.model_repo = BIMModelRepository(session)
        self.element_repo = BIMElementRepository(session)
        self.link_repo = BOQElementLinkRepository(session)
        self.qmap_repo = BIMQuantityMapRepository(session)
        self.diff_repo = BIMModelDiffRepository(session)

    # ── BIM Model CRUD ───────────────────────────────────────────────────────

    async def create_model(
        self,
        data: BIMModelCreate,
        user_id: str | None = None,
    ) -> BIMModel:
        """Create a new BIM model record."""
        from app.modules.bim_hub.quantity_previews import RECEIPTS_KEY

        model = BIMModel(
            project_id=data.project_id,
            name=data.name,
            discipline=data.discipline,
            model_format=data.model_format,
            version=data.version,
            import_date=data.import_date,
            status=data.status,
            bounding_box=data.bounding_box,
            original_file_id=data.original_file_id,
            parent_model_id=data.parent_model_id,
            created_by=user_id,
            metadata_={key: value for key, value in data.metadata.items() if key != RECEIPTS_KEY},
        )
        model = await self.model_repo.create(model)
        logger.info("BIM model created: %s (project=%s)", data.name, data.project_id)
        return model

    async def version_parent(self, project_id: uuid.UUID, parent_model_id: uuid.UUID) -> BIMModel:
        """The model an upload declares itself a new version of, checked.

        The parent must be a model of the same project whose import finished,
        and must not already have a finished newer version: a second child
        would fork the chain, and the change review follows only the newest
        child. A newer version that failed or is still converting does not
        count, so an upload can be retried. Each refusal is a 422 with a
        translated message.
        """
        parent = await self.session.get(BIMModel, parent_model_id)
        if parent is None or parent.project_id != project_id:
            raise self._version_refusal("bim_versions.parent_not_found")
        if (parent.status or "").strip().lower() not in USABLE_MODEL_STATUSES:
            raise self._version_refusal("bim_versions.parent_not_ready", name=parent.name)
        newer = (
            await self.session.execute(
                select(BIMModel.name, BIMModel.version)
                .where(
                    BIMModel.parent_model_id == parent.id,
                    func.lower(BIMModel.status).in_(sorted(USABLE_MODEL_STATUSES)),
                )
                .order_by(BIMModel.created_at.desc())
                .limit(1)
            )
        ).first()
        if newer is not None:
            raise self._version_refusal("bim_versions.parent_superseded", name=newer[0], version=newer[1])
        return parent

    @staticmethod
    def _version_refusal(code: str, **params: Any) -> HTTPException:
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": code, "message": translate(code, locale=get_locale(), **params)},
        )

    async def quantity_rule_offer(self, model_id: uuid.UUID) -> dict[str, Any]:
        """Quantity rules that priced an earlier version of *model_id*, per BOQ.

        Counts the active rules whose rule-based links sit on elements of the
        models this one replaces (its ``parent_model_id`` chain). Nothing is
        applied here: the BOQ's change review recomputes those rules on the
        newest version and writes only the quantities a person accepts.
        Empty for a model that is no new version or whose import has not
        finished.
        """
        model = await self.session.get(BIMModel, model_id)
        empty: dict[str, Any] = {"model_id": model_id, "parent_model_id": None, "rule_count": 0, "boqs": []}
        if model is None or model.parent_model_id is None:
            return empty
        empty["parent_model_id"] = model.parent_model_id
        if (model.status or "").strip().lower() not in USABLE_MODEL_STATUSES:
            return empty
        earlier: list[uuid.UUID] = []
        current: uuid.UUID | None = model.parent_model_id
        while current is not None and current not in earlier and current != model.id and len(earlier) < 100:
            row = (
                await self.session.execute(
                    select(BIMModel.project_id, BIMModel.parent_model_id).where(BIMModel.id == current)
                )
            ).first()
            if row is None or row[0] != model.project_id:
                break
            earlier.append(current)
            current = row[1]
        if not earlier:
            return empty
        rows = (
            await self.session.execute(
                select(BOQElementLink.rule_id, Position.boq_id, BOQElementLink.boq_position_id)
                .join(BIMElement, BIMElement.id == BOQElementLink.bim_element_id)
                .join(Position, Position.id == BOQElementLink.boq_position_id)
                .join(BOQ, BOQ.id == Position.boq_id)
                .where(
                    BIMElement.model_id.in_(earlier),
                    BOQElementLink.link_type == "rule_based",
                    BOQElementLink.rule_id.is_not(None),
                    BOQ.project_id == model.project_id,
                )
                .distinct()
            )
        ).all()
        rule_ids: set[uuid.UUID] = set()
        for raw, _boq, _pos in rows:
            try:
                rule_ids.add(uuid.UUID(str(raw)))
            except (TypeError, ValueError):
                continue
        active: set[uuid.UUID] = set()
        for chunk in [list(rule_ids)[i : i + 500] for i in range(0, len(rule_ids), 500)]:
            found = await self.session.execute(
                select(BIMQuantityMap.id).where(BIMQuantityMap.id.in_(chunk), BIMQuantityMap.is_active.is_(True))
            )
            active.update(found.scalars().all())
        per_boq: dict[uuid.UUID, tuple[set[uuid.UUID], set[uuid.UUID]]] = {}
        for raw, boq_id, position_id in rows:
            try:
                rule_id = uuid.UUID(str(raw))
            except (TypeError, ValueError):
                continue
            if rule_id not in active:
                continue
            rules, positions = per_boq.setdefault(boq_id, (set(), set()))
            rules.add(rule_id)
            positions.add(position_id)
        if not per_boq:
            return empty
        names = dict(
            (await self.session.execute(select(BOQ.id, BOQ.name).where(BOQ.id.in_(list(per_boq))))).tuples().all()
        )
        boqs = sorted(
            (
                {
                    "boq_id": boq_id,
                    "boq_name": names.get(boq_id) or "",
                    "rule_count": len(rules),
                    "position_count": len(positions),
                }
                for boq_id, (rules, positions) in per_boq.items()
            ),
            key=lambda item: (item["boq_name"].lower(), str(item["boq_id"])),
        )
        return {
            "model_id": model_id,
            "parent_model_id": model.parent_model_id,
            "rule_count": len(set().union(*(rules for rules, _ in per_boq.values()))),
            "boqs": boqs,
        }

    async def get_model(self, model_id: uuid.UUID) -> BIMModel:
        """Get a BIM model by ID. Raises 404 if not found."""
        model = await self.model_repo.get(model_id)
        if model is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM model not found",
            )
        return model

    # ── Streaming tiles (fast viewer) ──────────────────────────────────────
    async def ensure_tileset(self, model_id: uuid.UUID) -> dict[str, Any] | None:
        """Return the streaming-tile manifest for a model, baking it on demand.

        The monolithic ``geometry.glb`` is partitioned once (spatial octree)
        into content-addressed sub-GLBs so the viewer can stream geometry
        progressively and cache tiles immutably. This is idempotent and
        self-healing: a cached manifest is reused only while both the tiler
        version and a cheap source-geometry fingerprint still match, so a
        re-converted model transparently re-bakes instead of serving tiles
        that point at stale geometry.

        Returns the manifest dict, or ``None`` when the model has no GLB
        geometry or is not worth tiling - the caller then serves the
        monolithic GLB (the untouched fallback path).
        """
        from app.modules.bim_hub import tiler

        model = await self.model_repo.get(model_id)
        if model is None:
            return None
        project_id = str(model.project_id)
        mid = str(model_id)

        # Only GLB carries the triangles we tile cheaply. If the model has only
        # a DAE (demo seeds, CSV/Excel/DAE uploads), synthesize a plain GLB from
        # it once - preserving per-mesh node names - so the tiler can bake and
        # the fast viewer stops loading a multi-MB COLLADA on the main thread.
        # A DAE that cannot be converted keeps the monolith path unchanged.
        await self._ensure_glb(project_id, mid)

        found = await bim_file_storage.find_geometry_key(project_id, mid, prefer_ext=".glb")
        if found is None or found[1] != ".glb":
            return None
        glb_key = found[0]

        fingerprint = await self._geometry_fingerprint(glb_key)

        # Reuse a cached tileset only if it still matches this source + tiler.
        raw = await bim_file_storage.read_tiles_manifest(project_id, mid)
        if raw is not None:
            try:
                cached = json.loads(raw)
            except (ValueError, TypeError):
                cached = None
            if (
                isinstance(cached, dict)
                and cached.get("tiler_version") == tiler.TILER_VERSION
                and cached.get("source_fingerprint") == fingerprint
            ):
                return None if cached.get("skipped") else cached

            # Decline the re-bake rather than fill the volume. A bump of
            # TILER_VERSION invalidates every stored tileset at once, so the
            # first person to open each model triggers a bake; on a nearly full
            # disk that turns a deploy into an outage on someone's first
            # request. Checked BEFORE the wipe so a refusal is non-destructive.
            if not await self._has_room_to_bake(glb_key):
                still_this_building = (
                    isinstance(cached, dict)
                    and cached.get("source_fingerprint") == fingerprint
                    and not cached.get("skipped")
                )
                if still_this_building:
                    # Only the tiler changed, so these tiles still describe this
                    # exact building - just partitioned by the older rules.
                    # Serving them beats serving nothing.
                    logger.warning(
                        "ensure_tileset: low disk, keeping the previous tileset for model %s",
                        mid,
                    )
                    return cached
                # The geometry itself changed, so the stored tiles are the wrong
                # building. Drop them and let the monolithic GLB serve instead;
                # showing stale geometry would be worse than a slower load.
                logger.warning(
                    "ensure_tileset: low disk and stale geometry, dropping tiles for model %s",
                    mid,
                )
                await bim_file_storage.delete_tiles(project_id, mid)
                return None

            # Stale (new geometry or new tiler): wipe before re-baking.
            await bim_file_storage.delete_tiles(project_id, mid)

        glb_bytes = await self._read_blob_bytes(glb_key)
        if not glb_bytes:
            return None

        # CPU-bound: bake off the event loop so we never block request serving.
        result = await asyncio.to_thread(tiler.build_tileset, glb_bytes)
        if result is None:
            # Not worth tiling - persist a sentinel so we don't re-bake on
            # every open; keyed by fingerprint so a re-convert still retries.
            sentinel = {
                "tiler_version": tiler.TILER_VERSION,
                "source_fingerprint": fingerprint,
                "skipped": True,
            }
            await bim_file_storage.save_tiles_manifest(project_id, mid, json.dumps(sentinel).encode())
            return None

        manifest, tiles = result
        manifest["source_fingerprint"] = fingerprint
        manifest["model_id"] = mid
        for content_hash, blob in tiles.items():
            await bim_file_storage.save_tile(project_id, mid, content_hash, blob)
        # Manifest written last: its presence marks the tileset complete.
        await bim_file_storage.save_tiles_manifest(project_id, mid, json.dumps(manifest).encode())
        return manifest

    async def _has_room_to_bake(self, glb_key: str) -> bool:
        """Is there enough free disk to write a fresh tileset for this GLB?

        A baked tileset lands slightly larger than its source GLB (measured at
        roughly 7% on a real model: per-tile glTF headers and materials repeat
        in every tile), and finer partitions push that up. We require several
        times the source size so a bake cannot be the write that fills the
        volume, and so an unrelated process still has room to work afterwards.

        Fails open. An unknown size or an unreadable volume returns True: a
        broken probe must never stop a model from loading, and the old
        behaviour (bake unconditionally) is the safe default there.

        Args:
            glb_key: Storage key of the monolithic source GLB.

        Returns:
            True if the bake should proceed.
        """
        free = await bim_file_storage.free_space_bytes()
        if free is None:
            return True  # object storage, or the probe failed - do not block

        from app.core.storage import get_storage_backend

        try:
            size = await get_storage_backend().size(glb_key)
        except Exception:  # noqa: BLE001 - sizing is best-effort
            return True
        if not size or size <= 0:
            return True

        required = int(size * _TILESET_DISK_SAFETY_FACTOR)
        if free >= required:
            return True
        logger.warning(
            "ensure_tileset: refusing to bake, need %d bytes free but only %d remain",
            required,
            free,
        )
        return False

    async def _geometry_fingerprint(self, key: str) -> str:
        """Cheap change-detector for a geometry blob: ``size:sha256(head)``.

        Reads only the first 128 KB so re-checking a cached tileset never
        pages a 100 MB GLB into memory. A re-convert changes the size and/or
        the header, which flips the fingerprint and triggers a re-bake.
        """
        import hashlib

        from app.core.storage import get_storage_backend

        backend = get_storage_backend()
        try:
            size = await backend.size(key)
        except Exception:  # noqa: BLE001 - sizing is best-effort
            size = -1

        head = b""
        try:
            disk_path = backend.local_path(key)
            if disk_path is not None:

                def _read_head(p: Path) -> bytes:
                    with p.open("rb") as fh:
                        return fh.read(131072)

                head = await asyncio.to_thread(_read_head, disk_path)
            else:
                async for chunk in backend.open_stream(key):
                    head = chunk[:131072]
                    break
        except Exception:  # noqa: BLE001 - a bad read just weakens the fingerprint
            head = b""
        return f"{size}:{hashlib.sha256(head).hexdigest()[:16]}"

    async def _read_blob_bytes(self, key: str) -> bytes | None:
        """Read a stored blob fully, preferring a zero-copy local-disk read."""
        from app.core.storage import get_storage_backend

        backend = get_storage_backend()
        try:
            disk_path = backend.local_path(key)
            if disk_path is not None:
                return await asyncio.to_thread(disk_path.read_bytes)
            return await backend.get(key)
        except Exception:  # noqa: BLE001 - a read failure -> caller falls back
            logger.exception("Failed to read geometry blob key=%s", key)
            return None

    async def _ensure_glb(self, project_id: str, model_id: str) -> bool:
        """Ensure a ``.glb`` geometry blob exists, converting from DAE if needed.

        The fast viewer, the tiler and the property-panel lookup all key off the
        glTF node name, which must equal ``BIMElement.mesh_ref`` / ``stable_id``
        / the Parquet ``id`` column. Only the CAD-conversion path emits a GLB
        today; DAE-only models (demo seeds, CSV/Excel/DAE drops) would otherwise
        load as a multi-MB COLLADA on the main thread and never tile. This
        converts the DAE to a plain, uncompressed GLB exactly once, rebuilding
        the node<->mesh name pairing by bbox matching (see
        :func:`ifc_processor._convert_dae_to_glb`) so element identity survives.

        Idempotent: returns ``True`` immediately when a GLB already exists.
        Best-effort: a conversion failure leaves the DAE in place (still a valid
        viewer fallback) and returns ``False``.
        """
        # TODO(compression): a later, optional layer can wrap the GLB produced
        # here with a meshopt/gltfpack pass (separate dependency, not added now);
        # this method is the single write point such a step would hook.
        glb_found = await bim_file_storage.find_geometry_key(project_id, model_id, prefer_ext=".glb")
        if glb_found is not None and glb_found[1] == ".glb":
            return True

        dae_found = await bim_file_storage.find_geometry_key(project_id, model_id, prefer_ext=".dae")
        if dae_found is None or dae_found[1] != ".dae":
            return False

        dae_bytes = await self._read_blob_bytes(dae_found[0])
        if not dae_bytes:
            return False

        def _convert(data: bytes) -> bytes | None:
            import tempfile

            from app.modules.bim_hub import ifc_processor

            with tempfile.TemporaryDirectory(prefix="oe-bim-glb-") as tmp:
                tmp_dir = Path(tmp)
                dae_path = tmp_dir / "geometry.dae"
                dae_path.write_bytes(data)
                glb_path = ifc_processor._convert_dae_to_glb(dae_path, tmp_dir)
                if glb_path is None or not glb_path.is_file():
                    return None
                return glb_path.read_bytes()

        try:
            # CPU/memory-bound (trimesh loads the whole mesh graph): off the loop.
            # Keyed by content, so the demo seed's copies of the same model in
            # every showcase project convert once instead of once per project.
            glb_bytes = await convert_dae_once(dae_bytes, _convert)
        except Exception:  # noqa: BLE001 - conversion is best-effort
            logger.exception("ensure_glb: DAE->GLB conversion crashed for model %s", model_id)
            return False

        if not glb_bytes:
            logger.info("ensure_glb: no GLB produced for model %s - keeping DAE fallback", model_id)
            return False

        await bim_file_storage.save_geometry(
            project_id=project_id,
            model_id=model_id,
            ext=".glb",
            content=glb_bytes,
        )
        logger.info("ensure_glb: converted DAE->GLB for model %s (%d bytes)", model_id, len(glb_bytes))
        return True

    async def ensure_parquet(self, project_id: str, model_id: str) -> bool:
        """Synthesize the ``elements.parquet`` property sidecar from DB rows.

        The property-filter panels and the per-element "all properties" popover
        query ``data/bim/{project}/{model}/elements.parquet`` by the ``id``
        column, which must equal ``mesh_ref`` (== the glTF node name). Only the
        CAD path writes that sidecar today, so DAE / CSV / demo models return an
        empty panel. This backfills one row per ``oe_bim_element``, keyed by
        ``mesh_ref`` (falling back to ``stable_id`` so ``id == mesh_ref == node
        name`` still holds), flattening the ``properties`` and ``quantities``
        JSONB alongside the identity columns.

        Idempotent: skips when the sidecar already exists. Best-effort: a write
        failure is logged and returns ``False`` without touching the import.
        """
        from app.modules.bim_hub import dataframe_store

        existing = await asyncio.to_thread(dataframe_store._existing_parquet_path, project_id, model_id, None)
        if existing is not None:
            return True

        try:
            model_uuid = uuid.UUID(model_id)
        except (ValueError, TypeError):
            return False

        # ``noload`` on boq_links: this bulk read never needs the BOQ links, and
        # loading them (the relationship is lazy="selectin") would fire an extra
        # query per batch of elements for nothing.
        result = await self.session.execute(
            select(BIMElement).where(BIMElement.model_id == model_uuid).options(noload(BIMElement.boq_links))
        )
        elements = list(result.scalars().all())
        if not elements:
            return False
        # The import keeps the original header text beside the lowercased keys;
        # without it the rebuilt sidecar would list "phase created".
        model = await self.session.get(BIMModel, model_uuid)
        labels = (model.metadata_ or {}).get("column_labels") if model is not None else None
        if not isinstance(labels, dict):
            labels = None

        rows: list[dict[str, Any]] = []
        for el in elements:
            # ``id`` MUST equal mesh_ref (== the glTF node name); fall back to
            # stable_id so the invariant id == mesh_ref == node name still holds.
            row: dict[str, Any] = {"id": el.mesh_ref or el.stable_id, "stable_id": el.stable_id}
            if el.element_type is not None:
                row["element_type"] = el.element_type
            if el.name is not None:
                row["name"] = el.name
            if el.storey is not None:
                row["storey"] = el.storey
            if el.discipline is not None:
                row["discipline"] = el.discipline
            # Flatten properties then quantities; earlier (identity) keys win so
            # the id column can never be shadowed by a same-named property.
            for key, value in (el.properties or {}).items():
                row.setdefault(str(key), value)
            for key, value in (el.quantities or {}).items():
                row.setdefault(str(key), value)
            rows.append(row)

        try:
            await asyncio.to_thread(
                dataframe_store.write_dataframe,
                project_id=project_id,
                model_id=model_id,
                rows=rows,
                labels=labels,
                source=dataframe_store.SOURCE_DATABASE,
            )
        except Exception:  # noqa: BLE001 - the property panel is best-effort
            logger.exception("ensure_parquet: failed to synthesize sidecar for model %s", model_id)
            return False
        logger.info("ensure_parquet: synthesized %d-row sidecar for model %s", len(rows), model_id)
        return True

    async def ensure_artifacts(
        self,
        project_id: uuid.UUID | str,
        model_id: uuid.UUID | str,
    ) -> None:
        """Idempotently produce the viewer + property artifacts for a model.

        Three artifacts, in order:

        1. a plain (uncompressed) ``geometry.glb`` - converted from the model's
           DAE when only a DAE exists (see :meth:`_ensure_glb`);
        2. a baked streaming tileset (spatial-octree sub-GLBs) via
           :meth:`ensure_tileset`;
        3. an ``elements.parquet`` property sidecar keyed by ``id == mesh_ref``
           via :meth:`ensure_parquet`.

        Every BIM import path (CAD conversion, CSV/Excel/DAE upload, demo seed)
        calls this so the fast viewer and the property-filter panels behave the
        same for every model regardless of source. Each step is idempotent and
        independently guarded: a failure in one is logged and never aborts the
        import or the remaining steps. The CPU-bound bake already runs off the
        event loop inside the callees.

        ``project_id`` is advisory - the model's own ``project_id`` keys every
        step, so a caller cannot mis-file the artifacts.
        """
        try:
            model_uuid = model_id if isinstance(model_id, uuid.UUID) else uuid.UUID(str(model_id))
        except (ValueError, TypeError):
            logger.warning("ensure_artifacts: invalid model_id %r - skipping", model_id)
            return

        model = await self.model_repo.get(model_uuid)
        if model is None:
            logger.warning("ensure_artifacts: model %s not found - skipping", model_id)
            return
        pid = str(model.project_id)
        mid = str(model.id)

        try:
            await self._ensure_glb(pid, mid)
        except Exception:  # noqa: BLE001 - artifacts are best-effort
            logger.exception("ensure_artifacts: GLB step failed for model %s", mid)

        try:
            await self.ensure_tileset(model.id)
        except Exception:  # noqa: BLE001 - artifacts are best-effort
            logger.exception("ensure_artifacts: tileset step failed for model %s", mid)

        try:
            await self.ensure_parquet(pid, mid)
        except Exception:  # noqa: BLE001 - artifacts are best-effort
            logger.exception("ensure_artifacts: parquet step failed for model %s", mid)

    async def list_models(
        self,
        project_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[BIMModel], int]:
        """List BIM models for a project."""
        return await self.model_repo.list_for_project(project_id, offset=offset, limit=limit)

    async def update_model(
        self,
        model_id: uuid.UUID,
        data: BIMModelUpdate,
        *,
        canonical_file_path: str | None = None,
    ) -> BIMModel:
        """Update a BIM model's fields.

        ``canonical_file_path`` names a stored file, so only the server passes it: the
        request schemas do not carry it.
        """
        from app.modules.bim_hub.quantity_previews import RECEIPTS_KEY

        model = await self.get_model(model_id)  # 404 check

        fields = data.model_dump(exclude_unset=True)
        if "metadata" in fields:
            _incoming = fields.pop("metadata")
            if isinstance(_incoming, dict):
                _incoming = {key: value for key, value in _incoming.items() if key != RECEIPTS_KEY}
            else:
                _incoming = {}
            fields["metadata_"] = (
                {**(getattr(model, "metadata_", None) or {}), **_incoming} if isinstance(_incoming, dict) else _incoming
            )
        if canonical_file_path is not None:
            fields["canonical_file_path"] = canonical_file_path

        if not fields:
            return await self.get_model(model_id)

        await self.model_repo.update_fields(model_id, **fields)
        updated = await self.model_repo.get(model_id)
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM model not found after update",
            )
        logger.info("BIM model updated: %s (fields=%s)", model_id, list(fields.keys()))
        return updated

    async def delete_model(self, model_id: uuid.UUID) -> None:
        """Delete a BIM model, all its elements, and stored geometry blobs.

        CASCADE on the DB foreign key handles element deletion automatically.
        Orphaned BIM-link references in JSON columns (Task.bim_element_ids,
        Activity.bim_element_ids, Requirement.metadata_["bim_element_ids"])
        are cleaned lazily - callers that resolve these ids already tolerate
        missing elements, and a future background sweeper can purge stale
        references.  This keeps the delete O(1) w.r.t. element count so
        models with 7 000+ elements don't time out the HTTP request.

        Blob cleanup is best-effort - a failure to remove the blobs MUST
        NOT fail the delete operation (the DB row is already gone and the
        orphan sweeper can pick up any stragglers later).
        """
        model = await self.get_model(model_id)  # 404 check
        project_id = model.project_id

        # Publish a single model-level delete event instead of per-element
        # events.  Vector-store subscribers can bulk-purge by model_id.
        await _safe_publish(
            "bim_hub.model.deleted",
            {
                "model_id": str(model_id),
                "project_id": str(project_id) if project_id else None,
            },
        )

        # CASCADE handles element rows; no need to fetch element ids.
        await self.model_repo.delete(model_id)
        logger.info("BIM model deleted: %s  (elements removed via CASCADE)", model_id)

        # NOTE: _strip_orphaned_bim_links is intentionally skipped here.
        # For large models (7000+ elements) it loaded every Task, Activity,
        # and Requirement row in the project and filtered in Python, causing
        # 30+ second timeouts.  JSON-array link sites tolerate dangling ids
        # gracefully (the BIM viewer already ignores missing elements), and
        # a periodic orphan-sweep job can clean them up in the background.

        # Best-effort blob cleanup (after DB delete so we never strand
        # files belonging to a still-live DB row).  Routed through the
        # storage backend so S3 deployments work transparently.
        await bim_file_storage.delete_model_blobs(project_id, model_id)

    async def cleanup_orphan_bim_files(self) -> dict[str, Any]:
        """Scan ``data/bim/`` and remove directories with no matching DB row.

        Walks ``data/bim/{project_id}/{model_id}/`` and deletes any model
        directory whose ``model_id`` is not present in the ``oe_bim_models``
        table. Also removes empty ``project_id`` directories.

        Returns a summary with the count of removed model dirs and bytes
        reclaimed. Called from the admin-only
        ``POST /api/v1/bim_hub/cleanup-orphans/`` endpoint.
        """
        # ONLY ever scan the active data root - never the back-compat read
        # fallbacks (:func:`safe_data_roots`), since this method DELETES and a
        # blob found under a fallback root may still belong to a live model.
        bim_root = _bim_data_dir()
        if not bim_root.is_dir():
            return {"scanned": 0, "removed_models": 0, "removed_projects": 0, "bytes_freed": 0}

        # Load all known model ids from the DB in a single query.
        from app.modules.bim_hub.models import BIMModel

        result = await self.session.execute(select(BIMModel.id))
        known_ids = {str(row[0]) for row in result.all()}

        scanned = 0
        removed_models = 0
        removed_projects = 0
        bytes_freed = 0
        removed_details: list[str] = []

        for project_dir in bim_root.iterdir():
            if not project_dir.is_dir():
                continue
            for model_dir in project_dir.iterdir():
                if not model_dir.is_dir():
                    continue
                scanned += 1
                if model_dir.name in known_ids:
                    continue
                # Orphan - compute size then remove.
                try:
                    size = sum(f.stat().st_size for f in model_dir.rglob("*") if f.is_file())
                except OSError:
                    size = 0
                try:
                    shutil.rmtree(model_dir, ignore_errors=True)
                    removed_models += 1
                    bytes_freed += size
                    removed_details.append(str(model_dir))
                    logger.info("Orphan BIM dir removed: %s (%d bytes)", model_dir, size)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to remove orphan %s: %s", model_dir, exc)
            # Drop now-empty project directories.
            try:
                if not any(project_dir.iterdir()):
                    project_dir.rmdir()
                    removed_projects += 1
            except OSError:
                pass

        return {
            "scanned": scanned,
            "removed_models": removed_models,
            "removed_projects": removed_projects,
            "bytes_freed": bytes_freed,
            "removed": removed_details,
        }

    async def cleanup_stale_processing(
        self,
        project_id: uuid.UUID,
        max_age_hours: int = 1,
    ) -> int:
        """Remove models stuck in 'processing' with 0 elements older than max_age_hours."""
        count = await self.model_repo.cleanup_stale_processing(project_id, max_age_hours=max_age_hours)
        if count:
            logger.info(
                "Cleaned up %d stale processing model(s) for project %s",
                count,
                project_id,
            )
        return count

    async def get_model_schema(self, model_id: uuid.UUID) -> BIMModelSchemaResponse:
        """Harvest distinct element types and property key/value pairs from a
        model's element set (RFC 24).

        Caps each property's distinct-value list at 1000 (alpha-sorted) and
        flags truncation so the UI can show a "show more" hint. Null / empty
        property values are excluded from the value lists. Elements without
        an ``element_type`` do not contribute a type but still contribute
        properties.
        """
        model = await self.model_repo.get(model_id)
        if model is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM model not found",
            )

        fetch_limit = max(int(getattr(model, "element_count", 0) or 0), 50_000)
        elements, _total = await self.element_repo.list_for_model(
            model_id,
            offset=0,
            limit=fetch_limit,
        )

        distinct_types: set[str] = set()
        property_values: dict[str, set[str]] = {}
        cap = 1000

        for el in elements:
            etype = getattr(el, "element_type", None)
            if etype:
                distinct_types.add(etype)
            props = getattr(el, "properties", None) or {}
            if not isinstance(props, dict):
                continue
            for key, value in props.items():
                if value is None:
                    property_values.setdefault(key, set())
                    continue
                str_val = str(value).strip()
                if not str_val:
                    continue
                property_values.setdefault(key, set()).add(str_val)

        property_keys: dict[str, list[str]] = {}
        property_keys_truncated: dict[str, bool] = {}
        for key, values in property_values.items():
            sorted_vals = sorted(values)
            truncated = len(sorted_vals) > cap
            property_keys[key] = sorted_vals[:cap]
            property_keys_truncated[key] = truncated

        return BIMModelSchemaResponse(
            distinct_types=sorted(distinct_types),
            property_keys=property_keys,
            property_keys_truncated=property_keys_truncated,
            available_quantities=["area_m2", "volume_m3", "length_m", "weight_kg", "count"],
            element_count=len(elements),
        )

    # ── BIM Elements ─────────────────────────────────────────────────────────

    async def list_elements(
        self,
        model_id: uuid.UUID,
        *,
        element_type: str | None = None,
        storey: str | None = None,
        discipline: str | None = None,
        offset: int = 0,
        limit: int = 200,
    ) -> tuple[list[BIMElement], int]:
        """List elements for a model with optional filters."""
        await self.get_model(model_id)  # 404 check
        return await self.element_repo.list_for_model(
            model_id,
            element_type=element_type,
            storey=storey,
            discipline=discipline,
            offset=offset,
            limit=limit,
        )

    async def list_elements_with_links(
        self,
        model_id: uuid.UUID,
        *,
        element_id: uuid.UUID | None = None,
        element_type: str | None = None,
        storey: str | None = None,
        discipline: str | None = None,
        group_id: uuid.UUID | None = None,
        offset: int = 0,
        limit: int = 200,
    ) -> tuple[
        list[BIMElement],
        int,
        dict[uuid.UUID, list[dict[str, Any]]],
        dict[uuid.UUID, list[dict[str, Any]]],
        dict[uuid.UUID, list[dict[str, Any]]],
        dict[uuid.UUID, list[dict[str, Any]]],
        dict[uuid.UUID, list[dict[str, Any]]],
        dict[uuid.UUID, list[dict[str, Any]]],
        dict[uuid.UUID, float],
        dict[uuid.UUID, str],
    ]:
        """List elements AND their BOQ / Document / Task / Activity / Requirement briefs.

        Returns ``(elements, total, boq_links_by_element_id,
        doc_links_by_element_id, task_links_by_element_id,
        activity_briefs_by_element_id, requirement_briefs_by_element_id,
        validation_summaries_by_element_id, current_pct_by_element_id,
        current_pct_date_by_element_id)`` where each brief is a plain dict
        with the fields expected by the corresponding Pydantic brief schema.

        ``current_pct_date_by_element_id`` maps each element id to the
        ISO-8601 recorded date of the headline progress entry (the same
        entry whose percentage lands in ``current_pct_by_element_id``), so
        the viewer can show "65% as of 2026-06-01" when an element is
        selected in the "By progress" overlay. Absent when the element has
        no linked progress or the winning entry carries no recorded date.

        ``current_pct_by_element_id`` maps each element id to the latest
        ``percent_complete`` (0-100) of the BOQ position(s) it is linked
        to.  When an element links to several positions we take the MAX of
        their latest percentages, because a human reading a "by progress"
        3D overlay reads the most-advanced linked work as the element's
        headline state.  Elements with no linked position (or with linked
        positions that have no ProgressEntry yet) are simply absent from
        the dict, so the viewer paints them neutral grey.

        BOQ briefs match ``BOQElementLinkBrief`` (id, boq_position_id,
        boq_position_ordinal, boq_position_description, link_type, confidence).

        Document briefs match ``DocumentLinkBrief`` (id, document_id,
        document_name, document_category, link_type, confidence).

        Task briefs match ``bim_hub.schemas.TaskBrief`` (id, project_id,
        title, status, task_type, due_date). Tasks are denormalised - each
        ``Task`` row carries a JSON ``bim_element_ids`` array - so we load
        all project tasks once and filter in Python. This is cross-dialect
        safe and correct for the bounded sizes we expect (< a few thousand
        tasks per project).

        Activity briefs match ``bim_hub.schemas.ActivityBrief`` (id, name,
        start_date, end_date, status, percent_complete). Activities are
        loaded through ``oe_schedule_schedule`` for the model's project and
        filtered in Python on their ``bim_element_ids`` JSON array - same
        rationale as tasks.

        This avoids an N+1 by issuing:
            1. A single SELECT on BIMElement with ``selectinload(boq_links)``.
            2. A single SELECT on Position for all distinct linked position ids.
            3. A single SELECT joining ``oe_documents_bim_link`` → ``oe_documents_document``
               filtered by the element ids in the current page.
            4. A single SELECT on Task for all tasks in the project containing
               the model.
            5. A single SELECT on Activity joined to Schedule for all
               activities in the model's project.
        """
        # Local imports to avoid import-time cycles between bim_hub and
        # documents / tasks / schedule / requirements.
        from app.modules.documents.models import Document, DocumentBIMLink
        from app.modules.requirements.models import Requirement, RequirementSet
        from app.modules.schedule.models import Activity, Schedule
        from app.modules.tasks.models import Task

        model = await self.get_model(model_id)  # 404 check + need project_id

        # ── Step 1: load elements with BOQ links eagerly ────────────────
        base = select(BIMElement).where(BIMElement.model_id == model_id)
        if element_id is not None:
            # Single-element scope: powers the per-element context card, which
            # composes the same BOQ / doc / task / activity / requirement /
            # validation / progress briefs for exactly one selected element.
            base = base.where(BIMElement.id == element_id)
        if element_type is not None:
            base = base.where(BIMElement.element_type == element_type)
        if storey is not None:
            base = base.where(BIMElement.storey == storey)
        if discipline is not None:
            base = base.where(BIMElement.discipline == discipline)

        # Lazy-load by group: restrict to member element ids when a group
        # filter is supplied.  This makes cross-module deep-links like
        # ``/bim?group={id}`` load only the relevant subset instead of the
        # entire model (7k+ elements).
        if group_id is not None:
            group = await self.get_element_group(group_id)
            member_ids_raw = group.element_ids or []
            member_uuids = [uuid.UUID(eid) if isinstance(eid, str) else eid for eid in member_ids_raw]
            if member_uuids:
                base = base.where(BIMElement.id.in_(member_uuids))
            else:
                # Group has no members - return empty result set.
                base = base.where(False)  # type: ignore[arg-type]

        count_stmt = select(func.count()).select_from(base.subquery())
        total = (await self.session.execute(count_stmt)).scalar_one()

        stmt = (
            base.options(selectinload(BIMElement.boq_links)).order_by(BIMElement.created_at).offset(offset).limit(limit)
        )
        result = await self.session.execute(stmt)
        elements = list(result.scalars().all())
        element_ids = [elem.id for elem in elements]

        # ── Step 2: fetch ordinals/descriptions for every linked position
        pos_ids: set[uuid.UUID] = set()
        for elem in elements:
            for lnk in elem.boq_links or []:
                pos_ids.add(lnk.boq_position_id)

        pos_info: dict[uuid.UUID, tuple[str | None, str | None, Any, str | None, Any, Any]] = {}
        if pos_ids:
            pos_stmt = select(
                Position.id,
                Position.ordinal,
                Position.description,
                Position.quantity,
                Position.unit,
                Position.unit_rate,
                Position.total,
            ).where(Position.id.in_(pos_ids))
            pos_result = await self.session.execute(pos_stmt)
            for pid, ordinal, desc, qty, unit, urate, pos_total in pos_result.all():
                pos_info[pid] = (ordinal, desc, qty, unit, urate, pos_total)

        # ── Step 3: build BOQ brief dicts per element ───────────────────
        boq_links_by_element_id: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for elem in elements:
            briefs: list[dict[str, Any]] = []
            for lnk in elem.boq_links or []:
                info = pos_info.get(lnk.boq_position_id)
                ordinal = info[0] if info else None
                desc = info[1] if info else None
                qty = None
                if info and info[2] is not None:
                    try:
                        qty = float(info[2])
                    except (TypeError, ValueError):
                        qty = None  # non-numeric quantity must not 500 the list
                unit = info[3] if info else None
                # v3 §10 - money goes through Pydantic as the raw 4dp string
                # from Position so Decimal() doesn't round-trip through float
                # and re-introduce binary precision drift.
                urate = str(info[4]) if info and info[4] is not None and str(info[4]).strip() else None
                brief_total = str(info[5]) if info and info[5] is not None and str(info[5]).strip() else None
                briefs.append(
                    {
                        "id": lnk.id,
                        "boq_position_id": lnk.boq_position_id,
                        "boq_position_ordinal": ordinal,
                        "boq_position_description": desc,
                        "boq_position_quantity": qty,
                        "boq_position_unit": unit,
                        "boq_position_unit_rate": urate,
                        "boq_position_total": brief_total,
                        "link_type": lnk.link_type,
                        "confidence": lnk.confidence,
                    }
                )
            boq_links_by_element_id[elem.id] = briefs

        # ── Step 4: fetch DocumentBIMLink rows joined with Document for this page
        doc_links_by_element_id: dict[uuid.UUID, list[dict[str, Any]]] = {eid: [] for eid in element_ids}
        if element_ids:
            doc_link_stmt = (
                select(
                    DocumentBIMLink.id,
                    DocumentBIMLink.bim_element_id,
                    DocumentBIMLink.document_id,
                    DocumentBIMLink.link_type,
                    DocumentBIMLink.confidence,
                    Document.name,
                    Document.category,
                )
                .join(Document, Document.id == DocumentBIMLink.document_id)
                .where(DocumentBIMLink.bim_element_id.in_(element_ids))
                .order_by(DocumentBIMLink.created_at.desc())
            )
            doc_link_result = await self.session.execute(doc_link_stmt)
            for row in doc_link_result.all():
                link_id, elem_id, doc_id, link_type, confidence, doc_name, doc_cat = row
                doc_links_by_element_id.setdefault(elem_id, []).append(
                    {
                        "id": link_id,
                        "document_id": doc_id,
                        "document_name": doc_name,
                        "document_category": doc_cat,
                        "link_type": link_type,
                        "confidence": confidence,
                    }
                )

        # ── Step 5: fetch Task rows for this project and filter in Python ──
        # Tasks store bim_element_ids as a denormalised JSON array; pulling all
        # project tasks once and filtering in memory is cross-dialect safe and
        # fine for the bounded sizes we expect.
        task_links_by_element_id: dict[uuid.UUID, list[dict[str, Any]]] = {eid: [] for eid in element_ids}
        if element_ids:
            element_id_strs = {str(eid) for eid in element_ids}
            task_stmt = select(Task).where(Task.project_id == model.project_id)
            task_result = await self.session.execute(task_stmt)
            for task in task_result.scalars().all():
                raw_ids = task.bim_element_ids or []
                if not raw_ids:
                    continue
                task_ids_as_str = {str(x) for x in raw_ids}
                matching = element_id_strs & task_ids_as_str
                if not matching:
                    continue
                brief = {
                    "id": task.id,
                    "project_id": task.project_id,
                    "title": task.title,
                    "status": task.status,
                    "task_type": task.task_type,
                    "due_date": task.due_date,
                }
                for eid in element_ids:
                    if str(eid) in matching:
                        task_links_by_element_id.setdefault(eid, []).append(brief)

        # ── Step 6: fetch Schedule Activities for this project and filter ──
        # Activities store ``bim_element_ids`` as a JSON list on each row.
        # We join through ``oe_schedule_schedule`` to scope by the model's
        # project, then filter in Python - same cross-dialect reasoning as
        # the task loop above.
        activity_briefs_by_element_id: dict[uuid.UUID, list[dict[str, Any]]] = {eid: [] for eid in element_ids}
        if element_ids:
            element_id_strs = {str(eid) for eid in element_ids}
            activity_stmt = (
                select(Activity)
                .join(Schedule, Activity.schedule_id == Schedule.id)
                .where(Schedule.project_id == model.project_id)
                .where(Activity.bim_element_ids.isnot(None))
            )
            activity_result = await self.session.execute(activity_stmt)
            for act in activity_result.scalars().all():
                raw_ids = act.bim_element_ids
                if not isinstance(raw_ids, list) or not raw_ids:
                    continue
                act_ids_as_str = {str(x) for x in raw_ids}
                matching = element_id_strs & act_ids_as_str
                if not matching:
                    continue
                try:
                    pct = float(act.progress_pct) if act.progress_pct else 0.0
                except (TypeError, ValueError):
                    pct = 0.0
                brief = {
                    "id": act.id,
                    "name": act.name,
                    "start_date": act.start_date,
                    "end_date": act.end_date,
                    "status": act.status,
                    "percent_complete": pct,
                }
                for eid in element_ids:
                    if str(eid) in matching:
                        activity_briefs_by_element_id.setdefault(eid, []).append(brief)

        # ── Step 6.5: fetch Requirement rows for this project ──────────
        # Requirements pin themselves to BIM elements via a JSON array
        # in ``Requirement.metadata_["bim_element_ids"]`` (no dedicated
        # column to keep migrations cheap).  We load every requirement
        # in the project once and filter in Python - same cross-dialect
        # reasoning as the task and activity loops above.
        requirement_briefs_by_element_id: dict[uuid.UUID, list[dict[str, Any]]] = {eid: [] for eid in element_ids}
        if element_ids:
            element_id_strs = {str(eid) for eid in element_ids}
            req_stmt = (
                select(Requirement)
                .join(
                    RequirementSet,
                    Requirement.requirement_set_id == RequirementSet.id,
                )
                .where(RequirementSet.project_id == model.project_id)
            )
            req_result = await self.session.execute(req_stmt)
            for req in req_result.scalars().all():
                raw_meta = req.metadata_ or {}
                raw_ids = raw_meta.get("bim_element_ids") or []
                if not isinstance(raw_ids, list) or not raw_ids:
                    continue
                req_ids_as_str = {str(x) for x in raw_ids}
                matching = element_id_strs & req_ids_as_str
                if not matching:
                    continue
                # Built from the brief schema's own field list rather than
                # written out by hand. A hand-written list cannot notice a
                # field the schema gained, so the field would validate, ship
                # in the response model and be empty in every element forever.
                # An empty value is dropped instead of passed through, which
                # is what the previous ``or "must"`` spelling did per key:
                # pydantic then applies the field's own default.
                brief: dict[str, Any] = {}
                for name in RequirementBrief.model_fields:
                    value = getattr(req, name, None)
                    if value is None or value == "":
                        continue
                    brief[name] = value
                for eid in element_ids:
                    if str(eid) in matching:
                        requirement_briefs_by_element_id.setdefault(eid, []).append(brief)

        # ── Step 7: load latest ValidationReport for this model ──────────
        # Look up the most recent ``target_type='bim_model'`` report and
        # zip its per-element results into a dict keyed by element_id.
        # Missing reports are fine - the router falls back to 'unchecked'.
        #
        # To distinguish "report exists, element passed" from "no report
        # exists at all", we stash a sentinel entry under
        # ``_VALIDATION_REPORT_SENTINEL`` (UUID(int=0)) whose list contains
        # a single marker dict. The router inspects this key before the
        # per-element loop.
        validation_summaries_by_element_id: dict[uuid.UUID, list[dict[str, Any]]] = {eid: [] for eid in element_ids}
        if element_ids:
            from app.modules.validation.repository import ValidationReportRepository

            val_repo = ValidationReportRepository(self.session)
            latest_report = await val_repo.get_latest_for_target(
                target_type="bim_model",
                target_id=str(model_id),
            )
            if latest_report is not None:
                validation_summaries_by_element_id[_VALIDATION_REPORT_SENTINEL] = [{"report_id": str(latest_report.id)}]
                element_id_strs = {str(eid): eid for eid in element_ids}
                raw_results = latest_report.results or []
                for entry in raw_results:
                    if not isinstance(entry, dict):
                        continue
                    entry_eid = entry.get("element_id")
                    if not entry_eid:
                        continue
                    key_uuid = element_id_strs.get(str(entry_eid))
                    if key_uuid is None:
                        continue
                    severity = entry.get("severity") or "info"
                    if severity not in ("error", "warning", "info"):
                        severity = "info"
                    validation_summaries_by_element_id.setdefault(key_uuid, []).append(
                        {
                            "rule_id": entry.get("rule_id", ""),
                            "severity": severity,
                            "message": entry.get("message", ""),
                        }
                    )

        # ── Step 8: latest BOQ progress per element (model-based overlay) ─
        # Each element may link to one or more BOQ positions; we resolve the
        # latest ProgressEntry.percent_complete for every distinct linked
        # position in ONE round trip (correlated-MAX subquery in the
        # progress repository) and fold it back onto the elements. Taking
        # the MAX across an element's positions mirrors the "headline
        # progress" a human reads from a coloured 3D scene.
        #
        # We also resolve the recorded DATE of each position's latest entry
        # in the SAME round trip (the repository returns both columns), then
        # fold the date of the element's *winning* position so the selected-
        # element panel can show "65% as of 2026-06-01".
        current_pct_by_element_id: dict[uuid.UUID, float] = {}
        current_pct_date_by_element_id: dict[uuid.UUID, str] = {}
        if pos_ids and model.project_id is not None:
            from app.modules.progress.repository import ProgressRepository

            progress_repo = ProgressRepository(self.session)
            latest_by_position = await progress_repo.latest_pct_and_date_for_positions(
                model.project_id,
                list(pos_ids),
            )
            latest_pct_by_position = {pid: pct for pid, (pct, _dt) in latest_by_position.items()}
            date_by_position: dict[uuid.UUID, str | None] = {
                pid: (recorded_at.isoformat() if recorded_at is not None else None)
                for pid, (_pct, recorded_at) in latest_by_position.items()
            }
            current_pct_by_element_id = _fold_progress_onto_elements(
                elements,
                latest_pct_by_position,
            )
            current_pct_date_by_element_id = _fold_progress_date_onto_elements(
                elements,
                latest_pct_by_position,
                date_by_position,
            )

        return (
            elements,
            total,
            boq_links_by_element_id,
            doc_links_by_element_id,
            task_links_by_element_id,
            activity_briefs_by_element_id,
            requirement_briefs_by_element_id,
            validation_summaries_by_element_id,
            current_pct_by_element_id,
            current_pct_date_by_element_id,
        )

    async def get_element(self, element_id: uuid.UUID) -> BIMElement:
        """Get a single element by ID. Raises 404 if not found."""
        element = await self.element_repo.get(element_id)
        if element is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM element not found",
            )
        return element

    async def _reload_element_with_links(self, element_id: uuid.UUID) -> BIMElement:
        """Re-fetch an element with its ``boq_links`` eagerly loaded.

        A freshly created element (e.g. from ``ensure_element``'s lazy-create
        branches) has its ``selectin`` ``boq_links`` relationship UNLOADED.
        Serializing it through ``BIMElementResponse`` (from_attributes) would
        trigger an emit-on-access lazy load inside Pydantic's validation
        context, outside the async greenlet, raising ``MissingGreenlet`` →
        a raw 500. Reloading via an explicit SELECT eager-loads the
        relationship so serialization never touches the DB.
        """
        return (
            await self.session.execute(
                select(BIMElement).options(selectinload(BIMElement.boq_links)).where(BIMElement.id == element_id)
            )
        ).scalar_one()

    # ── Asset Register (v2.3.0) ─────────────────────────────────────────

    async def list_tracked_assets(
        self,
        project_id: uuid.UUID,
        *,
        element_type: str | None = None,
        operational_status: str | None = None,
        search: str | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> tuple[list[tuple[BIMElement, BIMModel]], int]:
        """Delegate to the repository. Kept on the service so permission
        checks and cross-module joins land in one place later without
        touching the router."""
        return await self.element_repo.list_tracked_assets_for_project(
            project_id,
            element_type=element_type,
            operational_status=operational_status,
            search=search,
            offset=offset,
            limit=limit,
        )

    async def update_asset_info(
        self,
        element_id: uuid.UUID,
        *,
        asset_info: dict,
        is_tracked_asset: bool | None = None,
    ) -> BIMElement:
        """Update an element's asset_info. 404 if element not found."""
        element = await self.element_repo.update_asset_info(
            element_id,
            asset_info=asset_info,
            is_tracked_asset=is_tracked_asset,
        )
        if element is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM element not found",
            )
        return element

    # ── COBie export (v2.3.0) ───────────────────────────────────────────

    async def export_cobie(self, model_id: uuid.UUID) -> tuple[bytes, str]:
        """Build a COBie.UK.2.4 workbook for a BIM model.

        Returns (xlsx_bytes, suggested_filename). 404 if model missing.
        """
        from app.modules.bim_hub.exporters import build_cobie_workbook

        model = await self.model_repo.get(model_id)
        if model is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM model not found",
            )
        # Pull every element for the model - pagination unnecessary here
        # because COBie is a handover snapshot, not an interactive view.
        # Large models (50k elements) still finish well under 10s in our
        # perf baseline with the existing paginated helper (limit=5000).
        elements: list[BIMElement] = []
        offset = 0
        page_size = 5000
        while True:
            batch, total = await self.element_repo.list_for_model(model_id, offset=offset, limit=page_size)
            elements.extend(batch)
            if offset + page_size >= total or not batch:
                break
            offset += page_size

        # The rows are loaded; building and saving the workbook is CPU work
        # that grows with the model (the fifty-thousand-element case takes
        # seconds), so it runs in a worker thread and the event loop keeps
        # serving everyone else meanwhile. The builder reads loaded column
        # values only and never touches the session.
        xlsx = await asyncio.to_thread(build_cobie_workbook, model, elements)
        safe_name = (model.name or "model").replace(" ", "_").replace("/", "_")
        filename = f"COBie_{safe_name}.xlsx"
        return xlsx, filename

    async def export_boq(
        self,
        model_id: uuid.UUID,
        *,
        element_ids: list[str] | None = None,
        group_id: uuid.UUID | None = None,
        filters: dict | None = None,
        group_by: str = "element_type",
        title: str | None = None,
    ) -> tuple[bytes, str]:
        """Build a single-file Excel Bill of Quantities for a BIM model.

        Selection precedence (most specific wins): ``element_ids`` (what the
        user has visible / selected) -> ``group_id`` (a saved Smart View /
        element group) -> ``filters`` (storey / element_type / discipline) ->
        the whole model. Returns ``(xlsx_bytes, suggested_filename)``; 404 if
        the model is missing.
        """
        from app.modules.bim_hub.exporters import BoqExportOptions, build_boq_workbook

        model = await self.model_repo.get(model_id)
        if model is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM model not found",
            )

        if group_id is not None:
            # A saved group already resolves to a concrete element list
            # (dynamic groups evaluate their rule tree here). Keep only
            # members that belong to this model so a project-scoped group
            # exported from one model's viewer cannot leak another's rows.
            members = await self.resolve_element_group_members(group_id)
            elements = [e for e in members if e.model_id == model_id]
        else:
            # Load the model's elements once, then narrow by the supplied
            # selector. COBie does the same full load - a BOQ is a snapshot,
            # not an interactive view, so pagination buys nothing.
            elements = []
            offset = 0
            page_size = 5000
            while True:
                batch, total = await self.element_repo.list_for_model(model_id, offset=offset, limit=page_size)
                elements.extend(batch)
                if offset + page_size >= total or not batch:
                    break
                offset += page_size

            if element_ids:
                wanted = {str(x) for x in element_ids}
                elements = [e for e in elements if str(e.id) in wanted or (e.stable_id and str(e.stable_id) in wanted)]
            elif filters:
                elements = [e for e in elements if _element_matches_filters(e, filters)]

        opts = BoqExportOptions(group_by=group_by, title=title)
        # Off the event loop, for the reason ``export_cobie`` gives.
        xlsx = await asyncio.to_thread(build_boq_workbook, model, elements, opts)
        safe_name = (model.name or "model").replace(" ", "_").replace("/", "_")
        filename = f"BOQ_{safe_name}.xlsx"
        return xlsx, filename

    async def export_elements(
        self,
        model_id: uuid.UUID,
        fmt: str,
        *,
        filters: dict | None = None,
    ) -> tuple[IO[bytes], str, str]:
        """Export a model's elements as CSV, JSON or XLSX into a spooled file (memory up to 8 MB, then disk).

        The filters run in SQL and the rows are paged in; CSV and JSON are written page by page. XLSX is built
        in memory, so it is capped at ``XLSX_EXPORT_MAX_ROWS`` (413 ``export_too_large_for_xlsx`` beyond it).
        Returns ``(file at position 0, media_type, filename)``; 404 if the model is missing, 400 for an unknown format.
        """
        import codecs
        import tempfile

        from app.modules.bim_hub.exporters import elements as ex

        if fmt not in ex.ELEMENT_EXPORT_FORMATS:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unsupported export format: {fmt}")
        model = await self.get_model(model_id)
        where = [BIMElement.model_id == model_id]
        for name, want in (filters or {}).items():
            if name not in ("storey", "element_type", "discipline") or not want:
                continue
            col = getattr(BIMElement, name)
            where.append(col.in_(list(want)) if isinstance(want, (list, tuple, set)) else col == want)
        order = (BIMElement.element_type, BIMElement.stable_id, BIMElement.id)
        page_size = 2000

        async def pages(*cols):
            offset = 0
            while True:
                stmt = select(*cols) if cols else select(BIMElement)
                stmt = stmt.where(*where).order_by(*order).offset(offset).limit(page_size)
                res = await self.session.execute(stmt)
                batch = list(res.all() if cols else res.scalars().all())
                if not batch:
                    return
                yield batch
                if not cols:
                    for el in batch:
                        self.session.expunge(el)
                offset += page_size

        if fmt == "xlsx":
            rows = (await self.session.execute(select(func.count()).select_from(BIMElement).where(*where))).scalar_one()
            if rows > XLSX_EXPORT_MAX_ROWS:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail={
                        "code": "export_too_large_for_xlsx",
                        "message": "Too many elements for one workbook; export CSV or JSON, or filter.",
                        "params": {"rows": rows, "max": XLSX_EXPORT_MAX_ROWS},
                    },
                )
            els = [e async for batch in pages() for e in batch]
            data = await asyncio.to_thread(ex.build_xlsx, els)
            out: IO[bytes] = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)  # noqa: SIM115
            out.write(data)
        else:
            out = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)  # noqa: SIM115
            if fmt == "csv":
                out.write(codecs.BOM_UTF8)
            text_out = codecs.getwriter("utf-8")(out)
            if fmt == "csv":
                props: dict[str, None] = {}
                qtys: dict[str, None] = {}
                async for batch in pages(
                    BIMElement.properties, BIMElement.quantities, BIMElement.metadata_.label("metadata_")
                ):
                    ex.columns(batch, props, qtys)
                writer = ex.CsvWriter(text_out, props, qtys)
                async for batch in pages():
                    writer.write(batch)
            else:
                jw = ex.JsonWriter(text_out)
                async for batch in pages():
                    jw.write(batch)
                jw.close()
        out.seek(0)
        safe_name = (model.name or "model").replace(" ", "_").replace("/", "_")
        return out, ex.media_type(fmt), f"Elements_{safe_name}.{fmt}"

    async def ensure_element(
        self,
        model_id: uuid.UUID,
        *,
        stable_id: str | None = None,
        mesh_ref: str | None = None,
    ) -> BIMElement:
        """Resolve a BIMElement by stable_id or mesh_ref, lazy-creating
        a DB row from Parquet when the element isn't already persisted.

        Rationale: the DDC "standard" Excel extract sometimes filters out
        entire categories (tapered roofs, planting, sketch lines, detail
        components). Those elements still have full property rows in the
        Parquet dataframe and their meshes exist in the GLB scene - so
        the user can CLICK them in the 3D viewer - but they have no
        ``oe_bim_element`` row. When the user tries to link one to a BOQ
        position the request fails because ``BOQElementLink.bim_element_id``
        needs a real UUID FK. This method creates that row on demand so
        linking works uniformly for every visible mesh.

        Lookup order: stable_id → mesh_ref. Returns an existing row when
        one already matches. Raises 404 if the reference can't be matched
        to either a DB row or a Parquet row.
        """
        if not stable_id and not mesh_ref:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Either stable_id or mesh_ref is required",
            )

        model = await self.get_model(model_id)

        stmt = select(BIMElement).where(BIMElement.model_id == model_id)
        if stable_id:
            existing = (await self.session.execute(stmt.where(BIMElement.stable_id == stable_id))).scalar_one_or_none()
            if existing is not None:
                return existing
        if mesh_ref:
            existing = (await self.session.execute(stmt.where(BIMElement.mesh_ref == mesh_ref))).scalar_one_or_none()
            if existing is not None:
                return existing
            # mesh_ref often equals stable_id (the Revit ElementId) for DDC exports
            existing = (await self.session.execute(stmt.where(BIMElement.stable_id == mesh_ref))).scalar_one_or_none()
            if existing is not None:
                return existing

        # Not in DB - try to lazy-create from Parquet.
        import asyncio

        from app.modules.bim_hub.dataframe_store import query_parquet, read_schema

        ref = mesh_ref or stable_id
        if not ref:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "BIM element not found")

        # The DDC Parquet "id" column is usually literally ``id`` but some
        # converter versions / IFC exports emit ``Id`` / ``ElementId`` /
        # ``Element ID``.  Probe the actual schema and pick the first
        # id-like column that exists so the lookup is converter-agnostic
        # instead of hard-coding ``id`` (which raised ValueError →
        # spurious 404 on every snapshot-seeded model).
        try:
            schema = await asyncio.to_thread(read_schema, str(model.project_id), str(model_id))
        except (OSError, ValueError):
            schema = []
        schema_cols = {c["name"] for c in schema}
        id_col: str | None = None
        for cand in ("id", "Id", "ID", "ElementId", "Element ID", "element_id"):
            if cand in schema_cols:
                id_col = cand
                break

        rows: list[dict[str, Any]] = []
        if id_col is not None:
            try:
                rows = await asyncio.to_thread(
                    query_parquet,
                    str(model.project_id),
                    str(model_id),
                    columns=None,
                    filters=[{"column": id_col, "op": "=", "value": str(ref)}],
                    limit=1,
                )
            except ValueError:
                rows = []

        if not rows:
            # No Parquet (snapshot-seeded models ship geometry only) or no
            # matching row: still create a minimal placeholder element so
            # the mesh the user clicked in the 3D viewer can be linked to a
            # BOQ position.  This is the whole point of ``ensure_element`` -
            # "every visible mesh is linkable" - and it must not depend on a
            # full DDC Parquet extract being present.  IDOR is already
            # enforced by the caller's ``_verify_model_access`` check.
            element = BIMElement(
                model_id=model_id,
                stable_id=str(ref),
                mesh_ref=str(ref),
                element_type="Unmatched",
                name=f"Element {ref}",
                properties={},
                quantities={},
                metadata_={"source": "viewer_lazy_create"},
            )
            element = await self.element_repo.create(element)
            await self.session.flush()
            logger.info(
                "Lazy-created placeholder BIMElement id=%s model=%s ref=%s (source=viewer, no parquet row)",
                element.id,
                model_id,
                ref,
            )
            return await self._reload_element_with_links(element.id)

        row = rows[0]
        # Split the Parquet row into canonical quantity / property buckets so
        # downstream unit-sync logic (_sync_boq_quantity_from_links) can find
        # Area/Volume/Length values. The row layout varies by Revit category
        # so we match case-insensitively on common keys.
        qty_key_map = {
            "area": "area_m2",
            "volume": "volume_m3",
            "length": "length_m",
            "width": "width_m",
            "height": "height_m",
            "perimeter": "perimeter_m",
            "weight": "weight_kg",
        }
        quantities: dict[str, Any] = {}
        properties: dict[str, Any] = {}
        for raw_key, raw_val in row.items():
            if raw_val is None or raw_val == "":
                continue
            lower = str(raw_key).strip().lower()
            target = None
            for needle, canonical in qty_key_map.items():
                if needle == lower or lower.endswith(f" {needle}") or lower.endswith(f"_{needle}"):
                    target = canonical
                    break
            if target is not None:
                try:
                    quantities[target] = float(raw_val)
                except (TypeError, ValueError):
                    properties[str(raw_key)] = raw_val
            else:
                properties[str(raw_key)] = raw_val

        element = BIMElement(
            model_id=model_id,
            stable_id=str(ref),
            mesh_ref=str(ref),
            element_type=str(row.get("category") or row.get("Category") or "Unknown"),
            name=str(row.get("name") or row.get("Name") or row.get("Type") or f"Element {ref}"),
            storey=str(row.get("level") or row.get("Level") or "") or None,
            discipline=str(row.get("discipline") or row.get("Discipline") or "") or None,
            properties=properties,
            quantities=quantities,
            metadata_={"source": "parquet_lazy_create"},
        )
        element = await self.element_repo.create(element)
        await self.session.flush()
        logger.info(
            "Lazy-created BIMElement id=%s model=%s ref=%s (source=parquet)",
            element.id,
            model_id,
            ref,
        )
        return await self._reload_element_with_links(element.id)

    async def bulk_import_elements(
        self,
        model_id: uuid.UUID,
        elements_data: list[BIMElementCreate],
    ) -> list[BIMElement]:
        """Bulk import elements for a model (from CAD pipeline results).

        Replaces all existing elements for the model and updates
        element_count on the model record.
        """
        model = await self.get_model(model_id)

        from app.modules.schedule.element_identity import identity_key

        # Capture existing element ids so we can emit element.deleted
        # events for the vector store before wiping them.
        existing_ids_stmt = select(BIMElement.id, BIMElement.stable_id, BIMElement.properties).where(
            BIMElement.model_id == model_id
        )
        existing_rows = (await self.session.execute(existing_ids_stmt)).all()
        existing_ids = [row[0] for row in existing_rows]
        old_key = {str(row[0]): identity_key(row[1], row[2]) for row in existing_rows}

        # Delete existing elements
        deleted = await self.element_repo.delete_all_for_model(model_id)
        if deleted:
            logger.info("Deleted %d existing elements for model %s", deleted, model_id)

        for old_id in existing_ids:
            await _safe_publish(
                "bim_hub.element.deleted",
                {
                    "element_id": str(old_id),
                    "model_id": str(model_id),
                    "project_id": str(model.project_id) if model.project_id else None,
                },
            )

        # Create new elements
        elements = [
            BIMElement(
                model_id=model_id,
                stable_id=e.stable_id,
                element_type=e.element_type,
                name=e.name,
                storey=e.storey,
                discipline=e.discipline,
                properties=e.properties,
                quantities=e.quantities,
                geometry_hash=e.geometry_hash,
                bounding_box=e.bounding_box,
                mesh_ref=e.mesh_ref,
                lod_variants=e.lod_variants,
                metadata_=e.metadata,
            )
            for e in elements_data
        ]
        created = await self.element_repo.bulk_create(elements)

        # Re-point JSON-array links (Tasks, Activities, Requirements) at the
        # new rows by stable id / IFC GlobalId; ids with no match are dropped.
        # Runs inline on the active session so SQLite write-lock contention
        # can not bite us.
        new_by_key = {k: str(e.id) for e in created if (k := identity_key(e.stable_id, e.properties))}
        remap = {old: new_by_key[k] for old, k in old_key.items() if k in new_by_key}
        relink = await _strip_orphaned_bim_links(
            self.session,
            [str(eid) for eid in existing_ids],
            model.project_id,
            remap=remap,
        )
        if relink["rematched"] or relink["lost"]:
            await _safe_publish(
                "bim_hub.links.rematched",
                {
                    "model_id": str(model_id),
                    "project_id": str(model.project_id) if model.project_id else None,
                    "rematched": relink["rematched"],
                    "lost": relink["lost"],
                },
            )

        for elem in created:
            await _safe_publish(
                "bim_hub.element.created",
                {
                    "element_id": str(elem.id),
                    "model_id": str(model_id),
                    "project_id": str(model.project_id) if model.project_id else None,
                },
            )

        # Compute unique storeys
        storeys = {e.storey for e in created if e.storey}

        # Eagerly capture the model name and the freshly-assigned
        # element PKs BEFORE ``update_fields`` - the repository helper
        # calls ``session.expire_all()`` which invalidates every mapped
        # instance in this session (including ``model`` and every row
        # we just created).  Attribute access after expire triggers a
        # lazy reload that needs a greenlet context, and under the
        # async HTTP test harness that lazy load raises
        # ``MissingGreenlet`` while building the response.
        model_name = model.name
        created_ids = [elem.id for elem in created]

        # Update model counts
        extra: dict[str, Any] = {}
        if relink["rematched"] or relink["lost"]:
            extra["metadata_"] = {**(model.metadata_ or {}), "link_relink": dict(relink)}
        await self.model_repo.update_fields(
            model_id,
            element_count=len(created),
            storey_count=len(storeys),
            status="active",
            **extra,
        )

        # Re-fetch the newly-created elements in a single round trip so
        # callers receive non-expired ORM instances that Pydantic can
        # serialise without lazy loads. The model holds exactly these rows
        # now; filtering by id put one bind per element in the query, past
        # PostgreSQL's 32 767 limit on a 50 000-element model.
        refresh_stmt = (
            select(BIMElement).where(BIMElement.model_id == model_id).options(selectinload(BIMElement.boq_links))
        )
        refreshed = list((await self.session.execute(refresh_stmt)).scalars().all())
        # Preserve the insertion order the caller requested - the IN
        # filter above returns in arbitrary order.
        order_index = {rid: idx for idx, rid in enumerate(created_ids)}
        refreshed.sort(key=lambda e: order_index.get(e.id, len(order_index)))

        logger.info(
            "Bulk imported %d elements for model %s (%d storeys)",
            len(refreshed),
            model_name,
            len(storeys),
        )
        return refreshed

    # ── BOQ Links ────────────────────────────────────────────────────────────

    async def list_links_for_position(
        self,
        boq_position_id: uuid.UUID,
    ) -> list[BOQElementLink]:
        """List all BIM element links for a BOQ position."""
        return await self.link_repo.list_by_boq_position(boq_position_id)

    async def list_links_for_model(
        self,
        model_id: uuid.UUID,
    ) -> list[dict[str, Any]]:
        """Aggregate BOQ links for every element in a model.

        Returns one row per ``(boq_position_id, link_type, confidence)`` with
        the full list of linked BIM element UUIDs and a handful of position
        fields. Powers the BIM viewer's "Linked BOQ" side-panel, which needs
        the totals across the whole model - not just the 2000-element page
        the enriched elements endpoint returns.
        """
        stmt = (
            select(
                BOQElementLink.boq_position_id,
                BOQElementLink.bim_element_id,
                BOQElementLink.link_type,
                BOQElementLink.confidence,
                Position.boq_id,
                Position.ordinal,
                Position.description,
                Position.quantity,
                Position.unit,
                Position.unit_rate,
                Position.total,
            )
            .join(BIMElement, BIMElement.id == BOQElementLink.bim_element_id)
            .join(Position, Position.id == BOQElementLink.boq_position_id)
            .where(BIMElement.model_id == model_id)
        )
        result = await self.session.execute(stmt)
        rows = result.all()

        # Aggregate by (position_id, link_type, confidence) - matches how the
        # panel groups visually. A position with both ``manual`` and
        # ``rule_based`` links shows as two rows, which is what the user
        # expects to see.
        agg: dict[tuple[uuid.UUID, str, str | None], dict[str, Any]] = {}
        for row in rows:
            key = (row.boq_position_id, row.link_type, row.confidence)
            entry = agg.get(key)
            if entry is None:
                entry = {
                    "boq_position_id": row.boq_position_id,
                    "boq_id": row.boq_id,
                    "boq_position_ordinal": row.ordinal,
                    "boq_position_description": row.description,
                    "boq_position_quantity": _safe_float(row.quantity),
                    "boq_position_unit": row.unit,
                    # v3 §10 - pass money values as their raw 4dp string so
                    # Pydantic Decimal coercion is exact (not float-rounded).
                    "boq_position_unit_rate": (
                        str(row.unit_rate) if row.unit_rate is not None and str(row.unit_rate).strip() else None
                    ),
                    "boq_position_total": (
                        str(row.total) if row.total is not None and str(row.total).strip() else None
                    ),
                    "link_type": row.link_type,
                    "confidence": row.confidence,
                    "element_ids": [],
                }
                agg[key] = entry
            entry["element_ids"].append(row.bim_element_id)

        return list(agg.values())

    async def link_check(self, model_id: uuid.UUID) -> dict[str, Any]:
        """Coverage of one model in the bill, run through the ``bim_link`` rules.

        Counts elements linked to no position (per element type), and lists
        the positions bound to the model with their live link count and the
        status of their last quantity sync. Three aggregate queries, whatever
        the model size.
        """
        from app.core.validation.cost_gate import finding, run_rule_set  # noqa: PLC0415
        from app.modules.bim_hub.validators import BIM_LINK_RULE_SET  # noqa: PLC0415

        model = await self.get_model(model_id)
        linked_exists = select(BOQElementLink.id).where(BOQElementLink.bim_element_id == BIMElement.id).exists()
        unlinked_rows = (
            await self.session.execute(
                select(BIMElement.element_type, func.count(BIMElement.id))
                .where(BIMElement.model_id == model_id, ~linked_exists)
                .group_by(BIMElement.element_type)
                .order_by(func.count(BIMElement.id).desc())
            )
        ).all()
        element_total = int(
            (
                await self.session.execute(select(func.count(BIMElement.id)).where(BIMElement.model_id == model_id))
            ).scalar_one()
        )
        link_counts = dict(
            (
                await self.session.execute(
                    select(BOQElementLink.boq_position_id, func.count(BOQElementLink.id))
                    .join(BIMElement, BIMElement.id == BOQElementLink.bim_element_id)
                    .where(BIMElement.model_id == model_id)
                    .group_by(BOQElementLink.boq_position_id)
                )
            ).all()
        )
        pos_rows = (
            await self.session.execute(
                select(Position.id, Position.ordinal, Position.unit, Position.metadata_).where(
                    or_(Position.cad_model_id == str(model_id), Position.id.in_(list(link_counts)))
                )
            )
        ).all()
        positions = []
        for pid, ordinal, unit, meta in pos_rows:
            record = (meta or {}).get("bim_link_quantity") if isinstance(meta, dict) else None
            record = record if isinstance(record, dict) else {}
            positions.append(
                {
                    "id": str(pid),
                    "ordinal": ordinal,
                    "unit": unit,
                    "linked": int(link_counts.get(pid, 0)),
                    "status": record.get("status") or "",
                    "manual_kept": bool(record.get("manual_kept")),
                }
            )
        unlinked = [{"element_type": t or "", "count": int(n)} for t, n in unlinked_rows]
        data = {
            "model": {"id": str(model.id), "name": model.name, "version": model.version},
            "unlinked_by_type": unlinked,
            "positions": positions,
        }
        report = await run_rule_set(
            BIM_LINK_RULE_SET,
            data,
            target_type="bim_model",
            target_id=str(model_id),
            project_id=str(model.project_id),
        )
        return {
            "model_id": str(model.id),
            "element_total": element_total,
            "unlinked_total": sum(r["count"] for r in unlinked),
            "unlinked_by_type": unlinked,
            "positions": positions,
            "findings": [finding(r) for r in [*report.errors, *report.warnings]],
        }

    async def unlinked_element_ids(self, model_id: uuid.UUID) -> list[str]:
        """Ids of the model's elements linked to no BOQ position, for highlighting in the viewer."""
        linked_exists = select(BOQElementLink.id).where(BOQElementLink.bim_element_id == BIMElement.id).exists()
        rows = await self.session.execute(
            select(BIMElement.id).where(BIMElement.model_id == model_id, ~linked_exists).order_by(BIMElement.stable_id)
        )
        return [str(r) for r in rows.scalars().all()]

    async def completeness_report(
        self,
        project_id: uuid.UUID,
        *,
        model_id: uuid.UUID | None = None,
        boq_id: uuid.UUID | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Both directions of the model/bill link in one report.

        Per model: elements linked to no position. Per project: measurable
        positions (section rows excluded) linked to no element - to no element
        of ``model_id`` when one is selected. Lists are cut at ``limit``; the
        totals are exact.
        """
        from app.modules.boq.service import _is_section  # noqa: PLC0415

        model_q = select(BIMModel).where(BIMModel.project_id == project_id)
        if model_id is not None:
            model_q = model_q.where(BIMModel.id == model_id)
        models = (await self.session.execute(model_q.order_by(BIMModel.name, BIMModel.version))).scalars().all()

        linked_exists = select(BOQElementLink.id).where(BOQElementLink.bim_element_id == BIMElement.id).exists()
        model_rows: list[dict[str, Any]] = []
        for model in models:
            total = int(
                (
                    await self.session.execute(select(func.count(BIMElement.id)).where(BIMElement.model_id == model.id))
                ).scalar_one()
            )
            by_type = (
                await self.session.execute(
                    select(BIMElement.element_type, func.count(BIMElement.id))
                    .where(BIMElement.model_id == model.id, ~linked_exists)
                    .group_by(BIMElement.element_type)
                    .order_by(func.count(BIMElement.id).desc(), BIMElement.element_type)
                )
            ).all()
            sample = (
                await self.session.execute(
                    select(BIMElement.id, BIMElement.stable_id, BIMElement.name, BIMElement.element_type)
                    .where(BIMElement.model_id == model.id, ~linked_exists)
                    .order_by(BIMElement.stable_id)
                    .limit(limit)
                )
            ).all()
            unlinked = sum(int(n) for _t, n in by_type)
            model_rows.append(
                {
                    "model_id": str(model.id),
                    "name": model.name,
                    "version": model.version,
                    "element_total": total,
                    "unlinked_total": unlinked,
                    "unlinked_by_type": [{"element_type": t or "", "count": int(n)} for t, n in by_type],
                    "unlinked_elements": [
                        {"id": str(i), "stable_id": sid, "name": nm or "", "element_type": et or ""}
                        for i, sid, nm, et in sample
                    ],
                }
            )

        pos_q = select(Position).join(BOQ, BOQ.id == Position.boq_id).where(BOQ.project_id == project_id)
        if boq_id is not None:
            pos_q = pos_q.where(BOQ.id == boq_id)
        all_positions = (
            (await self.session.execute(pos_q.order_by(BOQ.name, Position.sort_order, Position.ordinal)))
            .scalars()
            .all()
        )
        measurable = [p for p in all_positions if not _is_section(p)]
        # NOT EXISTS, not IN (ids): asyncpg caps a statement at 32767 parameters.
        position_link = select(BOQElementLink.id).where(BOQElementLink.boq_position_id == Position.id)
        if model_id is not None:
            position_link = position_link.join(BIMElement, BIMElement.id == BOQElementLink.bim_element_id).where(
                BIMElement.model_id == model_id
            )
        unlinked_ids = set(
            (await self.session.execute(pos_q.with_only_columns(Position.id).where(~position_link.exists())))
            .scalars()
            .all()
        )
        missing = [p for p in measurable if p.id in unlinked_ids]

        element_total = sum(m["element_total"] for m in model_rows)
        element_unlinked = sum(m["unlinked_total"] for m in model_rows)
        return {
            "project_id": str(project_id),
            "elements": {
                "total": element_total,
                "unlinked": element_unlinked,
                "coverage_pct": _pct(element_total - element_unlinked, element_total),
                "models": model_rows,
            },
            "positions": {
                "total": len(measurable),
                "unlinked": len(missing),
                "coverage_pct": _pct(len(measurable) - len(missing), len(measurable)),
                "items": [
                    {
                        "id": str(p.id),
                        "boq_id": str(p.boq_id),
                        "ordinal": p.ordinal,
                        "description": p.description,
                        "unit": p.unit,
                    }
                    for p in missing[:limit]
                ],
            },
        }

    async def restore_model_quantity(self, position_id: uuid.UUID) -> dict[str, Any]:
        """Drop a kept manual quantity, take the model figure again, and return the new quantity with its provenance."""
        pos = await self.session.get(Position, position_id)
        if pos is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BOQ position not found")
        meta = dict(pos.metadata_ or {})
        record = meta.get("bim_link_quantity")
        if isinstance(record, dict):
            meta["bim_link_quantity"] = {**record, "applied_quantity": None, "manual_kept": False}
            pos.metadata_ = meta
            await self.session.flush()
        await self._sync_boq_quantity_from_links(position_id)
        await self.session.refresh(pos)
        record = (pos.metadata_ or {}).get("bim_link_quantity")
        return {
            "position_id": str(pos.id),
            "quantity": pos.quantity,
            "unit": pos.unit,
            "provenance": record if isinstance(record, dict) else None,
        }

    async def create_link(
        self,
        data: BOQElementLinkCreate,
        user_id: str | None = None,
    ) -> BOQElementLink:
        """Create a link between a BOQ position and a BIM element.

        Also mirrors the BIM element id into ``Position.cad_element_ids``
        so legacy consumers that read that JSON array stay in sync with
        the canonical ``oe_bim_boq_link`` table.
        """
        # Verify element exists
        element = await self.element_repo.get(data.bim_element_id)
        if element is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM element not found",
            )

        # Idempotency guard. ``oe_bim_boq_link`` has a UNIQUE constraint on
        # (boq_position_id, bim_element_id). Re-linking the same element to a
        # position it is already linked to (the user clicks "Add to BOQ" twice,
        # or a group/bulk link includes an already-linked element) would
        # otherwise hit that constraint on flush and surface as a raw 500
        # "Internal server error". Return a clean 409 instead - the frontend
        # treats a 409 whose message contains "already" as a no-op so bulk
        # linking stays idempotent.
        existing = next(
            (
                lnk
                for lnk in await self.link_repo.list_by_boq_position(data.boq_position_id)
                if lnk.bim_element_id == data.bim_element_id
            ),
            None,
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This BIM element is already linked to that BOQ position",
            )

        link = BOQElementLink(
            boq_position_id=data.boq_position_id,
            bim_element_id=data.bim_element_id,
            link_type=data.link_type,
            confidence=data.confidence,
            rule_id=data.rule_id,
            created_by=user_id,
            metadata_=data.metadata,
        )
        try:
            link = await self.link_repo.create(link)
        except IntegrityError as exc:
            # Lost a race with a concurrent writer that inserted the same
            # (position, element) pair between our pre-check and flush. Roll
            # back the failed flush and report the same friendly 409.
            await self.session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This BIM element is already linked to that BOQ position",
            ) from exc

        # Keep Position.cad_element_ids in sync (legacy JSON mirror) and record
        # the element's owning model on the position (Issue #347).
        await self._append_cad_element_id(
            data.boq_position_id,
            data.bim_element_id,
            model_id=element.model_id,
        )

        # Auto-populate BOQ position quantity from linked element quantities.
        await self._sync_boq_quantity_from_links(data.boq_position_id)

        logger.info(
            "BOQ-BIM link created: pos=%s elem=%s type=%s",
            data.boq_position_id,
            data.bim_element_id,
            data.link_type,
        )
        return link

    async def create_links_bulk(
        self,
        boq_position_id: uuid.UUID,
        elements: Sequence[BIMElement],
        *,
        link_type: str = "manual",
        confidence: str | None = None,
        user_id: str | None = None,
    ) -> tuple[int, int]:
        """Link many elements to one BOQ position in one transaction.

        Elements already linked to the position are skipped, so the call is
        idempotent. The ``cad_element_ids`` mirror and the quantity sync run
        once for the whole batch instead of once per element.

        Args:
            boq_position_id: Target BOQ position (access already verified).
            elements: Elements to link (access already verified).
            link_type: Stored link type.
            confidence: Stored confidence label.
            user_id: Creator recorded on each link.

        Returns:
            ``(created, skipped)`` counts.
        """
        existing = {lnk.bim_element_id for lnk in await self.link_repo.list_by_boq_position(boq_position_id)}
        created_elements: list[BIMElement] = []
        skipped = 0
        seen: set[uuid.UUID] = set()
        for element in elements:
            if element.id in existing or element.id in seen:
                skipped += 1
                continue
            seen.add(element.id)
            self.session.add(
                BOQElementLink(
                    boq_position_id=boq_position_id,
                    bim_element_id=element.id,
                    link_type=link_type,
                    confidence=confidence,
                    created_by=user_id,
                )
            )
            created_elements.append(element)
        if not created_elements:
            return 0, skipped
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Some of these BIM elements were linked to that BOQ position at the same time; retry",
            ) from exc

        pos = await self.session.get(Position, boq_position_id)
        if pos is not None:
            current = list(pos.cad_element_ids or [])
            known = set(current)
            for element in created_elements:
                elem_str = str(element.id)
                if elem_str not in known:
                    current.append(elem_str)
                    known.add(elem_str)
            pos.cad_element_ids = current
            if getattr(pos, "cad_model_id", None) is None:
                pos.cad_model_id = str(created_elements[0].model_id)
            await self.session.flush()

        await self._sync_boq_quantity_from_links(boq_position_id)
        logger.info(
            "BOQ-BIM bulk link: pos=%s created=%d skipped=%d",
            boq_position_id,
            len(created_elements),
            skipped,
        )
        return len(created_elements), skipped

    async def delete_link(self, link_id: uuid.UUID) -> None:
        """Delete a BOQ-BIM link and drop the mirrored id from the position."""
        link = await self.link_repo.get(link_id)
        if link is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BOQ-BIM link not found",
            )
        position_id = link.boq_position_id
        element_id = link.bim_element_id
        await self.link_repo.delete(link_id)

        # Remove the mirrored id from Position.cad_element_ids.
        await self._remove_cad_element_id(position_id, element_id)

        # Re-sync BOQ position quantity after link removal.
        await self._sync_boq_quantity_from_links(position_id)

        logger.info("BOQ-BIM link deleted: %s", link_id)

    # ── cad_element_ids sync helpers ─────────────────────────────────────

    async def _append_cad_element_id(
        self,
        position_id: uuid.UUID,
        element_id: uuid.UUID,
        model_id: uuid.UUID | None = None,
    ) -> None:
        """Append ``element_id`` to ``Position.cad_element_ids`` if missing.

        Initialises the array when the column is NULL (legacy rows) and
        skips duplicates. When ``model_id`` is supplied and the position has
        no owning model yet, records it in ``Position.cad_model_id`` (Issue
        #347) so the BOQ "pick quantity from BIM" picker resolves this row
        against the right model in a multi-model project. First link wins -
        an existing ``cad_model_id`` is left untouched. No-op when the
        position no longer exists - the caller is responsible for verifying
        position existence beforehand.
        """
        pos = await self.session.get(Position, position_id)
        if pos is None:
            return
        changed = False
        current = list(pos.cad_element_ids or [])
        elem_str = str(element_id)
        if elem_str not in current:
            current.append(elem_str)
            pos.cad_element_ids = current
            changed = True
        # Issue #347: bind the position to the element's owning model on first
        # link. Nullable + first-link-wins keeps legacy / single-model rows on
        # the pre-#347 project-level fallback.
        if model_id is not None and getattr(pos, "cad_model_id", None) is None:
            pos.cad_model_id = str(model_id)
            changed = True
        if changed:
            # Re-assign to force SQLAlchemy to notice the mutation on JSON.
            await self.session.flush()

    async def _sync_boq_quantity_from_links(
        self,
        position_id: uuid.UUID,
        *,
        unrecorded_quantity_is_manual: bool = False,
    ) -> None:
        """Recompute ``Position.quantity`` from the linked elements and record how.

        The figure comes from :func:`app.modules.bim_hub.link_quantity.link_quantity`:
        count units count elements (E-XMOD-003), geometric units sum the
        dimensionally right SI key and convert it by an exact Decimal factor
        (kg -> t divides by 1000, D-TKC-005; m -> ft, m2 -> sf, m3 -> cy ...).
        A unit of no known dimension, or elements with no value for it, leave
        the quantity alone (D-TKC-028) and the provenance says why.

        The provenance lands in ``Position.metadata["bim_link_quantity"]``:
        models and versions, element count, keys used, factor, formula and the
        ids that carried no value. A quantity the estimator edited after the
        model last set it is kept; the model figure is recorded beside it as
        ``model_quantity`` with ``manual_kept`` so the difference stays visible.
        Elements are read in one query, never one per link.

        ``unrecorded_quantity_is_manual``: a non-zero quantity on a position the
        model never set (no previous record) counts as the estimator's own and is
        kept; rules linking into an existing position pass it.
        """
        pos = await self.session.get(Position, position_id)
        if pos is None:
            return
        # A section linked to elements (Issue #592) stays a section: a quantity
        # written here would turn it into a priced line. Its lines take their
        # quantities from its elements through inherit quantity links.
        from app.modules.boq.service import _is_section

        if _is_section(pos):
            return

        rows = (
            await self.session.execute(
                select(BIMElement.stable_id, BIMElement.quantities, BIMModel.id, BIMModel.name, BIMModel.version)
                .join(BOQElementLink, BOQElementLink.bim_element_id == BIMElement.id)
                .join(BIMModel, BIMModel.id == BIMElement.model_id)
                .where(BOQElementLink.boq_position_id == position_id)
            )
        ).all()
        if not rows:
            return

        unit = normalize_unit_token(pos.unit)
        result = link_quantity(unit, ((r[0], r[1]) for r in rows), count_units=_COUNT_UNITS)
        models: dict[str, dict[str, Any]] = {}
        for r in rows:
            entry = models.setdefault(str(r[2]), {"model_id": str(r[2]), "name": r[3], "version": r[4], "elements": 0})
            entry["elements"] += 1

        meta = dict(pos.metadata_ or {})
        previous = meta.get("bim_link_quantity") if isinstance(meta.get("bim_link_quantity"), dict) else None
        record = result.as_record()
        record["models"] = list(models.values())
        record["computed_at"] = datetime.now(UTC).isoformat()

        manual_kept = False
        if result.quantity is not None and previous and previous.get("applied_quantity") is not None:
            try:
                manual_kept = Decimal(str(pos.quantity or "0")) != Decimal(str(previous["applied_quantity"]))
            except (InvalidOperation, TypeError, ValueError):
                manual_kept = True
        elif result.quantity is not None and previous and previous.get("manual_kept"):
            manual_kept = True  # an override kept earlier stays until a person restores the model figure
        elif result.quantity is not None and previous is None and unrecorded_quantity_is_manual:
            try:
                current = Decimal(str(pos.quantity or "0"))
            except (InvalidOperation, TypeError, ValueError):
                current = Decimal(0)
            manual_kept = current != 0 and current != result.quantity
        record["manual_kept"] = manual_kept

        if result.quantity is not None and result.quantity > 0 and not manual_kept:
            pos.quantity = str(result.quantity)
            record["applied_quantity"] = str(result.quantity)
            try:
                rate = Decimal(pos.unit_rate or "0")
                pos.total = str((result.quantity * rate).quantize(Decimal("0.01")))
            except (InvalidOperation, TypeError, ValueError):
                pass
        else:
            record["model_quantity"] = None if result.quantity is None else str(result.quantity)
            if previous and previous.get("applied_quantity") is not None:
                record["applied_quantity"] = previous["applied_quantity"]
        meta["bim_link_quantity"] = record
        pos.metadata_ = meta
        await self.session.flush()
        logger.info(
            "BOQ position %s quantity from %d linked BIM element(s): status=%s quantity=%s manual_kept=%s",
            position_id,
            len(rows),
            result.status,
            result.quantity,
            manual_kept,
        )

    async def _remove_cad_element_id(
        self,
        position_id: uuid.UUID,
        element_id: uuid.UUID,
    ) -> None:
        """Remove ``element_id`` from ``Position.cad_element_ids`` if present."""
        pos = await self.session.get(Position, position_id)
        if pos is None:
            return
        current = list(pos.cad_element_ids or [])
        elem_str = str(element_id)
        if elem_str in current:
            current.remove(elem_str)
            pos.cad_element_ids = current
            await self.session.flush()

    # ── Quantity Maps ────────────────────────────────────────────────────────

    async def list_quantity_maps(
        self,
        *,
        project_ids: set[uuid.UUID] | None,
        offset: int = 0,
        limit: int = 100,
    ) -> tuple[list[BIMQuantityMap], int]:
        """List quantity mapping rules visible to the caller.

        ``project_ids`` is the caller's accessible-project set (``None`` for
        admins / unrestricted). Project-scoped rules belonging to other
        tenants are excluded; ``project_id IS NULL`` rows (global templates)
        remain visible to everyone.
        """
        return await self.qmap_repo.list_scoped(project_ids=project_ids, offset=offset, limit=limit)

    async def create_quantity_map(
        self,
        data: BIMQuantityMapCreate,
    ) -> BIMQuantityMap:
        """Create a new quantity mapping rule."""
        await self._check_rule_group(data.project_id, data.metadata)
        qmap = BIMQuantityMap(
            org_id=data.org_id,
            project_id=data.project_id,
            name=data.name,
            name_translations=data.name_translations,
            element_type_filter=data.element_type_filter,
            property_filter=data.property_filter,
            quantity_source=data.quantity_source,
            multiplier=data.multiplier,
            unit=data.unit,
            waste_factor_pct=data.waste_factor_pct,
            boq_target=data.boq_target,
            is_active=data.is_active,
            metadata_=data.metadata,
        )
        qmap = await self.qmap_repo.create(qmap)
        logger.info("Quantity map created: %s (source=%s)", data.name, data.quantity_source)
        return qmap

    async def _check_rule_group(self, project_id: uuid.UUID | None, metadata: dict[str, Any] | None) -> None:
        """Refuse a rule fed by a saved group that is not one of its project's groups.

        A rule without a project is a template for every project and cannot
        name one project's group.
        """
        raw = (metadata or {}).get("element_group_id")
        if raw is None or raw == "":
            return
        group_id = rule_element_group_id(SimpleNamespace(element_group_id=raw))
        group = await self.session.get(BIMElementGroup, group_id) if group_id is not None else None
        if group is None or project_id is None or group.project_id != project_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "code": "bim_rules.group_not_found",
                    "message": translate("bim_rules.group_not_found", locale=get_locale()),
                },
            )

    async def update_quantity_map(
        self,
        map_id: uuid.UUID,
        data: BIMQuantityMapUpdate,
    ) -> BIMQuantityMap:
        """Update a quantity mapping rule."""
        existing = await self.qmap_repo.get(map_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Quantity map rule not found",
            )

        fields = data.model_dump(exclude_unset=True)
        if isinstance(fields.get("metadata"), dict) and "element_group_id" in fields["metadata"]:
            await self._check_rule_group(existing.project_id, fields["metadata"])
        if "metadata" in fields:
            _incoming = fields.pop("metadata")
            fields["metadata_"] = (
                {**(getattr(existing, "metadata_", None) or {}), **_incoming}
                if isinstance(_incoming, dict)
                else _incoming
            )

        if not fields:
            return existing

        await self.qmap_repo.update_fields(map_id, **fields)
        updated = await self.qmap_repo.get(map_id)
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Quantity map rule not found after update",
            )
        return updated

    async def apply_quantity_maps(
        self,
        request: QuantityMapApplyRequest,
    ) -> QuantityMapApplyResult:
        """Read-only preview, or atomic Apply bound to that preview's fingerprint."""
        from app.modules.bim_hub.quantity_previews import apply_with_preview

        return await apply_with_preview(self, request)

    async def _apply_quantity_maps(
        self,
        request: QuantityMapApplyRequest,
        *,
        prepared: tuple,
    ) -> QuantityMapApplyResult:
        """Apply quantity mapping rules to all elements in a model.

        Two modes, selected by ``request.dry_run``:

        **dry_run=True (default)** - compute and return a preview only.
            No ``BOQElementLink`` rows and no ``Position`` rows are created.
            ``links_created`` and ``positions_created`` stay at 0.

        **dry_run=False** - actually persist the result:
            * For every rule with a resolvable ``boq_target``, create a
              ``BOQElementLink`` (link_type="rule_based", confidence="high",
              rule_id=rule.id) for each matched element, skipping any
              (position_id, element_id) pair that already exists.
            * If a rule's ``boq_target`` does not resolve to an existing
              position **and** the target dict has ``auto_create: True``,
              a new ``Position`` is inserted into the run's target bill
              with quantity = Σ(adjusted quantity across matched elements)
              and then the links are created against the new position.

        The target bill is ``request.target_boq_id`` when the caller names
        one, and otherwise the project's single unlocked bill. A project
        holding several has no default: the apply is refused with 409 and the
        candidates rather than writing priced positions into whichever bill
        happens to be oldest. A dry run reports the same fact as
        ``target_boq_ambiguous`` instead of raising, since it writes nothing.

        Raises:
            HTTPException: 409 when a rule would auto-create a position and
                the project cannot say which bill it belongs in.
            * The guarded public method owns one savepoint for all rules;
              any failure rolls the whole Apply back.
            * Also keeps ``Position.cad_element_ids`` in sync via
              ``_append_cad_element_id``.
        """
        model, elements, rules, subjects = prepared

        # ── Step 1: compute matches per rule (same math regardless of
        # dry_run so the preview stays identical across modes). ───────────
        # Tracks (element, rule) pairs that fired the rule but were
        # then dropped because the quantity could not be extracted -
        # most often because the element is missing the property the
        # rule reads.  We surface this in the result so the dry-run
        # preview can show *why* a population is smaller than expected
        # instead of silently dropping rows.
        per_rule_matches: dict[uuid.UUID, list[tuple[BIMElement, Decimal, Decimal]]] = {}
        # Per-rule count of elements that matched the filter but yielded no
        # usable quantity. Combined with the match count it gives a match
        # quality ratio we stamp onto the auto-created Position as a
        # confidence score (AI-augmented, human-confirmed provenance).
        per_rule_skips: dict[uuid.UUID, int] = {}
        results: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        matched_element_ids: set[uuid.UUID] = set()

        # One engine for apply (dry run or not) and the unsaved-rule preview,
        # see _evaluate_rules: rules read a copy with the properties the 30-key
        # cap left out, filled from the sidecar; writes below use the row.
        for element, rule, outcome in await self._evaluate_rules(elements, rules, subjects=subjects):
            if outcome.skip_reason is not None:
                per_rule_skips[rule.id] = per_rule_skips.get(rule.id, 0) + 1
                skipped.append(
                    {
                        "element_id": str(element.id),
                        "stable_id": element.stable_id,
                        "element_type": element.element_type,
                        "rule_id": str(rule.id),
                        "rule_name": rule.name,
                        "quantity_source": rule.quantity_source,
                        "reason": outcome.skip_reason,
                        "detail": outcome.detail,
                    }
                )
                continue
            qty, adjusted = outcome.raw, outcome.adjusted

            per_rule_matches.setdefault(rule.id, []).append((element, qty, adjusted))
            matched_element_ids.add(element.id)

            results.append(
                {
                    "element_id": str(element.id),
                    "stable_id": element.stable_id,
                    "element_type": element.element_type,
                    "rule_id": str(rule.id),
                    "rule_name": rule.name,
                    "quantity_source": rule.quantity_source,
                    "raw_quantity": float(qty),
                    "adjusted_quantity": float(adjusted),
                    "unit": rule.unit,
                    "boq_target": rule.boq_target,
                }
            )

        matched_elements = len(matched_element_ids)
        rules_applied = sum(1 for matches in per_rule_matches.values() if matches)
        links_created = 0
        positions_created = 0
        rules_by_id = {rule.id: rule for rule in rules}

        # ── Step 1b: decide once which bill auto-created positions land in ─
        # This is a property of the run, not of a rule, and it is settled here
        # rather than inside ``_auto_create_position_for_rule`` for two
        # reasons. It used to be settled per rule by "the oldest bill in the
        # project", which on a project holding two wrote priced positions into
        # whichever was created first and never looked at the lock. And the
        # per-rule savepoint below swallows every exception by design, so a
        # refusal raised in there would be logged and forgotten - exactly the
        # silence the guess had.
        auto_create_boq: BOQ | None = None
        target_boq_ambiguous = False
        if await self._run_needs_auto_create_boq(per_rule_matches, rules_by_id, model):
            try:
                auto_create_boq = await require_project_boq(
                    self.session,
                    model.project_id,
                    request.target_boq_id,
                    writable=True,
                    allow_missing=True,
                )
            except BOQTargetRefused as exc:
                explicit = request.target_boq_id is not None
                if request.dry_run and not explicit:
                    # A preview writes nothing, so it has nothing to refuse;
                    # what it owes the caller is the truth that the apply will
                    # not pick a bill for them. A caller who named a bill and
                    # named it wrong is told at once, dry run or not, because
                    # that is their own input being wrong.
                    target_boq_ambiguous = True
                    logger.info(
                        "Quantity-map preview on project %s cannot name a bill for auto-created positions (%s)",
                        model.project_id,
                        exc.reason,
                    )
                else:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=exc.detail,
                    ) from exc

        # ── Step 2: persist (only when dry_run is False) ───────────────
        if not request.dry_run and per_rule_matches:
            for rule_id, matches in per_rule_matches.items():
                rule = rules_by_id.get(rule_id)
                if rule is None or not matches:
                    continue

                confidence = self._match_quality_confidence(
                    matched=len(matches),
                    skipped=per_rule_skips.get(rule_id, 0),
                )
                created_links, created_positions = await self._persist_rule_matches(
                    rule=rule,
                    model=model,
                    matches=matches,
                    confidence=confidence,
                    auto_create_boq=auto_create_boq,
                )
                links_created += created_links
                positions_created += created_positions

        # Surface skip count alongside match counts so operators can
        # tell at-a-glance whether the population is honest.  A high
        # skip count almost always means the rule's ``quantity_source``
        # is wrong or the IFC export is missing a column.
        if skipped:
            logger.warning(
                "Quantity maps: %d (element, rule) pair(s) skipped on "
                "model %s - most common reason is a missing property "
                "(rule expects something the BIM export did not provide). "
                "First skipped pair: %s",
                len(skipped),
                model.name,
                skipped[0],
            )

        logger.info(
            "Quantity maps applied: %d elements matched, %d rules applied, "
            "%d links created, %d positions created, %d skipped for model "
            "%s (dry_run=%s)",
            matched_elements,
            rules_applied,
            links_created,
            positions_created,
            len(skipped),
            model.name,
            request.dry_run,
        )

        return QuantityMapApplyResult(
            matched_elements=matched_elements,
            rules_applied=rules_applied,
            links_created=links_created,
            positions_created=positions_created,
            skipped_count=len(skipped),
            results=results,
            skipped=skipped,
            target_boq_ambiguous=target_boq_ambiguous,
        )

    async def _run_needs_auto_create_boq(
        self,
        per_rule_matches: dict[uuid.UUID, list[tuple[BIMElement, Decimal, Decimal]]],
        rules_by_id: dict[uuid.UUID, BIMQuantityMap],
        model: BIMModel,
    ) -> bool:
        """Whether this apply run has to know which bill to create positions in.

        Only a rule that both matched something and would fall through to
        ``auto_create`` needs one. A rule whose ``boq_target`` names a position
        that resolves does not, so a project holding two bills is not refused
        over rules that were never going to create anything.

        Args:
            per_rule_matches: Matches computed for each rule in this run.
            rules_by_id: The active rules, keyed by id.
            model: The BIM model being applied, for its project scope.

        Returns:
            True as soon as one rule is found that would auto-create.
        """
        for rule_id, matches in per_rule_matches.items():
            rule = rules_by_id.get(rule_id)
            if rule is None or not matches:
                continue
            target = rule.boq_target if isinstance(rule.boq_target, dict) else {}
            if not target.get("auto_create"):
                continue
            if target.get("position_id") or target.get("position_ordinal"):
                # An explicit position wins when it resolves; only a rule that
                # falls past it into auto-create needs a bill named.
                resolved = await self._resolve_boq_target_position(target=target, project_id=model.project_id)
                if resolved is not None:
                    continue
            return True
        return False

    async def _persist_rule_matches(
        self,
        *,
        rule: BIMQuantityMap,
        model: BIMModel,
        matches: list[tuple[BIMElement, Decimal, Decimal]],
        confidence: str | None = None,
        auto_create_boq: BOQ | None = None,
    ) -> tuple[int, int]:
        """Create BOQElementLink (and optionally a Position) for one rule.

        Called from ``apply_quantity_maps`` inside a savepoint. Returns
        ``(links_created, positions_created)``.

        ``confidence`` is the rule's match-quality bucket (``high`` / ``medium``
        / ``low``); it is stamped onto an auto-created Position as provenance.

        ``auto_create_boq`` is the bill auto-created positions land in, decided
        once for the whole run by the caller. ``None`` means the project has no
        bill to attach to, so a rule that wanted one is skipped.
        """
        if not matches:
            return 0, 0

        target = rule.boq_target or {}
        if not isinstance(target, dict):
            logger.warning("Rule %s has non-dict boq_target; skipping persistence", rule.id)
            return 0, 0

        # ── Resolve the target Position ───────────────────────────────
        position = await self._resolve_boq_target_position(
            target=target,
            project_id=model.project_id,
        )
        existing_target = position is not None
        positions_created = 0

        if position is None:
            if not target.get("auto_create"):
                logger.info(
                    "Rule %s: boq_target unresolved and auto_create is false; skipping",
                    rule.id,
                )
                return 0, 0

            if auto_create_boq is None:
                logger.warning(
                    "Auto-create requested for rule %s but project %s has no bill to attach it to",
                    rule.id,
                    model.project_id,
                )
                return 0, 0

            position = await self._quantity_map_created_position(rule, model, auto_create_boq)
            if position is None:
                position = await self._auto_create_position_for_rule(
                    rule=rule,
                    boq=auto_create_boq,
                    matches=matches,
                    confidence=confidence,
                )
                if position is not None:
                    position.metadata_ = {**(position.metadata_ or {}), "quantity_map_model_id": str(model.id)}
                    positions_created = 1
            if position is None:
                return 0, 0

        # ── Create links for every matched element ────────────────────
        links_created = 0
        existing_elem_ids = await self._existing_link_element_ids(position.id)

        # One insert batch and one cad_element_ids rewrite for the whole rule:
        # a flush and a JSON-array rewrite per element was quadratic in model size.
        new_links: list[BOQElementLink] = []
        for element, _raw, _adjusted in matches:
            if element.id in existing_elem_ids:
                continue  # idempotent - dup UNIQUE would 500 us otherwise
            new_links.append(
                BOQElementLink(
                    boq_position_id=position.id,
                    bim_element_id=element.id,
                    link_type="rule_based",
                    confidence="high",
                    rule_id=str(rule.id),
                    metadata_={},
                )
            )
            existing_elem_ids.add(element.id)
        if new_links:
            self.session.add_all(new_links)
            current = list(position.cad_element_ids or [])
            known = set(current)
            for link in new_links:
                elem_str = str(link.bim_element_id)
                if elem_str not in known:
                    current.append(elem_str)
                    known.add(elem_str)
            position.cad_element_ids = current
            await self.session.flush()
            links_created = len(new_links)
            if existing_target:
                # A position the rule only links into takes the linked elements' figure; a manual one is kept, flagged
                await self._sync_boq_quantity_from_links(position.id, unrecorded_quantity_is_manual=True)

        return links_created, positions_created

    async def _quantity_map_created_position(self, rule: BIMQuantityMap, model: BIMModel, boq: BOQ) -> Position | None:
        """Reuse this rule/model's explicitly created position, never reprice it."""
        rows = (await self.session.execute(select(Position).where(Position.boq_id == boq.id))).scalars().all()
        # Pre-contract positions have rule provenance but no model stamp.
        # Their existing rule links supply that identity without a migration.
        linked = set(
            (
                await self.session.execute(
                    select(BOQElementLink.boq_position_id)
                    .join(BIMElement, BIMElement.id == BOQElementLink.bim_element_id)
                    .where(BIMElement.model_id == model.id, BOQElementLink.rule_id == str(rule.id))
                )
            )
            .scalars()
            .all()
        )
        matches = [
            position
            for position in rows
            if (position.metadata_ or {}).get("auto_created_by_rule") == str(rule.id)
            and (
                (position.metadata_ or {}).get("quantity_map_model_id") == str(model.id)
                or (not (position.metadata_ or {}).get("quantity_map_model_id") and position.id in linked)
            )
        ]
        if len(matches) > 1:
            raise HTTPException(status_code=409, detail={"code": "quantity_preview_ambiguous_position"})
        return matches[0] if matches else None

    async def _resolve_boq_target_position(
        self,
        *,
        target: dict[str, Any],
        project_id: uuid.UUID,
    ) -> Position | None:
        """Look up a Position from a rule's ``boq_target`` dict.

        Supports two lookup keys:
            - ``position_id``: direct UUID lookup (scoped to project).
            - ``position_ordinal``: match by ordinal across the project's
              bills. An ordinal is unique inside one bill but says nothing
              across two, so a match found in more than one bill is a question
              rather than an answer and resolves to ``None``. It used to take
              the first row of an unordered ``LIMIT 1``, which meant the
              database's row order decided which bill a rule wrote into.
        """
        raw_pid = target.get("position_id")
        if raw_pid:
            try:
                pid = uuid.UUID(str(raw_pid))
            except (ValueError, TypeError):
                return None
            pos = await self.session.get(Position, pid)
            if pos is None:
                return None
            # Make sure the position belongs to the same project.
            boq = await self.session.get(BOQ, pos.boq_id)
            if boq is None or boq.project_id != project_id:
                return None
            return pos

        ordinal = target.get("position_ordinal")
        if ordinal:
            # Two rows settle the only question worth asking here - whether
            # the ordinal names one position or picks between bills.
            stmt = (
                select(Position)
                .join(BOQ, BOQ.id == Position.boq_id)
                .where(BOQ.project_id == project_id, Position.ordinal == str(ordinal))
                .order_by(BOQ.created_at, Position.sort_order)
                .limit(2)
            )
            rows = list((await self.session.execute(stmt)).scalars().all())
            if not rows:
                return None
            if len(rows) > 1 and rows[0].boq_id != rows[1].boq_id:
                logger.warning(
                    "Ordinal %s matches positions in more than one bill of project %s; "
                    "the rule target is left unresolved rather than guessed",
                    ordinal,
                    project_id,
                )
                return None
            return rows[0]

        return None

    async def _auto_create_position_for_rule(
        self,
        *,
        rule: BIMQuantityMap,
        boq: BOQ,
        matches: list[tuple[BIMElement, Decimal, Decimal]],
        confidence: str | None = None,
    ) -> Position | None:
        """Insert a new Position in ``boq``.

        Quantity = sum of adjusted quantities across all matches for this
        rule. Unit = rule.unit (fallback "pcs"). Classification is lifted
        from ``rule.metadata_["classification"]`` when present.

        ``boq`` is decided once per apply run by ``apply_quantity_maps``, not
        here. This used to run its own ``ORDER BY created_at LIMIT 1`` and
        write into whatever came back, which on a project holding two bills
        put priced positions into whichever was created first, and which never
        looked at the lock, so an approved estimate could receive them. The
        decision moved out because it is a property of the run, not of the
        rule, and because a refusal raised in here would be swallowed by the
        per-rule savepoint handler and degrade into a log line.

        ``source`` is always ``"cad_import"`` (the position is derived from a
        BIM model) and ``confidence`` carries the rule's match-quality bucket so
        the estimator can audit how trustworthy the auto-generated quantity is.
        """
        # Aggregate the adjusted quantity across all matched elements.
        total_qty = sum((adjusted for _, _, adjusted in matches), Decimal("0"))

        # Pull classification out of the rule's metadata if present.
        rule_meta = rule.metadata_ or {}
        classification = rule_meta.get("classification") or {}
        if not isinstance(classification, dict):
            classification = {}

        # Pick a free ordinal - "BIM-<short rule id>" - unlikely to clash.
        ordinal = f"BIM-{str(rule.id)[:8]}"

        # Determine sort_order: after everything else.
        max_order_stmt = select(func.coalesce(func.max(Position.sort_order), 0)).where(Position.boq_id == boq.id)
        max_order = (await self.session.execute(max_order_stmt)).scalar_one() or 0

        # Pull a default unit_rate from the rule's boq_target dict if the
        # author prefilled one (e.g. via the "Suggest from CWICR" button
        # in the rule editor).  When non-zero we also compute the line
        # total here so the new position lands fully priced - no second
        # pass needed in the BOQ editor.
        #
        # QR-004 - a rule author could prefill an arbitrary
        # ``unit_rate`` (e.g. ``1e308``) that landed verbatim in a
        # priced BOQ position with ``source='cad_import'``. We parse
        # via Decimal (locale-independent), reject non-finite /
        # negative, and clamp implausibly large rates so a careless or
        # malicious rule cannot inject a corrupt price. ``total_qty``
        # itself is already a finite Decimal (the apply-time math is
        # now bounded by the QR-001 multiplier/waste validators).
        _MAX_PREFILL_RATE = Decimal("100000000")  # 1e8 per-unit ceiling
        default_rate = "0"
        rate_decimal = Decimal("0")
        target_dict = rule.boq_target or {}
        if isinstance(target_dict, dict):
            raw_rate = target_dict.get("unit_rate")
            candidate: str | None = None
            if isinstance(raw_rate, (int, float)):
                candidate = str(raw_rate)
            elif isinstance(raw_rate, str) and raw_rate.strip():
                candidate = raw_rate.strip()
            if candidate is not None:
                try:
                    parsed = Decimal(candidate)
                except (InvalidOperation, ValueError):
                    logger.warning(
                        "Rule %s prefilled a non-numeric unit_rate %r; falling back to 0",
                        rule.id,
                        raw_rate,
                    )
                    parsed = Decimal("0")
                if not parsed.is_finite() or parsed < 0:
                    logger.warning(
                        "Rule %s prefilled a non-finite/negative unit_rate %r; clamped to 0",
                        rule.id,
                        raw_rate,
                    )
                    parsed = Decimal("0")
                elif parsed > _MAX_PREFILL_RATE:
                    logger.warning(
                        "Rule %s prefilled an implausibly large unit_rate %r; clamped to %s",
                        rule.id,
                        raw_rate,
                        _MAX_PREFILL_RATE,
                    )
                    parsed = _MAX_PREFILL_RATE
                rate_decimal = parsed
                default_rate = str(parsed)

        line_total = total_qty * rate_decimal

        # E-XMOD-020 - persist the canonical ASCII unit token (m³→m3)
        # so the new position is subject to the same RateVsBenchmark /
        # MeasurementConsistency rules as a hand-typed "m3".
        canonical_unit = normalize_unit_token(rule.unit) or "pcs"

        position = Position(
            boq_id=boq.id,
            parent_id=None,
            ordinal=ordinal,
            description=rule.name,
            unit=canonical_unit,
            quantity=str(total_qty),
            unit_rate=default_rate,
            total=str(line_total),
            classification=classification,
            source="cad_import",
            confidence=confidence,
            cad_element_ids=[],
            validation_status="pending",
            metadata_={
                "auto_created_by_rule": str(rule.id),
                "match_confidence": confidence,
            },
            sort_order=max_order + 1,
        )
        self.session.add(position)
        await self.session.flush()
        logger.info(
            "Auto-created Position %s (ordinal=%s) for rule %s in BOQ %s",
            position.id,
            ordinal,
            rule.id,
            boq.id,
        )
        return position

    async def _existing_link_element_ids(
        self,
        position_id: uuid.UUID,
    ) -> set[uuid.UUID]:
        """Return the set of bim_element_ids already linked to a position."""
        stmt = select(BOQElementLink.bim_element_id).where(BOQElementLink.boq_position_id == position_id)
        result = await self.session.execute(stmt)
        return {row[0] for row in result.all()}

    async def sync_cad_element_ids(
        self,
        project_id: uuid.UUID | None = None,
    ) -> dict[str, int]:
        """Rewrite ``Position.cad_element_ids`` from ``oe_bim_boq_link``.

        Idempotent back-fill helper. Walks every ``BOQElementLink`` in the
        database (optionally scoped to a single project) and overwrites
        the JSON array on the linked ``Position`` with the sorted list of
        bim_element_id strings. Use this when:

            * the app shipped before the link↔position mirror existed and
              legacy rows have out-of-date or empty ``cad_element_ids``;
            * a bulk DB import bypassed the service layer;
            * a migration has added/removed links in bulk.

        Returns a small summary ``{"links_scanned", "positions_updated"}``.
        """
        # ── Load links (optionally scoped to project) ─────────────────
        # Issue #347: left-join the element so we also learn each link's owning
        # model (to back-fill Position.cad_model_id) without dropping orphan
        # links (element deleted) from the cad_element_ids rewrite.
        if project_id is not None:
            stmt = (
                select(
                    BOQElementLink.boq_position_id,
                    BOQElementLink.bim_element_id,
                    BIMElement.model_id,
                )
                .join(Position, Position.id == BOQElementLink.boq_position_id)
                .join(BOQ, BOQ.id == Position.boq_id)
                .join(BIMElement, BIMElement.id == BOQElementLink.bim_element_id, isouter=True)
                .where(BOQ.project_id == project_id)
            )
        else:
            stmt = select(
                BOQElementLink.boq_position_id,
                BOQElementLink.bim_element_id,
                BIMElement.model_id,
            ).join(BIMElement, BIMElement.id == BOQElementLink.bim_element_id, isouter=True)

        result = await self.session.execute(stmt)
        grouped: dict[uuid.UUID, set[str]] = {}
        model_by_pos: dict[uuid.UUID, str] = {}
        links_scanned = 0
        for pos_id, elem_id, elem_model_id in result.all():
            links_scanned += 1
            grouped.setdefault(pos_id, set()).add(str(elem_id))
            if elem_model_id is not None:
                # One owning model per position; deterministic pick (min) so a
                # position whose links span models still resolves consistently.
                mid = str(elem_model_id)
                prev = model_by_pos.get(pos_id)
                if prev is None or mid < prev:
                    model_by_pos[pos_id] = mid

        # Also make sure positions that exist in the project but have NO
        # links get their cad_element_ids reset to [] (so stale ids from a
        # previous state are cleared).
        if project_id is not None:
            all_pos_stmt = select(Position.id).join(BOQ, BOQ.id == Position.boq_id).where(BOQ.project_id == project_id)
            all_pos = (await self.session.execute(all_pos_stmt)).scalars().all()
            for pid in all_pos:
                grouped.setdefault(pid, set())

        positions_updated = 0
        for pos_id, elem_ids in grouped.items():
            pos = await self.session.get(Position, pos_id)
            if pos is None:
                continue
            changed = False
            desired = sorted(elem_ids)
            current = list(pos.cad_element_ids or [])
            if sorted(current) != desired:
                pos.cad_element_ids = desired
                changed = True
            # Issue #347: fill the owning model when the position has links but
            # no binding yet (first-link-wins; never clobber an existing one).
            owning = model_by_pos.get(pos_id)
            if owning is not None and getattr(pos, "cad_model_id", None) is None:
                pos.cad_model_id = owning
                changed = True
            if changed:
                positions_updated += 1

        await self.session.flush()
        logger.info(
            "sync_cad_element_ids: scanned %d links, updated %d positions (project=%s)",
            links_scanned,
            positions_updated,
            project_id,
        )
        return {
            "links_scanned": links_scanned,
            "positions_updated": positions_updated,
        }

    @staticmethod
    def _rule_matches_element(rule: BIMQuantityMap, element: BIMElement) -> bool:
        """Check if a quantity map rule matches an element.

        Same semantics as the rules-page sandbox (``ruleSandbox.ts``
        ``ruleMatchesElement``); both read the case table in
        ``frontend/src/features/bim/__tests__/fixtures/ruleMatchingParity.json``.
        """
        if not BIMHubService._type_filter_matches(rule.element_type_filter, element.element_type):
            return False

        # Check property_filter via the shared type-aware helper so we
        # match dynamic-element-group semantics: list values fall back
        # to membership, dict values to recursive containment, None to
        # explicit "not set" handling.  The previous implementation
        # str()'d everything, which collapsed ``["steel","concrete"]``
        # into the literal string ``"['steel', 'concrete']"`` and made
        # multi-valued IFC properties unmatchable.
        # Keys resolve like Smart Views ``properties.<key>``: exact first, then
        # trimmed and case-insensitive, so "Phase Created" finds the
        # lowercased "phase created" the DDC import stored.
        # A blank key is an unfinished editor row, not a filter; the sandbox
        # skips it too.
        if rule.property_filter:
            for key, pattern in rule.property_filter.items():
                if not str(key).strip():
                    continue
                actual = _resolve_field(element, f"properties.{key}")
                # An operator object ("not equals", "greater than", ...) goes
                # through ``rule_operators``; a bare value keeps the original
                # equality-with-wildcards meaning.
                cond = condition_of(pattern)
                if cond is not None:
                    if not condition_matches(actual, cond[0], cond[1], BIMHubService._property_value_matches):
                        return False
                elif not BIMHubService._property_value_matches(actual, pattern):
                    return False

        return True

    @staticmethod
    def _rule_outcome(rule: Any, subject: Any) -> _RuleOutcome:
        """The quantity a matched element gives a rule, or why it gives none.

        One place for apply and for "Test this rule" (``preview_quantity_rule``),
        so the preview cannot count differently from the apply.
        """
        qty = BIMHubService._extract_quantity(subject, rule.quantity_source)
        if qty is None:
            return _RuleOutcome(
                skip_reason="missing_property",
                detail=f"element has no value for '{rule.quantity_source}' (property/quantity key)",
            )
        try:
            multiplier = Decimal(rule.multiplier or "1")
            waste_pct = Decimal(rule.waste_factor_pct or "0")
            adjusted = qty * multiplier * (Decimal("1") + waste_pct / Decimal("100"))
        except (InvalidOperation, ValueError) as exc:
            return _RuleOutcome(
                skip_reason="invalid_decimal",
                detail=(
                    f"could not convert quantity {qty!r} with "
                    f"multiplier={rule.multiplier!r} / "
                    f"waste={rule.waste_factor_pct!r}: {exc}"
                ),
            )
        return _RuleOutcome(raw=qty, adjusted=adjusted)

    async def preview_quantity_rule(self, request: QuantityRulePreviewRequest) -> QuantityRulePreviewResult:
        """Run one unsaved rule against a model exactly as apply would; write nothing.

        The rules page's "Test this rule" used to run a browser copy of the
        engine on element rows the list endpoint sends without properties, so
        a property filter matched nothing there while apply matched. This is
        the apply path itself: same element read (every element), same sidecar
        read for properties the import's 30-key cap dropped, same matcher and
        quantity math.
        """
        model = await self.get_model(request.model_id)
        elements, _ = await self.element_repo.list_for_model(model.id, offset=0, limit=None)

        matches: list[QuantityRulePreviewMatch] = []
        skips: list[QuantityRulePreviewSkip] = []
        match_count = 0
        skip_count = 0
        matched_types: set[str] = set()
        total = Decimal("0")
        for element, _rule, outcome in await self._evaluate_rules(elements, [request.rule]):
            matched_types.add(element.element_type or "")
            if outcome.skip_reason is not None or outcome.raw is None or outcome.adjusted is None:
                skip_count += 1
                if len(skips) < PREVIEW_SAMPLE_LIMIT:
                    skips.append(
                        QuantityRulePreviewSkip(
                            element_id=str(element.id),
                            stable_id=element.stable_id or "",
                            element_type=element.element_type or "",
                            reason=outcome.skip_reason or "missing_property",
                        )
                    )
                continue
            match_count += 1
            total += outcome.adjusted
            if len(matches) < PREVIEW_SAMPLE_LIMIT:
                matches.append(
                    QuantityRulePreviewMatch(
                        element_id=str(element.id),
                        stable_id=element.stable_id or "",
                        element_type=element.element_type or "",
                        name=element.name or "",
                        raw_quantity=float(outcome.raw),
                        adjusted_quantity=float(outcome.adjusted),
                    )
                )
        return QuantityRulePreviewResult(
            matches=matches,
            skips=skips,
            match_count=match_count,
            skip_count=skip_count,
            matched_types=sorted(t for t in matched_types if t),
            total_adjusted=float(total),
            scanned=len(elements),
            sidecar=await asyncio.to_thread(sidecar_state, str(model.project_id), str(model.id)),
        )

    async def _evaluate_rules(
        self, elements: Sequence[BIMElement], rules: Sequence[Any], *, subjects: dict | None = None
    ) -> list[tuple[BIMElement, Any, _RuleOutcome]]:
        """Every (element, rule) pair a rule selects, with its quantity outcome.

        The one matching engine: ``apply_quantity_maps`` (dry run or not) and
        the unsaved-rule preview both read this, so "Test this rule" cannot
        select or count differently from Apply. Rules read a copy carrying the
        properties the import's 30-key cap left out of the row, read back from
        the model's sidecar, so a rule finds what property search finds. The
        pairs hold the ORM row, which is what any write uses.
        """
        if subjects is None:
            subjects = await self._rule_subjects(elements, rules)
        members = await self._rule_group_members(elements, rules)
        hits: list[tuple[BIMElement, Any, _RuleOutcome]] = []
        for element in elements:
            subject = subjects.get(element.id, element)
            for rule in rules:
                group_id = rule_element_group_id(rule)
                if group_id is not None and element.id not in members.get(group_id, set()):
                    continue
                if self._rule_matches_element(rule, subject):
                    hits.append((element, rule, self._rule_outcome(rule, subject)))
        return hits

    async def _rule_group_members(
        self, elements: Sequence[Any], rules: Sequence[Any]
    ) -> dict[uuid.UUID, set[uuid.UUID]]:
        """Members of each saved group a rule takes its elements from, among *elements*.

        A rule naming a saved element group or Smart View selects only that
        group's members; its type and property filters, when it has any, then
        narrow further. *elements* belong to one model, the one being applied.
        """
        wanted = {gid for rule in rules if (gid := rule_element_group_id(rule)) is not None}
        if not wanted or not elements:
            return {}
        model = await self.session.get(BIMModel, elements[0].model_id)
        project_id = model.project_id if model is not None else None
        return {gid: await self.group_members_among(gid, elements, project_id=project_id) for gid in wanted}

    async def group_members_among(
        self,
        group_id: uuid.UUID,
        elements: Sequence[Any],
        *,
        project_id: uuid.UUID | None,
    ) -> set[uuid.UUID]:
        """Ids of *elements* that belong to the saved group, on whichever model they come from.

        A group defined by a filter (a Smart View, or a dynamic group) is
        evaluated against these elements, so it answers for a new version of
        the model as it did for the old. A hand-picked static group answers
        with its own members and, on another version, with the elements that
        carry the same ``stable_id``. A group that is gone, or belongs to
        another project, has no members: the rule selects nothing rather than
        everything.
        """
        group = await self.session.get(BIMElementGroup, group_id)
        if group is None or project_id is None or group.project_id != project_id:
            return set()
        criteria = group.filter_criteria or {}
        if not criteria and not group.is_dynamic:
            snapshot: set[uuid.UUID] = set()
            for raw in group.element_ids or []:
                try:
                    snapshot.add(uuid.UUID(str(raw)))
                except (TypeError, ValueError):
                    continue
            stable: set[str] = set()
            for chunk in [list(snapshot)[i : i + 500] for i in range(0, len(snapshot), 500)]:
                rows = await self.session.execute(
                    select(BIMElement.stable_id).where(BIMElement.id.in_(chunk), BIMElement.stable_id.is_not(None))
                )
                stable.update(str(s) for s in rows.scalars().all() if s)
            return {
                e.id for e in elements if e.id in snapshot or (getattr(e, "stable_id", None) and e.stable_id in stable)
            }
        return set(await self._criteria_members(criteria, elements))

    async def _criteria_members(self, criteria: dict[str, Any], elements: Sequence[Any]) -> list[uuid.UUID]:
        """Ids of *elements* a group's ``filter_criteria`` selects, decided in Python.

        The same keys ``_resolve_members_for_group`` narrows in SQL (type,
        discipline, storey, name), plus the category, the property filter and
        a Smart View's ``rule_tree``.
        """

        def one_of(value: Any) -> list[str]:
            values = value if isinstance(value, list) else [value]
            return [str(v) for v in values if v]

        types = one_of(criteria.get("element_type")) if criteria.get("element_type") else []
        disciplines = one_of(criteria.get("discipline")) if criteria.get("discipline") else []
        storeys = one_of(criteria.get("storey")) if criteria.get("storey") else []
        name_contains = str(criteria.get("name_contains") or "").lower()
        pool = [
            e
            for e in elements
            if (not types or (e.element_type or "") in types)
            and (not disciplines or (getattr(e, "discipline", None) or "") in disciplines)
            and (not storeys or (getattr(e, "storey", None) or "") in storeys)
            and (not name_contains or name_contains in (getattr(e, "name", None) or "").lower())
        ]
        return await self._matching_by_properties(criteria, pool)

    async def _matching_by_properties(self, criteria: dict[str, Any], elements: Sequence[Any]) -> list[uuid.UUID]:
        """Ids of *elements* matching the category, property filter and rule tree of *criteria*."""
        category = criteria.get("category")
        property_filter = criteria.get("property_filter") or {}
        if not isinstance(property_filter, dict):
            property_filter = {}
        expected_props: dict[str, Any] = dict(property_filter)
        category_values: list[str] = []
        if category:
            category_values = category if isinstance(category, list) else [category]
            category_values = [str(v) for v in category_values if v]

        # A property the import's 30-key cap left out of an element's row is
        # read back from its model's sidecar, as the quantity rules do.
        keys = rule_property_keys(expected_props)
        wants = [(e, missing) for e in elements if keys and (missing := missing_keys(e, keys))]
        found = await fill_missing_properties(self.session, wants) if wants else []
        subjects: dict[uuid.UUID, Any] = {
            e.id: with_properties(e, extra) for (e, _keys), extra in zip(wants, found, strict=True) if extra
        }

        def _matches(elem: Any) -> bool:
            props = elem.properties or {}
            if category_values:
                cat = str(props.get("category") or "")
                if cat not in category_values:
                    return False
            # Use the shared type-aware helper so list/dict/None
            # property values match consistently with the quantity-map
            # rule engine.  Previously this used exact equality which
            # silently failed for multi-valued IFC properties.
            subject = subjects.get(elem.id, elem)
            return all(
                BIMHubService._property_value_matches(_resolve_field(subject, f"properties.{key}"), value)
                for key, value in expected_props.items()
            )

        selected = [e for e in elements if _matches(e)]
        # A Smart View saves its predicate as ``rule_tree``. It used to be
        # ignored here, so a saved Smart View resolved to every element of
        # its scope.
        tree = criteria.get("rule_tree")
        if tree:
            try:
                selected = evaluate_rule_tree(validate_rule_tree(tree), selected)
            except SmartViewRuleError:
                # A stored tree this version cannot read selects nothing,
                # never everything.
                logger.warning("Element group criteria carry an unreadable rule_tree; no members")
                selected = []
        return [e.id for e in selected]

    async def _rule_subjects(
        self, elements: Sequence[BIMElement], rules: Sequence[BIMQuantityMap]
    ) -> dict[uuid.UUID, Any]:
        """Copies of the elements a rule needs a property for that their rows lack.

        Only elements some rule's type filter selects, and only the keys that
        rule reads and the row does not answer, are looked up in the sidecar.
        Elements with nothing to add are left out: the caller reads the row.
        """
        rule_keys = [
            (rule, keys) for rule in rules if (keys := rule_property_keys(rule.property_filter, rule.quantity_source))
        ]
        if not rule_keys:
            return {}
        wants: list[tuple[BIMElement, list[str]]] = []
        for element in elements:
            needed: list[str] = []
            for rule, keys in rule_keys:
                if self._type_filter_matches(rule.element_type_filter, element.element_type):
                    needed.extend(missing_keys(element, keys))
            if needed:
                wants.append((element, list(dict.fromkeys(needed))))
        if not wants:
            return {}
        found = await fill_missing_properties(self.session, wants)
        return {
            element.id: with_properties(element, extra)
            for (element, _keys), extra in zip(wants, found, strict=True)
            if extra
        }

    @staticmethod
    def _type_filter_matches(type_filter: str | None, element_type: str | None) -> bool:
        """Does a rule's ``element_type_filter`` select an element of this type?

        The filter is a comma-separated list of case-insensitive wildcard
        patterns ("Wall*, IfcWall*"); one match is enough. It used to be
        fnmatched as ONE string, so every comma list (all four starter presets)
        matched nothing here while the sandbox showed matches.
        """
        type_filter = (type_filter or "").strip()
        if not type_filter or type_filter == "*":
            return True
        if not element_type:
            return False
        patterns = [p.strip() for p in type_filter.split(",") if p.strip()] or [type_filter]
        return any(_glob_match(element_type, p) for p in patterns)

    @staticmethod
    def _property_value_matches(actual: Any, expected: Any) -> bool:  # noqa: PLR0911
        """Type-aware comparison for BIM property filters.

        Used by both the dynamic-element-group ``_matches`` predicate
        and the quantity-map rule engine, so multi-valued IFC properties
        (lists, nested dicts) and missing properties behave consistently
        across the two callers.

        Rules:
            * ``expected is None`` matches when ``actual is None`` (explicit
              "this property must not be set").
            * ``actual is None`` otherwise → ``False`` (the filter wants
              a value but the element has none).
            * ``actual`` is a list →
                - ``expected`` is a list  → non-empty set intersection
                - ``expected`` is a scalar → membership test (with
                  fnmatch wildcards on each list item if it's a string)
            * ``actual`` is a dict + ``expected`` is a dict → recursive
              containment (every key in ``expected`` must match the
              corresponding key in ``actual``).
            * Both are strings → fnmatch (case-insensitive, supports
              ``*`` and ``?`` wildcards).
            * Otherwise → exact equality after stringifying.

        Returns ``True`` when the actual value satisfies the expected
        pattern, ``False`` otherwise.
        """
        # Explicit "must not be set" filter
        if expected is None:
            return actual is None
        if actual is None:
            return False

        # List actual: membership / intersection semantics
        if isinstance(actual, list):
            if isinstance(expected, list):
                return any(
                    BIMHubService._property_value_matches(item, exp_item) for item in actual for exp_item in expected
                )
            # Scalar expected → does the list contain a matching item?
            return any(BIMHubService._property_value_matches(item, expected) for item in actual)

        # Dict actual + dict expected: recursive containment
        if isinstance(actual, dict) and isinstance(expected, dict):
            return all(BIMHubService._property_value_matches(actual.get(k), v) for k, v in expected.items())

        # String values: ``*`` and ``?`` wildcards (existing _rule_matches_element
        # behaviour, kept for backwards compatibility with rules that use them).
        if isinstance(actual, str) and isinstance(expected, str):
            return _glob_match(actual, expected)

        # Booleans / numerics / mixed types → fall back to exact equality
        # via string coercion.  This handles e.g. ``actual=42`` against
        # ``expected="42"`` and ``actual=True`` against ``expected="true"``.
        # A whole-number float reads as the integer, as the sandbox's
        # ``String(300.0)`` gives "300": a width stored as 300.0 matches "300".
        # A whole number also matches its float spelling ("300.0"), which is
        # how the editor's value list writes a width stored as 300.0. Below
        # 1e16, where Python stops writing floats that way, on both sides.
        if isinstance(actual, (int, float)) and not isinstance(actual, bool):
            if isinstance(actual, float) and actual.is_integer() and abs(actual) < 1e21:
                actual = int(actual)
            if isinstance(actual, int) and abs(actual) < 10**16 and str(expected).lower() == f"{actual}.0":
                return True
        return str(actual).lower() == str(expected).lower()

    @staticmethod
    def _match_quality_confidence(*, matched: int, skipped: int) -> str | None:
        """Derive a confidence bucket from a rule's match quality.

        The signal is the share of elements selected by the rule's filter that
        actually produced a usable quantity (``matched`` of ``matched + skipped``).
        A rule that selected many elements but dropped most of them for missing
        properties is low-confidence, so the auto-created BOQ position is stamped
        accordingly and the estimator knows to look harder before pricing it.

        Mirrors the frontend ``draftConfidence`` thresholds so the sandbox
        preview and the persisted provenance agree.

        Returns ``"high"`` / ``"medium"`` / ``"low"``, or ``None`` when there is
        nothing to score.
        """
        considered = matched + skipped
        if considered == 0:
            return None
        ratio = matched / considered
        if ratio >= 0.9:
            return "high"
        if ratio >= 0.6:
            return "medium"
        return "low"

    @staticmethod
    def _extract_quantity(element: BIMElement, source: str) -> Decimal | None:
        """Extract a quantity from an element based on the source specification.

        Supports:
        - Direct quantity keys: area_m2, volume_m3, length_m, weight_kg, count
        - Property references: property:xxx (e.g., property:fire_rating), the
          key resolved like a property filter key (exact, then trimmed and
          case-insensitive)
        """
        quantities = element.quantities or {}

        if source.startswith("property:"):
            prop_name = source[len("property:") :]
            value = _resolve_field(element, f"properties.{prop_name}")
        elif source == "count":
            return Decimal("1")
        else:
            value = quantities.get(source)
            # Converter imports store ``Area`` / ``Volume`` / ``Length``, uploads ``area_m2`` ...
            for alias in _QUANTITY_SOURCE_ALIASES.get(source, ()):
                if value is not None:
                    break
                value = quantities.get(alias)

        if value is None:
            return None

        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None

    # ── Model Diff ───────────────────────────────────────────────────────────

    async def compute_diff(
        self,
        new_model_id: uuid.UUID,
        old_model_id: uuid.UUID,
    ) -> BIMModelDiff:
        """Compute diff between two model versions by comparing elements.

        Elements are matched by stable_id. Changes detected via geometry_hash.
        Returns a BIMModelDiff with summary counts and detailed changes.
        """
        new_model = await self.get_model(new_model_id)
        old_model = await self.get_model(old_model_id)

        # Check if diff already exists
        existing = await self.diff_repo.get_by_pair(old_model_id, new_model_id)
        if existing is not None:
            return existing

        # Every element of both models, columns only: a page limit here dropped
        # the elements past it into "deleted" / "added".
        async def _diff_rows(mid: uuid.UUID) -> list[Any]:
            stmt = select(
                BIMElement.stable_id,
                BIMElement.element_type,
                BIMElement.name,
                BIMElement.geometry_hash,
                BIMElement.quantities,
                BIMElement.properties,
            ).where(BIMElement.model_id == mid)
            return list((await self.session.execute(stmt)).all())

        old_elements = await _diff_rows(old_model.id)
        new_elements = await _diff_rows(new_model.id)

        old_by_sid = {e.stable_id: e for e in old_elements}
        new_by_sid = {e.stable_id: e for e in new_elements}

        old_ids = set(old_by_sid.keys())
        new_ids = set(new_by_sid.keys())

        added_ids = new_ids - old_ids
        deleted_ids = old_ids - new_ids
        common_ids = old_ids & new_ids

        modified: list[dict[str, Any]] = []
        unchanged = 0

        for sid in common_ids:
            old_e = old_by_sid[sid]
            new_e = new_by_sid[sid]

            changes: list[dict[str, Any]] = []
            # Detect what changed across all tracked fields
            if old_e.geometry_hash != new_e.geometry_hash:
                changes.append(
                    {
                        "field": "geometry_hash",
                        "old": old_e.geometry_hash,
                        "new": new_e.geometry_hash,
                    }
                )
            if old_e.element_type != new_e.element_type:
                changes.append(
                    {
                        "field": "element_type",
                        "old": old_e.element_type,
                        "new": new_e.element_type,
                    }
                )
            if old_e.quantities != new_e.quantities:
                changes.append(
                    {
                        "field": "quantities",
                        "old": old_e.quantities,
                        "new": new_e.quantities,
                    }
                )
            if old_e.properties != new_e.properties:
                changes.append(
                    {
                        "field": "properties",
                        "old": old_e.properties,
                        "new": new_e.properties,
                    }
                )

            if changes:
                modified.append(
                    {
                        "stable_id": sid,
                        "element_type": new_e.element_type,
                        "changes": changes,
                    }
                )
            else:
                unchanged += 1

        diff_summary = {
            "unchanged": unchanged,
            "modified": len(modified),
            "added": len(added_ids),
            "deleted": len(deleted_ids),
        }

        diff_details = {
            "modified": modified,
            "added": [
                {
                    "stable_id": sid,
                    "element_type": new_by_sid[sid].element_type,
                    "name": new_by_sid[sid].name,
                }
                for sid in added_ids
            ],
            "deleted": [
                {
                    "stable_id": sid,
                    "element_type": old_by_sid[sid].element_type,
                    "name": old_by_sid[sid].name,
                }
                for sid in deleted_ids
            ],
        }

        diff = BIMModelDiff(
            old_model_id=old_model_id,
            new_model_id=new_model_id,
            diff_summary=diff_summary,
            diff_details=diff_details,
        )
        diff = await self.diff_repo.create(diff)

        logger.info(
            "Model diff computed: %s -> %s (added=%d, deleted=%d, modified=%d, unchanged=%d)",
            old_model.name,
            new_model.name,
            len(added_ids),
            len(deleted_ids),
            len(modified),
            unchanged,
        )
        return diff

    async def get_diff(self, diff_id: uuid.UUID) -> BIMModelDiff:
        """Get a model diff by ID. Raises 404 if not found."""
        diff = await self.diff_repo.get(diff_id)
        if diff is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Model diff not found",
            )
        return diff

    # ── Element Groups ───────────────────────────────────────────────────────

    async def list_element_groups(
        self,
        project_id: uuid.UUID,
        *,
        model_id: uuid.UUID | None = None,
    ) -> list[BIMElementGroupResponse]:
        """List element groups for a project, optionally scoped to one model.

        With ``model_id`` the list also carries the project-wide groups
        (``model_id`` NULL), because they span every model, this one included.

        Dynamic groups are resolved on read: the cached snapshot goes stale as
        soon as a model is added or re-imported, and a seeded group starts
        empty. The live members are returned without being written back, so
        the list stays a read on a read-only deployment.
        """
        stmt = select(BIMElementGroup).where(BIMElementGroup.project_id == project_id)
        if model_id is not None:
            stmt = stmt.where(or_(BIMElementGroup.model_id == model_id, BIMElementGroup.model_id.is_(None)))
        stmt = stmt.order_by(BIMElementGroup.created_at.asc())
        result = await self.session.execute(stmt)
        groups = list(result.scalars().all())
        responses: list[BIMElementGroupResponse] = []
        for group in groups:
            response = self._group_to_response(group)
            if group.is_dynamic and (group.filter_criteria or {}):
                members = await self._resolve_members_for_group(group)
                response = response.model_copy(
                    update={"member_element_ids": members, "element_ids": members, "element_count": len(members)}
                )
            responses.append(response)
        return responses

    async def get_element_group(self, group_id: uuid.UUID) -> BIMElementGroup:
        """Get a BIM element group by id. Raises 404 if not found."""
        group = await self.session.get(BIMElementGroup, group_id)
        if group is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM element group not found",
            )
        return group

    async def create_element_group(
        self,
        project_id: uuid.UUID,
        payload: BIMElementGroupCreate,
        user_id: uuid.UUID | None,
    ) -> BIMElementGroupResponse:
        """Create a new element group.

        If ``payload.is_dynamic`` is True, the filter is evaluated immediately
        and the resolved element ids are cached in ``element_ids`` +
        ``element_count``. Otherwise the explicit ``element_ids`` list from
        the payload is stored verbatim.
        """
        group = BIMElementGroup(
            project_id=project_id,
            model_id=payload.model_id,
            name=payload.name,
            description=payload.description,
            folder=((payload.folder or "").strip() or None),
            is_dynamic=payload.is_dynamic,
            filter_criteria=payload.filter_criteria or {},
            element_ids=[str(eid) for eid in (payload.element_ids or [])],
            element_count=len(payload.element_ids or []),
            color=payload.color,
            created_by=user_id,
            metadata_=payload.metadata or {},
        )
        self.session.add(group)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An element group with this name already exists in the project",
            ) from exc

        # Dynamic groups: resolve membership now and cache it.
        if group.is_dynamic:
            resolved = await self._resolve_members_for_group(group)
            group.element_ids = [str(eid) for eid in resolved]
            group.element_count = len(resolved)
            await self.session.flush()

        await self.session.refresh(group)
        logger.info(
            "BIM element group created: %s (project=%s, dynamic=%s, count=%d)",
            group.name,
            project_id,
            group.is_dynamic,
            group.element_count,
        )
        return self._group_to_response(group)

    async def update_element_group(
        self,
        group_id: uuid.UUID,
        payload: BIMElementGroupUpdate,
    ) -> BIMElementGroupResponse:
        """Patch fields on a group and re-resolve the cache if needed.

        Re-resolution is triggered whenever ``filter_criteria``, ``model_id``,
        or ``is_dynamic`` is touched by the payload, OR when
        ``is_dynamic`` stays True and the caller supplied a new filter.
        """
        group = await self.get_element_group(group_id)

        fields = payload.model_dump(exclude_unset=True)
        if "metadata" in fields:
            _incoming = fields.pop("metadata")
            fields["metadata_"] = (
                {**(getattr(group, "metadata_", None) or {}), **_incoming} if isinstance(_incoming, dict) else _incoming
            )

        # Blank folder ("") means "move to ungrouped" - normalise to NULL.
        if "folder" in fields:
            _folder = fields["folder"]
            fields["folder"] = (_folder.strip() or None) if isinstance(_folder, str) else _folder

        # Normalise UUID list to str for JSON storage.
        if "element_ids" in fields and fields["element_ids"] is not None:
            fields["element_ids"] = [str(eid) for eid in fields["element_ids"]]
            fields["element_count"] = len(fields["element_ids"])

        re_resolve = "filter_criteria" in fields or "model_id" in fields or "is_dynamic" in fields

        for key, value in fields.items():
            setattr(group, key, value)

        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An element group with this name already exists in the project",
            ) from exc

        # Re-resolve the cache only for dynamic groups when their inputs moved.
        if re_resolve and group.is_dynamic:
            resolved = await self._resolve_members_for_group(group)
            group.element_ids = [str(eid) for eid in resolved]
            group.element_count = len(resolved)
            await self.session.flush()

        await self.session.refresh(group)
        logger.info(
            "BIM element group updated: %s (fields=%s)",
            group_id,
            list(fields.keys()),
        )
        return self._group_to_response(group)

    async def delete_element_group(self, group_id: uuid.UUID) -> None:
        """Delete a BIM element group. Raises 404 if not found."""
        group = await self.get_element_group(group_id)
        await self.session.delete(group)
        await self.session.flush()
        logger.info("BIM element group deleted: %s", group_id)

    async def resolve_element_group_members(
        self,
        group_id: uuid.UUID,
    ) -> list[uuid.UUID]:
        """Recompute the member list for a group and update its cache.

        Runs the current ``filter_criteria`` against ``oe_bim_element``,
        scoped to ``model_id`` (or all models in the project if
        ``model_id`` is NULL). Persists the refreshed ``element_ids`` +
        ``element_count`` snapshot and returns the new list.

        This works for both dynamic and static groups, but a static group
        will still overwrite its cached snapshot - callers that want to
        preserve a hand-curated static list should NOT call this method.
        """
        group = await self.get_element_group(group_id)
        resolved = await self._resolve_members_for_group(group)
        group.element_ids = [str(eid) for eid in resolved]
        group.element_count = len(resolved)
        await self.session.flush()
        return resolved

    async def _resolve_members_for_group(
        self,
        group: BIMElementGroup,
    ) -> list[uuid.UUID]:
        """Execute the filter against oe_bim_element for a group.

        Supported filter keys (``filter_criteria``):

        - ``element_type``: str | list[str] - exact match (OR across list).
        - ``category``: str | list[str] - match against ``properties.category``.
        - ``discipline``: str | list[str] - exact match.
        - ``storey``: str | list[str] - exact match.
        - ``property_filter``: dict[str, Any] - every key/value pair must be
          present inside ``properties`` JSON. On Postgres we use the native
          JSONB containment operator (``@>``); on SQLite we fall back to
          loading the candidates and filtering in Python.
        - ``name_contains``: str - case-insensitive substring match using
          ILIKE.

        Scope:
        - If ``group.model_id`` is set, we filter to that model only.
        - Otherwise we walk every ``BIMModel`` in ``group.project_id``.

        If the filter is empty and the group is static, we return the cached
        ``element_ids`` untouched so a static group's snapshot survives a
        re-resolve trigger; for dynamic empty filters we return the empty
        list.
        """
        criteria = group.filter_criteria or {}

        # Static group with no criteria: preserve the hand-curated snapshot.
        if not criteria and not group.is_dynamic:
            return [uuid.UUID(str(eid)) for eid in (group.element_ids or [])]

        base = select(BIMElement)

        if group.model_id is not None:
            base = base.where(BIMElement.model_id == group.model_id)
        else:
            # Constrain to every model belonging to the project.
            model_ids_stmt = select(BIMModel.id).where(BIMModel.project_id == group.project_id)
            model_ids_result = await self.session.execute(model_ids_stmt)
            model_ids = [row[0] for row in model_ids_result.all()]
            if not model_ids:
                return []
            base = base.where(BIMElement.model_id.in_(model_ids))

        # element_type (str or list) - OR-match.
        element_type = criteria.get("element_type")
        if element_type:
            values = element_type if isinstance(element_type, list) else [element_type]
            values = [v for v in values if v]
            if values:
                base = base.where(BIMElement.element_type.in_(values))

        # discipline (str or list) - OR-match.
        discipline = criteria.get("discipline")
        if discipline:
            values = discipline if isinstance(discipline, list) else [discipline]
            values = [v for v in values if v]
            if values:
                base = base.where(BIMElement.discipline.in_(values))

        # storey (str or list) - OR-match.
        storey = criteria.get("storey")
        if storey:
            values = storey if isinstance(storey, list) else [storey]
            values = [v for v in values if v]
            if values:
                base = base.where(BIMElement.storey.in_(values))

        # name_contains - case-insensitive substring.
        name_contains = criteria.get("name_contains")
        if name_contains:
            base = base.where(BIMElement.name.ilike(f"%{name_contains}%"))

        # Cap dynamic group materialisation. Dynamic groups are interactive
        # (3D-viewer click) so we trade exhaustive coverage for a bounded
        # response time. 50K elements is 2× the largest realistic single
        # model and the truncation will be obvious in the UI element-count.
        _DYNAMIC_GROUP_CAP = 50_000
        base = base.limit(_DYNAMIC_GROUP_CAP)

        # Load candidates and filter in Python with the shared type-aware
        # predicate. We deliberately do NOT push property_filter down to a
        # PostgreSQL ``@>`` JSONB containment query: ``@>`` is exact, type-strict
        # and case-sensitive, whereas ``_property_value_matches`` is
        # case-insensitive, supports ``*``/``?`` wildcards and coerces scalar
        # types (so ``{"count": 42}`` matches a stored ``"42"``). A ``@>``
        # fast-path therefore returned a DIFFERENT element set on PostgreSQL
        # than on SQLite for the same group filter. The 50K cap bounds the
        # in-Python pass, so both backends now resolve groups identically.
        result = await self.session.execute(base)
        elements = list(result.scalars().all())
        return await self._matching_by_properties(criteria, elements)

    async def _scoped_element_ids_for_group(
        self,
        group: BIMElementGroup,
    ) -> list[uuid.UUID] | None:
        """Return the candidate-element id-list a group's filter runs over.

        Group-scope rule:
        - If ``group.model_id`` is set, restrict to that single model.
        - Else, restrict to every model in the group's project.

        Returns ``None`` (treated as "no candidates") when the project has
        no BIM models at all so the caller can short-circuit to ``[]``.
        """
        if group.model_id is not None:
            stmt = select(BIMElement.id).where(BIMElement.model_id == group.model_id)
            return list((await self.session.execute(stmt)).scalars().all())

        model_ids_stmt = select(BIMModel.id).where(BIMModel.project_id == group.project_id)
        model_ids = [row[0] for row in (await self.session.execute(model_ids_stmt)).all()]
        if not model_ids:
            return None
        stmt = select(BIMElement.id).where(BIMElement.model_id.in_(model_ids))
        return list((await self.session.execute(stmt)).scalars().all())

    # ── Smart Views - property catalog + preview (canonical-format) ──────────

    async def get_smart_view_property_catalog(
        self,
        model_id: uuid.UUID,
    ) -> dict[str, Any]:
        """Build the Smart View property catalog for a single model.

        Returns the Identity / Geometry / Quantities / Properties grouped
        view of every queryable field, with sample distinct values and a
        source-format badge per row.  Caps element scan at 50K (the
        ``DYNAMIC_GROUP_CAP``) so federated models with hundreds of
        thousands of rows stay responsive.
        """
        from app.modules.bim_hub.smart_views import (
            _source_format_of,
            build_property_catalog,
            catalog_to_dict,
        )

        model = await self.model_repo.get(model_id)
        if model is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM model not found",
            )

        elements, _total = await self.element_repo.list_for_model(
            model_id,
            offset=0,
            limit=50_000,
        )

        catalog = build_property_catalog(
            list(elements),
            model_format=getattr(model, "model_format", None),
            labels=(model.metadata_ or {}).get("column_labels"),
        )
        return {
            "model_id": model_id,
            "source_format": _source_format_of(getattr(model, "model_format", None)),
            "element_count": len(elements),
            "entries": [catalog_to_dict(e) for e in catalog],
        }

    async def preview_smart_view(
        self,
        rule_tree: dict[str, Any] | None,
        legacy_criteria: dict[str, Any] | None,
        model_id: uuid.UUID | None,
        project_id: uuid.UUID | None,
        sample_limit: int = 20,
    ) -> dict[str, Any]:
        """Resolve a (possibly unsaved) Smart View predicate to (count, ids).

        Accepts either a new ``rule_tree`` or the legacy ``filter_criteria``
        shape and runs it through the canonical evaluator.  When neither is
        supplied the predicate is treated as "match every element in scope".
        """
        from app.modules.bim_hub.smart_views import (
            evaluate as smartview_evaluate,
        )
        from app.modules.bim_hub.smart_views import (
            legacy_criteria_to_tree,
            validate_rule_tree,
        )

        if rule_tree is not None:
            tree = validate_rule_tree(rule_tree)
        elif legacy_criteria:
            tree = legacy_criteria_to_tree(legacy_criteria)
        else:
            tree = {"op": "AND", "rules": []}

        # Scope: explicit model_id wins; otherwise restrict to project's models.
        base = select(BIMElement)
        if model_id is not None:
            base = base.where(BIMElement.model_id == model_id)
        elif project_id is not None:
            mids = await self.session.execute(select(BIMModel.id).where(BIMModel.project_id == project_id))
            mid_list = [row[0] for row in mids.all()]
            if not mid_list:
                return {
                    "matched_count": 0,
                    "sample_element_ids": [],
                    "truncated": False,
                    "normalised_rule_tree": tree,
                }
            base = base.where(BIMElement.model_id.in_(mid_list))
        else:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Either model_id or project_id is required for preview",
            )

        base = base.limit(50_000)
        result = await self.session.execute(base)
        elements = list(result.scalars().all())
        matched = smartview_evaluate(tree, elements)

        sample = [e.id for e in matched[: max(0, sample_limit)]]
        return {
            "matched_count": len(matched),
            "sample_element_ids": sample,
            "truncated": len(elements) >= 50_000,
            "normalised_rule_tree": tree,
        }

    @staticmethod
    def _group_to_response(group: BIMElementGroup) -> BIMElementGroupResponse:
        """Convert a ``BIMElementGroup`` ORM row to its API response.

        Populates ``member_element_ids`` from the cached ``element_ids``
        snapshot (which, for dynamic groups, is refreshed by the service
        whenever the filter or scope moves).
        """
        raw_ids = list(group.element_ids or [])
        parsed_ids: list[uuid.UUID] = []
        for raw in raw_ids:
            try:
                parsed_ids.append(uuid.UUID(str(raw)))
            except (ValueError, TypeError):
                continue
        return BIMElementGroupResponse(
            id=group.id,
            project_id=group.project_id,
            model_id=group.model_id,
            name=group.name,
            folder=group.folder,
            description=group.description,
            is_dynamic=group.is_dynamic,
            filter_criteria=group.filter_criteria or {},
            element_ids=parsed_ids,
            element_count=group.element_count,
            color=group.color,
            created_by=group.created_by,
            metadata_=group.metadata_ or {},
            created_at=group.created_at,
            updated_at=group.updated_at,
            member_element_ids=parsed_ids,
        )

    # ── BIM Federation (v4.0 / Slice 1) ──────────────────────────────────────

    async def create_federation(
        self,
        payload: FederationCreate,
    ) -> FederationResponse:
        """Persist a new federation header (no members yet)."""
        repo = BIMFederationRepository(self.session)
        await self._ensure_federation_name_free(repo, payload.project_id, payload.name)
        federation = BIMFederation(
            project_id=payload.project_id,
            name=payload.name,
            description=payload.description,
            origin_offset=payload.origin_offset.model_dump(),
            shared_units=payload.shared_units,
        )
        await repo.create(federation)
        await self.session.refresh(federation)
        logger.info(
            "BIM federation created: %s (project=%s)",
            federation.name,
            federation.project_id,
        )
        return self._federation_to_response(federation)

    @staticmethod
    async def _ensure_federation_name_free(
        repo: BIMFederationRepository,
        project_id: uuid.UUID,
        name: str,
        exclude_id: uuid.UUID | None = None,
    ) -> None:
        if await repo.name_taken(project_id, name, exclude_id=exclude_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A federation with this name already exists in the project",
            )

    async def list_federations(
        self,
        project_id: uuid.UUID,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> tuple[list[FederationResponse], int]:
        """List federations for a project."""
        repo = BIMFederationRepository(self.session)
        rows, total = await repo.list_for_project(
            project_id,
            offset=offset,
            limit=limit,
        )
        return [self._federation_to_response(f) for f in rows], total

    async def get_federation(
        self,
        federation_id: uuid.UUID,
    ) -> BIMFederation:
        """Fetch a federation with members or raise 404."""
        repo = BIMFederationRepository(self.session)
        federation = await repo.get(federation_id)
        if federation is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Federation not found",
            )
        return federation

    async def get_federation_full(
        self,
        federation_id: uuid.UUID,
    ) -> FederationFullResponse:
        """Get a federation header plus its z-ordered member list."""
        federation = await self.get_federation(federation_id)
        return self._federation_to_full_response(federation)

    async def update_federation(
        self,
        federation_id: uuid.UUID,
        payload: FederationUpdate,
    ) -> FederationFullResponse:
        """Patch a federation header (members untouched)."""
        federation = await self.get_federation(federation_id)
        fields = payload.model_dump(exclude_unset=True)
        if "origin_offset" in fields and fields["origin_offset"] is not None:
            # FederationOriginOffset → dict
            offset = fields["origin_offset"]
            if hasattr(offset, "model_dump"):
                fields["origin_offset"] = offset.model_dump()
        if fields:
            repo = BIMFederationRepository(self.session)
            if "name" in fields:
                await self._ensure_federation_name_free(
                    repo, federation.project_id, fields["name"], exclude_id=federation_id
                )
            await repo.update_fields(federation_id, **fields)
        await self.session.refresh(federation)
        return self._federation_to_full_response(federation)

    async def delete_federation(self, federation_id: uuid.UUID) -> None:
        """Delete a federation. Members cascade via FK."""
        federation = await self.get_federation(federation_id)
        await self.session.delete(federation)
        await self.session.flush()
        logger.info("BIM federation deleted: %s", federation_id)

    async def add_federation_member(
        self,
        federation_id: uuid.UUID,
        payload: FederationModelAdd,
    ) -> FederationModelResponse:
        """Bind an existing BIM model to a federation.

        Verifies that the BIM model exists AND belongs to the same project
        as the federation - cross-project membership would break the
        project-ownership authorization model.
        """
        federation = await self.get_federation(federation_id)
        # The model must exist and live in the same project as the
        # federation. ``BIMModelRepository`` already enforces existence;
        # we re-check project here.
        model_repo = BIMModelRepository(self.session)
        model = await model_repo.get(payload.bim_model_id)
        if model is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="BIM model not found",
            )
        if model.project_id != federation.project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "BIM model belongs to a different project - federations "
                    "can only contain models from the same project"
                ),
            )
        repo = BIMFederationRepository(self.session)
        # Duplicate guard - the DB-level UniqueConstraint will also fire,
        # but a friendly 409 beats a raw IntegrityError 500.
        existing = await repo.find_member(federation_id, payload.bim_model_id)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Model is already a member of this federation",
            )
        member = BIMFederationModel(
            federation_id=federation_id,
            bim_model_id=payload.bim_model_id,
            discipline=payload.discipline,
            color_hint=payload.color_hint,
            visible=payload.visible,
            z_order=payload.z_order,
            opacity=payload.opacity,
            pin_mode=payload.pin_mode,
        )
        try:
            await repo.add_member(member)
        except IntegrityError as exc:
            await self.session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Model is already a member of this federation",
            ) from exc
        await self.session.refresh(member)
        try:
            from app.modules.bim_hub.federation_workspace import cde_link_for_model

            async with self.session.begin_nested():
                link = await cde_link_for_model(self.session, model)
                if link:
                    member.cde_container_id = link["container_id"]
                    member.cde_revision_id = link["revision_id"]
                    member.cde_revision_code = link["revision_code"]
                    await self.session.flush()
        except Exception:
            logger.debug("CDE link lookup skipped for model %s", payload.bim_model_id, exc_info=True)
        logger.info(
            "BIM federation member added: federation=%s model=%s",
            federation_id,
            payload.bim_model_id,
        )
        return FederationModelResponse.model_validate(member)

    async def remove_federation_member(
        self,
        federation_id: uuid.UUID,
        bim_model_id: uuid.UUID,
    ) -> None:
        """Remove a model from a federation by model id."""
        # Touching the federation ensures 404 propagates correctly when
        # the federation itself is missing/foreign.
        await self.get_federation(federation_id)
        repo = BIMFederationRepository(self.session)
        member = await repo.find_member(federation_id, bim_model_id)
        if member is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Federation member not found",
            )
        await repo.remove_member(member.id)
        await self.session.flush()
        logger.info(
            "BIM federation member removed: federation=%s model=%s",
            federation_id,
            bim_model_id,
        )

    @staticmethod
    def _federation_to_response(
        federation: BIMFederation,
    ) -> FederationResponse:
        return FederationResponse(
            id=federation.id,
            project_id=federation.project_id,
            name=federation.name,
            description=federation.description,
            origin_offset=federation.origin_offset or {},
            shared_units=federation.shared_units,
            member_count=len(federation.members or []),
            version_number=federation.version_number or 0,
            created_at=federation.created_at,
            updated_at=federation.updated_at,
        )

    @staticmethod
    def _federation_to_full_response(
        federation: BIMFederation,
    ) -> FederationFullResponse:
        members_sorted = sorted(
            federation.members or [],
            key=lambda m: (m.z_order, m.created_at),
        )
        return FederationFullResponse(
            id=federation.id,
            project_id=federation.project_id,
            name=federation.name,
            description=federation.description,
            origin_offset=federation.origin_offset or {},
            shared_units=federation.shared_units,
            member_count=len(members_sorted),
            version_number=federation.version_number or 0,
            created_at=federation.created_at,
            updated_at=federation.updated_at,
            members=[FederationModelResponse.model_validate(m) for m in members_sorted],
        )

    # ── Federation Type Tree (v4.0 / Slice 2) ───────────────────────────────

    async def aggregate_federation_type_tree(
        self,
        federation_id: uuid.UUID,
    ) -> FederationTypeTreeResponse:
        """Compute the federation-flat type tree.

        Walks every BIM element that belongs to a model that is a
        member of the federation, groups by ``element_type`` (= IfcClass),
        and returns:

        * one row per IfcClass with the total element count,
        * a per-member breakdown for the drill-down ("how many IfcWalls
          live in the ARCH model vs. the STRUCT model"),
        * a small ``sample_properties`` set drawn from the first
          representative element of each class so the colour-by-property
          UI knows which property keys are even worth offering.

        The "federation-flat, not per-model" shape mirrors a coordination-tool view
        and is the key UX insight: it makes "select every IfcDuctSegment
        across 12 federated models" a one-click operation.

        Empty federations / federations whose members have no elements
        return ``total_elements=0`` and ``classes=[]`` - the response is
        always well-formed.
        """
        # 1. Resolve federation + members (raises 404 when missing).
        federation = await self.get_federation(federation_id)
        members = list(federation.members or [])
        if not members:
            return FederationTypeTreeResponse(
                federation_id=federation_id,
                total_elements=0,
                classes=[],
            )

        # 2. Build a stable model_id → (model_name, discipline) map.
        #    The federation's stored discipline tag wins over the model
        #    row's own discipline (member-level override is the source
        #    of truth for federation context).
        member_model_ids = [m.bim_model_id for m in members]
        model_rows = (
            (await self.session.execute(select(BIMModel).where(BIMModel.id.in_(member_model_ids)))).scalars().all()
        )
        model_lookup: dict[uuid.UUID, tuple[str, str]] = {}
        for row in model_rows:
            model_lookup[row.id] = (row.name, row.discipline or "other")
        # Overlay the federation-member discipline (canonical for this fed).
        for member in members:
            existing = model_lookup.get(member.bim_model_id)
            if existing is None:
                # Stale member referencing a deleted model - surface a
                # neutral placeholder so the row is still countable.
                model_lookup[member.bim_model_id] = (
                    f"model-{str(member.bim_model_id)[:8]}",
                    member.discipline or "other",
                )
            else:
                model_lookup[member.bim_model_id] = (
                    existing[0],
                    member.discipline or existing[1],
                )

        # 3. Aggregate per (model_id, ifc_class).
        #    SQLAlchemy func.count on a non-nullable PK column is the
        #    fast path across all supported dialects (SQLite + Postgres).
        agg_stmt = (
            select(
                BIMElement.model_id,
                BIMElement.element_type,
                func.count(BIMElement.id).label("element_count"),
            )
            .where(BIMElement.model_id.in_(member_model_ids))
            .group_by(BIMElement.model_id, BIMElement.element_type)
        )
        agg_rows = (await self.session.execute(agg_stmt)).all()
        if not agg_rows:
            return FederationTypeTreeResponse(
                federation_id=federation_id,
                total_elements=0,
                classes=[],
            )

        # 4. Pivot to {ifc_class -> {model_id -> count}} with a parallel
        #    {ifc_class -> total} for sort + total computation.
        class_totals: dict[str, int] = {}
        class_per_model: dict[str, dict[uuid.UUID, int]] = {}
        for model_id, element_type, element_count in agg_rows:
            # NULL / empty element_type rolls up under "Unclassified" so
            # they never silently disappear from the tree.
            ifc_class = element_type if element_type else "Unclassified"
            class_totals[ifc_class] = class_totals.get(ifc_class, 0) + int(element_count)
            per_model = class_per_model.setdefault(ifc_class, {})
            per_model[model_id] = per_model.get(model_id, 0) + int(element_count)

        # 5. Pull one representative element per class to extract the
        #    sample_properties - capped at 6 keys so the UI tooltip
        #    stays readable.
        #    A single subquery per class would be cleaner but Postgres
        #    + SQLite both run this fine as N small queries (N = number
        #    of distinct classes, typically < 50). For very wide models
        #    we could swap to DISTINCT ON; the current shape keeps
        #    portability simple.
        sample_props: dict[str, list[str]] = {}
        for ifc_class in class_totals:
            element_type_filter = (
                BIMElement.element_type == ifc_class
                if ifc_class != "Unclassified"
                else BIMElement.element_type.is_(None)
            )
            sample_stmt = (
                select(BIMElement.properties)
                .where(
                    BIMElement.model_id.in_(member_model_ids),
                    element_type_filter,
                )
                .limit(1)
            )
            row = (await self.session.execute(sample_stmt)).scalar_one_or_none()
            if isinstance(row, dict):
                sample_props[ifc_class] = list(row.keys())[:6]
            else:
                sample_props[ifc_class] = []

        # 6. Materialise the response, sorted by element_count DESC. Ties
        #    break by ifc_class ASC so the order is fully deterministic
        #    (tests + UI snapshots depend on this).
        classes_payload: list[FederationTypeTreeClass] = []
        for ifc_class in sorted(class_totals.keys(), key=lambda c: (-class_totals[c], c)):
            per_model = class_per_model.get(ifc_class, {})
            breakdown_rows: list[FederationTypeTreeMember] = []
            # Sort the breakdown by element_count DESC then model_name
            # ASC for a stable visual order across renders.
            sorted_pairs = sorted(
                per_model.items(),
                key=lambda kv: (-kv[1], model_lookup.get(kv[0], ("", ""))[0]),
            )
            for model_id, count in sorted_pairs:
                model_name, discipline = model_lookup.get(
                    model_id,
                    (f"model-{str(model_id)[:8]}", "other"),
                )
                breakdown_rows.append(
                    FederationTypeTreeMember(
                        model_id=model_id,
                        model_name=model_name,
                        discipline=discipline,
                        element_count=int(count),
                    )
                )
            classes_payload.append(
                FederationTypeTreeClass(
                    ifc_class=ifc_class,
                    display_name=_humanise_ifc_class(ifc_class),
                    element_count=int(class_totals[ifc_class]),
                    member_breakdown=breakdown_rows,
                    sample_properties=sample_props.get(ifc_class, []),
                )
            )

        total_elements = sum(class_totals.values())
        return FederationTypeTreeResponse(
            federation_id=federation_id,
            total_elements=total_elements,
            classes=classes_payload,
        )

    # ── Federation Health (v7.x) ─────────────────────────────────────────────

    async def compute_federation_health(
        self,
        federation_id: uuid.UUID,
    ) -> FederationHealthResponse:
        """Classify every member model into a readiness state.

        Resolves each member's underlying ``BIMModel`` and buckets it:

        * ``missing``    - the link points at a model row that no longer
          exists (dangling reference after the model was deleted).
        * ``failed``     - the model's conversion pipeline reported failure.
        * ``processing`` - the model is still importing / converting.
        * ``empty``      - the model is ready but extracted zero elements.
        * ``stale``      - the model is ready and non-empty but was last
          updated noticeably earlier than the freshest member (a likely
          superseded discipline that was never re-uploaded).
        * ``ready``      - the model is ready, non-empty, and fresh.

        The report is a pure read-only computation; nothing is persisted.
        Empty federations return a well-formed ``no_members`` report
        (``score=0.0``) rather than raising.
        """
        federation = await self.get_federation(federation_id)
        members = list(federation.members or [])
        if not members:
            return FederationHealthResponse(
                federation_id=federation_id,
                overall_state="no_members",
            )

        # Batch-resolve the underlying model rows so we never N+1.
        member_model_ids = [m.bim_model_id for m in members]
        model_rows = (
            (await self.session.execute(select(BIMModel).where(BIMModel.id.in_(member_model_ids)))).scalars().all()
        )
        models_by_id = {row.id: row for row in model_rows}

        # The "freshest" member anchors staleness: any ready+non-empty
        # member that lags the freshest by more than the threshold is stale.
        ready_update_times = [
            models_by_id[m.bim_model_id].updated_at
            for m in members
            if m.bim_model_id in models_by_id and models_by_id[m.bim_model_id].updated_at is not None
        ]
        newest = max(ready_update_times) if ready_update_times else None
        oldest = min(ready_update_times) if ready_update_times else None
        spread_days = (newest - oldest).days if (newest and oldest) else None

        member_reports: list[FederationMemberHealth] = []
        for member in members:
            model = models_by_id.get(member.bim_model_id)
            discipline = member.discipline or (model.discipline if model else None) or "other"
            report = _classify_federation_member(
                member_id=member.id,
                bim_model_id=member.bim_model_id,
                discipline=discipline,
                model=model,
                newest_update=newest,
            )
            member_reports.append(report)

        return _aggregate_federation_health(federation_id, member_reports, spread_days)

    # ── Federation Snapshot & Diff (v7.x) ────────────────────────────────────

    async def capture_federation_snapshot(
        self,
        federation_id: uuid.UUID,
    ) -> FederationSnapshot:
        """Build a portable, storage-free composition fingerprint.

        Captures the current member set with each member's discipline,
        resolved model name, version, and live element count. The FE
        exports this as JSON and can upload an older one later to diff
        against ``capture_federation_snapshot`` taken at compare time.
        """
        federation = await self.get_federation(federation_id)
        members = list(federation.members or [])
        snapshot_members: list[FederationSnapshotMember] = []
        total_elements = 0
        if members:
            member_model_ids = [m.bim_model_id for m in members]
            model_rows = (
                (await self.session.execute(select(BIMModel).where(BIMModel.id.in_(member_model_ids)))).scalars().all()
            )
            models_by_id = {row.id: row for row in model_rows}
            for member in sorted(members, key=lambda m: (m.z_order, m.created_at)):
                model = models_by_id.get(member.bim_model_id)
                element_count = model.element_count if model else 0
                total_elements += element_count
                snapshot_members.append(
                    FederationSnapshotMember(
                        bim_model_id=member.bim_model_id,
                        model_name=(model.name if model else f"model-{str(member.bim_model_id)[:8]}"),
                        discipline=member.discipline or (model.discipline if model else None) or "other",
                        element_count=element_count,
                        version=(model.version if model else None),
                    )
                )

        return FederationSnapshot(
            schema_version="1",
            federation_id=federation_id,
            name=federation.name,
            captured_at=datetime.now(UTC),
            member_count=len(snapshot_members),
            total_elements=total_elements,
            members=snapshot_members,
        )

    async def diff_federation_snapshot(
        self,
        federation_id: uuid.UUID,
        old_snapshot: FederationSnapshot,
    ) -> FederationDiffResponse:
        """Diff a caller-supplied prior snapshot against the live state.

        The "new" side is captured live at request time so the diff always
        reflects reality, never a second stale upload. Bucketing is by
        ``bim_model_id``: present-in-both => changed/unchanged (by element
        count), new-only => added, old-only => removed.
        """
        # Touch the federation so a missing/foreign id 404s consistently.
        new_snapshot = await self.capture_federation_snapshot(federation_id)
        return diff_federation_snapshots(federation_id, old_snapshot, new_snapshot)
