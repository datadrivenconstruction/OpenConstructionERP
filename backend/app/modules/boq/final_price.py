# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Charges that are a share of the final price they are themselves part of.

A bond premium quoted on the contract value, or a turnover levy, is taken on a
price that already contains it. With several such charges each one also raises
the base of the others, so they have to be solved together:

    T = B + f1(T) + f2(T) + ...

``B`` is the price before these charges, ``T`` the final price and each ``f``
is piecewise linear: a flat rate, or tiers each charged at their own rate, with
an optional deductible amount and minimum. ``T - f1(T) - f2(T) - ...`` is then
piecewise linear and, while the rates stay below 100 % together, increasing, so
exactly one ``T`` fits. It is found with exact fractions, no iteration and no
floating point.

Rounding comes after. Every charge is rounded half up to its own step on the
final price as printed, and rounding a charge moves that price, so the last
step repeats ``T = B + rounded charges`` from the exact solution until it holds.
The right-hand side never falls when ``T`` rises, so the walk goes one way
only and always ends on the same figure.

Pure functions, no database. ``frontend/src/features/boq/finalPrice.ts`` is the
mirror the editor uses between a keystroke and the server's answer; both are
checked against ``tests/fixtures/final_price_vectors.json``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any

#: ``BOQMarkup.apply_to`` value of a charge on the final price.
FINAL_PRICE = "final_price"
#: Markup types that have a rate and can therefore be solved for.
SOLVABLE_TYPES = ("percentage", "banded")
_RUNNING_TOTAL = ("cumulative", "subtotal")

#: Markup metadata keys. All optional.
ROUNDING_STEP_KEY = "rounding_step"
MINIMUM_KEY = "minimum_amount"
DEDUCTION_KEY = "base_deduction"
#: Where an applied rate card came from; written by the server only.
RATE_CARD_KEY = "rate_card"
#: Metadata that decides what a line costs, for copies that keep nothing else.
PRICING_KEYS = (
    "bands",
    ROUNDING_STEP_KEY,
    MINIMUM_KEY,
    DEDUCTION_KEY,
    "threshold_amount",
    "not_compounded",
    RATE_CARD_KEY,
)

CENT = Decimal("0.01")
_ZERO = Fraction(0)
_ONE = Fraction(1)
_MAX_ROUNDS = 10_000

Band = tuple[Decimal | None, Decimal]


