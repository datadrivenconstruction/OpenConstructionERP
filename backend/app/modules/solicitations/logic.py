# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bid bond rules: required face amount, capacity reserved by pursuits, release review flags.

Pure functions. Amounts are summed per currency and never converted. A capacity reservation is released
only when the surety confirms it; a lost or overdue bid raises a review flag and changes nothing else.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import ROUND_HALF_UP, Decimal
from typing import Any
from zoneinfo import ZoneInfo

from app.core.currency_registry import minor_units
from app.modules.guarantees.logic import is_live, was_issued

ZERO = Decimal(0)
STALE_CONFIRMATION_DAYS = 90
CLOSED_OUTCOMES = frozenset({"lost", "no_award", "cancelled"})
#: Solicitation statuses that record how the pursuit ended.
RESULT_STATUSES = frozenset({"awarded", "lost", "cancelled"})


def quantize(amount: Decimal, currency: str) -> Decimal:
    """Round to the currency's own minor units (0 for JPY, 3 for KWD)."""
    return amount.quantize(Decimal(1).scaleb(-minor_units(currency)), rounding=ROUND_HALF_UP)


def validity_ends_before_due(due: date | None, validity: date | None) -> bool:
    return due is not None and validity is not None and validity < due


def required_face(bid_amount: Decimal | None, pct: Decimal | None, currency: str) -> Decimal | None:
    """Face amount a solicitation requires, only when it states a percentage of a known bid.

    The percentage is a bond size, never a premium rate; with no percentage or no bid the answer is
    ``None`` rather than a guess.
    """
    if bid_amount is None or pct is None:
        return None
    return quantize(bid_amount * pct / Decimal(100), currency)


@dataclass(frozen=True)
class BondFacts:
    id: str
    program_id: str | None
    currency: str
    face_amount: Decimal | None
    reserved_amount: Decimal | None
    outcome: str
    release_status: str
    bid_validity_until: date | None = None
    expiry_date: date | None = None
    next_followup_date: date | None = None
    #: True when the bond is linked to awarded guarantees that the same program already counts as used.
    reconciled: bool = False
    #: The contract value offered: what a single-job limit is about. The bond face is only a share of it.
    bid_amount: Decimal | None = None
    #: Live awarded guarantees on the program while others are still to be issued: already counted as used.
    carried: Decimal = ZERO
    #: True when the solicitation itself is over without an award to us, whatever the bond outcome says.
    pursuit_closed: bool = False


def pursuit_is_closed(status: str, our_result: str) -> bool:
    """Lost, no-bid, not submitted or cancelled: the bond has nothing left to secure."""
    return status in {"lost", "no_bid", "cancelled"} or our_result in {"lost", "not_submitted"}


def counts_against_capacity(bond: BondFacts) -> bool:
    """Held until the surety confirms release, and not once the awarded guarantees carry it."""
    return bond.release_status != "released_confirmed" and not bond.reconciled


def reserved_value(bond: BondFacts) -> tuple[Decimal, str]:
    """``(amount, basis)``: the surety-confirmed reservation, else the face amount as an unconfirmed estimate.

    What issued award guarantees have already taken over is not reserved a second time.
    """
    if bond.reserved_amount is not None:
        return max(bond.reserved_amount - bond.carried, ZERO), "confirmed"
    if bond.face_amount is not None:
        return max(bond.face_amount - bond.carried, ZERO), "face_unconfirmed"
    return ZERO, "unknown"


def review_flags(bond: BondFacts, today: date) -> list[str]:
    """Why a person should look at this bond. Flags never release or reduce a reservation."""
    flags: list[str] = []
    held = bond.release_status != "released_confirmed"
    if held and (bond.outcome in CLOSED_OUTCOMES or bond.pursuit_closed):
        flags.append("release_review")
    if bond.outcome == "pending":
        if bond.bid_validity_until and bond.bid_validity_until < today:
            flags.append("decision_overdue")
        if bond.next_followup_date and bond.next_followup_date < today:
            flags.append("followup_overdue")
    if held and bond.expiry_date and bond.expiry_date < today:
        flags.append("expired_not_released")
    if bond.expiry_date and bond.bid_validity_until and bond.expiry_date < bond.bid_validity_until:
        flags.append("expiry_before_validity")
    return flags


