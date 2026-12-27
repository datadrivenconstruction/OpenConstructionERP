# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bidder price-entry links: a subcontractor prices the bill through a web link.

A firm on a package's distribution list has no account on the platform. Staff
make it a personal link (``/tendering/bid/{token}`` in the web app); the firm opens it,
sees the bill as text and quantities, types its unit prices, saves a draft as
often as it likes and submits once. Submitting writes a ``TenderBid`` through
the same ``TenderingService.create_bid`` / ``update_bid`` path a manually
entered bid takes, so the bid lands in the price comparison and the leveling
matrix with the same line shape and the same frozen-package rules.

The link is the credential, so:

* the token is 32 random bytes, shown once when the link is made, and only its
  sha256 is stored (:func:`hash_token`);
* the public payload is built field by field from the bill's text and
  quantities; the buyer's rates, sums, markups, resources, budget, the package
  metadata and the other bidders never enter it;
* an unknown token answers 404 and a revoked or expired one 410, all three with
  a bare code and no package data;
* a link expires at the tender deadline (end of day for a date-only deadline),
  or after :data:`DEFAULT_LINK_TTL` when the package has no deadline in the
  future. A link made before the deadline follows the package's current
  deadline both ways, so moving it later extends the link and moving it
  earlier (or setting one on a package that had none) cuts it. A link the
  buyer makes after the deadline has passed is a deliberate late invitation
  and keeps its own expiry; a bid submitted through it is marked ``late``.

Making a new link for a recipient revokes that recipient's older links and
carries their draft, their bid and their submitted state over, so a firm that
already submitted gets a read-only receipt, whether the link came from "Copy
bidder link" or from another distribution run. Only an explicit reopen by the
buyer (:meth:`BidPortalService.create_link` with ``reopen=True``) makes the
new link writable again; the resubmission then updates the same ``TenderBid``
rather than adding a second one, and the figures it replaces are kept in the
bid's ``metadata["revisions"]``.

The token helpers are three lines each and match ``app.modules.portal``'s; they
are not imported from there so tendering does not depend on the portal module
being installed.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import secrets
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from app.core.events import publish_after_commit
from app.core.rate_limiter import RateLimiter, client_identifier
from app.modules.contacts.parties import recipient_party
from app.modules.tendering.addenda import current_boq_revision
from app.modules.tendering.bid_requirements import SUPERSEDED, insurance_required, require_files
from app.modules.tendering.intl import _parse_deadline
from app.modules.tendering.models import TenderBidInvitation, TenderPackage
from app.modules.tendering.schemas import (
    BidCreate,
    BidInvitationCreated,
    BidInvitationResponse,
    BidLineItem,
    BidPortalDraft,
    BidPortalLine,
    BidPortalPricesRequest,
    BidPortalView,
    BidUpdate,
    PartySuggestion,
)
from app.modules.tendering.sealed import SealedTenderService

logger = logging.getLogger(__name__)

#: How long a link lives when the package has no deadline in the future.
DEFAULT_LINK_TTL = timedelta(days=30)

#: Package states in which the tender is decided; a link then only reads.
_CLOSED_PACKAGE_STATES = frozenset({"awarded", "closed"})

#: Upper bound for one unit price, and how many decimals it may carry.
_MAX_UNIT_PRICE = Decimal("100000000000")
_MAX_PRICE_DECIMALS = 4

_MAX_LONG_TEXT = 20_000

#: How many replaced versions of a reopened bid its metadata keeps.
_MAX_REVISIONS = 20

# The public routes answer anyone who holds a link, so each client address
# gets a budget. Reads are cheap and a bidder's page refetches; writes are a
# draft save or a submit. In-memory per process, like every limiter here.
_read_limiter = RateLimiter(max_requests=120, window_seconds=60)
_write_limiter = RateLimiter(max_requests=30, window_seconds=60)

# Codes the public routes answer with. They name the case and nothing else.
LINK_NOT_FOUND = "bid_link_not_found"
LINK_REVOKED = "bid_link_revoked"
LINK_EXPIRED = "bid_link_expired"


# ── Pure helpers ──────────────────────────────────────────────────────────────


def generate_token() -> str:
    """32 random bytes, URL-safe (43 characters)."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """sha256 hex digest of a token; the only form that is stored."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _aware(value: datetime | None) -> datetime | None:
    """Read a naive timestamp (SQLite hands those back) as UTC."""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def deadline_instant(deadline: str | None) -> datetime | None:
    """The tender deadline as an instant, or None when it is empty or unreadable.

    Uses the module's own deadline rule (:func:`intl._parse_deadline`): a
    date-only deadline means the end of that day, UTC.
    """
    try:
        return _parse_deadline(deadline)
    except ValueError:
        return None


def initial_expiry(deadline: str | None, now: datetime) -> datetime:
    """When a link made at ``now`` expires.

    The deadline when it is still ahead, otherwise ``now`` plus
    :data:`DEFAULT_LINK_TTL`. A package without a readable deadline, or one
    whose deadline already passed when the buyer chose to send a link anyway,
    gets the default rather than a link that is dead on arrival.
    """
    due = deadline_instant(deadline)
    if due is not None and due > now:
        return due
    return now + DEFAULT_LINK_TTL


def effective_expiry(invitation: TenderBidInvitation, deadline: str | None) -> datetime:
    """When a link stops working, given the package's deadline as it is now.

    A link made before the deadline lives exactly as long as the tender runs:
    the current deadline decides, whether it moved later or earlier since the
    link was made. A link made after the deadline had passed is the buyer
    deliberately inviting a late bid; the deadline cannot cut it, only extend it.
    """
    stored = _aware(invitation.expires_at) or datetime.now(UTC)
    due = deadline_instant(deadline)
    if due is None:
        return stored
    created = _aware(invitation.created_at)
    if created is not None and created < due:
        return due
    return max(stored, due)


