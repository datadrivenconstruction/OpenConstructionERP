# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""​‌‍⁠​‌‍⁠​‌‍⁠​‌‍⁠Tendering service - business logic for tender packages and bids.

Stateless service layer. Handles:
- Package CRUD with status workflow
- Bid CRUD and comparison generation
- Event publishing on key actions
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.event_effects import tender_award_key
from app.core.events import event_bus, publish_after_commit
from app.core.i18n import get_locale, t
from app.core.json_merge import merge_metadata
from app.core.unit_conversion import display_unit_for
from app.core.validation.messages import translate

_logger_ev = __import__("logging").getLogger(__name__ + ".events")

# ── Lifecycle state machine ──────────────────────────────────────────────────
# Package status transitions. ``closed`` is terminal; ``awarded`` may still be
# closed for archival but never re-opened. Anything not listed is rejected.
# ``evaluating -> awarded`` is the lifecycle step, but only ``apply_winner``
# takes it: ``update_package`` refuses a PATCH to ``awarded``.
_PACKAGE_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"draft", "issued", "closed"},
    "issued": {"issued", "collecting", "closed"},
    "collecting": {"collecting", "evaluating", "closed"},
    "evaluating": {"evaluating", "awarded", "closed"},
    "awarded": {"awarded", "closed"},
    "closed": {"closed"},
}

# Package states from which a winner may legitimately be applied. Awarding a
# draft/issued package, or re-awarding an already-awarded/closed one, is invalid.
_AWARDABLE_PACKAGE_STATES: set[str] = {"collecting", "evaluating"}

# Bid statuses that disqualify a bid from being awarded.
_NON_AWARDABLE_BID_STATES: set[str] = {"rejected"}

# Package states in which a bid's figures are final. ``apply_winner`` copies
# the winning bid's rates into the BOQ and records the award against them, and
# a closed package has ended its tender either way; repricing any bid after
# that would leave the award, the bill and the comparison describing figures
# the bid no longer carries.
_BID_FIGURES_FROZEN_STATES: frozenset[str] = frozenset({"awarded", "closed"})

# The bid fields that carry its money.
_BID_MONEY_FIELDS: tuple[str, ...] = ("total_amount", "currency", "line_items")

_CENTS = Decimal("0.01")

# The open part of the lifecycle in order. Work on a package moves it forward
# by itself: a bid link or a bid means it is collecting, levelling or an award
# means it is being evaluated. It never moves back and never leaves this list.
_OPEN_STATES_IN_ORDER: tuple[str, ...] = ("draft", "issued", "collecting", "evaluating")


def delete_refusal(package_status: str, bids: int, sent: int, links: int, linked_bid_packages: int) -> str | None:
    """Why a package may not be deleted outright, or None when it may.

    A package that reached any firm (an email sent, a bidder link made, a bid
    entered) or that a bid-management package points at is part of the
    tender's record; it is cancelled instead, which closes it and keeps it.
    """
    if package_status != "draft":
        return "not_draft"
    if bids:
        return "has_bids"
    if sent:
        return "sent"
    if links:
        return "has_links"
    if linked_bid_packages:
        return "linked_bid_package"
    return None


#: Package metadata flag that puts the winning sum into rejection notices.
#: Off by default; a package under a regime that requires disclosure sets it.
DISCLOSE_AWARD_SUM_KEY = "disclose_award_sum"


def _to_decimal(value: object, default: str = "0") -> Decimal:
    """Parse an arbitrary value into Decimal, never raising.

    Money is parsed exactly (no float intermediary) so bid-comparison sums and
    deviations are not subject to binary-float drift.
    """
    try:
        if value is None or value == "":
            return Decimal(default)
        d = Decimal(str(value))
        return d if d.is_finite() else Decimal(default)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _round2(value: Decimal) -> float:
    """Round a Decimal to 2 dp at the presentation boundary and emit float.

    For the response-schema fields still typed ``float`` (quantities and
    informational totals); rounding happens only here so all intermediate
    arithmetic stays in Decimal.
    """
    return float(value.quantize(_CENTS, rounding=ROUND_HALF_UP))


def _round2_dec(value: Decimal) -> Decimal:
    """Round a Decimal to 2 dp and keep it Decimal (v3 §10 money fields)."""
    return value.quantize(_CENTS, rounding=ROUND_HALF_UP)


def _positions_in_scope(positions: list, metadata: dict | None) -> list:
    """Narrow a package's BOQ positions to the lines it was raised over.

    A tender package can cover part of a bill: ``create_from_boq`` freezes the
    chosen sections into ``line_item_template``, and the demo installer records
    the same thing as a plain ``scope_position_ids`` list. Both comparison
    screens read the package's whole BOQ, so without this narrowing the lines
    nobody was asked to price still land on the reference side, where every
    bidder reads as having omitted them. A package over a quarter of a bill
    then levels a bid of 812,400 to roughly four times that, because each
    out-of-scope line is imputed at the bidder's own mean rate, and compares it
    against a budget four times its own.

    Metadata that declares no scope means the package covers everything its
    BOQ holds, which is what every package created before this carried. A scope
    that matches nothing in the BOQ is stale metadata rather than an empty
    package, so it is ignored too: an empty matrix would be a worse answer than
    a wide one.

    Args:
        positions: BOQ positions as loaded for the package.
        metadata: The package's metadata mapping, possibly empty.

    Returns:
        The positions in scope, in their original order.
    """
    scope = _scope_position_ids(metadata)
    if not scope:
        return positions
    narrowed = [p for p in positions if str(p.id) in scope]
    return narrowed or positions


def requested_positions(positions: list, metadata: dict | None) -> list:
    """The bill rows a package really asks for.

    Unlike :func:`_positions_in_scope`, a declared scope that matches nothing
    asks for nothing: its lines were deleted or imported again, and counting
    the whole bill would report quantities nobody requested.
    """
    scope = _scope_position_ids(metadata)
    return [p for p in positions if str(p.id) in scope] if scope else positions


def _scope_position_ids(metadata: dict | None) -> set[str]:
    """The position ids a package declares, from either shape the metadata takes.

    Empty means the package declares no scope, which every package created
    before the scope was recorded carries and which means the whole bill.
    """
    meta = metadata or {}
    scope: set[str] = set()

    raw = meta.get("scope_position_ids")
    if isinstance(raw, list):
        scope.update(str(v) for v in raw if v)

    template = meta.get("line_item_template")
    if isinstance(template, list):
        for item in template:
            if isinstance(item, dict) and item.get("position_id"):
                scope.add(str(item["position_id"]))

    return scope


def is_heading_row(position: object) -> bool:
    """Whether a bill row is a section heading, never a line to price.

    A row whose unit says ``section`` is a heading whatever figures it carries
    (bills imported or rolled up can give a heading a quantity or a rate); a
    row with no unit is a heading when it also has no quantity and no rate.
    """
    from app.modules.boq.service import _is_section

    unit = (getattr(position, "unit", "") or "").strip().lower()
    if unit == "section":
        return True
    try:
        return _is_section(position)  # type: ignore[arg-type]
    except (AttributeError, TypeError):
        return False


def line_sections(positions: list) -> dict[str, tuple[str, str, str]]:
    """Top-level section of every bill row, as ``(id, ordinal, title)``.

    A row nested under headings belongs to its outermost heading. A bill
    imported flat (heading rows without parent links) puts a row under the
    last top-level heading above it. A row above any heading maps to empty
    strings.

    Args:
        positions: BOQ positions in bill order, exposing ``id``, ``parent_id``,
            ``ordinal``, ``description`` and ``unit``.
    """
    by_id = {str(p.id): p for p in positions}
    out: dict[str, tuple[str, str, str]] = {}
    current: tuple[str, str, str] = ("", "", "")

    def _label(p: object) -> tuple[str, str, str]:
        return (str(p.id), getattr(p, "ordinal", "") or "", getattr(p, "description", "") or "")  # type: ignore[attr-defined]

    for pos in positions:
        top = None
        parent = getattr(pos, "parent_id", None)
        seen: set[str] = set()
        while parent is not None and str(parent) in by_id and str(parent) not in seen:
            seen.add(str(parent))
            node = by_id[str(parent)]
            if is_heading_row(node):
                top = node
            parent = getattr(node, "parent_id", None)
        if top is None and getattr(pos, "parent_id", None) is None and is_heading_row(pos):
            current = _label(pos)
            out[str(pos.id)] = current
            continue
        out[str(pos.id)] = _label(top) if top is not None else current
    return out


def _is_bill_line(position: object) -> bool:
    """Whether a bill row is a line a bidder prices.

    Not a section header and not a blank placeholder (no text, no quantity):
    the rows the bill for bidders carries, in Excel and in GAEB, so a count of
    lines the winner left unpriced never includes a row the bidder was not
    sent.

    Args:
        position: A BOQ position, or any row exposing ``unit``,
            ``description``, ``quantity`` and ``unit_rate``.
    """
    from app.modules.boq.service import is_empty_position

    unit = (getattr(position, "unit", "") or "").strip().lower()
    return unit not in ("", "section") and not is_empty_position(position)


def _scope_sections(positions: list, metadata: dict | None) -> dict:
    """Describe a package's scope in the bill's own terms.

    Answers the question the comparison screens compute silently: which sections
    was this package raised over, and how much of the bill is that. Kept pure so
    it can be read and tested without a database, the way the scope filter above
    it is.

    ``create_from_boq`` records the chosen sections as ``source_section_ids``.
    Packages that predate that, and the ones the demo installer writes, record
    only a flat position list, so the sections are derived by walking each
    in-scope position up to its top-level ancestor. That gives the same answer
    whenever the scope was built from whole sections, and an honest
    approximation when it was not, which ``sections_recorded`` reports.

    Returns:
        A mapping with ``sections_recorded``, ``covers_whole_bill``,
        ``included_position_count`` and ``sections``, each section carrying its
        id, ordinal, description and how many in-scope positions sit under it.
    """
    by_id = {str(p.id): p for p in positions}
    parent_of = {str(p.id): (str(p.parent_id) if getattr(p, "parent_id", None) else None) for p in positions}

    # Section headings are structure, not positions: count only the lines a bidder prices.
    parents = {v for v in parent_of.values() if v}
    lines = {pid for pid, p in by_id.items() if pid not in parents and not is_heading_row(p)}
    scope = _scope_position_ids(metadata)
    in_scope = {pid for pid in scope if pid in lines}
    counted = in_scope or lines

    def top_level(pid: str) -> str:
        seen: set[str] = set()
        while parent_of.get(pid) and pid not in seen:
            seen.add(pid)
            pid = parent_of[pid] or pid
        return pid

    per_section: dict[str, int] = {}
    for pid in counted:
        root = top_level(pid)
        per_section[root] = per_section.get(root, 0) + 1

    meta = metadata if isinstance(metadata, dict) else {}
    recorded = meta.get("source_section_ids")
    sections_recorded = isinstance(recorded, list) and any(str(v) in by_id for v in recorded)
    if sections_recorded:
        section_ids = [str(v) for v in recorded if str(v) in by_id]  # type: ignore[union-attr]
    else:
        section_ids = sorted(per_section, key=lambda pid: str(getattr(by_id[pid], "ordinal", "") or ""))

    return {
        "sections_recorded": sections_recorded,
        "covers_whole_bill": not in_scope or len(in_scope) == len(lines),
        "included_position_count": len(counted),
        "boq_position_count": len(lines),
        "sections": [
            {
                "id": by_id[sid].id,
                "ordinal": str(getattr(by_id[sid], "ordinal", "") or ""),
                "description": str(getattr(by_id[sid], "description", "") or ""),
                "position_count": per_section.get(sid, 0),
            }
            for sid in section_ids
            if sid in by_id
        ],
    }


async def _safe_publish(name: str, data: dict, source_module: str = "") -> None:
    try:
        event_bus.publish_detached(name, data, source_module=source_module)
    except Exception:
        _logger_ev.debug("Event publish skipped: %s", name)


def _publish_after_commit(session: Any, name: str, data: dict) -> None:
    """Announce a row once it is durable; dropped when the transaction rolls back."""
    try:
        publish_after_commit(session, name, data, source_module="oe_tendering")
    except Exception:
        _logger_ev.debug("Event publish skipped: %s", name)


from app.modules.tendering import addenda as addenda_logic
from app.modules.tendering.bid_requirements import INSURANCE_REQUIRED_KEY, with_defaults
from app.modules.tendering.messages import translate as tender_message
from app.modules.tendering.models import TenderBid, TenderPackage
from app.modules.tendering.package_contents import SCOPE_KEY
from app.modules.tendering.repository import TenderingRepository
from app.modules.tendering.schemas import (
    AddendumAckEntry,
    AddendumCreate,
    AddendumResponse,
    AwardRecordNoteCreate,
    AwardRecordResponse,
    BidComparisonResponse,
    BidComparisonRow,
    BidCreate,
    BidLevelingSummary,
    BidUpdate,
    CreatePackageFromBOQData,
    DistributeRequest,
    DistributeResponse,
    DistributeResultEntry,
    LevelBidsResponse,
    LevelingMatrixCell,
    LevelingMatrixResponse,
    LevelingMatrixRow,
    PackageCreate,
    PackagePreviewComponent,
    PackagePreviewDocument,
    PackagePreviewLine,
    PackagePreviewRecipient,
    PackagePreviewResponse,
    PackageScopeResponse,
    PackageUpdate,
    RecipientCreate,
    RecipientImportPreview,
    RecipientImportResult,
    RecipientImportRow,
    RecipientResponse,
)
from app.modules.tendering.sealed import SEALED_NOT_OPENED, SealedTenderService
from app.modules.tendering.sealed import is_closed as sealed_is_closed

logger = logging.getLogger(__name__)