def expires_soon(expiry: date | None, notice_days: int | None, today: date) -> bool:
    """Whether a bond still in force ends within the notice asked for; without a notice nothing is soon."""
    return bool(expiry and notice_days and today <= expiry <= today + timedelta(days=notice_days))


def capacity(
    program: Mapping[str, Any],
    bonds: Iterable[BondFacts],
    used_by_guarantees: Decimal,
    today: date,
    stale_after_days: int = STALE_CONFIRMATION_DAYS,
) -> dict[str, Any]:
    """Used and available capacity of one surety program in its own currency."""
    currency = program["currency"]
    reserved = ZERO
    counted: list[dict[str, Any]] = []
    unconfirmed = 0
    over_single: list[str] = []
    unchecked_single: list[str] = []
    other_currency: list[str] = []
    single = program.get("single_job_limit")
    for bond in bonds:
        if bond.currency != currency:
            other_currency.append(bond.id)
            continue
        if not counts_against_capacity(bond):
            continue
        if single is not None:
            if bond.bid_amount is None:
                unchecked_single.append(bond.id)
            elif bond.bid_amount > single:
                over_single.append(bond.id)
        amount, basis = reserved_value(bond)
        reserved += amount
        unconfirmed += basis != "confirmed"
        counted.append({"bond_id": bond.id, "amount": amount, "basis": basis, "flags": review_flags(bond, today)})
    aggregate = program.get("aggregate_limit")
    confirmed_on = program.get("capacity_confirmed_on")
    stale = confirmed_on is None or (today - confirmed_on).days > stale_after_days
    used = used_by_guarantees + reserved
    return {
        "program_id": str(program["id"]),
        "surety_name": program.get("surety_name", ""),
        "program_name": program.get("program_name", ""),
        "currency": currency,
        "aggregate_limit": aggregate,
        "single_job_limit": single,
        "used_by_guarantees": used_by_guarantees,
        "reserved_by_pursuits": reserved,
        "used_total": used,
        "available": None if aggregate is None else aggregate - used,
        "over_committed": None if aggregate is None else max(used - aggregate, ZERO),
        "confirmation_stale": stale,
        "capacity_confirmed_on": confirmed_on,
        "unconfirmed_reservations": unconfirmed,
        "bonds_over_single_job_limit": over_single,
        "bonds_single_job_unchecked": unchecked_single,
        "bonds_in_other_currency": other_currency,
        "reservations": counted,
    }


def limit_warnings(
    bond: BondFacts,
    before: BondFacts | None,
    other_used: Decimal,
    aggregate: Decimal | None,
    single: Decimal | None,
) -> list[dict[str, Any]]:
    """Limits of its surety program that saving ``bond`` would exceed, with the numbers.

    ``other_used`` is what the program already carries without this bond. An edit only warns when it
    adds to the excess, so a correction that lowers an over-committed reservation is not questioned.
    """
    if not counts_against_capacity(bond):
        return []
    if before is not None and before.program_id != bond.program_id:
        before = None
    warnings: list[dict[str, Any]] = []

    def _warn(code: str, limit: Decimal, amount: Decimal) -> None:
        warnings.append(
            {"code": code, "limit": limit, "amount": amount, "over_by": amount - limit, "currency": bond.currency}
        )

    bid = bond.bid_amount
    if single is not None and bid is not None and bid > single:
        if before is None or before.bid_amount is None or bid > before.bid_amount:
            _warn("over_single_job_limit", single, bid)
    reserved = reserved_value(bond)[0]
    prior = reserved_value(before)[0] if before is not None and counts_against_capacity(before) else ZERO
    if aggregate is not None and other_used + reserved > aggregate and reserved > prior:
        _warn("over_aggregate_limit", aggregate, other_used + reserved)
    return warnings


def lowered_limit_warnings(
    program: Mapping[str, Any], changes: Mapping[str, Any], used_total: Decimal, largest_bid: Decimal | None
) -> list[dict[str, Any]]:
    """Limits being lowered (or first set) below what the program already carries."""
    warnings: list[dict[str, Any]] = []
    for field, code, carried in (
        ("single_job_limit", "over_single_job_limit", largest_bid),
        ("aggregate_limit", "over_aggregate_limit", used_total),
    ):
        new, old = changes.get(field), program.get(field)
        if new is None or carried is None or carried <= new or (old is not None and new >= old):
            continue
        warnings.append(
            {"code": code, "limit": new, "amount": carried, "over_by": carried - new, "currency": program["currency"]}
        )
    return warnings