class FinalPriceError(ValueError):
    """The charges cannot be solved.

    Attributes:
        code: ``rates_too_high``, ``negative_rate`` or ``not_settled``.
        percent: The combined rate in percent for ``rates_too_high``.
    """

    def __init__(self, code: str, percent: Decimal | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.percent = percent


@dataclass(frozen=True)
class Charge:
    """One charge on the final price.

    Attributes:
        bands: ``(ceiling or None, percent)`` ascending; a flat rate is one open band.
        deduction: Amount taken off the final price before the rate applies.
        minimum: Least the charge can be.
        threshold: The charge is zero while its base is at or below this value.
        step: Rounding step of this charge, or None for the currency's.
    """

    bands: tuple[Band, ...]
    deduction: Decimal = Decimal("0")
    minimum: Decimal = Decimal("0")
    threshold: Decimal | None = None
    step: Decimal | None = None


@dataclass(frozen=True)
class Solution:
    """The final price and what each charge comes to, in input order."""

    total: Decimal
    exact_total: Fraction
    amounts: tuple[Decimal, ...]
    bases: tuple[Decimal, ...]


# ── Reading a markup line ───────────────────────────────────────────────────


def _lower(line: Any, attr: str, default: str = "") -> str:
    return str(getattr(line, attr, None) or default).lower()


def is_final_price(line: Any) -> bool:
    """Whether an active markup line is charged on the final price."""
    return (
        bool(getattr(line, "is_active", True))
        and _lower(line, "apply_to") == FINAL_PRICE
        and _lower(line, "markup_type", "percentage") in SOLVABLE_TYPES
    )


def is_tax_on_top(line: Any) -> bool:
    """Whether a line is a tax on the running total, such as VAT.

    In a bill with charges on the final price such a tax is added on top of
    that price: it is not part of it, and its own base contains those charges.
    """
    return (
        bool(getattr(line, "is_active", True))
        and _lower(line, "category") == "tax"
        and _lower(line, "apply_to") in _RUNNING_TOTAL
    )


def settlement_order(lines: Sequence[Any]) -> list[Any]:
    """Lines inside the price first, then the charges on it, then the taxes on top."""

    def rank(line: Any) -> int:
        return 1 if is_final_price(line) else 2 if is_tax_on_top(line) else 0

    return sorted(lines, key=rank)


def positive_or_none(value: object) -> Decimal | None:
    """A finite amount above zero, or None for anything else."""
    if value is None or isinstance(value, bool) or str(value).strip() == "":
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() and number > 0 else None


def charge_of(line: Any, bands: Iterable[Band], threshold: Decimal | None = None) -> Charge:
    """The charge a final-price markup line stands for; ``bands`` is its parsed rate card."""
    meta = getattr(line, "metadata_", None)
    meta = meta if isinstance(meta, dict) else {}
    if _lower(line, "markup_type", "percentage") == "percentage":
        bands = [(None, Decimal(str(getattr(line, "percentage", None) or "0")))]
    return Charge(
        bands=tuple(bands),
        deduction=positive_or_none(meta.get(DEDUCTION_KEY)) or Decimal("0"),
        minimum=positive_or_none(meta.get(MINIMUM_KEY)) or Decimal("0"),
        threshold=threshold,
        step=positive_or_none(meta.get(ROUNDING_STEP_KEY)),
    )


# ── Arithmetic ──────────────────────────────────────────────────────────────


def round_to_step(value: Fraction, step: Decimal) -> Decimal:
    """``value`` to the nearest multiple of ``step``, halves away from zero."""
    units = abs(value) / Fraction(step)
    whole = (2 * units.numerator + units.denominator) // (2 * units.denominator)
    return Decimal(whole if value >= 0 else -whole) * step


def tariff(charge: Charge, base: Fraction) -> Fraction:
    """Each tier of ``base`` at its own rate, before minimum and rounding."""
    total = lower = _ZERO
    for ceiling, percent in charge.bands:
        top = base if ceiling is None else min(base, Fraction(ceiling))
        if top <= lower:
            continue
        total += (top - lower) * Fraction(percent) / 100
        lower = top
        if lower >= base:
            break
    return total


def _base(charge: Charge, price: Fraction) -> Fraction:
    return max(_ZERO, price - Fraction(charge.deduction))


def _value(charge: Charge, price: Fraction) -> Fraction:
    return max(Fraction(charge.minimum), tariff(charge, _base(charge, price)))


def _corners(charge: Charge) -> set[Fraction]:
    """Final prices at which the slope of this charge can change."""
    offset = Fraction(charge.deduction)
    corners = {offset}
    minimum = Fraction(charge.minimum)
    paid = lower = _ZERO
    for ceiling, percent in charge.bands:
        rate = Fraction(percent) / 100
        top = None if ceiling is None else Fraction(ceiling)
        if top is not None and top <= lower:
            continue
        gain = None if top is None else (top - lower) * rate
        if rate > 0 and paid < minimum and (gain is None or paid + gain >= minimum):
            corners.add(offset + lower + (minimum - paid) / rate)
        if top is None or gain is None:
            break
        corners.add(offset + top)
        paid, lower = paid + gain, top
    return {corner for corner in corners if corner > 0}


def _solve_exact(before: Fraction, charges: Sequence[Charge]) -> Fraction:
    """The one price with ``price - charges(price) == before``."""

    def left(price: Fraction) -> Fraction:
        return price - sum((_value(charge, price) for charge in charges), _ZERO)

    corners = sorted({_ZERO}.union(*(_corners(charge) for charge in charges)))
    ends = [*corners[1:], corners[-1] + 1]
    pieces = []
    for start, end in zip(corners, ends, strict=True):
        at = left(start)
        pieces.append((start, at, (left(end) - at) / (end - start)))
    flattest = min(slope for _start, _at, slope in pieces)
    if flattest <= 0:
        percent = (_ONE - flattest) * 100
        raise FinalPriceError("rates_too_high", round_to_step(percent, CENT))
    start, at, slope = next(piece for piece in reversed(pieces) if piece[1] <= before)
    return start + (before - at) / slope


def check_solvable(charges: Sequence[Charge]) -> None:
    """Refuse a set of charges for which a final price need not exist.

    Raises:
        FinalPriceError: If a rate is negative, or if the rates that can apply
            at the same price reach 100 % together.
    """
    if any(percent < 0 or not percent.is_finite() for charge in charges for _ceiling, percent in charge.bands):
        raise FinalPriceError("negative_rate")
    if charges:
        _solve_exact(_ZERO, charges)


def solve(before: Decimal, charges: Sequence[Charge], money_step: Decimal = CENT) -> Solution:
    """Find the final price and what each charge comes to.

    Args:
        before: The price before these charges, exactly.
        charges: The charges to settle together.
        money_step: Smallest unit of the currency. The final price a charge is
            taken on is read to this step, so a person can check each charge
            against the printed figure.

    Returns:
        The solution, with ``total`` equal to ``before`` plus the amounts.

    Raises:
        FinalPriceError: If no final price exists.
    """
    check_solvable(charges)
    start = Fraction(before)
    if start <= 0 or not charges:
        # Nothing is sold, so nothing is charged, a minimum included.
        nothing = tuple(Decimal("0") * (charge.step or money_step) for charge in charges)
        return Solution(before, start, nothing, tuple(before for _ in charges))

    # A charge due only above a value is switched on once the price without it
    # exceeds that value. Switching one on only raises the price, so this ends.
    live = [charge.threshold is None for charge in charges]
    while True:
        exact = _solve_exact(start, [c for c, on in zip(charges, live, strict=True) if on])
        due = [on or _base(c, exact) > Fraction(c.threshold or 0) for c, on in zip(charges, live, strict=True)]
        if due == live:
            break
        live = due

    def rounded(price: Fraction) -> tuple[Decimal, ...]:
        printed = Fraction(round_to_step(price, money_step))
        return tuple(
            round_to_step(_value(c, printed) if on else _ZERO, c.step or money_step)
            for c, on in zip(charges, live, strict=True)
        )

    price = exact
    for _ in range(_MAX_ROUNDS):
        amounts = rounded(price)
        following = start + sum((Fraction(a) for a in amounts), _ZERO)
        if following == price:
            break
        price = following
    else:
        raise FinalPriceError("not_settled")
    total = before + sum(amounts, Decimal("0"))
    printed_total = round_to_step(price, money_step)
    bases = tuple(max(Decimal("0"), printed_total - c.deduction) for c in charges)
    return Solution(total, exact, amounts, bases)


def tariff_amount(charge: Charge, base: Decimal) -> Decimal:
    """Minimum and rounding of a rate card on a base that is already known."""
    if base <= 0:
        return Decimal("0")
    value = max(Fraction(charge.minimum), tariff(charge, Fraction(base)))
    if charge.step is not None:
        return round_to_step(value, charge.step)
    return Decimal(value.numerator) / Decimal(value.denominator)


def premium_change(
    charge: Charge, original: Decimal, revised: Decimal, money_step: Decimal = CENT
) -> tuple[Fraction, Fraction, Decimal]:
    """What a changed base adds to a charge: exact amount before, exact amount after, rounded difference.

    The rounding of the charge applies once, to the difference. Rounding both amounts
    first can move the result by a whole step.
    """

    def exact(base: Decimal) -> Fraction:
        return max(Fraction(charge.minimum), tariff(charge, Fraction(base))) if base > 0 else _ZERO

    before, after = exact(original), exact(revised)
    return before, after, round_to_step(after - before, charge.step or money_step)


def percent_text(percent: Decimal | None) -> str:
    """The combined rate of a refusal for a sentence, without trailing zeros."""
    return format((percent or Decimal("100")).normalize(), "f")


def pricing_metadata(metadata: object) -> dict[str, Any]:
    """The part of a line's metadata that decides what it costs."""
    if not isinstance(metadata, dict):
        return {}
    return {key: metadata[key] for key in PRICING_KEYS if metadata.get(key) not in (None, "")}
