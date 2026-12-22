# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bid bond rules: required face amount, capacity reserved by pursuits, release review flags.

Pure functions. Amounts are summed per currency and never converted. A capacity reservation is released
only when the surety confirms it; a lost or overdue bid raises a review flag and changes nothing else.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.core.currency_registry import minor_units

ZERO = Decimal(0)
STALE_CONFIRMATION_DAYS = 90
CLOSED_OUTCOMES = frozenset({"lost", "no_award", "cancelled"})


def quantize(amount: Decimal, currency: str) -> Decimal:
    """Round to the currency's own minor units (0 for JPY, 3 for KWD)."""
    return amount.quantize(Decimal(1).scaleb(-minor_units(currency)), rounding=ROUND_HALF_UP)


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


def counts_against_capacity(bond: BondFacts) -> bool:
    """Held until the surety confirms release, and not once the awarded guarantees carry it."""
    return bond.release_status != "released_confirmed" and not bond.reconciled


def reserved_value(bond: BondFacts) -> tuple[Decimal, str]:
    """``(amount, basis)``: the surety-confirmed reservation, else the face amount as an unconfirmed estimate."""
    if bond.reserved_amount is not None:
        return bond.reserved_amount, "confirmed"
    if bond.face_amount is not None:
        return bond.face_amount, "face_unconfirmed"
    return ZERO, "unknown"


def review_flags(bond: BondFacts, today: date) -> list[str]:
    """Why a person should look at this bond. Flags never release or reduce a reservation."""
    flags: list[str] = []
    held = bond.release_status != "released_confirmed"
    if held and bond.outcome in CLOSED_OUTCOMES:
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
    other_currency: list[str] = []
    single = program.get("single_job_limit")
    for bond in bonds:
        if bond.currency != currency:
            other_currency.append(bond.id)
            continue
        if single is not None and bond.face_amount is not None and bond.face_amount > single:
            over_single.append(bond.id)
        if not counts_against_capacity(bond):
            continue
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
        "confirmation_stale": stale,
        "capacity_confirmed_on": confirmed_on,
        "unconfirmed_reservations": unconfirmed,
        "bonds_over_single_job_limit": over_single,
        "bonds_in_other_currency": other_currency,
        "reservations": counted,
    }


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
    """Whether every awarded guarantee is already counted as used by the program (so the bond stops reserving)."""
    items = list(linked)
    if not items or not program_facility_id:
        return False
    return all(
        str(g.get("facility_id") or "") == program_facility_id and g.get("currency") == program_currency for g in items
    )