def usable_recipient_id(value: object) -> str | None:
    """A recipient id a link can be keyed on, or None for a missing one.

    ``None``, ``0`` and their string forms are what a recipient entry without
    an id turns into after ``str()``; a link keyed on them would be shared by
    every such entry.
    """
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if text.lower() in ("", "none", "null", "0"):
        return None
    return text


def invitation_status(invitation: TenderBidInvitation, deadline: str | None, now: datetime) -> str:
    """``revoked``, ``submitted``, ``declined``, ``expired``, ``opened`` or ``not_opened``.

    Revoked wins over everything, and a submitted link stays ``submitted`` after
    it expires, because what the buyer needs to know then is that a bid came in.
    A firm that said it will not bid stays ``declined`` for the same reason.
    """
    if invitation.revoked_at is not None:
        return "revoked"
    if invitation.submitted_at is not None:
        return "submitted"
    if getattr(invitation, "declined_at", None) is not None:
        return "declined"
    if now > effective_expiry(invitation, deadline):
        return "expired"
    if invitation.opened_at is not None:
        return "opened"
    return "not_opened"


def _decimal_text(value: object) -> str:
    """A stored quantity as a plain decimal string; empty when unreadable."""
    try:
        number = Decimal(str(value if value not in (None, "") else "0"))
    except (InvalidOperation, ValueError):
        return ""
    if not number.is_finite():
        return ""
    text = format(number.normalize(), "f")
    return "0" if text in ("-0", "") else text


def _long_text(position: Any) -> str:
    meta = getattr(position, "metadata_", None)
    if not isinstance(meta, Mapping):
        return ""
    for key in ("gaeb_long_text", "long_text"):
        value = meta.get(key)
        if isinstance(value, str) and value.strip():
            text = value.strip()[:_MAX_LONG_TEXT]
            return "" if text == (getattr(position, "description", "") or "").strip() else text
    return ""


def bidder_lines(positions: list[Any], metadata: Mapping[str, Any] | None) -> tuple[list[dict], dict[str, Any]]:
    """The rows a bidder prices, with the section headings above them.

    The package scope decides which lines are asked for, exactly as the
    comparison and leveling read it (:func:`service._positions_in_scope`).
    Section headings come from the whole bill, so a package whose scope lists
    only priced lines still shows the bidder the headings those lines sit
    under. Placeholder rows nobody filled in are left out.

    Returns:
        ``(lines, priceable)``: the rows in bill order as plain dicts, and the
        priceable positions keyed by their id string.
    """
    from app.core.unit_conversion import display_unit_for
    from app.modules.boq.service import is_empty_position
    from app.modules.tendering.service import _positions_in_scope, is_heading_row

    in_scope = _positions_in_scope(positions, dict(metadata or {}))
    priceable: dict[str, Any] = {}
    for position in in_scope:
        if is_heading_row(position) or is_empty_position(position):
            continue
        priceable[str(position.id)] = position

    by_id = {str(p.id): p for p in positions}
    depth_of: dict[str, int] = {}

    def depth(start: str) -> int:
        if start in depth_of:
            return depth_of[start]
        seen: set[str] = set()
        level = 0
        current = by_id.get(start)
        while current is not None and getattr(current, "parent_id", None) and str(current.id) not in seen:
            seen.add(str(current.id))
            current = by_id.get(str(current.parent_id))
            if current is not None:
                level += 1
        depth_of[start] = level
        return level

    headings: set[str] = set()
    for pid in priceable:
        seen: set[str] = set()
        parent_id = getattr(by_id[pid], "parent_id", None)
        while parent_id and str(parent_id) in by_id and str(parent_id) not in seen:
            seen.add(str(parent_id))
            parent = by_id[str(parent_id)]
            if is_heading_row(parent):
                headings.add(str(parent_id))
            parent_id = getattr(parent, "parent_id", None)

    from app.modules.tendering.package_contents import line_components, read_scope

    scope = read_scope(metadata)
    lines: list[dict] = []
    for position in positions:
        pid = str(position.id)
        if pid in priceable:
            kind = "item"
        elif pid in headings:
            kind = "section"
        else:
            continue
        lines.append(
            {
                "id": pid,
                "kind": kind,
                "ordinal": str(getattr(position, "ordinal", "") or ""),
                "short_text": str(getattr(position, "description", "") or ""),
                "long_text": _long_text(position),
                "unit": str(getattr(position, "unit", "") or "") if kind == "item" else "",
                "unit_label": display_unit_for(str(getattr(position, "unit", "") or "")) if kind == "item" else "",
                "quantity": _decimal_text(getattr(position, "quantity", "")) if kind == "item" else "",
                "depth": depth(pid),
                # Components of the line the bidder is not asked to price.
                "supplied_by_others": (
                    [c.name for c in line_components(position, scope) if not c.included]
                    if scope is not None and kind == "item"
                    else []
                ),
            }
        )
    return lines, priceable


def parse_unit_price(raw: object) -> Decimal | None:
    """Parse one entered unit price; None means the line is left unpriced.

    Raises:
        ValueError: with a short reason code (``not_a_number``, ``negative``,
            ``too_large``, ``too_many_decimals``).
    """
    if raw is None or isinstance(raw, bool):
        if isinstance(raw, bool):
            raise ValueError("not_a_number")
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("not_a_number") from exc
    # Before any comparison: ``Decimal('sNaN') < 0`` raises instead of answering.
    if not value.is_finite():
        raise ValueError("not_a_number")
    if value < 0:
        raise ValueError("negative")
    if value > _MAX_UNIT_PRICE:
        raise ValueError("too_large")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and -exponent > _MAX_PRICE_DECIMALS:
        raise ValueError("too_many_decimals")
    # ``-0`` passes the sign check; store it as the zero it is.
    return value.copy_abs() if value.is_zero() else value