def estimating_cost(premium: Decimal | None, currency: str, covers_payment_performance: bool) -> dict[str, Any]:
    """The bond premium as its own estimating cost; a combined quote is not priced twice."""
    return {
        "kind": "bond_premium",
        "amount": premium,
        "currency": currency,
        "covers": ["bid", "payment", "performance"] if covers_payment_performance else ["bid"],
        "separate_payment_performance_premium_expected": not covers_payment_performance and premium is not None,
    }


def reconciles_with_program(
    program_facility_id: str | None, linked: Iterable[Mapping[str, Any]], program_currency: str
) -> bool:
    """Whether every awarded guarantee was issued on the program's own line, so the bond stops reserving.

    A guarantee released or expired later has done its part: the bid bond does not start reserving again.
    """
    items = list(linked)
    if not items or not program_facility_id:
        return False
    return all(
        str(g.get("facility_id") or "") == program_facility_id
        and g.get("currency") == program_currency
        and was_issued(g.get("status"))
        for g in items
    )


def carried_by_program(
    program_facility_id: str | None, linked: Iterable[Mapping[str, Any]], program_currency: str
) -> Decimal:
    """Face amount of the awarded guarantees that the program's line already counts as used."""
    if not program_facility_id:
        return ZERO
    return sum(
        (
            g["amount"]
            for g in linked
            if str(g.get("facility_id") or "") == program_facility_id
            and g.get("currency") == program_currency
            and is_live(g.get("status"))
        ),
        ZERO,
    )


# -- submission checklist -----------------------------------------------------------------------------------------

#: The bid was not sent, or its result is known: an open item no longer asks for action.
_CHECKLIST_CLOSED = frozenset({"no_bid", *RESULT_STATUSES})


def time_zone(name: str) -> tzinfo:
    """UTC works without a time zone database on the server; any other zone needs one."""
    return UTC if name == "UTC" else ZoneInfo(name)


def checklist_is_live(status: str, our_result: str) -> bool:
    return status not in _CHECKLIST_CLOSED and our_result == "pending"


def item_is_open(item: Mapping[str, Any]) -> bool:
    return item["status"] in ("open", "ready")


def item_is_overdue(item: Mapping[str, Any], bid_due_date: date | None, now: datetime) -> bool:
    """An unchecked item whose own due time has passed; without one, the bid due date counts.

    The bid due date has no zone, so it has passed only when that day is over everywhere on earth.
    """
    if not item_is_open(item):
        return False
    if item.get("due_at") is not None:
        return item["due_at"] < now
    return bid_due_date is not None and now >= datetime.combine(bid_due_date, time(12), UTC) + timedelta(days=1)


def item_due_after_bid(item: Mapping[str, Any], bid_due_date: date | None) -> bool:
    """Compared as calendar days in the zone the item's deadline was given in."""
    if item.get("due_at") is None or bid_due_date is None or item["status"] == "not_applicable":
        return False
    return item["due_at"].astimezone(time_zone(item.get("due_timezone") or "UTC")).date() > bid_due_date


def item_self_checked(item: Mapping[str, Any]) -> bool:
    return item["status"] == "checked" and bool(item.get("checked_by")) and item["checked_by"] == item["prepared_by"]


def checklist_summary(items: Iterable[Mapping[str, Any]], bid_due_date: date | None, now: datetime) -> dict[str, int]:
    """Progress over the mandatory items that apply; optional ones never change these numbers."""
    counted = [i for i in items if i["mandatory"] and i["status"] != "not_applicable"]
    checked = sum(1 for i in counted if i["status"] == "checked")
    return {
        "mandatory_total": len(counted),
        "mandatory_checked": checked,
        "mandatory_left": len(counted) - checked,
        "mandatory_overdue": sum(1 for i in counted if item_is_overdue(i, bid_due_date, now)),
    }


# -- owner results: offers, ranking, lowest price and award stay separate ----------------------------------------


def normalize_lot(code: str) -> str:
    """One spelling per lot: no surrounding or repeated spaces, upper case."""
    return " ".join(code.split()).upper()


