# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""An awarded RFQ becomes a draft purchase order.

``rfq_bidding.service.award_bid`` publishes ``rfq.awarded`` once the award has
committed, and until now nothing listened: the buyer awarded a quote and then
typed the same supplier, lines and amount into a purchase order by hand. This
subscriber drafts that order. It is a draft and nothing more. Approving it is
what commits budget, issuing it is what reaches the supplier, and both stay with
a person, who also sees the vendor gate on issue.

What the draft carries
----------------------
* **Supplier.** The directory contact the quote was entered against, and only
  when that contact resolves and is one the awarding user (or the project
  owner) can see. A bidder id that does not resolve, or a contact from another
  tenant, leaves the vendor empty for the reviewer to pick, and the draft says
  so in its notes. The raw bidder id is never copied into ``vendor_contact_id``.
* **Money.** The awarded quote's own headline in the quote's own currency,
  which is what the supplier will invoice. The award record's figure is the
  same quote restated on the RFQ basis, with any missing items added back for
  the comparison; that number ranked the quotes, it is not what the supplier
  charges, so it is kept in metadata for the audit trail and not ordered.
* **Lines.** The priced scope lines of the awarded quote, in scope order, with
  the supplier's quantity, unit and rate. When those lines fall short of the
  headline the gap is ordered as one balancing line so the order still adds up
  to what was quoted; when they exceed it (an overall discount) every line is
  reduced by the same share, so each keeps its scope item and cost line; when
  there are none, the order is one lump-sum line at the headline. A
  difference within the comparison's rounding tolerance is taken up on the
  largest line. A line priced against an optional scope item is an alternate:
  it is ordered only when the headline can be seen to include it, and
  otherwise named in the notes. Either way the item amounts sum to the order
  total exactly, and every line's amount is its quantity times its rate, the
  arithmetic approval checks: where the supplier's amount and rate disagree,
  or a line was adjusted, the amount stands and the rate is restated, with
  the quoted rate named in the notes.
* **Adjustments.** Charges the supplier stated outside the headline (freight,
  installation and the like) are listed in the notes, not ordered: whether the
  supplier invoices them or the buyer sources them elsewhere is the reviewer's
  call.

Idempotency and the award standing
----------------------------------
``metadata.rfq_award_id`` is the key. A second delivery of the same event finds
the draft and stops. The award row is locked while the check and the write run,
so two deliveries racing each other serialise on it.

The draft is written only while the award still stands: the award row exists,
names the RFQ and the quote the event names, the quote is still marked awarded
and the RFQ is in an awarded status. A delivery that arrives after the award
was taken back writes nothing. A re-award (a new award id for the same RFQ)
retires a still-draft order left by the earlier award, and refuses to draft a
second order while the earlier one is past draft, because two live orders for
one RFQ is a double commitment.