class TenderingService:
    """Business logic for tendering operations."""

    #: Language of the last letter built, for the ``Content-Language`` header.
    last_letter_language: str = "en"
    last_letter_wording: str | None = None

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = TenderingRepository(session)

    # ── Packages ─────────────────────────────────────────────────────────

    async def create_package(self, data: PackageCreate) -> TenderPackage:
        """Create a new tender package."""
        package = TenderPackage(
            project_id=data.project_id,
            boq_id=data.boq_id,
            name=data.name,
            description=data.description,
            deadline=data.deadline,
            metadata_=with_defaults(data.metadata),
        )
        package = await self.repo.create_package(package)

        _publish_after_commit(
            self.session,
            "tendering.package.created",
            {
                "package_id": str(package.id),
                "project_id": str(package.project_id),
                "boq_id": str(package.boq_id) if package.boq_id else None,
                "name": package.name,
                "deadline": package.deadline,
            },
        )

        logger.info("Tender package created: %s", package.name)
        return package

    async def create_package_from_boq(
        self,
        data: CreatePackageFromBOQData,
        *,
        actor_id: str | None = None,
        boq_data: Any = None,
    ) -> TenderPackage:
        """Create a tender package pre-seeded from selected BOQ sections.

        Loads the BOQ the same way ``compare_bids`` and ``_build_leveling`` do,
        identifies the top-level rows (positions whose ``parent_id`` is
        ``None``: sections, and priced lines that sit loose at the top of the
        bill), filters to the requested ``section_ids`` (or takes every top-level
        row when the list is empty), then recursively gathers every descendant.
        The resulting positions are stored as a compact line-item template in
        ``metadata_`` so bids can be pre-seeded without an additional BOQ read.

        Currency is inferred from the linked project via the same project
        repository path used in ``apply_winner`` and ``_build_leveling``. When
        not available it is omitted from the metadata rather than defaulted to a
        wrong value.

        ``boq_data`` is the bill as ``get_boq_with_positions`` returns it, for a
        caller that raises several packages over one bill.

        Raises 400 if ``boq_id`` references a BOQ that cannot be read.
        """
        # Load BOQ positions the same way existing comparison/leveling code does.
        from app.modules.boq.service import BOQService

        boq_service = BOQService(self.session)
        try:
            if boq_data is None or boq_data.id != data.boq_id:
                boq_data = await boq_service.get_boq_with_positions(data.boq_id)
            all_positions = boq_data.positions
        except HTTPException as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Could not load BOQ {data.boq_id}: {exc.detail}",
            ) from exc

        # Tenant guard: the BOQ must belong to the same project the caller was
        # verified to own. The router checks ownership of ``data.project_id``
        # only, not the BOQ, so without this a caller could pair their own
        # ``project_id`` with another tenant's ``boq_id`` and read that BOQ's
        # full line-item template back out of the package metadata. Return 404
        # (not 403) so we don't disclose the existence of BOQs in other
        # tenants - matches the IDOR-404 convention used elsewhere.
        if boq_data.project_id != data.project_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Could not load BOQ {data.boq_id}: not found",
            )

        # Index positions by id for fast descendant lookup.
        pos_by_id: dict[uuid.UUID, object] = {p.id: p for p in all_positions}

        # Every top-level row is a unit of scope the caller can pick: a section
        # with its lines, or a priced line sitting loose at the top of the bill.
        # Only sections used to count, so a flat bill (no sections at all)
        # became an empty package, and a loose line beside the sections was
        # left out of a package that claimed to cover the whole bill.
        section_positions = [p for p in all_positions if getattr(p, "parent_id", None) is None]

        # Individual positions: validated against this bill first, so a stray id
        # cannot pull a line of another bill into the package.
        picked_ids = list(dict.fromkeys(data.position_ids))
        resource_scope = None
        if data.resource_keys:
            from app.modules.rfq_bidding.resource_usage import package_scope_for

            if data.section_ids or picked_ids:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=translate("errors.package_resources_or_positions", locale=get_locale()),
                )
            wanted = set(data.resource_keys)
            picked_ids, resource_scope, found = package_scope_for(all_positions, wanted)
            if found != wanted:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail={"code": "unknown_resources", "resource_keys": sorted(wanted - found)[:20]},
                )
        unknown_picks = [str(pid) for pid in picked_ids if pid not in pos_by_id]
        if unknown_picks:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "unknown_positions", "position_ids": unknown_picks[:20]},
            )

        # Filter to the requested section_ids when the caller specified any.
        if not data.section_ids and picked_ids:
            # Positions only: the package holds those lines, not the whole bill.
            section_positions = []
        elif data.section_ids:
            requested = set(data.section_ids)
            section_positions = [p for p in section_positions if p.id in requested]
            if not section_positions:
                # A pick that matches no top-level row of this bill would make
                # an empty package that reads as a real one.
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="None of the chosen sections is a top-level row of this BOQ",
                )

        # Build set of chosen section IDs for the metadata record.
        chosen_section_ids = [str(p.id) for p in section_positions]

        # Recursively collect all descendants of the chosen sections.
        # Build a parent->children index first so we traverse the tree once
        # at O(n) rather than O(n*depth) with repeated linear scans.
        children_of: dict[uuid.UUID | None, list[object]] = {}
        for p in all_positions:
            parent_key = getattr(p, "parent_id", None)
            children_of.setdefault(parent_key, []).append(p)

        included_ids: set[uuid.UUID] = set()

        def _collect(pos_id: uuid.UUID) -> None:
            included_ids.add(pos_id)
            for child in children_of.get(pos_id, []):
                _collect(child.id)

        for sec in section_positions:
            _collect(sec.id)
        for pid in picked_ids:
            _collect(pid)

        # Bill order, so the template reads like the bill it came from.
        included = [p for p in all_positions if p.id in included_ids]

        from app.modules.tendering.scope_edit import template_line

        line_item_template = [template_line(p) for p in included]

        # Infer project currency the same way apply_winner and _build_leveling do.
        from app.modules.projects.repository import ProjectRepository

        project = await ProjectRepository(self.session).get_by_id(data.project_id)
        project_currency = (getattr(project, "currency", "") or "").strip().upper() if project is not None else ""

        # Build the metadata payload.
        meta: dict = {
            **data.metadata,
            "source_boq_id": str(data.boq_id),
            "source_section_ids": chosen_section_ids,
            "source_position_ids": [str(pid) for pid in picked_ids],
            "included_position_count": len(included),
            "line_item_template": line_item_template,
        }
        if project_currency:
            meta["currency"] = project_currency
        if resource_scope is not None:
            meta[SCOPE_KEY] = resource_scope

        package = TenderPackage(
            project_id=data.project_id,
            boq_id=data.boq_id,
            name=data.package_name,
            description=data.package_description,
            status="draft",
            deadline=data.deadline or None,
            metadata_=with_defaults(meta),
        )
        package = await self.repo.create_package(package)
        if data.excerpts:
            from app.modules.tendering.scope_excerpts import ExcerptService

            await ExcerptService(self.session).set_excerpts(package, data.excerpts, actor_id)

        _publish_after_commit(
            self.session,
            "tendering.package.created",
            {
                "package_id": str(package.id),
                "project_id": str(package.project_id),
                "boq_id": str(package.boq_id) if package.boq_id else None,
                "name": package.name,
                "deadline": package.deadline,
                "source": "from_boq",
                "included_position_count": len(included),
            },
        )

        logger.info(
            "Tender package created from BOQ: %s (sections=%s positions=%s by=%s)",
            package.name,
            len(chosen_section_ids),
            len(included),
            actor_id,
        )
        return package

    async def procurement_plan(self, project_id: uuid.UUID, boq_id: uuid.UUID) -> dict[str, Any]:
        """Which trades of a bill are out to tender, awarded or not yet packaged.

        Raises 404 when the bill is not part of ``project_id``. Cancelled
        packages do not count as covering anything.
        """
        from app.modules.boq.service import BOQService
        from app.modules.tendering.procurement_plan import build_plan

        try:
            boq_data = await BOQService(self.session).get_boq_with_positions(boq_id)
        except HTTPException as exc:
            raise HTTPException(status_code=exc.status_code, detail="BOQ not found") from exc
        if boq_data.project_id != project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="BOQ not found")

        packages, _ = await self.repo.list_packages(project_id=project_id, offset=0, limit=10000)
        rows: list[dict[str, Any]] = []
        for pk in packages:
            if pk.boq_id != boq_id:
                continue
            awarded_total = None
            if pk.status in ("awarded", "closed"):
                won = [b for b in await self.repo.list_bids_for_package(pk.id) if b.status == "accepted"]
                if won:
                    awarded_total = won[0].total_amount
            rows.append(
                {
                    "id": pk.id,
                    "name": pk.name,
                    "status": pk.status,
                    "metadata": pk.metadata_,
                    "awarded_total": awarded_total,
                }
            )
        plan = build_plan(boq_data.positions, rows)
        plan["boq_id"] = str(boq_id)
        plan["currency"] = next(
            (str((r["metadata"] or {}).get("currency") or "") for r in rows if (r["metadata"] or {}).get("currency")),
            "",
        )
        return plan

    async def split_boq_into_packages(
        self,
        project_id: uuid.UUID,
        boq_id: uuid.UUID,
        *,
        section_ids: list[uuid.UUID] | None = None,
        actor_id: str | None = None,
    ) -> list[TenderPackage]:
        """Raise one draft package per trade (top-level section) no live package covers yet.

        ``section_ids`` narrows the split to those rows. Running it again after
        a new section was added creates a package for the new one only.
        """
        plan = await self.procurement_plan(project_id, boq_id)
        wanted = {str(s) for s in section_ids} if section_ids else None
        created: list[TenderPackage] = []
        for row in plan["sections"]:
            if row["state"] != "unpackaged" or (wanted is not None and row["section_id"] not in wanted):
                continue
            label = f"{row['ordinal']} {row['description']}".strip() or row["section_id"]
            package = await self.create_package_from_boq(
                CreatePackageFromBOQData(
                    project_id=project_id,
                    boq_id=boq_id,
                    section_ids=[uuid.UUID(row["section_id"])],
                    package_name=label[:255],
                ),
                actor_id=actor_id,
            )
            if row["description"]:
                package.trade = row["description"][:100]
                await self.session.flush()
            created.append(package)
        return created

    async def package_scope(self, package_id: uuid.UUID) -> "PackageScopeResponse":
        """Report which part of the bill a package was raised over.

        ``create_from_boq`` records the chosen sections as ``source_section_ids``
        and has never had a reader, so a package covering one trade looked on
        screen exactly like a package covering the whole bill. Comparison and
        levelling already narrow to that scope, which means the number a bidder
        is measured against depends on a fact the reader could not see.

        Packages that predate the metadata, and the ones the demo installer
        writes, record the scope as a flat position list instead. For those the
        sections are derived by walking each in-scope position up to its
        top-level ancestor, and ``sections_recorded`` says so.

        Raises 404 when the package does not exist, and answers with an empty
        scope rather than an error when its BOQ cannot be read, because a bill
        that has since been deleted is not a reason to refuse the question.
        """
        from app.modules.tendering.schemas import PackageScopeSection

        package = await self.get_package(package_id)
        answer = PackageScopeResponse(package_id=package_id, boq_id=package.boq_id)
        if package.boq_id is None:
            answer.covers_whole_bill = False
            return answer

        from app.modules.boq.service import BOQService

        try:
            boq_data = await BOQService(self.session).get_boq_with_positions(package.boq_id)
        except HTTPException:
            logger.info("Package %s names a BOQ that cannot be read", package_id)
            return answer

        positions = list(boq_data.positions)
        answer.boq_name = getattr(boq_data, "name", "") or ""
        described = _scope_sections(positions, package.metadata_)
        answer.boq_position_count = described["boq_position_count"]
        answer.sections_recorded = described["sections_recorded"]
        answer.covers_whole_bill = described["covers_whole_bill"]
        answer.included_position_count = described["included_position_count"]
        answer.sections = [PackageScopeSection(**section) for section in described["sections"]]
        return answer

    async def get_package(self, package_id: uuid.UUID) -> TenderPackage:
        """Get a package by ID. Raises 404 if not found."""
        package = await self.repo.get_package_by_id(package_id)
        if package is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tender package not found",
            )
        return package

    async def list_packages(
        self,
        *,
        project_id: uuid.UUID | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[TenderPackage], int]:
        """List packages with optional project filter."""
        return await self.repo.list_packages(project_id=project_id, offset=offset, limit=limit)

    async def update_package(self, package_id: uuid.UUID, data: PackageUpdate) -> TenderPackage:
        """Update package fields. Raises 404 if not found.

        Status changes are validated against the lifecycle state machine so
        illegal transitions (re-issuing a closed package, reverting an
        ``awarded`` package to ``draft``, skipping evaluation, etc.) are
        rejected with 409 instead of being silently persisted. ``boq_id`` is
        already immutable post-creation (absent from ``PackageUpdate``), so
        bids can never be re-pointed at a different BOQ underneath them.
        """
        package = await self.get_package(package_id)

        fields = data.model_dump(exclude_unset=True)
        await SealedTenderService(self.session).guard_package_update(package, fields)
        self._fold_budget_fields(package, fields)
        needs_insurance = fields.pop("insurance_required", None)
        if needs_insurance is not None:
            fields["metadata"] = {**(fields.get("metadata") or {}), INSURANCE_REQUIRED_KEY: needs_insurance}

        # Map schema field 'metadata' to model column 'metadata_'. Merge a
        # partial metadata patch into the existing column instead of replacing
        # it wholesale - a PATCH that touches one key must not wipe every other
        # key already stored (lifecycle stamps, evaluation notes, etc.).
        if "metadata" in fields:
            incoming_meta = fields.pop("metadata")
            if isinstance(incoming_meta, dict):
                fields["metadata_"] = merge_metadata(package.metadata_, incoming_meta)
            else:
                fields["metadata_"] = incoming_meta

        # Validate status transition before persisting anything.
        new_status = fields.get("status")
        if new_status == "awarded" and package.status in _AWARDABLE_PACKAGE_STATES:
            # Awarding is a decision with consequences, not a label: apply_winner
            # names the winning bid, writes its rates into the BOQ, rejects the
            # other bids and announces the award. A PATCH would do none of that
            # and leave a package that reads as awarded with no winner, which
            # apply_winner then refuses for good. It also needs tendering.award,
            # which this route does not ask for.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "A package is awarded by applying the winning bid, which records the winner "
                    "and writes its rates into the BOQ. Use apply-winner instead of changing the status."
                ),
            )
        if new_status is not None and new_status != package.status:
            allowed = _PACKAGE_TRANSITIONS.get(package.status, set())
            if new_status not in allowed:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(f"Illegal package transition: {package.status!r} → {new_status!r}"),
                )
            # Stamp lifecycle timestamps into metadata (no schema column
            # exists; metadata_ is the extensible store per the data model).
            meta = dict(package.metadata_ or {})
            stamp_key = {
                "issued": "issued_at",
                "closed": "closed_at",
                "awarded": "awarded_at",
            }.get(new_status)
            if stamp_key and stamp_key not in meta:
                meta[stamp_key] = datetime.now(UTC).isoformat()
                fields["metadata_"] = {**meta, **fields.get("metadata_", {})}
        elif new_status is not None and new_status == package.status:
            # No-op status write - drop it so we don't emit a misleading
            # "status changed" update event for an unchanged value.
            fields.pop("status")

        if not fields:
            return await self.get_package(package_id)

        await self.repo.update_package_fields(package_id, **fields)

        await _safe_publish(
            "tendering.package.updated",
            {
                "package_id": str(package_id),
                "updated_fields": list(fields.keys()),
            },
            source_module="oe_tendering",
        )

        logger.info("Tender package updated: %s (fields=%s)", package_id, list(fields.keys()))

        # Re-fetch to return updated data with relationships
        return await self.get_package(package_id)

    @staticmethod
    def _fold_budget_fields(package: TenderPackage, fields: dict) -> None:
        """Move ``budget_override`` and ``resource_scope`` of a patch into the metadata.

        Both decide what the bids are measured against, so they are fixed once
        the package is decided, like the bids' own figures.
        """
        from app.modules.tendering.package_contents import OVERRIDE_KEY, read_scope, scope_to_metadata

        touched = [k for k in ("budget_override", "resource_scope") if k in fields]
        if not touched:
            return
        if package.status in _BID_FIGURES_FROZEN_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Package is '{package.status}'; its budget and scope are fixed",
            )
        meta = dict(fields.get("metadata") or {})
        if "budget_override" in fields:
            value = fields.pop("budget_override")
            meta[OVERRIDE_KEY] = format(Decimal(str(value)), "f") if value is not None else None
        if "resource_scope" in fields:
            raw = fields.pop("resource_scope")
            meta[SCOPE_KEY] = scope_to_metadata(raw["kinds"], raw.get("excluded") or {}) if raw else None
            if package.status != "draft" and read_scope(meta) != read_scope(package.metadata_):
                # Bidders price what they were sent; a change reaches them as an addendum.
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"code": "tender_scope.issued", "params": {"name": package.name}},
                )
        fields["metadata"] = meta

    async def package_positions(self, package: TenderPackage) -> list:
        """The bill positions of a package's BOQ in bill order, [] when it has none or it is gone."""
        if package.boq_id is None:
            return []
        from app.modules.boq.repository import PositionRepository

        return list(await PositionRepository(self.session).list_all_for_boq(package.boq_id))

    async def package_preview(self, package_id: uuid.UUID) -> PackagePreviewResponse:
        """Everything that goes out with a package, readable before it does.

        The lines are the ones the bidder link shows, with the buyer's budget
        beside each, the cost components of each line marked in or out of the
        package, the documents (addenda and the document changes they issue),
        and the firms on the distribution list with the state of their link.
        """
        from app.modules.tendering.bid_portal import BidPortalService, bidder_lines
        from app.modules.tendering.package_contents import package_budget, read_scope, scoped_line

        package = await self.get_package(package_id)
        positions = await self.package_positions(package)
        lines, priceable = bidder_lines(positions, package.metadata_)
        scope = read_scope(package.metadata_)
        budget = package_budget(priceable.values(), package.metadata_)
        _project_name, currency = await self._project_name_and_currency(package)

        out_lines: list[PackagePreviewLine] = []
        for line in lines:
            position = priceable.get(line["id"])
            if position is None:
                out_lines.append(PackagePreviewLine(**line))
                continue
            scoped = scoped_line(position, scope)
            out_lines.append(
                PackagePreviewLine(
                    **line,
                    budget_rate=scoped.unit_rate,
                    budget_total=scoped.total,
                    split=scoped.split,
                    unsplittable=scoped.unsplittable,
                    components=[
                        PackagePreviewComponent(
                            key=c.key,
                            name=c.name,
                            code=c.code,
                            kind=c.kind,
                            unit=c.unit,
                            quantity=c.quantity,
                            unit_cost=c.unit_cost,
                            included=c.included,
                        )
                        for c in scoped.components
                    ],
                )
            )

        invitations = await BidPortalService(self.session).list_invitations(package_id)
        latest: dict[str, str] = {}
        for inv in invitations:
            latest.setdefault(inv.recipient_id, inv.status)
        recipients = [
            PackagePreviewRecipient(
                company_name=str(r.get("company_name", "")),
                email=str(r.get("email", "")),
                status=str(r.get("status", "pending")),
                link_status=latest.get(str(r.get("id", ""))),
            )
            for r in self._read_recipients(package)
        ]
        documents = [
            PackagePreviewDocument(
                addendum_revision=a.revision_no,
                addendum_title=a.title,
                published=a.published_at is not None,
                title=str(d.get("title") or d.get("drawing_number") or ""),
                drawing_number=str(d.get("drawing_number") or ""),
                revision=str(d.get("revision") or ""),
                document_id=str(d.get("document_id")) if d.get("document_id") else None,
            )
            for a in await self.list_addenda(package_id)
            for d in (a.document_changes or [])
            if isinstance(d, dict)
        ]
        from app.modules.tendering.package_contents import SCOPE_KINDS

        return PackagePreviewResponse(
            package_id=package_id,
            name=package.name,
            description=package.description or "",
            status=package.status,
            deadline=package.deadline,
            currency=currency,
            lines=out_lines,
            item_count=len(priceable),
            budget_computed=budget.computed,
            budget_override=budget.override,
            budget_total=budget.effective,
            scope_kinds=sorted(scope.kinds) if scope is not None else list(SCOPE_KINDS),
            scope_active=scope is not None,
            recipients=recipients,
            documents=documents,
            bid_count=len(package.bids or []),
        )

    async def delete_package(self, package_id: uuid.UUID, *, actor_id: str | None = None) -> None:
        """Delete a package that never left the office.

        Only a draft with no bid, no link made and nothing sent may go: once a
        firm has the invitation, the tender is part of the record and is
        cancelled instead (:meth:`cancel_package`).

        Raises:
            HTTPException 404: the package does not exist.
            HTTPException 409: ``{"code": "package_in_use", ...}`` naming why.
        """
        from sqlalchemy import func, select

        from app.modules.tendering.models import TenderBidInvitation

        package = await self.get_package(package_id)
        sent = sum(1 for r in self._read_recipients(package) if r.get("status") == "sent" or r.get("sent_at"))
        links = (
            await self.session.execute(
                select(func.count())
                .select_from(TenderBidInvitation)
                .where(TenderBidInvitation.package_id == package_id)
            )
        ).scalar_one()
        linked = 0
        try:
            from app.modules.bid_management.models import BidPackage

            linked = (
                await self.session.execute(
                    select(func.count()).select_from(BidPackage).where(BidPackage.tender_id == package_id)
                )
            ).scalar_one()
        except ImportError:  # pragma: no cover - bid management not installed
            linked = 0
        reason = delete_refusal(package.status, len(package.bids or []), sent, int(links or 0), int(linked or 0))
        if reason is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "package_in_use",
                    "reason": reason,
                    "status": package.status,
                    "bids": len(package.bids or []),
                    "sent": sent,
                },
            )
        await self.repo.delete_package(package_id)
        await _safe_publish(
            "tendering.package.deleted",
            {"package_id": str(package_id), "project_id": str(package.project_id)},
            source_module="oe_tendering",
        )
        logger.info("Tender package deleted: %s by=%s", package_id, actor_id)

    async def cancel_package(
        self, package_id: uuid.UUID, reason: str = "", *, actor_id: str | None = None
    ) -> TenderPackage:
        """Cancel a tender: close it, record why, keep everything.

        The bidder links then answer that the tender is closed. An awarded
        package is not cancelled: the award has consequences (contract, order,
        rates in the bill) that a cancel would not undo, so it is closed instead.

        Raises:
            HTTPException 409: the package is awarded or already closed.
        """
        package = await self.get_package(package_id)
        if package.status in _BID_FIGURES_FROZEN_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "package_decided", "status": package.status},
            )
        meta = dict(package.metadata_ or {})
        now = datetime.now(UTC).isoformat()
        meta.update(
            {
                "cancelled_at": now,
                "cancelled_by": str(actor_id) if actor_id else None,
                "cancel_reason": reason,
                "closed_at": meta.get("closed_at") or now,
            }
        )
        await self.repo.update_package_fields(package_id, status="closed", metadata_=meta)
        await _safe_publish(
            "tendering.package.cancelled",
            {"package_id": str(package_id), "project_id": str(package.project_id), "reason": reason},
            source_module="oe_tendering",
        )
        logger.info("Tender package cancelled: %s by=%s", package_id, actor_id)
        return await self.get_package(package_id)

    # ── Bids ─────────────────────────────────────────────────────────────

    async def create_bid(self, package_id: uuid.UUID, data: BidCreate, *, via_portal: bool = False) -> TenderBid:
        """Create a new bid for a package.

        On a sealed package only the bidder link (``via_portal``) may add a
        bid; staff entry is refused until the opening.

        Raises:
            HTTPException 404: Package not found.
            HTTPException 409: The package is awarded or closed; its tender is
                over and a bid added now would join a decided comparison.
        """
        package = await self.get_package(package_id)
        if package.status in _BID_FIGURES_FROZEN_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Package is '{package.status}' and accepts no new bids",
            )
        sealed_pkg = await self._sealing(package_id)
        if sealed_pkg is not None and not via_portal:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SEALED_NOT_OPENED)

        # v3 §10 - ``BidLineItem.unit_rate`` is Decimal; dump in JSON
        # mode so the serializer converts it to a string (the JSON DB
        # column can't natively persist a ``Decimal`` object).
        line_items_raw = [item.model_dump(mode="json") for item in data.line_items]

        bid = TenderBid(
            package_id=package_id,
            company_name=data.company_name,
            contact_email=data.contact_email,
            total_amount=data.total_amount,
            currency=(data.currency or "").strip().upper() or await self._project_currency(package.project_id),
            # A bid that arrives submitted carries the moment it arrived.
            submitted_at=data.submitted_at
            or (datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if data.status == "submitted" else None),
            status=data.status,
            notes=data.notes,
            line_items=line_items_raw,
            # The tender BOQ revision this bid priced, unless the caller states one.
            metadata_={
                "boq_revision_no": addenda_logic.current_boq_revision(package.metadata_),
                **(data.metadata or {}),
            },
        )
        bid = await self.repo.create_bid(bid)

        event: dict[str, Any] = {
            "bid_id": str(bid.id),
            "package_id": str(package_id),
            "company_name": bid.company_name,
            "status": bid.status,
        }
        if sealed_pkg is None:
            event["total_amount"] = bid.total_amount
            event["currency"] = bid.currency
        else:
            event["sealed"] = True
        await _safe_publish("tendering.bid.created", event, source_module="oe_tendering")

        logger.info("Bid created: %s for package %s", bid.company_name, package_id)
        await self.advance_status(package_id, "collecting")
        return bid

    async def _project_currency(self, project_id: uuid.UUID) -> str:
        """The project's currency, the one a bid is priced in unless it says otherwise."""
        from app.modules.projects.repository import ProjectRepository  # noqa: PLC0415

        project = await ProjectRepository(self.session).get_by_id(project_id)
        return (getattr(project, "currency", "") or "").strip().upper()

    async def advance_status(self, package_id: uuid.UUID, target: str) -> TenderPackage:
        """Move an open package forward to ``target`` when it is behind it.

        A package already at or past ``target`` (or awarded, closed) is left
        as it is. The step is stamped in the metadata like a manual one.
        """
        package = await self.get_package(package_id)
        current = package.status
        if current not in _OPEN_STATES_IN_ORDER or target not in _OPEN_STATES_IN_ORDER:
            return package
        if _OPEN_STATES_IN_ORDER.index(current) >= _OPEN_STATES_IN_ORDER.index(target):
            return package
        meta = dict(package.metadata_ or {})
        now = datetime.now(UTC).isoformat()
        meta.setdefault("issued_at", now)
        meta.setdefault(f"{target}_at", now)
        meta["status_advanced"] = {"from": current, "to": target, "at": now}
        await self.repo.update_package_fields(package_id, status=target, metadata_=meta)
        package.status = target
        package.metadata_ = meta
        logger.info("Tender package %s moved %s -> %s by its own work", package_id, current, target)
        return package

    async def get_bid(self, bid_id: uuid.UUID) -> TenderBid:
        """Get a bid by ID. Raises 404 if not found."""
        bid = await self.repo.get_bid_by_id(bid_id)
        if bid is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Bid not found",
            )
        return bid

    async def list_bids(self, package_id: uuid.UUID) -> list[TenderBid]:
        """List all bids for a package."""
        await self.get_package(package_id)
        return await self.repo.list_bids_for_package(package_id)

    async def update_bid(self, bid_id: uuid.UUID, data: BidUpdate, *, via_portal: bool = False) -> TenderBid:
        """Update bid fields.

        A bid on a sealed package changes only through the bidder link until
        the opening, and never after it: its receipt fixes the content.

        Raises:
            HTTPException 404: Bid not found.
            HTTPException 409: The package is awarded or closed and the patch
                would change the bid's total, currency or line items.
        """
        bid = await self.get_bid(bid_id)
        sealed_pkg = await self._sealing(bid.package_id)
        if sealed_pkg is not None and not via_portal:
            if sealed_pkg.opened_at is None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SEALED_NOT_OPENED)
            touched = set(data.model_dump(exclude_unset=True)) - {"status"}
            if touched:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="sealed_bid_content_fixed")

        fields = data.model_dump(exclude_unset=True)

        # Map schema field 'metadata' to model column 'metadata_'. Merge a
        # partial metadata patch into the existing column instead of replacing
        # it wholesale, so a PATCH touching one key keeps the rest intact.
        if "metadata" in fields:
            incoming_meta = fields.pop("metadata")
            if isinstance(incoming_meta, dict):
                fields["metadata_"] = merge_metadata(bid.metadata_, incoming_meta)
            else:
                fields["metadata_"] = incoming_meta

        # Serialize line_items if present - JSON mode coerces Decimal to
        # string so the persisted JSON value matches the wire contract. The
        # dump above has already turned each item into a dict that still holds
        # Decimal values, so dump the models themselves, exactly as create_bid
        # does; otherwise an unchanged line never equals its stored form.
        if "line_items" in fields and data.line_items is not None:
            fields["line_items"] = [item.model_dump(mode="json") for item in data.line_items]

        # The winner of a decided package stays the winner: flipping an accepted
        # bid, or accepting another one, would leave the award record, the
        # contract draft and the bid statuses naming different firms.
        new_bid_status = fields.get("status")
        if new_bid_status is not None and new_bid_status != bid.status and "accepted" in (new_bid_status, bid.status):
            decided = await self.get_package(bid.package_id)
            if decided.status in _BID_FIGURES_FROZEN_STATES:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=t("api_errors.bid_status_fixed_after_award", status=decided.status),
                )

        # Once the package is decided the bid's money is final. Compared in the
        # stored form, so a client that sends the bid back unchanged is not
        # refused, and fields without money (notes, contact) stay editable.
        changed_money = [f for f in _BID_MONEY_FIELDS if f in fields and fields[f] != getattr(bid, f, None)]
        if changed_money:
            package = await self.get_package(bid.package_id)
            if package.status in _BID_FIGURES_FROZEN_STATES:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Bid is locked - package is '{package.status}'. "
                        "Its total, currency and line items cannot change after the award or close."
                    ),
                )

        if not fields:
            return await self.get_bid(bid_id)

        await self.repo.update_bid_fields(bid_id, **fields)

        await _safe_publish(
            "tendering.bid.updated",
            {
                "bid_id": str(bid_id),
                "updated_fields": list(fields.keys()),
            },
            source_module="oe_tendering",
        )

        logger.info("Bid updated: %s (fields=%s)", bid_id, list(fields.keys()))
        return await self.get_bid(bid_id)

    # ── Comparison ───────────────────────────────────────────────────────

    async def _sealing(self, package_id: uuid.UUID) -> Any:
        """The sealing row of a package; None for informal or a session-less test double."""
        if not hasattr(getattr(self, "session", None), "execute"):
            return None
        return await SealedTenderService(self.session).get(package_id)

    async def _closed_sealed_ids(self, package_ids: set[uuid.UUID]) -> set[uuid.UUID]:
        if not hasattr(getattr(self, "session", None), "execute"):
            return set()
        return await SealedTenderService(self.session).closed_package_ids(package_ids)

    async def _ensure_unsealed(self, package_id: uuid.UUID) -> None:
        """Refuse any computation over bid figures while the package is sealed."""
        if sealed_is_closed(await self._sealing(package_id)):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SEALED_NOT_OPENED)

    async def compare_bids(self, package_id: uuid.UUID) -> BidComparisonResponse:
        """Generate a side-by-side bid comparison for a package.

        Builds a matrix of positions vs. bids, computing totals and
        deviation percentages from the budget (first available BOQ rates).
        """
        await self._ensure_unsealed(package_id)
        package = await self.get_package(package_id)
        bids = await self.repo.list_bids_for_package(package_id)

        # Load BOQ positions as the budget baseline
        from app.modules.boq.service import BOQService

        boq_service = BOQService(self.session)
        try:
            boq_data = await boq_service.get_boq_with_positions(package.boq_id)
            budget_positions = _positions_in_scope(boq_data.positions, package.metadata_)
        except HTTPException:
            budget_positions = []

        # Build position map from BOQ (exact Decimal arithmetic).
        from app.modules.boq.gaeb_common import is_excluded_from_total, provis_kind
        from app.modules.tendering.package_contents import package_budget, read_scope, scoped_line

        scope = read_scope(package.metadata_)
        sections = line_sections(list(boq_data.positions)) if budget_positions else {}
        position_map: dict[str, dict] = {}
        budget_total = Decimal("0")
        budget_provis_total = Decimal("0")
        for pos in budget_positions:
            if is_heading_row(pos):
                continue
            pid = str(pos.id)
            qty = _to_decimal(pos.quantity)
            # The package's share of the line: the whole line unless a resource
            # scope leaves some of its components with the owner.
            scoped = scoped_line(pos, scope)
            rate = scoped.unit_rate
            total = scoped.total
            position_map[pid] = {
                "position_id": pid,
                "description": pos.description or "",
                "unit": pos.unit or "",
                "quantity": qty,
                "unit_rate": rate,
                "total": total,
                "ordinal": pos.ordinal or "",
                "is_line": _is_bill_line(pos),
                "provis": provis_kind(pos),
            }
            if is_excluded_from_total(pos):
                budget_provis_total += total
            else:
                budget_total += total

        # Index each bid's line items by position_id once → comparison is
        # O(positions·bids + bids·line_items) instead of the previous
        # O(positions·bids·line_items) triple nested scan.
        bid_line_index: dict[str, dict[str, dict]] = {}
        for bid in bids:
            idx: dict[str, dict] = {}
            for item in bid.line_items or []:
                key = item.get("position_id")
                if key and key not in idx:
                    idx[key] = item
            bid_line_index[str(bid.id)] = idx

        # Best-effort cross-currency guard. The BOQ/Position ORM carries no
        # single authoritative budget currency (currency is tracked per
        # position payload), so we can only suppress a deviation when the
        # budget currency is actually discoverable. When it is not, we do not
        # invent one - we simply do not suppress (degrades safely, never
        # emits a *wrong* percentage). Where bidders disagree among
        # themselves, the dominant bid currency is treated as the comparison
        # baseline so a single odd-currency bid cannot poison every row.
        bid_ccy_counts: dict[str, int] = {}
        for b in bids:
            c = (b.currency or "").strip().upper()
            if c:
                bid_ccy_counts[c] = bid_ccy_counts.get(c, 0) + 1
        baseline_currency = ""
        if budget_positions:
            baseline_currency = (getattr(budget_positions[0], "currency", "") or "").strip().upper()
        if not baseline_currency and bid_ccy_counts:
            baseline_currency = max(bid_ccy_counts.items(), key=lambda kv: (kv[1], kv[0]))[0]

        def _bid_currency(bid: TenderBid) -> str:
            return (bid.currency or "").strip().upper()

        def _same_currency(bid: TenderBid) -> bool:
            bc = _bid_currency(bid)
            return not baseline_currency or not bc or bc == baseline_currency

        # Build comparison rows
        rows: list[BidComparisonRow] = []
        # Priced lines per bid, section headers and blank placeholder rows not
        # counted, so a bid total can say how complete it is (``matched_lines``
        # of ``total_lines``) over the lines the bidders were sent.
        line_count = 0
        priced_lines: dict[str, int] = {str(b.id): 0 for b in bids}
        provis_by_bid: dict[str, Decimal] = {str(b.id): Decimal("0") for b in bids}
        for pid, pdata in position_map.items():
            bid_entries = []
            budget_rate: Decimal = pdata["unit_rate"]
            is_line = pdata["is_line"]
            if is_line:
                line_count += 1
            for bid in bids:
                matching = bid_line_index.get(str(bid.id), {}).get(pid)
                # A line the bidder sent no rate for is not priced. It carries no
                # figure at all (None, not 0), so no reader can rank it as the
                # cheapest price on the line or sum it as a zero.
                priced = bool(matching) and matching.get("unit_rate") not in (None, "")
                if priced:
                    if is_line:
                        priced_lines[str(bid.id)] += 1
                    bid_rate = _to_decimal(matching.get("unit_rate", 0))
                    bid_total = _to_decimal(matching.get("total", 0))
                    if pdata["provis"].lower() == "withouttotal":
                        provis_by_bid[str(bid.id)] += bid_total
                    if budget_rate > 0 and _same_currency(bid):
                        deviation = (bid_rate - budget_rate) / budget_rate * Decimal("100")
                        dev_val = round(float(deviation), 1)
                    else:
                        dev_val = 0.0
                    bid_entries.append(
                        {
                            "company_name": bid.company_name,
                            "bid_id": str(bid.id),
                            "unit_rate": _round2(bid_rate),
                            "total": _round2(bid_total),
                            "deviation_pct": dev_val,
                            "priced": True,
                        }
                    )
                else:
                    bid_entries.append(
                        {
                            "company_name": bid.company_name,
                            "bid_id": str(bid.id),
                            "unit_rate": None,
                            "total": None,
                            "deviation_pct": 0.0,
                            "priced": False,
                        }
                    )

            rows.append(
                BidComparisonRow(
                    position_id=pid,
                    ordinal=pdata["ordinal"],
                    description=pdata["description"],
                    unit=pdata["unit"],
                    unit_label=display_unit_for(pdata["unit"]),
                    budget_quantity=_round2(pdata["quantity"]),
                    budget_rate=_round2(budget_rate),
                    budget_total=_round2(pdata["total"]),
                    bids=bid_entries,
                    provis=pdata["provis"],
                    section_id=sections.get(pid, ("", "", ""))[0],
                    section_ordinal=sections.get(pid, ("", "", ""))[1],
                    section_title=sections.get(pid, ("", "", ""))[2],
                )
            )

        # A budget the buyer entered by hand replaces the sum for the bid
        # totals; the line rows keep the bill's figures.
        computed_total = budget_total
        budget = package_budget([], package.metadata_)
        if budget.override is not None:
            budget_total = budget.override

        compliance = addenda_logic.bid_compliance(package.metadata_, bids)
        # Build bid totals - never compute a deviation against the budget for
        # a bid quoted in a different currency (mixed-currency comparison is a
        # data error, not a 0% match).
        bid_totals = []
        for bid in bids:
            total = _to_decimal(bid.total_amount)
            # The 0.0 below is a placeholder, not a match; ``deviation_known``
            # lets a reader print N/A instead of "0.0%".
            # A bid with no amount is unpriced, not 100% under the budget.
            deviation_known = budget_total > 0 and total > 0 and _same_currency(bid)
            if deviation_known:
                deviation = (total - budget_total) / budget_total * Decimal("100")
                dev_val = round(float(deviation), 1)
            else:
                dev_val = 0.0
            bid_totals.append(
                {
                    "bid_id": str(bid.id),
                    "company_name": bid.company_name,
                    "total": _round2(total),
                    "currency": bid.currency,
                    "deviation_pct": dev_val,
                    "deviation_known": deviation_known,
                    "status": bid.status,
                    "matched_lines": priced_lines[str(bid.id)],
                    "total_lines": line_count,
                    # Priced Bedarfspositionen ohne Gesamtbetrag, shown apart.
                    "provis_total": _round2(provis_by_bid[str(bid.id)]),
                    **compliance.get(str(bid.id), {}),
                }
            )

        return BidComparisonResponse(
            package_id=package_id,
            package_name=package.name,
            bid_count=len(bids),
            bid_companies=[b.company_name for b in bids],
            budget_total=_round2(budget_total),
            budget_computed=_round2(computed_total),
            budget_override=_round2(budget.override) if budget.override is not None else None,
            budget_provis_total=_round2(budget_provis_total),
            rows=rows,
            bid_totals=bid_totals,
            current_boq_revision=addenda_logic.current_boq_revision(package.metadata_),
            published_addenda=len(addenda_logic.published_addenda(package.metadata_)),
        )

    async def apply_winner(
        self,
        package_id: uuid.UUID,
        bid_id: uuid.UUID,
        awarded_by: str | None = None,
    ) -> dict:
        """Apply a winning bid's unit rates back to the BOQ.

        Iterates the bid's ``line_items`` and updates the matching BOQ
        position ``unit_rate`` (recomputing ``total`` via quantity * new rate).
        A locked BOQ is never rewritten, and a bid priced as a lump sum has no
        line rates to write; the award still stands in both cases and the
        response names the reason in ``rates_skipped_reason`` (``boq_locked``
        or ``no_line_rates``, ``None`` when rates were written). A line the
        bid left unpriced keeps the bill's rate, and ``positions_unpriced``
        counts the package's lines that did.
        The package is transitioned to ``awarded``, the winning bid to
        ``accepted`` and every other bid to ``rejected``. An event is
        published for downstream budget / EVM modules.

        Lifecycle is enforced at the root:
        - the package must be in an awardable state (``collecting`` /
          ``evaluating``) - you cannot award a ``draft``/``issued`` package;
        - an already ``awarded``/``closed`` package cannot be re-awarded
          (no double-award);
        - a ``rejected``/disqualified bid cannot win.
        The decision-maker identity and timestamp are stamped into the
        package metadata (no dedicated column exists in the schema).
        """
        await self._ensure_unsealed(package_id)
        package = await self.get_package(package_id)
        bid = await self.get_bid(bid_id)

        if bid.package_id != package_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bid does not belong to this package",
            )
        if package.boq_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Package has no linked BOQ to write back to",
            )
        if package.status in _OPEN_STATES_IN_ORDER and bid.status not in _NON_AWARDABLE_BID_STATES:
            # A package with a valid bid is awarded whatever open step it was
            # left at; nobody has to click it through the lifecycle first.
            package = await self.advance_status(package_id, "evaluating")
        if package.status not in _AWARDABLE_PACKAGE_STATES:
            # Covers double-award (already 'awarded'), awarding a 'draft'
            # or 'issued' package, and re-awarding a 'closed' one.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Package in status {package.status!r} cannot be awarded; "
                    f"it must be one of {sorted(_AWARDABLE_PACKAGE_STATES)}"
                ),
            )
        if bid.status in _NON_AWARDABLE_BID_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(f"Bid is {bid.status!r} and cannot be awarded (disqualified bids are not eligible)"),
            )

        if _to_decimal(bid.total_amount) <= 0 and not any(
            isinstance(item, dict) and item.get("unit_rate") not in (None, "") for item in (bid.line_items or [])
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=t("api_errors.bid_has_no_price"),
            )

        # ── Currency-mismatch guard ────────────────────────────────────────
        # Awarding writes the winning bid's unit_rate values straight into
        # the BOQ positions (which are denominated in the project currency).
        # If the winning bid - or any of its line items - is quoted in a
        # different currency we would silently overwrite project-currency
        # rates with foreign-currency numbers, corrupting the budget.
        # Block the award and surface every offending entity so the user
        # can re-quote in the right currency or run FX conversion first.
        from app.modules.projects.repository import ProjectRepository

        project_repo = ProjectRepository(self.session)
        project = await project_repo.get_by_id(package.project_id)
        project_currency = (getattr(project, "currency", "") or "").strip().upper() if project is not None else ""
        if project_currency:
            offenders: list[dict[str, str]] = []
            bid_ccy = (bid.currency or "").strip().upper()
            if bid_ccy and bid_ccy != project_currency:
                offenders.append(
                    {
                        "bid_id": str(bid.id),
                        "scope": "bid",
                        "currency": bid_ccy,
                    }
                )
            for idx, item in enumerate(bid.line_items or []):
                # line_items are stored as plain dicts; an optional per-line
                # currency override is honoured if present (some bid imports
                # carry it explicitly, see GAEB X84 / Excel templates).
                line_ccy_raw = item.get("currency") if isinstance(item, dict) else None
                line_ccy = (line_ccy_raw or "").strip().upper() if line_ccy_raw else ""
                if line_ccy and line_ccy != project_currency:
                    offenders.append(
                        {
                            "bid_id": str(bid.id),
                            "scope": f"line[{idx}]",
                            "position_id": str(item.get("position_id") or ""),
                            "currency": line_ccy,
                        }
                    )
            if offenders:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail={
                        "code": "currency_mismatch",
                        "message": (
                            f"Winning bid currency does not match project "
                            f"currency {project_currency!r}; refusing to "
                            f"overwrite BOQ rates with foreign-currency values."
                        ),
                        "project_currency": project_currency,
                        "offenders": offenders,
                    },
                )

        # The award is the owner's earliest legal commitment, so the release
        # check runs here, before any write; the contract and PO the award
        # subscribers draft inherit this check and are not checked again.
        # ``ok`` when no commitment matrix is installed or the package is not
        # linked to a commitment item; ``block`` raises 409.
        # The award terms decide the figure: a blocked firm, a lapsed certificate
        # or a negotiated bid without its approved final offer refuses the award
        # (409), and the contract sum after discount or lump sum is what binds.
        from app.modules.tendering.award_terms import AwardTermsService

        award_preview = await AwardTermsService(self.session).assert_awardable(package, bid, project)

        from app.core import commitment_guard

        guard_verdict = await commitment_guard.enforce(
            self.session,
            project_id=package.project_id,
            kind="tender_package",
            document_id=package_id,
            new_amount=award_preview.contract_sum,
            currency=(bid.currency or project_currency or "").strip().upper(),
            actor_id=awarded_by,
        )

        from sqlalchemy import select, update

        from app.modules.boq.models import BOQ, Position
        from app.modules.boq.service import _quantize_money_str
        from app.modules.tendering.section_award import PRICE_BASIS, stamp_price_source

        # The rates go into the bill only where they can go honestly. A locked
        # bill is an approved baseline: an award must not rewrite it behind the
        # approval, so the award stands and the bill is left as approved. A bid
        # priced as a lump sum carries no line rates, so there is nothing to
        # write. Either way the caller is told why, instead of reading an award
        # that "wrote the rates back" into a bill that never changed.
        boq_locked = bool(
            (await self.session.execute(select(BOQ.is_locked).where(BOQ.id == package.boq_id))).scalar_one_or_none()
        )
        # A line the winner sent no rate for (no key, null or empty) is not
        # priced, and the bill keeps its own rate there: writing it would
        # replace the estimate with 0. A rate of 0 that was sent is a price and
        # is written.
        rate_lines = [
            item
            for item in (bid.line_items or [])
            if isinstance(item, dict) and item.get("position_id") and item.get("unit_rate") not in (None, "")
        ]
        rates_skipped_reason: str | None = None
        if boq_locked:
            rates_skipped_reason = "boq_locked"
            rate_lines = []
        elif not rate_lines:
            rates_skipped_reason = "no_line_rates"
        else:
            from app.modules.tendering.package_contents import read_scope

            if read_scope(package.metadata_) is not None:
                # The bid prices part of each line (labour without the owner's
                # materials, say); written as the line's rate it would drop the
                # rest of the line's cost from the estimate.
                rates_skipped_reason = "partial_scope"
                rate_lines = []

        # How many of the package's lines keep the bill's rate because the
        # winner did not price them, so the caller can say so. Section headers
        # and blank placeholder rows are not lines (``_is_bill_line``); a
        # locked bill keeps every rate for its own reason.
        positions_unpriced = 0
        if not boq_locked:
            bill_rows = (
                await self.session.execute(
                    select(
                        Position.id, Position.unit, Position.description, Position.quantity, Position.unit_rate
                    ).where(Position.boq_id == package.boq_id)
                )
            ).all()
            priced_ids = {str(item.get("position_id")) for item in rate_lines}
            positions_unpriced = sum(
                1
                for row in _positions_in_scope(list(bill_rows), package.metadata_)
                if _is_bill_line(row) and str(row.id) not in priced_ids
            )

        updated = 0
        awarded_stamp = datetime.now(UTC).isoformat()
        for item in rate_lines:
            pos_id = item.get("position_id")
            rate = _to_decimal(item.get("unit_rate"))
            try:
                pos_uuid = uuid.UUID(str(pos_id))
            except (ValueError, AttributeError):
                continue
            pos = await self.session.get(Position, pos_uuid)
            if pos is None:
                continue
            # A bid stores position_id values as free-form JSON; never trust
            # them to belong to this package's BOQ. Skip any foreign position
            # so a winning bid can only ever overwrite rates in its own BOQ.
            if pos.boq_id != package.boq_id:
                continue
            qty = _to_decimal(pos.quantity)
            # Quantize at this write boundary the same way every other BOQ
            # writer does (boq/service.py:_quantize_money_str). Writing the raw
            # Decimal would store more than 4 fractional digits and break the
            # money invariant the BOQ engine assumes, forcing a needless rewrite
            # on the next recompute.
            rate_str = _quantize_money_str(rate)
            new_total_str = _quantize_money_str(qty * rate)
            # The rate is an awarded quotation: say so on the line, and keep a
            # resource build-up on it from re-deriving the awarded figure.
            await self.session.execute(
                update(Position)
                .where(Position.id == pos.id, Position.boq_id == package.boq_id)
                .values(
                    unit_rate=rate_str,
                    total=new_total_str,
                    price_basis=PRICE_BASIS,
                    metadata_=stamp_price_source(
                        pos.metadata_,
                        package_id=package_id,
                        bid_id=bid_id,
                        company_name=bid.company_name,
                        awarded_at=awarded_stamp,
                        awarded_by=awarded_by,
                    ),
                )
            )
            updated += 1

        # Stamp decision-maker identity + timestamp into package metadata
        # (the data model keeps lifecycle audit trail in metadata_).
        meta = dict(package.metadata_ or {})
        meta.setdefault("awarded_at", datetime.now(UTC).isoformat())
        if awarded_by:
            meta["awarded_by"] = str(awarded_by)
        meta["awarded_bid_id"] = str(bid_id)

        # Flip statuses - package: awarded, winning bid: accepted,
        # every competing bid: rejected (a closed tender has one winner).
        await self.repo.update_package_fields(package_id, status="awarded", metadata_=meta)
        all_bids = await self.repo.list_bids_for_package(package_id)
        for other in all_bids:
            if other.id == bid_id:
                if other.status != "accepted":
                    await self.repo.update_bid_fields(bid_id, status="accepted")
            elif other.status not in ("rejected",):
                await self.repo.update_bid_fields(other.id, status="rejected")

        from app.modules.tendering.award_flow import controlling_fields

        controlling = await controlling_fields(self.session, package, bid)
        # After commit, not now: the subscribers (the purchase order and the
        # contract draft) open their own sessions, and an award that rolls
        # back must not leave either behind.
        publish_after_commit(
            self.session,
            "tendering.package.awarded",
            {
                **controlling,
                "package_id": str(package_id),
                "bid_id": str(bid_id),
                "company_name": bid.company_name,
                "positions_updated": updated,
                "positions_unpriced": positions_unpriced,
                "rates_skipped_reason": rates_skipped_reason,
                "boq_id": str(package.boq_id),
                "awarded_by": str(awarded_by) if awarded_by else None,
                "idempotency_key": tender_award_key(package_id, bid_id),
            },
            source_module="oe_tendering",
        )

        logger.info(
            "Tender winner applied: package=%s bid=%s positions_updated=%s by=%s",
            package_id,
            bid_id,
            updated,
            awarded_by,
        )
        result = {
            "package_id": str(package_id),
            "bid_id": str(bid_id),
            "positions_updated": updated,
            "positions_unpriced": positions_unpriced,
            "rates_skipped_reason": rates_skipped_reason,
            "boq_id": str(package.boq_id),
        }
        if guard_verdict.result == "warn":
            result["commitment_guard"] = guard_verdict.as_dict()
        return result

    # ── Distribution to subcontractors ─────────────────────────────────────
    # The recipient list lives in the package ``metadata_`` JSON store under
    # ``recipients`` (the same extensible-per-package pattern used for addenda),
    # so distribution needs no new table or migration. Each recipient records
    # who it went to and the per-recipient send state/timestamp. Distribution
    # reuses the platform email sender (``app.core.email``); when SMTP is not
    # configured the sender falls back to the console backend and never raises,
    # so the action degrades to a clear "sent via console" status on a dev
    # checkout instead of crashing. Each entry shape:
    #   {id, company_name, email, subcontractor_id, status, sent_at,
    #    last_error, created_at}

    @staticmethod
    def _read_recipients(package: TenderPackage) -> list[dict]:
        raw = (package.metadata_ or {}).get("recipients")
        return [r for r in raw if isinstance(r, dict)] if isinstance(raw, list) else []

    @staticmethod
    def _recipient_to_response(raw: dict) -> RecipientResponse:
        return RecipientResponse(
            id=str(raw.get("id", "")),
            company_name=str(raw.get("company_name", "")),
            email=str(raw.get("email", "")),
            subcontractor_id=raw.get("subcontractor_id"),
            contact_id=raw.get("contact_id"),
            status=str(raw.get("status", "pending")),
            sent_at=raw.get("sent_at"),
            last_error=raw.get("last_error"),
            created_at=str(raw.get("created_at", "")),
        )

    async def list_recipients(self, package_id: uuid.UUID) -> list[RecipientResponse]:
        """List a package's distribution recipients."""
        package = await self.get_package(package_id)
        return [self._recipient_to_response(r) for r in self._read_recipients(package)]

    async def add_recipient(
        self,
        package_id: uuid.UUID,
        data: RecipientCreate,
        tenant_id: str | None = None,
    ) -> RecipientResponse:
        """Add a subcontractor to a package's distribution list.

        De-duplicates on a case-insensitive email match so the same firm is
        not invited twice; returns the existing entry if already present.

        The entry carries ``contact_id`` of the directory contact: the one named
        in ``data.contact_id`` (404 unless it belongs to ``tenant_id``), else the
        same-tenant contact with that email (none is created: a recipient is a firm).
        """
        from app.modules.contacts import bridge  # noqa: PLC0415

        package = await self.get_package(package_id)
        recipients = self._read_recipients(package)
        email_norm = data.email.strip().lower()
        for r in recipients:
            if str(r.get("email", "")).strip().lower() == email_norm:
                return self._recipient_to_response(r)
        contact_id: str | None = None
        if data.contact_id is not None:
            contact = await bridge.get_contact_in_tenant(self.session, data.contact_id, tenant_id=tenant_id)
            if contact is None:
                raise HTTPException(status_code=404, detail="Contact not found")
            contact_id = str(contact.id)
        else:
            resolved = await bridge.find_contact_by_email(self.session, data.email, tenant_id=tenant_id)
            contact_id = str(resolved.id) if resolved is not None else None
        # A firm the subcontractor directory blocks is not invited (409 award.bidder_blocked).
        from app.modules.tendering.award_terms import AwardTermsService  # noqa: PLC0415

        await AwardTermsService(self.session).invite_gate(
            package, subcontractor_id=data.subcontractor_id, contact_id=contact_id
        )
        entry = {
            "id": str(uuid.uuid4()),
            "company_name": data.company_name,
            "email": data.email,
            "subcontractor_id": data.subcontractor_id,
            "contact_id": contact_id,
            "status": "pending",
            "sent_at": None,
            "last_error": None,
            "created_at": datetime.now(UTC).isoformat(),
        }
        meta = dict(package.metadata_ or {})
        meta["recipients"] = [*recipients, entry]
        await self.repo.update_package_fields(package_id, metadata_=meta)
        logger.info("Tender recipient added: package=%s company=%s", package_id, data.company_name)
        return self._recipient_to_response(entry)

    async def _checked_import_rows(self, package: TenderPackage, filename: str, content: bytes) -> list:
        from app.modules.tendering.recipient_import import (  # noqa: PLC0415
            RecipientFileError,
            check_rows,
            parse_recipient_file,
        )

        try:
            rows = parse_recipient_file(filename, content)
        except RecipientFileError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        existing = {str(r.get("email", "")) for r in self._read_recipients(package)}
        return check_rows(rows, existing)

    @staticmethod
    def _import_row_response(row) -> RecipientImportRow:  # noqa: ANN001
        return RecipientImportRow(
            line=row.line,
            company=row.company,
            contact_name=row.contact_name,
            email=row.email,
            trade=row.trade,
            vat_id=row.vat_id,
            issues=list(row.issues),
            valid=row.valid,
        )

    async def preview_recipient_import(
        self, package_id: uuid.UUID, filename: str, content: bytes
    ) -> RecipientImportPreview:
        """Check a CSV/XLSX recipient file row by row; stores nothing."""
        package = await self.get_package(package_id)
        rows = await self._checked_import_rows(package, filename, content)
        return RecipientImportPreview(
            total=len(rows),
            valid=sum(1 for r in rows if r.valid),
            rows=[self._import_row_response(r) for r in rows],
        )

    async def import_recipients(
        self, package_id: uuid.UUID, filename: str, content: bytes, tenant_id: str | None = None
    ) -> RecipientImportResult:
        """Add the valid rows of a recipient file; invalid rows are returned, not stored.

        Each added firm goes through the contact bridge: a same-tenant contact
        with that email is linked (its own fields are never overwritten), else a
        contact is created from the row. Two contacts are never merged.
        """
        from app.modules.contacts import bridge  # noqa: PLC0415

        package = await self.get_package(package_id)
        rows = await self._checked_import_rows(package, filename, content)
        recipients = self._read_recipients(package)
        added: list[dict] = []
        blocked: list[str] = []
        created = linked = 0
        from app.modules.tendering.award_terms import AwardTermsService  # noqa: PLC0415

        gate = AwardTermsService(self.session).invitation_checker(package)
        for row in rows:
            if not row.valid:
                continue
            existing = await bridge.find_contact_by_email(self.session, row.email, tenant_id=tenant_id)
            contact = await bridge.ensure_contact_for_person(
                self.session,
                full_name=row.contact_name or None,
                email=row.email,
                phone=None,
                contact_type="subcontractor",
                module_tag=bridge.SUBCONTRACTOR_TAG,
                tenant_id=tenant_id,
            )
            if await gate.blocks_invitation(contact_id=contact.id):
                blocked.append(row.company)
                continue
            if existing is None:
                contact.company_name = row.company
                contact.vat_number = row.vat_id or None
                if row.trade:
                    contact.custom_properties = {**(contact.custom_properties or {}), "trade": row.trade}
                created += 1
            else:
                linked += 1
            added.append(
                {
                    "id": str(uuid.uuid4()),
                    "company_name": row.company,
                    "email": row.email,
                    "subcontractor_id": None,
                    "contact_id": str(contact.id),
                    "status": "pending",
                    "sent_at": None,
                    "last_error": None,
                    "created_at": datetime.now(UTC).isoformat(),
                }
            )
        if added:
            meta = dict(package.metadata_ or {})
            meta["recipients"] = [*recipients, *added]
            await self.repo.update_package_fields(package_id, metadata_=meta)
        logger.info("Tender recipients imported: package=%s added=%d", package_id, len(added))
        return RecipientImportResult(
            added=[self._recipient_to_response(a) for a in added],
            skipped=[self._import_row_response(r) for r in rows if not r.valid],
            contacts_created=created,
            contacts_linked=linked,
            blocked=blocked,
        )

    async def remove_recipient(self, package_id: uuid.UUID, recipient_id: str) -> None:
        """Remove a recipient from a package's distribution list."""
        package = await self.get_package(package_id)
        recipients = self._read_recipients(package)
        remaining = [r for r in recipients if str(r.get("id")) != str(recipient_id)]
        if len(remaining) == len(recipients):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recipient not found")
        meta = dict(package.metadata_ or {})
        meta["recipients"] = remaining
        await self.repo.update_package_fields(package_id, metadata_=meta)
        # A firm taken off the list must not keep a working price-entry link.
        from app.modules.tendering.bid_portal import BidPortalService

        await BidPortalService(self.session).retire_others(package_id, str(recipient_id), keep=None)
        logger.info("Tender recipient removed: package=%s recipient=%s", package_id, recipient_id)

    async def distribute_package(
        self,
        package_id: uuid.UUID,
        data: DistributeRequest,
        *,
        actor_id: str | None = None,
        origin: str = "",
    ) -> DistributeResponse:
        """Email the tender package to its recipients and record send state.

        Reuses the platform email sender (``app.core.email.get_email_service``).
        Each recipient gets one ``EmailMessage`` so the per-recipient delivery
        status stays independent; we stamp ``status``/``sent_at`` (or
        ``last_error``) back onto the recipient entry in package metadata.

        Graceful no-SMTP behaviour: ``EmailService.send`` never raises and, when
        ``EMAIL_BACKEND`` is the default ``console`` (or ``smtp`` without a
        configured ``SMTP_HOST``), it logs the message and returns ``ok=True``
        via the console backend. The response reports the resolved ``backend``
        and ``smtp_configured`` so the UI can tell the operator whether real
        mail went out. A genuinely failed delivery (smtp configured but the
        server refused) is recorded as ``failed`` without aborting the batch.

        The package is moved to ``issued`` on the first successful send if it is
        still a draft, mirroring the existing lifecycle (draft -> issued).
        """
        from app.config import get_settings
        from app.core.email import EmailMessage, get_email_service
        from app.core.email.service import email_delivery_enabled

        package = await self.get_package(package_id)
        recipients = self._read_recipients(package)
        if not recipients:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No recipients on the distribution list; add subcontractors before distributing",
            )

        requested = {str(rid) for rid in data.recipient_ids}

        settings = get_settings()
        smtp_configured = email_delivery_enabled(settings)
        service = get_email_service()
        backend_name = service.backend_name

        # Each email carries the recipient's own price-entry link (made per
        # send below): the bidder has no account, so the internal
        # ``/tendering`` route would only show them a login page.
        from app.modules.tendering.bid_portal import BidPortalService, bid_link_url, usable_recipient_id
        from app.modules.tendering.invitation_email import email_locale, invitation_subject

        portal = BidPortalService(self.session)

        # Resolve a reporting currency / project name once (tenant-correct:
        # the project was already verified as accessible by the router). The
        # email is written in the project's language, not the sender's.
        from app.modules.projects.repository import ProjectRepository

        project = await ProjectRepository(self.session).get_by_id(package.project_id)
        project_name = (getattr(project, "name", "") or "") if project is not None else ""
        locale = email_locale(getattr(project, "locale", None) if project is not None else None)
        from app.core.company_profile import read_company_profile
        from app.modules.letter_templates.service import resolve as resolve_letter
        from app.modules.tendering.letter_texts import INVITATION_KEY

        letter = await resolve_letter(self.session, INVITATION_KEY, locale, package.project_id)
        invitation_text = letter.text
        try:
            sender_company = read_company_profile().get("legal_name", "") or ""
        except Exception:  # noqa: BLE001 - an email never fails on a missing profile
            sender_company = ""

        results: list[DistributeResultEntry] = []
        sent_count = 0
        failed_count = 0
        skipped_count = 0
        any_sent = False

        # Work on a copy we can mutate, keyed by id, preserving order.
        by_id = {str(r.get("id")): dict(r) for r in recipients}

        for rid, r in by_id.items():
            if requested and rid not in requested:
                continue
            if r.get("status") == "sent" and not data.resend:
                skipped_count += 1
                results.append(
                    DistributeResultEntry(
                        recipient_id=rid,
                        company_name=str(r.get("company_name", "")),
                        email=str(r.get("email", "")),
                        status="skipped",
                        detail="already sent (use resend to send again)",
                    )
                )
                continue

            to_email = str(r.get("email", "")).strip()
            company = str(r.get("company_name", "")) or "Sir or Madam"
            if not to_email:
                failed_count += 1
                r["status"] = "failed"
                r["last_error"] = "missing email"
                results.append(
                    DistributeResultEntry(
                        recipient_id=rid,
                        company_name=company,
                        email="",
                        status="failed",
                        detail="missing email",
                    )
                )
                continue
            if usable_recipient_id(r.get("id")) is None:
                # A link is keyed on the recipient; one without an id would
                # share its link with every other such entry.
                failed_count += 1
                r["status"] = "failed"
                r["last_error"] = "missing recipient id"
                results.append(
                    DistributeResultEntry(
                        recipient_id=rid,
                        company_name=company,
                        email=to_email,
                        status="failed",
                        detail="missing recipient id",
                    )
                )
                continue

            # A fresh link per send. A firm that already submitted gets a
            # read-only receipt link (``mint`` carries the submitted state);
            # only the buyer's explicit reopen makes it writable. The older
            # link stays valid until this email is known to have gone out, so
            # a failed send never leaves the firm with no working link.
            invitation, token = await portal.mint(package, r, actor_id=actor_id)
            subject = invitation_subject(
                locale,
                package.name,
                text=invitation_text,
                values={
                    "bidder": str(r.get("company_name", "") or "").strip(),
                    "project": project_name,
                    "deadline": package.deadline or "",
                    "company": sender_company,
                },
            )
            html_body = self._build_distribution_html(
                company_name=str(r.get("company_name", "") or "").strip(),
                package=package,
                project_name=project_name,
                action_url=bid_link_url(token, origin),
                custom_message=data.message,
                locale=locale,
                text=invitation_text,
                sender_company=sender_company,
            )

            try:
                result = await service.send(
                    EmailMessage(
                        to=to_email,
                        subject=subject,
                        html_body=html_body,
                        tags=["tendering", "distribution", str(package_id)],
                    ),
                )
                ok = bool(getattr(result, "ok", False))
                reason = getattr(result, "reason", "") or ""
            except Exception as exc:  # noqa: BLE001 - degrade, never crash distribution
                ok = False
                reason = f"send crashed: {type(exc).__name__}"
                logger.warning("Tender distribution send crashed: package=%s to=%s", package_id, to_email)

            now = datetime.now(UTC).isoformat()
            if ok:
                await portal.retire_others(package_id, rid, keep=invitation.id)
            else:
                await self.session.delete(invitation)
                await self.session.flush()
            if ok:
                sent_count += 1
                any_sent = True
                r["status"] = "sent"
                r["sent_at"] = now
                r["last_error"] = None
                results.append(
                    DistributeResultEntry(
                        recipient_id=rid,
                        company_name=company,
                        email=to_email,
                        status="sent",
                        detail=reason or "sent",
                    )
                )
            else:
                failed_count += 1
                r["status"] = "failed"
                r["last_error"] = reason
                results.append(
                    DistributeResultEntry(
                        recipient_id=rid,
                        company_name=company,
                        email=to_email,
                        status="failed",
                        detail=reason or "delivery failed",
                    )
                )

        # Persist the updated recipient states and a distribution audit stamp.
        meta = dict(package.metadata_ or {})
        meta["recipients"] = list(by_id.values())
        meta["last_distributed_at"] = datetime.now(UTC).isoformat()
        if actor_id:
            meta["last_distributed_by"] = str(actor_id)

        if any_sent:
            from app.modules.doc_templates.service import log_letter_issue

            await log_letter_issue(
                self.session,
                INVITATION_KEY,
                str(package_id),
                package.project_id,
                letter.language,
                actor_id,
                wording="project" if letter.source == "project" else None,
            )

        new_status = package.status
        if any_sent and package.status == "draft":
            new_status = "issued"
            meta.setdefault("issued_at", datetime.now(UTC).isoformat())

        if new_status != package.status:
            await self.repo.update_package_fields(package_id, status=new_status, metadata_=meta)
        else:
            await self.repo.update_package_fields(package_id, metadata_=meta)

        await _safe_publish(
            "tendering.package.distributed",
            {
                "package_id": str(package_id),
                "sent_count": sent_count,
                "failed_count": failed_count,
                "skipped_count": skipped_count,
                "backend": backend_name,
                "distributed_by": str(actor_id) if actor_id else None,
            },
            source_module="oe_tendering",
        )

        logger.info(
            "Tender package distributed: package=%s sent=%s failed=%s skipped=%s backend=%s by=%s",
            package_id,
            sent_count,
            failed_count,
            skipped_count,
            backend_name,
            actor_id,
        )

        return DistributeResponse(
            package_id=package_id,
            package_name=package.name,
            backend=backend_name,
            smtp_configured=smtp_configured,
            sent_count=sent_count,
            failed_count=failed_count,
            skipped_count=skipped_count,
            results=results,
        )

    @staticmethod
    def _build_distribution_html(
        *,
        company_name: str,
        package: TenderPackage,
        project_name: str,
        action_url: str,
        custom_message: str | None,
        locale: str = "en",
        text: Any = None,
        sender_company: str = "",
    ) -> str:
        """Render the invitation-to-tender email body in ``locale``.

        The strings live in :mod:`app.modules.tendering.invitation_email`; an
        empty ``company_name`` reads as a generic salutation.
        """
        from app.modules.tendering.invitation_email import invitation_html

        return invitation_html(
            locale=locale,
            company_name=company_name,
            package_name=package.name,
            project_name=project_name,
            description=package.description or "",
            deadline=package.deadline or "",
            custom_message=custom_message,
            action_url=action_url,
            text=text,
            sender_company=sender_company,
        )

    # ── Decision documents (award / rejection PDFs) ─────────────────────────

    async def _letter_text(self, package: Any, key: str, override: Any = None) -> Any:
        """The wording for one letter: the one-off *override*, else the resolved template.

        Resolution is project, company, default in the project's language
        (:mod:`app.modules.letter_templates.service`). The language used is
        kept on ``self.last_letter_language`` for the response header.
        """
        from app.core.letter_templates import default_text, template_language
        from app.modules.letter_templates.service import project_language, require_template, resolve

        template = require_template(key)
        session = getattr(self, "session", None)
        project_id = getattr(package, "project_id", None)
        if session is None:
            self.last_letter_language = template_language(template, None)
            self.last_letter_wording = "override" if override else None
            return override or default_text(template, self.last_letter_language)
        if override is not None:
            self.last_letter_language = template_language(template, await project_language(session, project_id))
            self.last_letter_wording = "override"
            return override
        resolved = await resolve(session, key, None, project_id)
        self.last_letter_language = resolved.language
        self.last_letter_wording = "project" if resolved.source == "project" else None
        return resolved.text

    async def build_award_letter_pdf(
        self, package_id: uuid.UUID, bid_id: uuid.UUID, text: Any = None
    ) -> tuple[bytes, str]:
        """Generate a PDF letter of award for a winning bid.

        Returns ``(pdf_bytes, filename)``. Tenant scoping is enforced at the
        router (project access on the package) plus the bid-belongs-to-package
        check here. The winning bid is normally the package's recorded
        ``awarded_bid_id`` and/or a bid in ``accepted`` status, but we render
        for any bid the caller selects so an award letter can be produced for
        the recommended winner before the formal award is applied.
        """
        from app.modules.tendering.pdf_documents import generate_award_letter_pdf

        await self._ensure_unsealed(package_id)
        package = await self.get_package(package_id)
        bid = await self.get_bid(bid_id)
        if bid.package_id != package_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bid does not belong to this package",
            )

        project_name, _currency = await self._project_name_and_currency(package)
        meta = package.metadata_ or {}
        from app.modules.tendering.letter_texts import AWARD_KEY

        letter = await self._letter_text(package, AWARD_KEY, text)
        # The arguments are plain values read above. Laying out the PDF is pure CPU,
        # so it runs in a worker thread and the event loop keeps serving requests.
        pdf = await asyncio.to_thread(
            generate_award_letter_pdf,
            package_name=package.name,
            package_ref=str(package_id)[:8],
            project_name=project_name,
            company_name=bid.company_name,
            contact_email=bid.contact_email or "",
            awarded_amount=bid.total_amount or "0",
            currency=bid.currency or "",
            awarded_at=meta.get("awarded_at"),
            awarded_by_name=meta.get("awarded_by_name"),
            notes=bid.notes or None,
            text=letter,
            locale=self.last_letter_language,
            issuer=await self._letter_issuer(package),
            country=await self._project_country(package),
        )
        filename = f"award_letter_{self._slug(package.name)}_{self._slug(bid.company_name)}.pdf"
        return pdf, filename

    async def build_rejection_letter_pdf(
        self, package_id: uuid.UUID, bid_id: uuid.UUID, text: Any = None
    ) -> tuple[bytes, str]:
        """Generate a PDF rejection notice for an unsuccessful bid.

        Returns ``(pdf_bytes, filename)``. The notice does not disclose the
        winning price by default: the other bidders' prices are commercial
        information, and in most private tenders the unsuccessful bidder learns
        only that it was not selected. Some public procurement regimes require
        the awarded value in the notice, so a package can opt in through
        ``metadata.disclose_award_sum`` (off unless set to ``true``). Even then
        the sum is printed only in the rejected bid's own currency, never
        blended.
        """
        from app.modules.tendering.pdf_documents import generate_rejection_letter_pdf

        await self._ensure_unsealed(package_id)
        package = await self.get_package(package_id)
        bid = await self.get_bid(bid_id)
        if bid.package_id != package_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bid does not belong to this package",
            )

        project_name, _currency = await self._project_name_and_currency(package)
        meta = package.metadata_ or {}

        # The awarded sum only where the package opted in, the winning bid
        # resolves, and it shares the rejected bid's currency.
        winning_amount: str | None = None
        awarded_bid_id = meta.get("awarded_bid_id")
        if awarded_bid_id and meta.get(DISCLOSE_AWARD_SUM_KEY) is True:
            try:
                winner = await self.repo.get_bid_by_id(uuid.UUID(str(awarded_bid_id)))
            except (ValueError, AttributeError):
                winner = None
            if (
                winner is not None
                and winner.package_id == package_id
                and (winner.currency or "").strip().upper() == (bid.currency or "").strip().upper()
            ):
                winning_amount = winner.total_amount or None

        from app.modules.tendering.letter_texts import REJECTION_KEY

        letter = await self._letter_text(package, REJECTION_KEY, text)
        # The arguments are plain values read above. Laying out the PDF is pure CPU,
        # so it runs in a worker thread and the event loop keeps serving requests.
        pdf = await asyncio.to_thread(
            generate_rejection_letter_pdf,
            package_name=package.name,
            package_ref=str(package_id)[:8],
            project_name=project_name,
            company_name=bid.company_name,
            contact_email=bid.contact_email or "",
            bid_amount=bid.total_amount or None,
            currency=bid.currency or "",
            winning_amount=winning_amount,
            rejected_at=meta.get("awarded_at"),
            signed_by_name=meta.get("awarded_by_name"),
            reason=(bid.notes or None),
            text=letter,
            locale=self.last_letter_language,
            issuer=await self._letter_issuer(package),
            country=await self._project_country(package),
        )
        filename = f"rejection_notice_{self._slug(package.name)}_{self._slug(bid.company_name)}.pdf"
        return pdf, filename

    async def _letter_issuer(self, package: Any) -> dict | None:
        """The company of the group a letter of *package* is issued in (see ``award_flow``)."""
        from app.modules.tendering.award_flow import issuer_for

        return await issuer_for(getattr(self, "session", None), package)

    async def _project_name_and_currency(self, package: TenderPackage) -> tuple[str, str]:
        """Resolve (project_name, project_currency) for a package's project."""
        from app.modules.projects.repository import ProjectRepository

        project = await ProjectRepository(self.session).get_by_id(package.project_id)
        if project is None:
            return "", ""
        name = getattr(project, "name", "") or ""
        currency = (getattr(project, "currency", "") or "").strip().upper()
        return name, currency

    async def _project_country(self, package: TenderPackage) -> str | None:
        """The country the package's project writes its documents for, ``None`` when unknown."""
        from app.core.regional_format import project_country
        from app.modules.projects.repository import ProjectRepository

        return project_country(await ProjectRepository(self.session).get_by_id(package.project_id))

    @staticmethod
    def _slug(value: str) -> str:
        """Filesystem-safe slug for a download filename."""
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (value or "").strip())
        return (safe or "tender")[:40]

    # ── Addenda (mid-tender clarifications) ────────────────────────────────
    # Addenda live in the package ``metadata_`` JSON store under ``addenda``
    # (an append-only list of revision dicts). No dedicated table is needed:
    # an addendum is a small, package-scoped revision log and ``metadata_`` is
    # already the data model's extensible per-package store. Each entry shape:
    #   {id, revision_no, title, body, published_at, published_by_user_id,
    #    acknowledged_by: [{bidder_id, acknowledged_at, user_id}],
    #    created_at, updated_at}

    @staticmethod
    def _addendum_to_response(package_id: uuid.UUID, raw: dict, meta: dict | None = None) -> AddendumResponse:
        acks = [
            AddendumAckEntry(
                bidder_id=str(a.get("bidder_id", "")),
                acknowledged_at=str(a.get("acknowledged_at", "")),
                user_id=a.get("user_id"),
            )
            for a in (raw.get("acknowledged_by") or [])
            if isinstance(a, dict)
        ]
        return AddendumResponse(
            id=str(raw.get("id", "")),
            package_id=package_id,
            revision_no=int(raw.get("revision_no", 0)),
            title=str(raw.get("title", "")),
            body=raw.get("body"),
            published_at=raw.get("published_at"),
            published_by_user_id=raw.get("published_by_user_id"),
            acknowledged_by=acks,
            created_at=str(raw.get("created_at", "")),
            updated_at=str(raw.get("updated_at", "")),
            document_changes=list(raw.get("document_changes") or []),
            boq_changes=list(raw.get("boq_changes") or []),
            boq_revision_no=raw.get("boq_revision_no"),
            previous_deadline=raw.get("previous_deadline"),
            new_deadline=raw.get("new_deadline"),
            source_clarification_id=raw.get("source_clarification_id"),
            notified=list(raw.get("notified") or []),
            pending_recipient_ids=addenda_logic.pending_recipients(meta, raw),
        )

    @staticmethod
    def _read_addenda(package: TenderPackage) -> list[dict]:
        raw = (package.metadata_ or {}).get("addenda")
        return [a for a in raw if isinstance(a, dict)] if isinstance(raw, list) else []

    async def list_addenda(self, package_id: uuid.UUID) -> list[AddendumResponse]:
        """List a package's addenda, oldest revision first."""
        package = await self.get_package(package_id)
        addenda = sorted(self._read_addenda(package), key=lambda a: int(a.get("revision_no", 0)))
        # A document an addendum issued that the register has since replaced is flagged on read.
        doc_ids = {
            str(d["document_id"]) for a in addenda for d in a.get("document_changes") or [] if d.get("document_id")
        }
        if doc_ids:
            from app.modules.boq.drawing_refs import superseded_documents

            replaced = await superseded_documents(self.session, doc_ids)
            for a in addenda:
                a["document_changes"] = [
                    {
                        **d,
                        "superseded": str(d.get("document_id")) in replaced,
                        "current_document_id": replaced.get(str(d.get("document_id"))),
                    }
                    for d in a.get("document_changes") or []
                ]
        return [self._addendum_to_response(package_id, a, package.metadata_) for a in addenda]

    async def create_addendum(self, package_id: uuid.UUID, data: AddendumCreate) -> AddendumResponse:
        """Append a new draft addendum to a package."""
        package = await self.get_package(package_id)
        addenda = self._read_addenda(package)
        next_rev = max((int(a.get("revision_no", 0)) for a in addenda), default=0) + 1
        now = datetime.now(UTC).isoformat()
        entry = {
            "id": str(uuid.uuid4()),
            "revision_no": next_rev,
            "title": data.title,
            "body": data.body,
            "published_at": None,
            "published_by_user_id": None,
            "acknowledged_by": [],
            "created_at": now,
            "updated_at": now,
            "document_changes": [d.model_dump(mode="json") for d in data.document_changes],
            "boq_changes": [c.model_dump(mode="json") for c in data.boq_changes],
            "new_deadline": data.new_deadline or None,
            "source_clarification_id": str(data.source_clarification_id) if data.source_clarification_id else None,
        }
        if data.new_deadline and addenda_logic.closing_date(data.new_deadline) is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="new_deadline is not a date")
        meta = dict(package.metadata_ or {})
        meta["addenda"] = [*addenda, entry]
        await self.repo.update_package_fields(package_id, metadata_=meta)

        await _safe_publish(
            "tendering.addendum.created",
            {"package_id": str(package_id), "addendum_id": entry["id"], "revision_no": next_rev},
            source_module="oe_tendering",
        )
        logger.info("Addendum created: package=%s rev=%s", package_id, next_rev)
        return self._addendum_to_response(package_id, entry, meta)

    async def discard_addendum(self, package: TenderPackage, addendum_id: str, user_id: str | None) -> None:
        """Drop an addendum that never went out; a published one is part of the tender's record."""
        from app.modules.tendering.scope_edit import ScopeEditor, refuse

        package = await ScopeEditor(self.session).lock(package.id)
        addenda = self._read_addenda(package)
        entry = next((a for a in addenda if str(a.get("id")) == str(addendum_id)), None)
        if entry is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=tender_message("errors.addendum_not_found", locale=get_locale()),
            )
        if entry.get("published_at"):
            raise refuse("tender_scope.addendum_published", number=str(entry.get("revision_no", "")))
        package.metadata_ = {**(package.metadata_ or {}), "addenda": [a for a in addenda if a is not entry]}
        await self.session.flush()
        await addenda_logic.AddendaService(self.session).audit(
            user_id, package, "addendum_discarded", {"addendum_id": addendum_id, "title": entry.get("title")}
        )

    async def find_addendum_package(
        self,
        addendum_id: str,
        accessible_project_ids: list[uuid.UUID] | None = None,
    ) -> tuple[TenderPackage, dict, int]:
        """Locate the package and stored entry for ``addendum_id``.

        Returns ``(package, entry, index)``. Raises 404 if no package holds an
        addendum with that id (the IDOR/access check still runs at the router,
        which scopes by the returned package's project).

        ``accessible_project_ids`` scopes the lookup to the caller's own
        projects so a regular user never triggers a cross-tenant table scan
        over every package in the database. ``None`` means "no filter" and is
        reserved for admins (who are cross-tenant by design); an empty list
        means the caller owns no projects and therefore can hold no addendum,
        so we short-circuit to 404 without any scan. The package relationship
        ``bids`` is *not* eager-loaded here - addendum lookup only reads the
        package ``metadata_`` JSON, so we avoid the heavy bids fan-out the old
        ``list_packages(limit=10_000)`` path incurred.
        """
        from sqlalchemy import select

        if accessible_project_ids is not None and len(accessible_project_ids) == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Addendum not found")

        stmt = select(TenderPackage)
        if accessible_project_ids is not None:
            stmt = stmt.where(TenderPackage.project_id.in_(accessible_project_ids))
        result = await self.session.execute(stmt)
        for package in result.scalars().all():
            addenda = self._read_addenda(package)
            for idx, a in enumerate(addenda):
                if str(a.get("id")) == str(addendum_id):
                    return package, a, idx
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Addendum not found")

    async def publish_addendum(self, package: TenderPackage, addendum_id: str, user_id: str | None) -> AddendumResponse:
        """Mark an addendum as published (stamps timestamp + publisher)."""
        addenda = self._read_addenda(package)
        target_idx = next(
            (i for i, a in enumerate(addenda) if str(a.get("id")) == str(addendum_id)),
            None,
        )
        if target_idx is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Addendum not found")
        entry = dict(addenda[target_idx])
        if entry.get("published_at"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Addendum is already published",
            )
        now = datetime.now(UTC).isoformat()
        entry["published_at"] = now
        entry["published_by_user_id"] = str(user_id) if user_id else None
        entry["updated_at"] = now
        meta = dict(package.metadata_ or {})
        fields: dict[str, Any] = {}
        if entry.get("boq_changes"):
            from app.modules.tendering.scope_edit import EmptyScopeError, refuse

            meta = addenda_logic.next_boq_revision(meta, entry, now)
            try:
                meta = addenda_logic.apply_boq_changes_to_scope(
                    meta, entry["boq_changes"], await self.package_positions(package)
                )
            except EmptyScopeError as exc:
                raise refuse("tender_scope.last_line", name=package.name) from exc
        if entry.get("new_deadline"):
            entry["previous_deadline"] = package.deadline
            fields["deadline"] = entry["new_deadline"]
        addenda[target_idx] = entry
        meta["addenda"] = addenda
        await self.repo.update_package_fields(package.id, metadata_=meta, **fields)
        package.metadata_ = meta
        if fields:
            package.deadline = fields["deadline"]

        side = addenda_logic.AddendaService(self.session)
        entry["notified"] = await side.after_publish(package, entry, user_id)
        addenda[target_idx] = entry
        meta = dict(meta)
        meta["addenda"] = addenda
        await self.repo.update_package_fields(package.id, metadata_=meta)
        package.metadata_ = meta

        await _safe_publish(
            "tendering.addendum.published",
            {
                "package_id": str(package.id),
                "addendum_id": addendum_id,
                "revision_no": entry.get("revision_no"),
                "boq_revision_no": entry.get("boq_revision_no"),
            },
            source_module="oe_tendering",
        )
        if entry.get("boq_revision_no"):
            await _safe_publish(
                "tendering.boq.revised",
                {"package_id": str(package.id), "boq_revision_no": entry["boq_revision_no"]},
                source_module="oe_tendering",
            )
        if entry.get("new_deadline"):
            rules = await side.rules(package)
            close = addenda_logic.closing_date(entry["new_deadline"])
            validity = close + timedelta(days=rules.bid_validity_days) if close else None
            await _safe_publish(
                "tendering.deadline.extended",
                {
                    "package_id": str(package.id),
                    "previous_deadline": entry.get("previous_deadline"),
                    "new_deadline": entry["new_deadline"],
                    "bid_validity_until": validity.isoformat() if validity else None,
                },
                source_module="oe_tendering",
            )
        logger.info("Addendum published: package=%s addendum=%s", package.id, addendum_id)
        return self._addendum_to_response(package.id, entry, package.metadata_)

    async def acknowledge_addendum(
        self, package: TenderPackage, addendum_id: str, bidder_id: str, user_id: str | None
    ) -> AddendumResponse:
        """Record a bidder acknowledgement of a published addendum."""
        addenda = self._read_addenda(package)
        target_idx = next(
            (i for i, a in enumerate(addenda) if str(a.get("id")) == str(addendum_id)),
            None,
        )
        if target_idx is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Addendum not found")
        entry = dict(addenda[target_idx])
        if not entry.get("published_at"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cannot acknowledge a draft addendum; publish it first",
            )
        acks = [a for a in (entry.get("acknowledged_by") or []) if isinstance(a, dict)]
        if not any(str(a.get("bidder_id")) == str(bidder_id) for a in acks):
            acks.append(
                {
                    "bidder_id": str(bidder_id),
                    "acknowledged_at": datetime.now(UTC).isoformat(),
                    "user_id": str(user_id) if user_id else None,
                }
            )
        entry["acknowledged_by"] = acks
        entry["updated_at"] = datetime.now(UTC).isoformat()
        addenda[target_idx] = entry
        meta = dict(package.metadata_ or {})
        meta["addenda"] = addenda
        await self.repo.update_package_fields(package.id, metadata_=meta)
        logger.info(
            "Addendum acknowledged: package=%s addendum=%s bidder=%s",
            package.id,
            addendum_id,
            bidder_id,
        )
        package.metadata_ = meta
        await addenda_logic.AddendaService(self.session).audit(
            user_id, package, "addendum_acknowledged", {"addendum_id": addendum_id, "bidder_id": str(bidder_id)}
        )
        return self._addendum_to_response(package.id, entry, meta)

    # ── Award record (Vergabevermerk) ──────────────────────────────────────
    # The written record of an award procedure that German public procurement
    # asks a contracting authority to keep as the procedure runs (VOB/A section
    # 20 below the EU threshold, VgV section 8 above it). Everything about the
    # procedure is assembled on read from the package, its bids, its scope and
    # its levelling, so the record cannot drift away from the procedure it
    # describes. The statements only a person can make live beside those facts
    # in the package ``metadata_`` store, and nothing is written there until
    # somebody writes one: a package that has nothing to do with any of this is
    # untouched.

    async def award_record(self, package_id: uuid.UUID) -> AwardRecordResponse:
        """Assemble the award record for a package at whatever stage it stands.

        Readable from the first day rather than only once an award exists. The
        estimated value is summed over the live bill positions the package was
        raised over, the same narrowing ``compare_bids`` and levelling apply, so
        it is the value the bidders were actually measured against and not the
        frozen line-item template written on the day the package was created.

        A bill that can no longer be read leaves the value and the scope
        unstated, which the record then names as a gap, rather than refusing the
        whole question.
        """
        from app.modules.tendering.award_record import build_award_record

        await self._ensure_unsealed(package_id)

        package = await self.get_package(package_id)
        bids = await self.repo.list_bids_for_package(package_id)
        project_name, currency = await self._project_name_and_currency(package)

        described: dict = {}
        boq_name = ""
        budget_total = Decimal("0")
        if package.boq_id is not None:
            from app.modules.boq.service import BOQService

            try:
                boq_data = await BOQService(self.session).get_boq_with_positions(package.boq_id)
            except HTTPException:
                logger.info("Package %s names a BOQ that cannot be read", package_id)
            else:
                positions = list(boq_data.positions)
                boq_name = getattr(boq_data, "name", "") or ""
                described = _scope_sections(positions, package.metadata_)
                from app.modules.tendering.package_contents import package_budget

                budget_total = package_budget(
                    _positions_in_scope(positions, package.metadata_), package.metadata_
                ).effective

        # The evaluation section states the levelled figures rather than the raw
        # sums, because those are what the bids were actually compared on. Only
        # run it when there is something to level.
        summaries: list[BidLevelingSummary] = []
        excluded_off_currency = 0
        if bids:
            _pkg, _rows, summaries, _currency, excluded_off_currency = await self._build_leveling(package_id)

        assembled = build_award_record(
            package_name=package.name,
            status=package.status,
            metadata=package.metadata_,
            bids=bids,
            package_description=package.description or "",
            deadline=package.deadline,
            project_name=project_name,
            currency=currency,
            boq_name=boq_name,
            scope=described,
            budget_total=budget_total,
            leveling=summaries,
            excluded_off_currency=excluded_off_currency,
        )
        return AwardRecordResponse(
            package_id=package_id,
            package_name=package.name,
            project_name=project_name,
            **assembled,
        )

    async def record_award_note(
        self,
        package_id: uuid.UUID,
        data: AwardRecordNoteCreate,
        *,
        actor_id: str | None = None,
    ) -> AwardRecordResponse:
        """Write one human statement into a package's award record.

        Statements are append-only, the way addenda are: writing a section again
        supersedes the earlier statement and leaves it readable, so the record
        still shows what was written when it was written.
        """
        from app.modules.tendering.award_record import REASONING_SECTIONS, append_note

        package = await self.get_package(package_id)
        if data.section not in REASONING_SECTIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(f"Unknown award record section {data.section!r}; expected one of {sorted(REASONING_SECTIONS)}"),
            )
        if not data.text.strip() and not data.value.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An award record statement needs either a text or a chosen value",
            )

        meta = append_note(
            package.metadata_,
            note_id=str(uuid.uuid4()),
            section=data.section,
            text=data.text,
            value=data.value,
            recorded_at=datetime.now(UTC).isoformat(),
            recorded_by=str(actor_id) if actor_id else None,
        )
        await self.repo.update_package_fields(package_id, metadata_=meta)

        await _safe_publish(
            "tendering.award_record.recorded",
            {
                "package_id": str(package_id),
                "section": data.section,
                "recorded_by": str(actor_id) if actor_id else None,
            },
            source_module="oe_tendering",
        )
        logger.info("Award record statement written: package=%s section=%s by=%s", package_id, data.section, actor_id)
        return await self.award_record(package_id)

    async def build_award_record_pdf(self, package_id: uuid.UUID) -> tuple[bytes, str]:
        """Render the award record as the PDF the authority files.

        Downloadable at every stage the record is readable, gaps included: a
        record filed halfway through a procedure is the normal case, and one
        that could only be exported after the award would be the reconstruction
        the law is trying to prevent.
        """
        from app.modules.tendering.pdf_documents import generate_award_record_pdf

        record = await self.award_record(package_id)
        package = await self.get_package(package_id)
        issuer = await self._letter_issuer(package)
        country = await self._project_country(package)
        # The arguments are plain values from the record DTO. Laying out the PDF is pure CPU,
        # so it runs in a worker thread and the event loop keeps serving requests.
        pdf = await asyncio.to_thread(
            generate_award_record_pdf,
            record=record.model_dump(),
            package_ref=str(package_id)[:8],
            issuer=issuer,
            country=country,
        )
        return pdf, f"award_record_{self._slug(record.package_name)}.pdf"

    # ── Bid leveling ───────────────────────────────────────────────────────
    # Normalize every bid onto the package's reference BOQ lines. Pure
    # computation over existing data (BOQ positions + bid line_items); no
    # persistence. Omitted lines are imputed at the bidder's own mean unit
    # rate so a short quote cannot win on a misleadingly low total.

    async def _build_leveling(
        self, package_id: uuid.UUID
    ) -> tuple[TenderPackage, list[LevelingMatrixRow], list[BidLevelingSummary], str, int]:
        await self._ensure_unsealed(package_id)
        package = await self.get_package(package_id)
        all_bids = await self.repo.list_bids_for_package(package_id)

        # Cross-currency guard. Leveling normalises every bid onto the SAME
        # reference BOQ quantities and emits raw_total / leveled_total numbers
        # with no per-cell currency tag - so blending bids quoted in different
        # currencies would silently sum euros with dollars. Scope leveling to
        # the package's reporting currency (mirrors compare_bids'
        # ``_same_currency`` and bid_management.leveling_matrix). Bids quoted in
        # another currency are excluded and their count is surfaced so the user
        # can re-quote / FX convert before trusting the leveled totals.
        #
        # Currency bug fix: ``TenderPackage`` has NO ``currency`` column (only
        # each ``TenderBid`` carries one), so the previous
        # ``package.currency`` read raised AttributeError -> HTTP 500 on both
        # leveling endpoints. The package's reporting currency is the project
        # currency, so derive it from the project exactly as ``apply_winner``
        # already does. Fall back to "" (unknown) - NEVER hardcode "EUR" - so
        # that when the project currency is unknown we degrade safely (the
        # ``_same_currency`` guard then keeps every bid rather than blending a
        # provably-foreign one). ``getattr`` is used defensively in case the
        # project row is missing or lacks the attribute.
        from app.modules.projects.repository import ProjectRepository

        project = await ProjectRepository(self.session).get_by_id(package.project_id)
        package_currency = (getattr(project, "currency", "") or "").strip().upper() if project is not None else ""

        def _same_currency(bid: TenderBid) -> bool:
            bc = (bid.currency or "").strip().upper()
            # No package currency, or a bid that did not declare one, cannot
            # be proven mismatched - keep it (degrades safely, never blends a
            # *provably* foreign-currency bid).
            return not package_currency or not bc or bc == package_currency

        bids = [b for b in all_bids if _same_currency(b)]
        excluded_off_currency = len(all_bids) - len(bids)

        from app.modules.boq.service import BOQService

        boq_service = BOQService(self.session)
        try:
            boq_data = await boq_service.get_boq_with_positions(package.boq_id)
            ref_positions = _positions_in_scope(boq_data.positions, package.metadata_)
        except HTTPException:
            ref_positions = []

        # Reference line index → (position_id, code, description, unit, qty, rate, total)
        from app.modules.tendering.package_contents import read_scope, scoped_line

        ref_scope = read_scope(package.metadata_)
        ref_rows: list[dict] = []
        for pos in ref_positions:
            if not _is_bill_line(pos):
                continue
            qty = _to_decimal(pos.quantity)
            scoped = scoped_line(pos, ref_scope)
            rate = scoped.unit_rate
            total = scoped.total
            ref_rows.append(
                {
                    "position_id": str(pos.id),
                    "line_code": pos.ordinal or "",
                    "description": pos.description or "",
                    "unit": pos.unit or "",
                    "quantity": qty,
                    "rate": rate,
                    "total": total,
                }
            )

        # Index each bid's line items by position_id (last write wins per pid).
        bid_index: dict[str, dict[str, dict]] = {}
        for bid in bids:
            idx: dict[str, dict] = {}
            for item in bid.line_items or []:
                if not isinstance(item, dict):
                    continue
                key = item.get("position_id")
                if key:
                    idx[str(key)] = item
            bid_index[str(bid.id)] = idx

        # A line a bidder left unpriced is filled with the median rate of the
        # other bids that priced the same line, so the gap costs what the market
        # quoted for that work; with no other price the package's reference
        # rate stands in. The rule travels with the cell and the response.
        def _impute(bid_id: str, pid: str, reference_rate: Decimal) -> tuple[Decimal, str, int]:
            others = [
                _to_decimal(index[pid].get("unit_rate", 0))
                for other_id, index in bid_index.items()
                if other_id != bid_id and pid in index and index[pid].get("unit_rate") not in (None, "")
            ]
            others = sorted(r for r in others if r > 0)
            if others:
                mid = len(others) // 2
                median = others[mid] if len(others) % 2 else (others[mid - 1] + others[mid]) / Decimal(2)
                return median, "median_of_bids", len(others)
            if reference_rate > 0:
                return reference_rate, "reference_rate", 0
            return Decimal("0"), "none", 0

        summaries: dict[str, dict] = {
            str(bid.id): {
                "bid_id": str(bid.id),
                "company_name": bid.company_name,
                "raw_amount": _to_decimal(bid.total_amount),
                "leveled_amount": Decimal("0"),
                "matched_lines": 0,
                "scaled_lines": 0,
                "imputed_lines": 0,
                "currency": bid.currency or "",
            }
            for bid in bids
        }

        rows: list[LevelingMatrixRow] = []
        for ref in ref_rows:
            pid = ref["position_id"]
            ref_qty: Decimal = ref["quantity"]
            cells: list[LevelingMatrixCell] = []
            for bid in bids:
                bid_id = str(bid.id)
                matching = bid_index[bid_id].get(pid)
                if matching is not None and matching.get("unit_rate") in (None, ""):
                    matching = None
                imputed_rule, imputed_from = "", 0
                if matching is not None:
                    unit_rate = _to_decimal(matching.get("unit_rate", 0))
                    raw_total = _to_decimal(matching.get("total", 0))
                    # When the bidder quoted a rate but not a total (or a total
                    # that disagrees with rate×ref_qty), level to ref_qty so all
                    # bids are compared at the SAME quantity.
                    leveled_total = unit_rate * ref_qty if ref_qty > 0 else raw_total
                    # OC-24: use a tolerance so minor rounding differences
                    # (e.g. 44.36 vs 44.360000) are not flagged as "scaled".
                    if raw_total > 0 and abs(leveled_total - raw_total) > Decimal("0.01"):
                        cell_status = "scaled"
                        summaries[bid_id]["scaled_lines"] += 1
                    else:
                        cell_status = "matched"
                        summaries[bid_id]["matched_lines"] += 1
                else:
                    unit_rate, imputed_rule, imputed_from = _impute(bid_id, pid, _to_decimal(ref["rate"]))
                    leveled_total = unit_rate * ref_qty if ref_qty > 0 else Decimal("0")
                    raw_total = Decimal("0")
                    cell_status = "imputed"
                    summaries[bid_id]["imputed_lines"] += 1
                summaries[bid_id]["leveled_amount"] += leveled_total
                cells.append(
                    LevelingMatrixCell(
                        bid_id=bid_id,
                        company_name=bid.company_name,
                        raw_total=_round2(raw_total),
                        leveled_total=_round2(leveled_total),
                        status=cell_status,
                        unit_rate=_round2_dec(unit_rate),
                        imputed_rule=imputed_rule if cell_status == "imputed" else "",
                        imputed_from=imputed_from if cell_status == "imputed" else 0,
                    )
                )
            rows.append(
                LevelingMatrixRow(
                    position_id=pid,
                    line_code=ref["line_code"],
                    description=ref["description"],
                    unit=ref["unit"],
                    unit_label=display_unit_for(ref["unit"]),
                    reference_quantity=float(ref_qty),
                    reference_rate=_round2(ref["rate"]),
                    reference_total=_round2(ref["total"]),
                    cells=cells,
                )
            )

        summary_list = [
            BidLevelingSummary(
                bid_id=s["bid_id"],
                company_name=s["company_name"],
                raw_amount=_round2_dec(s["raw_amount"]),
                leveled_amount=_round2_dec(s["leveled_amount"]),
                matched_lines=s["matched_lines"],
                scaled_lines=s["scaled_lines"],
                imputed_lines=s["imputed_lines"],
                currency=s["currency"],
            )
            for s in summaries.values()
        ]
        return package, rows, summary_list, package_currency, excluded_off_currency

    async def get_leveling_matrix(self, package_id: uuid.UUID) -> LevelingMatrixResponse:
        """Return the full bid-leveling matrix for a package."""
        package, rows, summaries, currency, excluded = await self._build_leveling(package_id)
        return LevelingMatrixResponse(
            package_id=package_id,
            package_name=package.name,
            currency=currency,
            excluded_off_currency=excluded,
            bid_summaries=summaries,
            rows=rows,
        )

    async def level_bids(self, package_id: uuid.UUID) -> LevelBidsResponse:
        """Run bid leveling and return the per-bid rollup; a package with bids moves to evaluating."""
        package, rows, summaries, currency, excluded = await self._build_leveling(package_id)
        if summaries:
            await self.advance_status(package_id, "evaluating")
        await _safe_publish(
            "tendering.bids.leveled",
            {"package_id": str(package_id), "bid_count": len(summaries)},
            source_module="oe_tendering",
        )
        return LevelBidsResponse(
            package_id=package_id,
            package_name=package.name,
            currency=currency,
            excluded_off_currency=excluded,
            bid_count=len(summaries),
            reference_line_count=len(rows),
            bid_summaries=summaries,
        )

    # ── Project Intelligence (RFC 25) ──────────────────────────────────────

    async def get_bid_analysis(self, project_id: uuid.UUID):
        """Aggregate all bids for a project: vendors, outliers, spread."""
        from sqlalchemy import select

        from app.modules.tendering.schemas import (
            BidAnalysisResponse,
            BidOutlierEntry,
            BidSpread,
            BidVendorEntry,
        )

        stmt = (
            select(TenderBid)
            .join(TenderPackage, TenderBid.package_id == TenderPackage.id)
            .where(TenderPackage.project_id == project_id)
        )
        result = await self.session.execute(stmt)
        bids: list[TenderBid] = list(result.scalars().all())
        # Sealed packages that are not opened yet stay out of every aggregate.
        hidden = await self._closed_sealed_ids({b.package_id for b in bids})
        bids = [b for b in bids if b.package_id not in hidden]

        if not bids:
            return BidAnalysisResponse()

        def _norm_ccy(value: str | None) -> str:
            return (value or "").strip().upper()

        # Statistical aggregates (spread / outliers) are only meaningful
        # within a single currency - summing or comparing totals across
        # currencies produces nonsense. Scope numeric stats to the dominant
        # currency cohort (the currency carried by the most bids).
        ccy_counts: dict[str, int] = {}
        for b in bids:
            ccy_counts[_norm_ccy(b.currency)] = ccy_counts.get(_norm_ccy(b.currency), 0) + 1
        dominant_ccy = max(ccy_counts.items(), key=lambda kv: (kv[1], kv[0]))[0]

        # Vendor rollup - Decimal sums, and a vendor that bid in more than
        # one currency is reported with a blank currency rather than a
        # silently-mixed total.
        vendor_map: dict[str, dict] = {}
        for bid in bids:
            company = (bid.company_name or "").strip() or "(unnamed)"
            amount = _to_decimal(bid.total_amount)
            ccy = _norm_ccy(bid.currency)
            entry = vendor_map.setdefault(
                company,
                {
                    "company_name": company,
                    "total": Decimal("0"),
                    "currencies": set(),
                    "bid_count": 0,
                },
            )
            entry["total"] += amount
            entry["currencies"].add(ccy)
            entry["bid_count"] += 1

        vendors = [
            BidVendorEntry(
                company_name=str(v["company_name"]),
                total=_round2(v["total"]),
                currency=(next(iter(v["currencies"])) if len(v["currencies"]) == 1 else ""),
                bid_count=int(v["bid_count"]),
            )
            for v in sorted(
                vendor_map.values(),
                key=lambda e: -float(e["total"]),
            )
        ]

        # Cohort restricted to the dominant currency for spread/outliers.
        # A bid with no amount is unpriced; as a zero it would be the minimum and drag the mean down.
        cohort = [
            (b, _to_decimal(b.total_amount))
            for b in bids
            if _norm_ccy(b.currency) == dominant_ccy and _to_decimal(b.total_amount) > 0
        ]
        if not cohort:
            return BidAnalysisResponse(vendors=vendors)
        totals: list[Decimal] = [t for _, t in cohort]
        sorted_totals = sorted(totals)

        def _pct(values: list[Decimal], p: float) -> Decimal:
            if not values:
                return Decimal("0")
            idx = max(0, min(len(values) - 1, int(round((len(values) - 1) * p))))
            return values[idx]

        p25 = _pct(sorted_totals, 0.25)
        p50 = _pct(sorted_totals, 0.50)
        p75 = _pct(sorted_totals, 0.75)
        n = len(totals)
        mean = sum(totals, Decimal("0")) / Decimal(n)
        variance = sum(((t - mean) ** 2 for t in totals), Decimal("0")) / Decimal(n)
        std = variance.sqrt()

        spread = BidSpread(
            min=_round2(sorted_totals[0]),
            max=_round2(sorted_totals[-1]),
            p25=_round2(p25),
            p50=_round2(p50),
            p75=_round2(p75),
            mean=_round2(mean),
            std=_round2(std),
            sample_size=n,
        )

        # Outliers (IQR rule) - also confined to the dominant-currency cohort.
        iqr = p75 - p25
        low_bound = p25 - Decimal("1.5") * iqr
        high_bound = p75 + Decimal("1.5") * iqr
        outliers: list[BidOutlierEntry] = []
        if n >= 4 and iqr > 0:
            for bid, total in cohort:
                if total < low_bound or total > high_bound:
                    reason = "too_low" if total < low_bound else "too_high"
                    outliers.append(
                        BidOutlierEntry(
                            bid_id=bid.id,
                            company_name=(bid.company_name or "").strip() or "(unnamed)",
                            total=_round2(total),
                            reason=reason,
                        )
                    )

        return BidAnalysisResponse(vendors=vendors, outliers=outliers, spread=spread)