def award_flags(offer_status: str | None) -> list[str]:
    """Why a person should look at an award: the awarded offer is out of the running."""
    return [f"offer_{offer_status}"] if offer_status in ("withdrawn", "disqualified") else []


def superseded_offer_ids(offers: Iterable[Mapping[str, Any]]) -> set[Any]:
    """Offers replaced by a linked revision that is not withdrawn itself."""
    return {o.get("parent_offer_id") for o in offers if o.get("status") != "withdrawn"} - {None}


def _bidder(name: str) -> str:
    return " ".join(name.split()).casefold()


def latest_own_offer(offers: Iterable[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """Our offer that stands: the newest one that is neither withdrawn nor replaced (``offers`` oldest first)."""
    items = list(offers)
    revised = superseded_offer_ids(items)
    own = [o for o in items if o.get("is_ours") and o.get("status") != "withdrawn" and o["id"] not in revised]
    return own[-1] if own else None


def ledger_outcome(status: str, our_result: str) -> str | None:
    """How our bid ended in the words of the bid outcome ledger; None when we did not bid."""
    if our_result == "not_submitted":
        return None
    return "no_decision" if status == "cancelled" else our_result


def ledger_facts(
    offers: Iterable[Mapping[str, Any]], awards: Iterable[Mapping[str, Any]], currency: str
) -> dict[str, Any]:
    """Prices and bidders the solicitation can state for the ledger; what it does not know is left out.

    The winning price is known only when the whole solicitation went to one award with an amount: the
    awards of single lots do not compare with a price for all of them. ``currency`` is used while our
    own offer has no amount.
    """
    items = list(offers)
    revised = superseded_offer_ids(items)
    own = latest_own_offer(items)
    facts: dict[str, Any] = {}
    if own is not None and own.get("amount"):
        currency = own.get("currency") or currency
        facts["our_price"] = own["amount"]
        facts["currency"] = currency
    ours = {_bidder(o["proponent_name"]) for o in items if o.get("is_ours")}
    others = {
        _bidder(o["proponent_name"])
        for o in items
        if not o.get("is_ours") and o.get("status") != "withdrawn" and o["id"] not in revised
    }
    if others - ours:
        facts["competitor_count"] = len(others - ours)
    given = list(awards)
    if len(given) == 1 and not given[0]["lot_code"].strip() and given[0].get("amount"):
        if (given[0].get("currency") or currency) == currency:
            facts["winning_price"] = given[0]["amount"]
    return facts


def award_is_ours(award: Mapping[str, Any], offers: Iterable[Mapping[str, Any]]) -> bool:
    """Whether a lot went to us, by the linked offer or by the name we bid under."""
    own = [o for o in offers if o.get("is_ours")]
    if award.get("offer_id"):
        return award["offer_id"] in {o["id"] for o in own}
    return _bidder(award.get("awardee_name") or "") in {_bidder(o["proponent_name"]) for o in own}


def summarize_results(
    offers: Iterable[Mapping[str, Any]], awards: Iterable[Mapping[str, Any]], our_result: str = "pending"
) -> dict[str, Any]:
    """Offers, the lowest submitted price per currency, the published ranking and the actual award.

    ``lowest_submitted`` counts every offer with a known amount that was neither withdrawn nor revised;
    ``lowest_responsive`` also drops disqualified and non-responsive ones. Neither is the award: the award rows are reported as
    the owner recorded them. A missing amount is counted as unknown and never compared as zero.
    """
    items = list(offers)
    revised = superseded_offer_ids(items)
    lowest_submitted: dict[str, Mapping[str, Any]] = {}
    lowest_responsive: dict[str, Mapping[str, Any]] = {}
    for offer in items:
        amount = offer.get("amount")
        if amount is None or offer.get("status") == "withdrawn" or offer.get("id") in revised:
            continue
        currency = offer.get("currency", "")
        if currency not in lowest_submitted or amount < lowest_submitted[currency]["amount"]:
            lowest_submitted[currency] = offer
        if offer.get("status") != "disqualified" and offer.get("responsiveness") != "non_responsive":
            if currency not in lowest_responsive or amount < lowest_responsive[currency]["amount"]:
                lowest_responsive[currency] = offer
    ranked = sorted((o for o in items if o.get("published_rank") is not None), key=lambda o: o["published_rank"])

    def _ref(offer: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "offer_id": str(offer["id"]),
            "proponent_name": offer.get("proponent_name", ""),
            "amount": offer["amount"],
            "currency": offer.get("currency", ""),
        }

    return {
        "offer_count": len(items),
        "unknown_amount_count": sum(1 for o in items if o.get("amount") is None),
        "lowest_submitted": [_ref(o) for _, o in sorted(lowest_submitted.items())],
        "lowest_responsive": [_ref(o) for _, o in sorted(lowest_responsive.items())],
        "published_ranking": [
            {"rank": o["published_rank"], "offer_id": str(o["id"]), "proponent_name": o.get("proponent_name", "")}
            for o in ranked
        ],
        "awards": [dict(a) for a in awards],
        "our_result": our_result,
        "our_offer_ids": [str(o["id"]) for o in items if o.get("is_ours")],
    }


def rate_benchmarks(
    lines: Iterable[Mapping[str, Any]], description: str, unit: str, currency: str
) -> list[dict[str, Any]]:
    """Verified, comparable unit prices from earlier offers, tagged with where they came from.

    Comparable means the same item text, unit and currency; unverified or price-less lines never appear.
    Submitted and awarded prices keep their own ``price_kind``. These inform an estimate; they are not quotes.
    """
    key = description.strip().casefold()
    unit = unit.strip().casefold()
    return [
        {
            "kind": "benchmark",
            "substitute_for_quote": False,
            "description": line["description"],
            "unit": line["unit"],
            "unit_price": line["unit_price"],
            "currency": line["currency"],
            "price_kind": line["price_kind"],
            "solicitation_title": line.get("solicitation_title", ""),
            "proponent_name": line.get("proponent_name", ""),
            "source_record_id": str(line["source_record_id"]) if line.get("source_record_id") else None,
            "source_page": line.get("source_page"),
        }
        for line in lines
        if line.get("verification") == "verified"
        and line.get("unit_price") is not None
        and line["description"].strip().casefold() == key
        and line["unit"].strip().casefold() == unit
        and line["currency"] == currency
    ]


# -- pre-bid estimate ----------------------------------------------------------------------------------------------


def line_amount(
    quantity: Decimal | None, unit_cost: Decimal | None, amount: Decimal | None, currency: str
) -> Decimal | None:
    """A stated amount (allowance, lump sum) wins; otherwise quantity times unit cost; otherwise unknown."""
    if amount is not None:
        return amount
    if quantity is None or unit_cost is None:
        return None
    return quantize(quantity * unit_cost, currency)


@dataclass(frozen=True)
class CarriedPosition:
    quantity: Decimal
    unit: str
    rate: Decimal

    @property
    def total(self) -> Decimal:
        """Quantity times rate to 4 decimals, as the bill of quantities computes it on every edit."""
        return (self.quantity * self.rate).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def carried_position(
    quantity: Decimal | None, unit: str, unit_cost: Decimal | None, amount: Decimal | None
) -> CarriedPosition:
    """An estimate line as a bill position whose quantity times rate is the estimated value.

    A stated amount that quantity times unit cost does not reproduce becomes one lump sum; a line with no
    price is carried at zero.
    """
    unit = unit or "lsum"
    if quantity is not None and unit_cost is not None and amount in (None, quantity * unit_cost):
        return CarriedPosition(quantity, unit, unit_cost)
    if amount is not None:
        return CarriedPosition(Decimal(1), "lsum", amount)
    return CarriedPosition(quantity if quantity is not None else Decimal(1), unit, ZERO)


def estimate_totals(lines: Iterable[Mapping[str, Any]], currency: str) -> dict[str, Any]:
    """Total and per-kind sums; lines without a computable amount are counted, not treated as zero."""
    by_kind: dict[str, Decimal] = {}
    total = ZERO
    unpriced = 0
    for line in lines:
        value = line_amount(line.get("quantity"), line.get("unit_cost"), line.get("amount"), currency)
        if value is None:
            unpriced += 1
            continue
        total += value
        by_kind[line["kind"]] = by_kind.get(line["kind"], ZERO) + value
    return {"currency": currency, "total": total, "by_kind": by_kind, "unpriced_lines": unpriced}