The project is always the RFQ's own, read from the database, never the event
payload's. A project whose orders are placed in an external purchasing system
gets no draft: that system orders for the award, and a local draft would be a
second order for the same decision (issue #516).

Failure mode: everything is logged and swallowed. The award is already
committed and must never be affected; the buyer can raise the order by hand.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.event_effects import EFFECT_PURCHASE_ORDER, claim_effect, rfq_award_key
from app.core.events import Event, _log_failures
from app.core.money import money_quantum
from app.database import async_session_factory
from app.modules.procurement.cost_spine import resolve_cost_line_ids
from app.modules.procurement.models import PurchaseOrder, PurchaseOrderItem
from app.modules.procurement.order_owner import EXTERNAL, order_owner_for_project
from app.modules.procurement.repository import PurchaseOrderRepository
from app.modules.procurement.service import _compute_po_total, _po_tax_from_rate, _project_default_vat_rate
from app.modules.procurement.validators import MONEY_TOLERANCE

logger = logging.getLogger(__name__)

#: ``metadata.origin`` of an order drafted here.
ORIGIN = "rfq_award"

#: RFQ metadata keys that name the tender or bid package the RFQ prices. The
#: awards of those packages stamp the same keys on their order, so one need is
#: one order whichever award fires first.
NEED_KEYS = ("bid_package_id", "tender_package_id")

#: RFQ statuses in which an award stands. ``po_issued`` and ``completed`` come
#: after the award in the RFQ lifecycle and keep it.
_AWARD_STANDING_STATUSES = frozenset({"awarded", "po_issued", "completed"})

#: ``oe_procurement_po_item.description`` is String(500).
_DESCRIPTION_MAX = 500
#: ``oe_procurement_po_item.unit`` is String(20).
_UNIT_MAX = 20

_ZERO = Decimal("0")
_CENT = Decimal("0.01")
#: A restated rate reproduces its line's amount to the half cent.
_RATE_FIT = Decimal("0.005")
#: Most decimals a restated rate is written with before the full quotient is used.
_RATE_MAX_PLACES = 12


def _uuid(value: object) -> uuid.UUID | None:
    if value is None or value == "":
        return None
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _dec(value: object) -> Decimal | None:
    """A Decimal, or ``None`` for a value that is not a finite number."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return parsed if parsed.is_finite() else None


def _money(value: Decimal, quantum: Decimal = _CENT) -> str:
    """A money amount at ``quantum`` (the currency's minor unit) as a plain decimal string, never an exponent."""
    return format(value.quantize(quantum, rounding=ROUND_HALF_UP), "f")


def _plain(value: Decimal) -> str:
    """A quantity or rate as a plain decimal string, trailing zeros dropped."""
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


@dataclass(frozen=True)
class _Item:
    description: str
    quantity: Decimal
    unit: str | None
    unit_rate: Decimal
    amount: Decimal
    cost_line_id: uuid.UUID | None = None
    #: The supplier's own rate, when the order states a different one so that
    #: the line's amount is quantity x rate.
    quoted_rate: Decimal | None = None


@dataclass(frozen=True)
class _Vendor:
    """Who the draft is addressed to, and how that was decided."""

    contact_id: uuid.UUID | None
    name: str | None
    #: ``linked``, ``not_in_directory`` or ``not_accessible``.
    link: str


# ── Subscriber ──────────────────────────────────────────────────────────────


async def on_rfq_awarded(event: Event) -> None:
    """Schedule the draft as a detached task.

    The publisher defers ``rfq.awarded`` until its transaction has committed
    (``publish_after_commit``), so the award is visible to the session the
    draft opens. Detaching keeps the draft off the publish path, and
    ``_log_failures`` reports a crash at WARNING instead of losing it.
    """
    _log_failures(draft_po_from_rfq_award(event), name="procurement.draft_po_from_rfq_award")


async def draft_po_from_rfq_award(event: Event) -> uuid.UUID | None:
    """Draft the purchase order for an RFQ award, in a session of its own.

    Returns:
        The id of the draft for this award (new or already there), or ``None``
        when none was written. The subscriber ignores it; tests read it.
    """
    data = event.data or {}
    award_id = _uuid(data.get("award_id"))
    rfq_id = _uuid(data.get("rfq_id"))
    bid_id = _uuid(data.get("bid_id"))
    if award_id is None or rfq_id is None or bid_id is None:
        logger.warning(
            "rfq.awarded without usable award/rfq/bid ids: %r",
            {k: data.get(k) for k in ("award_id", "rfq_id", "bid_id")},
        )
        return None
    actor_id = _uuid(data.get("actor_id"))
    try:
        async with async_session_factory() as session:
            return await _draft(session, award_id=award_id, rfq_id=rfq_id, bid_id=bid_id, actor_id=actor_id)
    except Exception:
        logger.exception(
            "Draft purchase order for RFQ award %s (rfq=%s) failed; the award itself is unaffected",
            award_id,
            rfq_id,
        )
        return None


async def _draft(
    session: AsyncSession,
    *,
    award_id: uuid.UUID,
    rfq_id: uuid.UUID,
    bid_id: uuid.UUID,
    actor_id: uuid.UUID | None,
) -> uuid.UUID | None:
    from app.modules.rfq_bidding.models import RFQ, RFQAward, RFQBid  # noqa: PLC0415

    # Lock the award first: a redelivery racing this one waits here and then
    # finds the draft this one wrote.
    award = (
        await session.execute(select(RFQAward).where(RFQAward.id == award_id).with_for_update())
    ).scalar_one_or_none()
    if award is None:
        logger.info("rfq.awarded: award %s no longer exists; no purchase order drafted", award_id)
        return None
    if award.rfq_id != rfq_id or award.bid_id != bid_id:
        logger.warning(
            "rfq.awarded: award %s is for rfq=%s bid=%s, the event names rfq=%s bid=%s; nothing drafted",
            award_id,
            award.rfq_id,
            award.bid_id,
            rfq_id,
            bid_id,
        )
        return None

    # Read the RFQ with its scope and every quote's lines and adjustments in
    # this statement, and over whatever the session already holds: everything
    # below reads these collections, and a lazy load from here would fail.
    rfq = (
        await session.execute(
            select(RFQ)
            .where(RFQ.id == rfq_id)
            .options(
                selectinload(RFQ.lines),
                selectinload(RFQ.bids).selectinload(RFQBid.lines),
                selectinload(RFQ.bids).selectinload(RFQBid.adjustments),
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if rfq is None or rfq.status not in _AWARD_STANDING_STATUSES:
        logger.info(
            "rfq.awarded: RFQ %s is %s, the award no longer stands; nothing drafted",
            rfq_id,
            None if rfq is None else rfq.status,
        )
        return None
    bid = next((b for b in rfq.bids if b.id == bid_id), None)
    if bid is None or not bid.is_awarded:
        logger.info("rfq.awarded: quote %s is no longer the awarded one on RFQ %s; nothing drafted", bid_id, rfq_id)
        return None

    project_id = rfq.project_id
    if await order_owner_for_project(session, project_id) == EXTERNAL:
        logger.info(
            "rfq.awarded: project %s orders in an external purchasing system; no draft for award %s",
            project_id,
            award_id,
        )
        return None
    rfq_key = str(rfq_id)
    award_key = str(award_id)
    rfq_md = rfq.metadata_ if isinstance(rfq.metadata_, dict) else {}
    need = {k: str(rfq_md[k]) for k in NEED_KEYS if rfq_md.get(k)}

    orders = (
        (await session.execute(select(PurchaseOrder).where(PurchaseOrder.project_id == project_id))).scalars().all()
    )
    earlier: list[PurchaseOrder] = []
    for po in orders:
        if po.status == "cancelled":
            continue
        md = po.metadata_ if isinstance(po.metadata_, dict) else {}
        if md.get("rfq_award_id") == award_key:
            logger.info("rfq.awarded: PO %s already drafted for award %s (idempotent skip)", po.po_number, award_id)
            return po.id
        if md.get("origin") == ORIGIN and md.get("rfq_id") == rfq_key:
            earlier.append(po)
        elif any(md.get(k) == v for k, v in need.items()):
            logger.info(
                "rfq.awarded: order %s already exists for the package RFQ %s prices (idempotent skip)",
                po.po_number,
                rfq_id,
            )
            return po.id

    for po in earlier:
        if po.status != "draft":
            logger.warning(
                "rfq.awarded: RFQ %s was re-awarded but order %s from the earlier award is %s; "
                "cancel it before a new order is drafted",
                rfq_id,
                po.po_number,
                po.status,
            )
            return None
    for po in earlier:
        if not await _retire_superseded_draft(session, po, rfq_number=rfq.rfq_number):
            return None

    headline = _dec(bid.bid_amount)
    if headline is not None and headline <= _ZERO:
        headline = None
    currency = (bid.currency_code or rfq.currency_code or "").strip()
    quantum = money_quantum(currency)
    lines = _order_lines(rfq, bid, headline, quantum)
    items = lines.items
    if not items:
        logger.warning("rfq.awarded: quote %s on RFQ %s has no readable amount; nothing drafted", bid_id, rfq_id)
        return None
    await _link_cost_lines(session, project_id, items)
    subtotal = sum((item.amount for item in items), _ZERO)

    vendor = await _resolve_vendor(session, bid.bidder_contact_id, actor_id=actor_id, project_id=project_id)
    notes = _notes(rfq, bid, lines=lines, vendor=vendor, headline=headline, subtotal=subtotal, currency=currency)

    claim = await claim_effect(
        session,
        rfq_award_key(award_id),
        EFFECT_PURCHASE_ORDER,
        event_name="rfq.awarded",
    )
    if claim is None:
        return None
    # Taxed like an order typed by hand: at the project's default VAT rate.
    vat_rate = await _project_default_vat_rate(session, project_id)
    tax = _po_tax_from_rate(_money(subtotal, quantum), vat_rate, currency) if vat_rate is not None else "0"
    po_number = await PurchaseOrderRepository(session).next_po_number(project_id)
    po = PurchaseOrder(
        project_id=project_id,
        vendor_contact_id=str(vendor.contact_id) if vendor.contact_id else None,
        po_number=po_number,
        po_type="standard",
        issue_date=None,
        delivery_date=None,
        currency_code=currency,
        amount_subtotal=_money(subtotal, quantum),
        tax_rate_pct=vat_rate,
        tax_amount=tax,
        amount_total=_compute_po_total(_money(subtotal, quantum), tax),
        status="draft",
        payment_terms=None,
        notes=notes[:5000],
        created_by=None,
        metadata_={
            "origin": ORIGIN,
            "rfq_id": rfq_key,
            "rfq_number": rfq.rfq_number,
            "rfq_title": rfq.title,
            "rfq_award_id": award_key,
            **need,
            "rfq_bid_id": str(bid_id),
            "supplier_name": vendor.name,
            "vendor_link": vendor.link,
            "pricing": lines.pricing,
            "quoted_amount": _money(headline, quantum) if headline is not None else None,
            "quoted_currency": currency,
            # The figure the ranking used, on the RFQ basis. Audit only.
            "award_basis_amount": _money(basis) if (basis := _dec(award.awarded_amount)) is not None else None,
            "award_basis_currency": award.awarded_currency,
            "award_is_override": bool(award.is_override),
            "awarded_by": str(award.awarded_by) if award.awarded_by else None,
        },
    )
    session.add(po)
    await session.flush()
    claim.record_id = str(po.id)
    for idx, item in enumerate(items):
        session.add(
            PurchaseOrderItem(
                po_id=po.id,
                description=item.description[:_DESCRIPTION_MAX],
                quantity=_plain(item.quantity),
                unit=(item.unit or "")[:_UNIT_MAX] or None,
                unit_rate=_plain(item.unit_rate),
                amount=_money(item.amount, quantum),
                cost_line_id=item.cost_line_id,
                sort_order=idx,
            )
        )
    await session.commit()
    logger.info(
        "Draft PO %s from RFQ %s award %s: %d line(s), %s %s, vendor=%s",
        po_number,
        rfq.rfq_number,
        award_id,
        len(items),
        _money(subtotal, quantum),
        currency,
        vendor.link,
    )
    return po.id


async def _retire_superseded_draft(session: AsyncSession, po: PurchaseOrder, *, rfq_number: str) -> bool:
    """Cancel a draft left by an earlier award of the same RFQ.

    Goes through the service so the cancellation is recorded and audited like
    any other. Returns ``False`` when the service refuses (another record holds
    the order), in which case nothing new is drafted either.
    """
    from app.modules.procurement.service import ProcurementService  # noqa: PLC0415

    try:
        await ProcurementService(session).cancel_po(
            po.id,
            reason=f"Superseded: {rfq_number} was re-awarded",
        )
    except HTTPException as exc:
        logger.warning(
            "rfq.awarded: could not retire draft %s left by an earlier award (%s); nothing new drafted",
            po.po_number,
            exc.detail,
        )
        return False
    return True


# ── Lines ───────────────────────────────────────────────────────────────────


def _scope_label(code: str | None, description: str) -> str:
    code = (code or "").strip()
    description = (description or "").strip()
    return f"{code} {description}".strip() if code else description


def _stored_gap(quantity: Decimal, unit_rate: Decimal, amount: Decimal) -> Decimal:
    """How far ``quantity x unit_rate`` lands from ``amount`` once all three are stored.

    Measured on the strings the order line will hold, because those are what
    ``procurement.po_line_amount`` reads back at approval.
    """
    return abs(Decimal(_plain(quantity)) * Decimal(_plain(unit_rate)) - Decimal(_plain(amount)))


def _fit_rate(amount: Decimal, quantity: Decimal) -> Decimal:
    """The shortest rate whose product with ``quantity`` gives ``amount`` to the half cent.

    ``amount / quantity`` written out in full would pass, but a rate of 28
    digits is no use to anyone matching an invoice, so the fewest decimals that
    still reproduce the amount win. The full quotient is the fallback.
    """
    exact = amount / quantity
    for places in range(2, _RATE_MAX_PLACES + 1):
        try:
            rate = exact.quantize(Decimal(1).scaleb(-places))
        except InvalidOperation:  # more digits than the context holds
            break
        if _stored_gap(quantity, rate, amount) <= _RATE_FIT:
            return rate
    return exact


def _implied_quantity(amount: Decimal, rate: Decimal) -> Decimal | None:
    """``amount / rate`` when it is a quantity the supplier plainly priced.

    Plainly means at most three decimals and exactly the amount at the
    supplier's own rate. Anything looser is a guess at a quantity nobody
    stated, and the scope's quantity is the better guess.
    """
    exact = amount / rate
    for places in range(4):
        try:
            quantity = exact.quantize(Decimal(1).scaleb(-places))
        except InvalidOperation:  # more digits than the context holds
            return None
        if quantity > _ZERO and quantity * rate == amount:
            return quantity
    return None


def _item_from_bid_line(bid_line: Any, scope_line: Any | None, quantum: Decimal = _CENT) -> _Item | None:
    """One order line from one priced line of the awarded quote.

    The supplier's amount is what they charge, so it is kept as quoted. When
    the quote gives no quantity, the quantity the supplier's own rate and
    amount imply is used, and failing that the scope's. Whether the rate still
    agrees with the amount is settled once, for every line, by
    :func:`_consistent`.
    """
    amount = _dec(bid_line.amount) or _ZERO
    quantity = _dec(bid_line.quantity) or _ZERO
    rate = _dec(bid_line.unit_rate) or _ZERO
    if amount <= _ZERO and quantity > _ZERO and rate > _ZERO:
        amount = quantity * rate
    amount = amount.quantize(quantum, rounding=ROUND_HALF_UP)
    if amount <= _ZERO:
        return None
    if quantity <= _ZERO:
        implied = _implied_quantity(amount, rate) if rate > _ZERO else None
        if implied is not None:
            quantity = implied
        else:
            scope_qty = _dec(scope_line.quantity) if scope_line is not None else None
            quantity = scope_qty if scope_qty is not None and scope_qty > _ZERO else Decimal("1")
    if rate <= _ZERO:
        rate = _fit_rate(amount, quantity)
    unit = (bid_line.unit or "").strip() or (scope_line.unit if scope_line is not None else None)
    if scope_line is not None:
        description = _scope_label(scope_line.code, scope_line.description)
    else:
        description = (bid_line.description or "").strip() or "Additional item priced by the supplier"
    return _Item(
        description=description,
        quantity=quantity,
        unit=unit,
        unit_rate=rate,
        amount=amount,
        cost_line_id=scope_line.cost_line_id if scope_line is not None else None,
    )


def _consistent(item: _Item) -> _Item:
    """The item with a rate that agrees with its amount.

    Approval refuses a line whose amount is not ``quantity x unit_rate``
    (``procurement.po_line_amount``), so a draft that carried one would be a
    draft the platform itself refuses. The amount is never the one to move:
    the items have to keep summing to the quoted total. So a rate that
    disagrees with its line's amount by more than the rule tolerates is
    restated as amount / quantity, and the rate the supplier quoted is kept on
    the item for the notes.
    """
    if _stored_gap(item.quantity, item.unit_rate, item.amount) <= MONEY_TOLERANCE:
        return item
    return replace(item, unit_rate=_fit_rate(item.amount, item.quantity), quoted_rate=item.unit_rate)


@dataclass(frozen=True)
class _Lines:
    """The order lines for the awarded quote, and how they were arrived at."""

    items: list[_Item]
    #: ``itemised``, ``itemised_with_balance``, ``itemised_discounted`` or
    #: ``lump_sum``.
    pricing: str
    #: Lines priced against optional scope items and left out of the order.
    optional_left_out: list[_Item]
    #: A rounding difference within the comparison's tolerance, taken up on the
    #: largest line so the items still sum to the quoted total. Signed.
    rounding: Decimal = _ZERO
    #: The priced lines exceed the quoted total by more than rounding and could
    #: not be reduced in proportion, so the order is one lump sum.
    lines_over_total: bool = False
    #: An overall discount spread over the lines: what the lines added up to
    #: before it. ``None`` when there was none.
    discounted_from: Decimal | None = None


def _total(items: list[_Item]) -> Decimal:
    return sum((item.amount for item in items), _ZERO)


def _on_largest(items: list[_Item], difference: Decimal) -> list[_Item]:
    """The items with ``difference`` added to the largest one."""
    largest = max(range(len(items)), key=lambda idx: items[idx].amount)
    adjusted = list(items)
    adjusted[largest] = replace(items[largest], amount=items[largest].amount + difference)
    return adjusted


def _spread_discount(items: list[_Item], headline: Decimal, quantum: Decimal = _CENT) -> list[_Item] | None:
    """The items reduced in proportion so they sum to ``headline`` exactly.

    Each line keeps its description, quantity, unit and cost-line link, so the
    commitment still lands on the scope it buys; only its amount (and with it
    the rate) comes down by the same share. The cents the per-line rounding
    leaves over go on the largest line. ``None`` when that would leave a line
    below zero, which only a total far below the lines can do.
    """
    lines_total = _total(items)
    scaled = [
        replace(item, amount=(item.amount * headline / lines_total).quantize(quantum, rounding=ROUND_HALF_UP))
        for item in items
    ]
    remainder = headline - _total(scaled)
    if remainder != _ZERO:
        scaled = _on_largest(scaled, remainder)
    if any(item.amount < _ZERO for item in scaled):
        return None
    return scaled


def _order_lines(rfq: Any, bid: Any, headline: Decimal | None, quantum: Decimal = _CENT) -> _Lines:
    """The order lines for the awarded quote.

    Each priced line of the quote becomes an order line, in scope order, with
    supplier extras after the scope. A line against an optional scope item is
    an alternate the supplier priced separately, so it is ordered only when the
    quoted total can be seen to include it (the lines add up to the total with
    it and not without it); otherwise it is left out and named in the notes.

    The item amounts always sum to the quoted total when there is one:

    * equal: the lines as quoted;
    * within the comparison's rounding tolerance: the lines as quoted, the cents
      taken up on the largest line;
    * short of the total: the lines as quoted plus one balancing line;
    * over the total (an overall discount): every line reduced by the same
      share, the left-over cents on the largest line, because a discount
      cannot be a negative order line and one lump sum would lose what each
      line buys and which cost line it lands on;
    * no priced lines at all: one lump-sum line at the total.

    And every item's rate agrees with its amount (:func:`_consistent`), so the
    draft passes the arithmetic the approval gate checks.
    """
    lines = _shape_lines(rfq, bid, headline, quantum)
    return replace(lines, items=[_consistent(item) for item in lines.items])


def _shape_lines(rfq: Any, bid: Any, headline: Decimal | None, quantum: Decimal = _CENT) -> _Lines:
    from app.modules.rfq_bidding.comparison import LINE_TOTAL_TOLERANCE  # noqa: PLC0415

    scope = sorted(rfq.lines, key=lambda line: line.line_no)
    scope_by_id = {line.id: line for line in scope}
    priced = [bl for bl in bid.lines if not bl.is_excluded]

    entries: list[tuple[_Item, bool]] = []
    for line in scope:
        for bid_line in priced:
            if bid_line.rfq_line_id == line.id:
                item = _item_from_bid_line(bid_line, line, quantum)
                if item is not None:
                    entries.append((item, bool(line.is_optional)))
    for bid_line in priced:
        if bid_line.rfq_line_id is None or bid_line.rfq_line_id not in scope_by_id:
            item = _item_from_bid_line(bid_line, None, quantum)
            if item is not None:
                entries.append((item, False))

    base = [item for item, optional in entries if not optional]
    optional_items = [item for item, optional in entries if optional]
    with_optional = [item for item, _ in entries]

    if headline is None:
        if not base:
            return _Lines(optional_items, "itemised", [])
        return _Lines(base, "itemised", optional_items)

    headline = headline.quantize(quantum, rounding=ROUND_HALF_UP)
    items, left_out = base, optional_items
    if (
        optional_items
        and abs(headline - _total(base)) > LINE_TOTAL_TOLERANCE
        and abs(headline - _total(with_optional)) <= LINE_TOTAL_TOLERANCE
    ):
        items, left_out = with_optional, []

    gap = headline - _total(items)
    if items and gap == _ZERO:
        return _Lines(items, "itemised", left_out)
    if items and abs(gap) <= LINE_TOTAL_TOLERANCE:
        return _Lines(_on_largest(items, gap), "itemised", left_out, rounding=gap)
    if items and gap > _ZERO:
        balance = _Item(
            description="Quoted total not itemised against the priced lines",
            quantity=Decimal("1"),
            unit=None,
            unit_rate=gap,
            amount=gap,
        )
        return _Lines([*items, balance], "itemised_with_balance", left_out)
    if items:
        spread = _spread_discount(items, headline, quantum)
        if spread is not None:
            return _Lines(spread, "itemised_discounted", left_out, discounted_from=_total(items))
    label = _scope_label(rfq.rfq_number, rfq.title or "")
    lump = _Item(
        description=f"{label}: awarded quote, lump sum",
        quantity=Decimal("1"),
        unit=None,
        unit_rate=headline,
        amount=headline,
    )
    return _Lines([lump], "lump_sum", left_out, lines_over_total=bool(items))


async def _link_cost_lines(session: AsyncSession, project_id: uuid.UUID, items: list[_Item]) -> None:
    """Keep each scope line's cost-line link when it belongs to this project.

    One bad link must not lose the order, nor the links of the other lines,
    so a refusal of the batch is retried line by line.
    """
    if not any(item.cost_line_id for item in items):
        return

    def _ref(item: _Item) -> tuple[str | None, None]:
        return (str(item.cost_line_id) if item.cost_line_id else None, None)

    try:
        resolved = await resolve_cost_line_ids(session, project_id, [_ref(item) for item in items])
    except HTTPException:
        resolved = []
        for item in items:
            try:
                [one] = await resolve_cost_line_ids(session, project_id, [_ref(item)])
            except HTTPException:
                one = None
            resolved.append(one)
    for idx, cost_line_id in enumerate(resolved):
        if items[idx].cost_line_id != cost_line_id:
            items[idx] = replace(items[idx], cost_line_id=cost_line_id)


# ── Supplier ────────────────────────────────────────────────────────────────


async def _resolve_vendor(
    session: AsyncSession,
    bidder_contact_id: str | None,
    *,
    actor_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> _Vendor:
    """The directory contact the quote was entered against, if the order may name it.

    The contact must be visible to the user who awarded the RFQ or to the
    project owner, by the same rule the contacts register applies (tenant, or
    the legacy ``created_by`` for rows from before tenants), with admins
    seeing everything. The order list resolves vendor names without a tenant
    filter, so linking a contact from another tenant would show its name to
    this project.
    """
    raw = (bidder_contact_id or "").strip()
    contact_uuid = _uuid(raw)
    if contact_uuid is None:
        # Not an id at all: a supplier typed in by name on the quote. It is the
        # RFQ's own data, so it names the supplier, but there is no contact.
        return _Vendor(None, raw or None, "not_in_directory")

    from app.core.party_names import contact_display_name  # noqa: PLC0415
    from app.modules.contacts.models import Contact  # noqa: PLC0415

    contact = await session.get(Contact, contact_uuid)
    if contact is None:
        return _Vendor(None, None, "not_in_directory")
    if not await _may_see_contact(session, contact, actor_id=actor_id, project_id=project_id):
        logger.warning(
            "rfq.awarded: contact %s on the awarded quote is outside the awarding user's tenant; "
            "the draft order is left without a vendor",
            contact_uuid,
        )
        return _Vendor(None, None, "not_accessible")
    name = contact_display_name(contact.company_name, contact.legal_name, contact.first_name, contact.last_name)
    return _Vendor(contact.id, name or None, "linked")


async def _may_see_contact(
    session: AsyncSession,
    contact: Any,
    *,
    actor_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> bool:
    from app.modules.projects.models import Project  # noqa: PLC0415
    from app.modules.users.models import User  # noqa: PLC0415

    viewers: set[str] = set()
    if actor_id is not None:
        actor = await session.get(User, actor_id)
        if actor is not None and getattr(actor, "role", "") == "admin":
            return True
        viewers.add(str(actor_id))
    owner_id = (await session.execute(select(Project.owner_id).where(Project.id == project_id))).scalar_one_or_none()
    if owner_id is not None:
        viewers.add(str(owner_id))

    tenant = getattr(contact, "tenant_id", None)
    if tenant is not None:
        return str(tenant) in viewers
    created_by = getattr(contact, "created_by", None)
    return created_by is not None and str(created_by) in viewers


# ── Notes ───────────────────────────────────────────────────────────────────


def _notes(
    rfq: Any,
    bid: Any,
    *,
    lines: _Lines,
    vendor: _Vendor,
    headline: Decimal | None,
    subtotal: Decimal,
    currency: str,
) -> str:
    """What the reviewer needs to know before approving the draft."""
    q = money_quantum(currency)
    label = _scope_label(rfq.rfq_number, rfq.title or "")
    parts = [f"Drafted from the award of {label}. Review the supplier, lines and terms before approving."]
    if lines.pricing == "itemised_with_balance":
        parts.append(
            "The priced lines of the quote add up to less than its total, so the difference is ordered as one "
            "balancing line."
        )
    elif lines.pricing == "itemised_discounted" and lines.discounted_from is not None and headline is not None:
        before = lines.discounted_from
        share = ((before - headline) / before * 100).quantize(_CENT)
        parts.append(
            f"The priced lines of the quote add up to {_money(before, q)} {currency}, more than its total of "
            f"{_money(headline, q)} {currency} (an overall discount of {share}%), so every line is reduced by that "
            "share and its rate restated. Each line keeps its scope item and cost line."
        )
    elif lines.pricing == "lump_sum":
        if lines.lines_over_total:
            parts.append(
                "The priced lines of the quote add up to more than its total (an overall discount), so the "
                "order is one line at the quoted total."
            )
        else:
            parts.append("The quote was given as a single total, so the order is one line at that total.")
    if lines.rounding != _ZERO:
        parts.append(
            f"The priced lines differ from the quoted total by {_money(abs(lines.rounding), q)} {currency} through "
            "rounding; the difference is taken up on the largest line."
        )
    restated = [item for item in lines.items if item.quoted_rate is not None]
    if restated and lines.pricing != "itemised_discounted":
        listed = "; ".join(
            f"{item.description} (quoted {_plain(item.quoted_rate)}, ordered {_plain(item.unit_rate)})"
            for item in restated
            if item.quoted_rate is not None
        )
        parts.append(
            "On these lines the amount is not the quantity times the quoted rate, so the rate is restated as the "
            f"amount divided by the quantity: {listed}."
        )
    if lines.optional_left_out:
        listed = "; ".join(
            f"{item.description} {_money(item.amount, q)} {currency}" for item in lines.optional_left_out
        )
        parts.append(f"Optional items the supplier priced separately, not included in this order: {listed}.")
    if vendor.link == "not_in_directory":
        parts.append("The awarded supplier is not a directory contact. Pick the vendor before approving.")
    elif vendor.link == "not_accessible":
        parts.append(
            "The awarded supplier's contact is not available in this workspace. Pick the vendor before approving."
        )
    extras = [adj for adj in bid.adjustments if not adj.included_in_bid and adj.source == "bidder"]
    if extras:
        listed = "; ".join(
            f"{adj.kind}{f' ({adj.description})' if adj.description else ''} {_money(_dec(adj.amount) or _ZERO, q)} "
            f"{adj.currency_code}"
            for adj in extras
        )
        parts.append(f"Charges the supplier stated outside the quoted total, not included in this order: {listed}.")
    if headline is None:
        parts.append(
            f"The quote had no readable total; the order is the sum of its priced lines, {_money(subtotal, q)} {currency}."
        )
    return " ".join(parts)