def checked_lump_sum(body: Any, *, required: bool) -> Decimal | None:
    """The lump sum of a ``lump_sum`` offer, parsed like a unit price; None for a unit-price offer.

    Raises:
        HTTPException 422: ``lump_sum_required`` when a submitted lump-sum offer names none,
            ``lump_sum_invalid`` when it is not a non-negative number.
    """
    if getattr(body, "pricing_mode", "unit_price") != "lump_sum":
        return None
    try:
        value = parse_unit_price(getattr(body, "lump_sum", None))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": "lump_sum_invalid", "reason": str(exc)}
        ) from exc
    if value is None and required:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="lump_sum_required")
    return value


def validate_unit_prices(raw_prices: Mapping[str, object], priceable: Mapping[str, Any]) -> dict[str, Decimal]:
    """Check every entered price against the package's lines.

    Returns only the priced lines. Refuses the whole request with 422 when any
    line id is not a priceable line of this package or any value is not a
    usable price, naming each offending line, so nothing is half saved.
    """
    errors: list[dict[str, str]] = []
    priced: dict[str, Decimal] = {}
    for line_id, raw in raw_prices.items():
        key = str(line_id)
        if key not in priceable:
            errors.append({"line_id": key[:64], "reason": "not_in_package"})
            continue
        try:
            value = parse_unit_price(raw)
        except ValueError as exc:
            errors.append({"line_id": key, "reason": str(exc)})
            continue
        if value is not None:
            priced[key] = value
    if errors:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "invalid_unit_prices", "errors": errors[:200]},
        )
    return priced


def price_lines(
    priceable: Mapping[str, Any], priced: Mapping[str, Decimal]
) -> tuple[list[BidLineItem], str, list[str]]:
    """Bid line items from unit prices, every other field from the server's own position.

    Returns ``(line_items, amount, unpriced_ids)``. Lines left blank are not
    priced and stay out of the items, so leveling imputes them instead of
    reading a zero. The amount is rounded to cents.
    """
    from app.modules.boq.gaeb_common import is_excluded_from_total

    line_items: list[BidLineItem] = []
    bid_sum = Decimal("0")
    # Bill order, and every field from the server's own position.
    for pid, position in priceable.items():
        if pid not in priced:
            continue
        unit_price = priced[pid]
        quantity = Decimal(_decimal_text(getattr(position, "quantity", "")) or "0")
        line_sum = unit_price * quantity
        # A Bedarfsposition ohne Gesamtbetrag is priced but never summed.
        if not is_excluded_from_total(position):
            bid_sum += line_sum
        line_items.append(
            BidLineItem(
                position_id=str(position.id),
                description=position.description or "",
                unit=position.unit or "",
                quantity=quantity,
                unit_rate=unit_price,
                # Exact product, not rounded: leveling reads a gap above
                # 0.01 between rate x quantity and the line sum as a scaled
                # line.
                total=line_sum,
            )
        )
    unpriced = [pid for pid in priceable if pid not in priced]
    return line_items, format(bid_sum.quantize(Decimal("0.01")), "f"), unpriced


def decode_logo(data_url: object) -> tuple[bytes, str] | None:
    """(bytes, media type) of a ``data:image/...;base64,`` logo, None when there is none or it is unreadable."""
    if not isinstance(data_url, str) or not data_url.startswith("data:image/"):
        return None
    head, _, payload = data_url.partition(",")
    if ";base64" not in head or not payload:
        return None
    media = head[len("data:") :].split(";", 1)[0]
    try:
        return base64.b64decode(payload, validate=True), media
    except (binascii.Error, ValueError):
        return None


def enforce_rate_limit(request: Request, *, write: bool) -> None:
    """Refuse with 429 once a client address has spent its budget."""
    limiter = _write_limiter if write else _read_limiter
    allowed, _ = limiter.is_allowed(client_identifier(request))
    if not allowed:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="rate_limited")


def reset_rate_limits() -> None:
    """Forget every bucket (tests share one process)."""
    for limiter in (_read_limiter, _write_limiter):
        with limiter._lock:
            limiter._requests.clear()


def public_origin(headers: Mapping[str, str] | None, fallback_url: str = "") -> str:
    """The scheme and host a request was made on, as its user typed it.

    Reads ``X-Forwarded-Proto`` / ``X-Forwarded-Host`` first (the app sits
    behind a proxy), then ``Origin``, then ``Host`` with the scheme of
    ``fallback_url``. Returns ``""`` when nothing names a host.
    """
    if not headers:
        return ""
    lower = {str(k).lower(): str(v) for k, v in headers.items()}
    host = lower.get("x-forwarded-host", "").split(",")[0].strip()
    proto = lower.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if not host:
        origin = lower.get("origin", "").strip()
        if origin.startswith(("http://", "https://")) and origin != "null":
            return origin.rstrip("/")
        host = lower.get("host", "").strip()
    if not host or any(c in host for c in "/\\ @"):
        return ""
    if proto not in ("http", "https"):
        proto = "https" if fallback_url.startswith("https") else "http"
    return f"{proto}://{host}"


def bid_link_url(token: str, origin: str = "") -> str:
    """The web-app address of a bidder link.

    A configured ``PUBLIC_BASE_URL`` wins; else the public origin of the staff
    request that made the link; else the configured frontend address.
    """
    from app.config import get_settings

    settings = get_settings()
    base = (settings.public_base_url or origin or settings.resolved_frontend_url or "").rstrip("/")
    # Under ``/tendering/`` on purpose: the production proxy forwards an
    # allowlist of top-level segments to the app, and ``tendering`` is on it,
    # so the link works without a proxy change. The route itself is public
    # and sits outside the app shell.
    path = f"/tendering/bid/{token}"
    return f"{base}{path}" if base else path


def _utc_stamp(moment: datetime) -> str:
    # ``BidCreate.submitted_at`` allows 20 characters, which is exactly this form.
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Service ───────────────────────────────────────────────────────────────────


class BidPortalService:
    """Staff and public operations on bidder links."""

    def __init__(self, session: AsyncSession) -> None:
        from app.modules.tendering.service import TenderingService

        self.session = session
        self.tendering = TenderingService(session)

    # Staff side ───────────────────────────────────────────────────────────

    def to_response(self, invitation: TenderBidInvitation, deadline: str | None) -> BidInvitationResponse:
        """Staff view of a link, with its status as of now."""
        now = datetime.now(UTC)
        return BidInvitationResponse(
            id=invitation.id,
            package_id=invitation.package_id,
            recipient_id=invitation.recipient_id,
            company_name=invitation.company_name,
            email=invitation.email,
            status=invitation_status(invitation, deadline, now),
            expires_at=effective_expiry(invitation, deadline),
            opened_at=_aware(invitation.opened_at),
            draft_saved_at=_aware(invitation.draft_saved_at),
            submitted_at=_aware(invitation.submitted_at),
            revoked_at=_aware(invitation.revoked_at),
            declined_at=_aware(invitation.declined_at),
            decline_reason=invitation.decline_reason,
            bid_id=invitation.bid_id,
            created_at=_aware(invitation.created_at) or now,
            contact_id=invitation.contact_id,
            contact_match_method=invitation.contact_match_method,
            contact_match_confidence=invitation.contact_match_confidence,
        )

    async def _invitations_for(
        self, package_id: uuid.UUID, recipient_id: str | None = None
    ) -> list[TenderBidInvitation]:
        stmt = select(TenderBidInvitation).where(TenderBidInvitation.package_id == package_id)
        if recipient_id is not None:
            stmt = stmt.where(TenderBidInvitation.recipient_id == recipient_id)
        stmt = stmt.order_by(TenderBidInvitation.created_at.desc())
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_invitations(self, package_id: uuid.UUID) -> list[BidInvitationResponse]:
        """Every link of a package, newest first."""
        package = await self.tendering.get_package(package_id)
        rows = await self._invitations_for(package_id)
        items = [self.to_response(row, package.deadline) for row in rows]
        await self._add_party_names(items)
        from app.modules.tendering.award_exchange import AwardExchangeService

        counts = await AwardExchangeService(self.session).file_counts(package_id)
        for item in items:
            item.file_count = counts.get(item.recipient_id, 0)
        return items

    async def _add_party_names(self, items: list[BidInvitationResponse]) -> None:
        """Fill the party name, and the best pending suggestion for unlinked rows."""
        from app.modules.contacts.lookup import contact_display_name  # noqa: PLC0415
        from app.modules.contacts.models import Contact, PartyLinkReview  # noqa: PLC0415

        linked = {i.contact_id for i in items if i.contact_id}
        ids = {i.id for i in items if not i.contact_id}
        pending: dict[uuid.UUID, PartyLinkReview] = {}
        if ids:
            reviews = (
                (
                    await self.session.execute(
                        select(PartyLinkReview)
                        .where(
                            PartyLinkReview.entity_type == "tender_invitation",
                            PartyLinkReview.entity_id.in_(ids),
                            PartyLinkReview.status == "pending",
                        )
                        .order_by(PartyLinkReview.confidence.asc())
                    )
                )
                .scalars()
                .all()
            )
            pending = {r.entity_id: r for r in reviews}  # highest confidence wins (written last)
        wanted = linked | {r.contact_id for r in pending.values()}
        names: dict[uuid.UUID, str] = {}
        if wanted:
            contacts = (await self.session.execute(select(Contact).where(Contact.id.in_(wanted)))).scalars().all()
            names = {c.id: contact_display_name(c) for c in contacts}
        for item in items:
            if item.contact_id:
                item.contact_name = names.get(item.contact_id, "")
            elif item.id in pending:
                review = pending[item.id]
                item.suggestion = PartySuggestion(
                    review_id=review.id,
                    contact_id=review.contact_id,
                    contact_name=names.get(review.contact_id, ""),
                    method=review.method,
                    confidence=review.confidence,
                )

    async def mint(
        self,
        package: TenderPackage,
        recipient: Mapping[str, Any],
        *,
        actor_id: str | None,
        reopen: bool = False,
    ) -> tuple[TenderBidInvitation, str]:
        """Make a new link for a recipient without touching the older ones.

        The newest earlier link's draft, bid and submitted state are carried
        over, so a firm that gets a fresh link keeps what it typed, a firm that
        already submitted gets a read-only receipt, and a resubmission updates
        its existing bid. ``reopen`` drops the submitted state so the firm can
        revise its bid; only the buyer's explicit reopen passes it. Call
        :meth:`retire_others` once the new link is known to have reached the
        firm.

        Raises:
            ValueError: the recipient entry has no usable id.
        """
        recipient_id = usable_recipient_id(recipient.get("id"))
        if recipient_id is None:
            raise ValueError("recipient_without_id")
        previous = await self._invitations_for(package.id, recipient_id)
        carried = previous[0] if previous else None
        now = datetime.now(UTC)
        token = generate_token()
        invitation = TenderBidInvitation(
            package_id=package.id,
            recipient_id=recipient_id,
            company_name=str(recipient.get("company_name") or "")[:255],
            email=str(recipient.get("email") or "")[:255],
            token_hash=hash_token(token),
            expires_at=initial_expiry(package.deadline, now),
            draft=dict(carried.draft or {}) if carried is not None else {},
            draft_saved_at=carried.draft_saved_at if carried is not None else None,
            submitted_at=carried.submitted_at if carried is not None and not reopen else None,
            declined_at=carried.declined_at if carried is not None and not reopen else None,
            decline_reason=carried.decline_reason if carried is not None and not reopen else None,
            bid_id=carried.bid_id if carried is not None else None,
            created_by=str(actor_id) if actor_id else None,
            **recipient_party(recipient),
        )
        self.session.add(invitation)
        await self.session.flush()
        return invitation, token

    async def retire_others(self, package_id: uuid.UUID, recipient_id: str, keep: uuid.UUID | None) -> int:
        """Revoke every live link of a recipient except ``keep``. Returns how many."""
        now = datetime.now(UTC)
        count = 0
        for row in await self._invitations_for(package_id, recipient_id):
            if row.id == keep or row.revoked_at is not None:
                continue
            row.revoked_at = now
            count += 1
        if count:
            await self.session.flush()
        return count

    async def create_link(
        self,
        package_id: uuid.UUID,
        recipient_id: str,
        *,
        actor_id: str | None,
        reopen: bool = False,
        origin: str = "",
    ) -> BidInvitationCreated:
        """Make (or remake) a recipient's link and return its URL, once.

        A firm that already submitted gets a read-only link to its receipt
        unless ``reopen`` is set, which lets it revise and submit again.

        Raises:
            HTTPException 404: the package or the recipient does not exist.
            HTTPException 422: the recipient entry has no usable id.
        """
        package = await self.tendering.get_package(package_id)
        wanted = usable_recipient_id(recipient_id)
        if wanted is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="recipient_without_id")
        recipient = next(
            (r for r in self.tendering._read_recipients(package) if usable_recipient_id(r.get("id")) == wanted),
            None,
        )
        if recipient is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recipient not found")
        invitation, token = await self.mint(package, recipient, actor_id=actor_id, reopen=reopen)
        replaced = await self.retire_others(package_id, invitation.recipient_id, keep=invitation.id)
        logger.info(
            "Bidder link made: package=%s recipient=%s replaced=%s reopen=%s by=%s",
            package_id,
            invitation.recipient_id,
            replaced,
            reopen,
            actor_id,
        )
        base = self.to_response(invitation, package.deadline)
        await self.tendering.advance_status(package.id, "collecting")
        return BidInvitationCreated(**base.model_dump(), url=bid_link_url(token, origin), replaced_count=replaced)

    async def revoke(self, package_id: uuid.UUID, invitation_id: uuid.UUID) -> BidInvitationResponse:
        """Revoke one link. A link of another package answers 404."""
        package = await self.tendering.get_package(package_id)
        invitation = await self.session.get(TenderBidInvitation, invitation_id)
        if invitation is None or invitation.package_id != package_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bidder link not found")
        if invitation.revoked_at is None:
            invitation.revoked_at = datetime.now(UTC)
            await self.session.flush()
        return self.to_response(invitation, package.deadline)

    # Public side ──────────────────────────────────────────────────────────

    async def _resolve(self, token: str, *, for_update: bool = False) -> TenderBidInvitation:
        """The live link behind a token, or 404 / 410 with a bare code."""
        if not token or len(token) > 128:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=LINK_NOT_FOUND)
        stmt = select(TenderBidInvitation).where(TenderBidInvitation.token_hash == hash_token(token))
        if for_update:
            stmt = stmt.with_for_update()
        invitation = (await self.session.execute(stmt)).scalar_one_or_none()
        if invitation is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=LINK_NOT_FOUND)
        if invitation.revoked_at is not None:
            raise HTTPException(status_code=status.HTTP_410_GONE, detail=LINK_REVOKED)
        package = await self.session.get(TenderPackage, invitation.package_id)
        deadline = package.deadline if package is not None else None
        if datetime.now(UTC) > effective_expiry(invitation, deadline):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail=LINK_EXPIRED)
        return invitation

    async def resolve_live(self, token: str) -> TenderBidInvitation:
        """The live link behind a token (404 / 410 otherwise), for the addenda and Q&A routes."""
        return await self._resolve(token)

    async def _context(self, invitation: TenderBidInvitation) -> tuple[TenderPackage, str, str, list[dict], dict]:
        """(package, project name, currency, lines, priceable) for a link."""
        package = await self.tendering.get_package(invitation.package_id)
        project_name, currency = await self.tendering._project_name_and_currency(package)
        if not currency:
            meta_currency = (package.metadata_ or {}).get("currency")
            currency = meta_currency.strip().upper() if isinstance(meta_currency, str) else ""
        positions: list[Any] = []
        if package.boq_id is not None:
            from app.modules.boq.repository import PositionRepository

            positions = await PositionRepository(self.session).list_all_for_boq(package.boq_id)
        lines, priceable = bidder_lines(positions, package.metadata_)
        return package, project_name, currency, lines, priceable

    def _view(
        self,
        invitation: TenderBidInvitation,
        package: TenderPackage,
        project_name: str,
        currency: str,
        lines: list[dict],
        priceable: dict,
        bid_amount: str | None = None,
        *,
        sealed: bool = False,
        receipt: Any = None,
    ) -> BidPortalView:
        from app.core.company_profile import read_company_profile

        draft = invitation.draft if isinstance(invitation.draft, dict) else {}
        raw_prices = draft.get("unit_prices") if isinstance(draft.get("unit_prices"), dict) else {}
        # Only lines that are still on the bill are handed back.
        prices = {str(k): str(v) for k, v in raw_prices.items() if str(k) in priceable and v not in (None, "")}
        if invitation.submitted_at is not None:
            state = "submitted"
        elif package.status in _CLOSED_PACKAGE_STATES:
            state = "closed"
        elif invitation.declined_at is not None:
            state = "declined"
        else:
            state = "open"
        try:
            profile = read_company_profile()
            buyer_name = profile.get("legal_name", "") or ""
            buyer_logo = bool(profile.get("document_logo_data_url"))
        except Exception:  # noqa: BLE001 - a missing letterhead is not a reason to refuse the page
            buyer_name = ""
            buyer_logo = False
        return BidPortalView(
            state=state,
            package_name=package.name,
            package_description=package.description or "",
            deadline=package.deadline,
            currency=currency,
            project_name=project_name,
            buyer_name=buyer_name,
            buyer_logo=buyer_logo,
            bidder_company=invitation.company_name,
            expires_at=effective_expiry(invitation, package.deadline),
            lines=[BidPortalLine(**line) for line in lines],
            draft=BidPortalDraft(
                unit_prices=prices,
                notes=str(draft.get("notes") or ""),
                saved_at=_aware(invitation.draft_saved_at),
                pricing_mode="lump_sum" if draft.get("pricing_mode") == "lump_sum" else "unit_price",
                lump_sum=str(draft["lump_sum"]) if draft.get("lump_sum") not in (None, "") else None,
            ),
            submitted_at=_aware(invitation.submitted_at),
            bid_amount=bid_amount,
            sealed=sealed,
            receipt_sha256=receipt.content_sha256 if receipt is not None else None,
            received_at=_aware(receipt.received_at) if receipt is not None else None,
            item_count=len(priceable),
            unpriced_count=sum(1 for pid in priceable if pid not in prices),
            declined_at=_aware(invitation.declined_at),
            decline_reason=invitation.decline_reason,
            insurance_required=insurance_required(package.metadata_),
        )

    async def enrich(
        self, view: BidPortalView, invitation: TenderBidInvitation, package: TenderPackage
    ) -> BidPortalView:
        """Add the firm's own uploaded files and the documents sent out with the package."""
        from app.modules.tendering.award_exchange import AwardExchangeService
        from app.modules.tendering.models import TenderBidFile
        from app.modules.tendering.schemas import BidPortalDocument, BidPortalFile

        rows = (
            (
                await self.session.execute(
                    select(TenderBidFile)
                    .where(
                        TenderBidFile.package_id == package.id,
                        TenderBidFile.recipient_id == invitation.recipient_id,
                        TenderBidFile.kind != SUPERSEDED,
                    )
                    .order_by(TenderBidFile.uploaded_at)
                )
            )
            .scalars()
            .all()
        )
        view.files = [
            BidPortalFile(
                id=row.id,
                kind=row.kind,
                file_name=row.file_name,
                file_size=row.file_size,
                sha256=row.sha256,
                uploaded_at=_aware(row.uploaded_at) or datetime.now(UTC),
            )
            for row in rows
        ]
        pairs = await AwardExchangeService(self.session).package_documents(package)
        view.documents = [
            BidPortalDocument(
                id=link.id,
                name=doc.name,
                file_size=doc.file_size or 0,
                mime_type=doc.mime_type or "",
                revision_code=getattr(doc, "revision_code", None),
            )
            for link, doc in pairs
        ]
        view.excerpts = await self._excerpts(package, {doc.id: link.id for link, doc in pairs})
        return view

    async def _excerpts(self, package: TenderPackage, link_by_document: dict[uuid.UUID, uuid.UUID]) -> list[Any]:
        """The package's drawing excerpts as a bidder reads them: document link, page, label, item numbers."""
        from app.modules.boq.models import Position
        from app.modules.tendering.schemas import BidPortalExcerpt
        from app.modules.tendering.scope_excerpts import read_excerpts

        entries = read_excerpts(package.metadata_)
        wanted: set[uuid.UUID] = set()
        for entry in entries:
            for raw in entry.get("position_ids") or []:
                try:
                    wanted.add(uuid.UUID(str(raw)))
                except ValueError:
                    continue
        ordinal_of: dict[str, str] = {}
        if wanted and package.boq_id is not None:
            rows = await self.session.execute(
                select(Position.id, Position.ordinal).where(Position.id.in_(wanted), Position.boq_id == package.boq_id)
            )
            ordinal_of = {str(r[0]): str(r[1]) for r in rows}
        out: list[BidPortalExcerpt] = []
        for entry in entries:
            try:
                link_id = link_by_document.get(uuid.UUID(str(entry["document_id"])))
            except ValueError:
                link_id = None
            if link_id is None:
                continue
            out.append(
                BidPortalExcerpt(
                    document_id=link_id,
                    page=entry.get("page"),
                    label=str(entry.get("label") or ""),
                    ordinals=[ordinal_of[str(p)] for p in entry.get("position_ids") or [] if str(p) in ordinal_of],
                )
            )
        return out

    @staticmethod
    def _submitted_amount(invitation: TenderBidInvitation) -> str | None:
        """The sum the firm submitted, as it was at submit time.

        Read from the link, not from the ``TenderBid``: the buyer may edit the
        bid afterwards, and the firm's receipt must not show those edits.
        """
        if invitation.submitted_at is None:
            return None
        draft = invitation.draft if isinstance(invitation.draft, dict) else {}
        amount = draft.get("submitted_amount")
        return str(amount) if amount not in (None, "") else None

    async def public_view(self, token: str) -> BidPortalView:
        """What the bidder's page shows. Stamps ``opened_at`` on the first read."""
        invitation = await self._resolve(token)
        package, project_name, currency, lines, priceable = await self._context(invitation)
        if invitation.opened_at is None:
            invitation.opened_at = datetime.now(UTC)
            await self.session.flush()
        amount = self._submitted_amount(invitation)
        sealed = SealedTenderService(self.session)
        sealing = await sealed.get(package.id)
        receipt = None
        if sealing is not None and invitation.submitted_at is not None and invitation.bid_id is not None:
            receipt = await sealed.latest_receipt(invitation.bid_id)
        view = self._view(
            invitation,
            package,
            project_name,
            currency,
            lines,
            priceable,
            amount,
            sealed=sealing is not None,
            receipt=receipt,
        )
        return await self.enrich(view, invitation, package)

    async def _check_writable(
        self, invitation: TenderBidInvitation, package: TenderPackage, currency: str, body: BidPortalPricesRequest
    ) -> bool:
        """Refuse a write the link may not make; True when the package is sealed."""
        if invitation.submitted_at is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="bid_already_submitted")
        if package.status in _CLOSED_PACKAGE_STATES:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="tender_closed")
        if invitation.declined_at is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="bid_declined")
        # Sealed: the server clock decides, a late invitation does not exist.
        sealed = SealedTenderService(self.session)
        sealing = await sealed.get(package.id)
        if sealing is not None:
            sealed.check_submission_window(package, sealing)
        # A link made while the tender ran stops at the deadline. ``_resolve``
        # already answers so through the expiry; this says it where the write
        # is decided, so a change to the expiry rule cannot reopen late writes.
        due = deadline_instant(package.deadline)
        created = _aware(invitation.created_at)
        if due is not None and created is not None and created < due < datetime.now(UTC):
            raise HTTPException(status_code=status.HTTP_410_GONE, detail=LINK_EXPIRED)
        # A package whose project names no currency cannot prove a mismatch.
        sent = (body.currency or "").strip().upper()
        if sent and currency and sent != currency:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"code": "currency_mismatch", "expected": currency},
            )
        return sealing is not None

    async def save_draft(self, token: str, body: BidPortalPricesRequest) -> BidPortalView:
        """Store the bidder's entries without submitting. Partial is fine."""
        invitation = await self._resolve(token, for_update=True)
        package, project_name, currency, lines, priceable = await self._context(invitation)
        await self._check_writable(invitation, package, currency, body)
        priced = validate_unit_prices(body.unit_prices, priceable)
        lump_sum = checked_lump_sum(body, required=False)
        invitation.draft = {
            "unit_prices": {pid: format(value, "f") for pid, value in priced.items()},
            "notes": body.notes,
            "pricing_mode": body.pricing_mode,
            "lump_sum": format(lump_sum, "f") if lump_sum is not None else None,
        }
        invitation.draft_saved_at = datetime.now(UTC)
        if invitation.opened_at is None:
            invitation.opened_at = invitation.draft_saved_at
        await self.session.flush()
        view = self._view(invitation, package, project_name, currency, lines, priceable)
        return await self.enrich(view, invitation, package)

    async def _existing_bid(self, invitation: TenderBidInvitation, package_id: uuid.UUID) -> Any:
        """The bid this firm already has on the package, if any.

        Normally the link carries it. A link made while an older link of the
        same firm was still live has none if the older one submitted in
        between (during the email send, say), so the firm's other links are
        asked too; otherwise that submission would add a second bid.
        """
        candidates = [invitation.bid_id] if invitation.bid_id is not None else []
        if not candidates:
            siblings = await self._invitations_for(package_id, invitation.recipient_id)
            candidates = [row.bid_id for row in siblings if row.bid_id is not None and row.id != invitation.id]
        for bid_id in candidates:
            bid = await self.tendering.repo.get_bid_by_id(bid_id)
            if bid is not None and bid.package_id == package_id:
                return bid
        return None

    async def logo(self, token: str) -> tuple[bytes, str] | None:
        """The issuing company's document logo for a live link: (bytes, media type), or None."""
        from app.core.company_profile import read_company_profile

        await self._resolve(token)
        try:
            profile = read_company_profile()
        except Exception:  # noqa: BLE001 - no letterhead, no logo
            return None
        return decode_logo(profile.get("document_logo_data_url", ""))

    async def buyer_prices(self, bid_id: uuid.UUID, unit_prices: Mapping[str, object], notes: str | None = None) -> Any:
        """Price a bid line by line on the buyer's side, from a quote received by mail or phone.

        The lines and quantities come from the package exactly as the bidder
        link shows them; only the unit prices are the buyer's. Staff rules of
        :meth:`TenderingService.update_bid` apply (sealed packages refuse it,
        a decided package keeps its figures).

        Raises:
            HTTPException 404: the bid does not exist.
            HTTPException 422: a price is not a number, or names a line that is not in the package.
        """
        bid = await self.tendering.get_bid(bid_id)
        package = await self.tendering.get_package(bid.package_id)
        positions = await self.tendering.package_positions(package)
        _lines, priceable = bidder_lines(positions, package.metadata_)
        priced = validate_unit_prices(unit_prices, priceable)
        line_items, amount, unpriced = price_lines(priceable, priced)
        meta: dict[str, Any] = {
            "priced_by_buyer_at": _utc_stamp(datetime.now(UTC)),
            "unpriced_position_ids": unpriced,
            "unpriced_count": len(unpriced),
        }
        extra = {"notes": notes} if notes is not None else {}
        update = BidUpdate(line_items=line_items, total_amount=amount, metadata=meta, **extra)
        return await self.tendering.update_bid(bid_id, update)

    async def link_for_bid(
        self, bid_id: uuid.UUID, *, actor_id: str | None, reopen: bool = False, origin: str = ""
    ) -> BidInvitationCreated:
        """A price-entry link for a bid the buyer entered by hand.

        The firm is put on the distribution list (or found there by its email)
        and gets a link bound to this bid, prefilled with the prices already on
        it, so what it submits updates this bid instead of adding a second one.

        Raises:
            HTTPException 404: the bid does not exist.
            HTTPException 409: the package is decided, or the bid came through a link of another firm.
            HTTPException 422: ``bid_without_email``, the bid names no email to send the link to.
        """
        bid = await self.tendering.get_bid(bid_id)
        package = await self.tendering.get_package(bid.package_id)
        if package.status in _CLOSED_PACKAGE_STATES:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="tender_closed")
        email = (bid.contact_email or "").strip()
        if not email:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="bid_without_email")
        from app.modules.tendering.schemas import RecipientCreate

        recipient = await self.tendering.add_recipient(
            package.id, RecipientCreate(company_name=bid.company_name, email=email)
        )
        meta = bid.metadata_ if isinstance(bid.metadata_, dict) else {}
        bound_to = meta.get("recipient_id")
        if bound_to and str(bound_to) != recipient.id:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="bid_of_another_recipient")
        package = await self.tendering.get_package(package.id)
        entry = next(
            r for r in self.tendering._read_recipients(package) if usable_recipient_id(r.get("id")) == recipient.id
        )
        invitation, token = await self.mint(package, entry, actor_id=actor_id, reopen=reopen)
        invitation.bid_id = bid.id
        if not (invitation.draft or {}).get("unit_prices"):
            invitation.draft = {
                "unit_prices": {
                    str(item.get("position_id")): str(item.get("unit_rate"))
                    for item in bid.line_items or []
                    if isinstance(item, dict) and item.get("position_id") and item.get("unit_rate") not in (None, "")
                },
                "notes": "",
            }
        await self.session.flush()
        replaced = await self.retire_others(package.id, invitation.recipient_id, keep=invitation.id)
        logger.info("Bidder link made for a manual bid: package=%s bid=%s by=%s", package.id, bid.id, actor_id)
        base = self.to_response(invitation, package.deadline)
        await self.tendering.advance_status(package.id, "collecting")
        return BidInvitationCreated(**base.model_dump(), url=bid_link_url(token, origin), replaced_count=replaced)

    async def submit(self, token: str, body: BidPortalPricesRequest) -> BidPortalView:
        """Submit the bid: write the ``TenderBid`` and make the link read-only.

        Lines left blank are not priced and are left out of the bid's
        ``line_items``, so leveling imputes them instead of reading a zero; the
        bid's metadata names them. A submission with nothing priced is refused.
        """
        invitation = await self._resolve(token, for_update=True)
        package, project_name, currency, lines, priceable = await self._context(invitation)
        is_sealed = await self._check_writable(invitation, package, currency, body)
        priced = validate_unit_prices(body.unit_prices, priceable)
        lump_sum = checked_lump_sum(body, required=True)
        if not priced and lump_sum is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="nothing_priced")
        await require_files(
            self.session,
            package_id=package.id,
            recipient_id=invitation.recipient_id,
            metadata=package.metadata_ or {},
            pricing_mode=body.pricing_mode,
        )

        now = datetime.now(UTC)
        line_items, amount, unpriced = price_lines(priceable, priced)
        lines_amount = amount
        if lump_sum is not None:
            amount = format(lump_sum.quantize(Decimal("0.01")), "f")
        # The bid is in the tender's currency, never in one the bidder names:
        # with none known on the GC side it stays "" (unknown), which every
        # currency check here reads as "cannot prove a mismatch".
        bid_currency = currency
        # Only a link the buyer made after the deadline gets this far once the
        # deadline has passed (``_check_writable``); the buyer sees it marked.
        due = deadline_instant(package.deadline)
        bid_meta: dict[str, Any] = {
            "source": "bid_portal",
            "invitation_id": str(invitation.id),
            "recipient_id": invitation.recipient_id,
            "unpriced_position_ids": unpriced,
            "unpriced_count": len(unpriced),
            "bidder_note": body.notes,
            "late": due is not None and now > due,
            "boq_revision_no": current_boq_revision(package.metadata_),
            "pricing_mode": body.pricing_mode,
            "lines_amount": lines_amount,
        }

        existing = await self._existing_bid(invitation, package.id)
        if existing is not None:
            # A reopened bid is overwritten in place; what it said before is
            # kept, so the buyer can still see the figures it replaced.
            old_meta = existing.metadata_ if isinstance(existing.metadata_, dict) else {}
            revisions = list(old_meta.get("revisions") or [])
            revisions.append(
                {
                    "total_amount": existing.total_amount,
                    "currency": existing.currency,
                    "submitted_at": existing.submitted_at,
                    "line_items": existing.line_items or [],
                    "pricing_mode": old_meta.get("pricing_mode"),
                    "replaced_at": _utc_stamp(now),
                }
            )
            bid_meta["revisions"] = revisions[-_MAX_REVISIONS:]
            bid = await self.tendering.update_bid(
                existing.id,
                BidUpdate(
                    total_amount=amount,
                    currency=bid_currency,
                    submitted_at=_utc_stamp(now),
                    status="submitted",
                    line_items=line_items,
                    metadata=bid_meta,
                ),
                via_portal=True,
            )
        else:
            bid = await self.tendering.create_bid(
                package.id,
                BidCreate(
                    company_name=invitation.company_name or "-",
                    contact_email=invitation.email,
                    total_amount=amount,
                    currency=bid_currency,
                    submitted_at=_utc_stamp(now),
                    status="submitted",
                    line_items=line_items,
                    metadata=bid_meta,
                ),
                via_portal=True,
            )

        invitation.draft = {
            "unit_prices": {pid: format(value, "f") for pid, value in priced.items()},
            "notes": body.notes,
            "submitted_amount": amount,
            "pricing_mode": body.pricing_mode,
            "lump_sum": amount if lump_sum is not None else None,
        }
        invitation.draft_saved_at = now
        invitation.submitted_at = now
        invitation.bid_id = bid.id
        if invitation.contact_id is not None and bid.contact_id is None:
            bid.contact_id = invitation.contact_id
            bid.contact_match_method = invitation.contact_match_method
            bid.contact_match_confidence = invitation.contact_match_confidence
        if invitation.opened_at is None:
            invitation.opened_at = now
        await self.session.flush()
        receipt = None
        if is_sealed:
            receipt = await SealedTenderService(self.session).issue_receipt(bid, invitation.id, now)
        # After the commit, so the notification reads a bid that is really there.
        publish_after_commit(
            self.session,
            "tendering.bid.received",
            {"bid_id": str(bid.id), "package_id": str(package.id), "invitation_id": str(invitation.id)},
            source_module="oe_tendering",
        )
        logger.info(
            "Bid submitted through bidder link: package=%s recipient=%s priced=%s unpriced=%s",
            package.id,
            invitation.recipient_id,
            len(priced),
            len(unpriced),
        )
        view = self._view(
            invitation, package, project_name, currency, lines, priceable, amount, sealed=is_sealed, receipt=receipt
        )
        return await self.enrich(view, invitation, package)
