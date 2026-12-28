# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""What a certificate rests on: the valuation behind a progress claim's amount.

The certified amount raises an invoice. This module says whether the certified
quantities on a claim's lines support what was submitted, and what the claim
comes to where they were recorded lower. Pure: the service loads the rows and writes the outcome.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.core.currency_registry import money_quantum
from app.modules.contracts.payment_plan import GROSS_FIXED_BASES

ZERO = Decimal("0")

#: The certified quantities recorded on the lines carry the amount.
BASIS_LINES = "lines"
#: The certifier takes the submission on every line nobody valued: its quantity, or its value where it has none.
BASIS_SUBMITTED = "submitted_quantities"
#: The certifier certifies the amount itself, without quantities.
BASIS_AMOUNT = "amount"

NOT_RECORDED = "not_recorded"
QUANTITY_DIFFERS = "quantity_differs"
AMOUNT_DIFFERS = "amount_differs"
GROSS_DIFFERS = "gross_differs"

#: What certifying by amount settles. A recorded quantity other than the
#: submitted one is a decision against the billed amount, so nothing does.
_SETTLED_BY_AMOUNT = frozenset({NOT_RECORDED, AMOUNT_DIFFERS, GROSS_DIFFERS})

#: Half a unit in the last stored digit of a quantity.
_QTY_HALF_STEP = Decimal("0.00005")


@dataclass(frozen=True)
class CertificationReview:
    """The outcome for one basis: what stands in the way, and what accepting would write."""

    basis: str
    #: Finding code -> the claim lines it names (empty for a claim-level finding).
    findings: dict[str, list[Any]] = field(default_factory=dict)
    accepted: list[Any] = field(default_factory=list)
    #: Lines certified below what was submitted, each with its value at the contract rate.
    reduced: list[tuple[Any, Decimal]] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.findings


def _dec(value: Any) -> Decimal:
    return ZERO if value is None else Decimal(str(value))


def _rates(sov: Any) -> list[Decimal]:
    """The rates a schedule line can be priced at: its own, and its total over its quantity."""
    if sov is None:
        return []
    rates = [_dec(sov.unit_rate)]
    quantity = _dec(sov.quantity)
    if quantity:
        rates.append(_dec(sov.total_value) / quantity)
    return [rate for rate in rates if rate]


def _prices_to(quantity: Decimal, value: Decimal, rates: list[Decimal], quantum: Decimal) -> bool:
    return any(abs(quantity * rate - value) <= quantum + abs(rate) * _QTY_HALF_STEP for rate in rates)


def _submitted_quantity(line: Any, sov: Any) -> Decimal:
    """The quantity a line was billed for, read off its value when it states none."""
    stated = _dec(line.period_completed_qty)
    total = _dec(sov.total_value) if sov is not None else ZERO
    if stated or not total:
        return stated
    return (_dec(line.period_completed_value) * _dec(sov.quantity) / total).quantize(Decimal("0.0001"))


def _reduced_value(line: Any, sov: Any, *, certified: Decimal, quantum: Decimal) -> Decimal | None:
    """The value of a line certified below its submission, or None when it is not a reduction."""
    submitted, value = _submitted_quantity(line, sov), _dec(line.period_completed_value)
    if certified * submitted < 0 or abs(certified) >= abs(submitted):
        return None
    if not certified:
        return ZERO
    rates = _rates(sov)
    if not rates:
        return None
    rate = next((r for r in rates if _prices_to(submitted, value, [r], quantum)), None)
    if rate is None:
        # Billed at no contract rate: its own price per unit, but never more than the contract pays.
        share = value * certified / submitted
        reduced = min(share, certified * rates[0], key=abs)
    else:
        reduced = certified * rate
    reduced = reduced.quantize(quantum, rounding=ROUND_HALF_UP)
    return reduced if reduced * value >= 0 and abs(reduced) <= abs(value) else None


def _line_finding(line: Any, sov: Any, *, certified: Decimal, recorded: bool, quantum: Decimal) -> str | None:
    submitted = _dec(line.period_completed_qty)
    value = _dec(line.period_completed_value)
    if not recorded:
        return NOT_RECORDED if value else None
    rates = _rates(sov)
    if certified == submitted:
        if not submitted:
            # Certified at zero on a line that bills a value without a quantity.
            return AMOUNT_DIFFERS if value else None
        return None if not rates or _prices_to(certified, value, rates, quantum) else AMOUNT_DIFFERS
    if certified and _prices_to(certified, value, rates, quantum):
        return None
    return QUANTITY_DIFFERS


def review_certification(
    claim: Any,
    lines: Iterable[Any],
    sov_by_id: Mapping[Any, Any],
    *,
    basis: str = BASIS_LINES,
) -> CertificationReview:
    """Whether ``claim`` can be certified on ``basis``, and why not.

    A recorded quantity below the submitted one certifies the line for less,
    whatever the contract type: 0.6 of a lump sum is 60 % of its value. A claim whose gross was agreed or taken from cost, and one with no lines,
    is an amount already: only a quantity recorded against it can object.
    """
    rows = list(lines)
    fixed = claim.gross_basis in GROSS_FIXED_BASES
    if fixed or not rows:
        basis = BASIS_AMOUNT
    quantum = money_quantum(claim.currency or "")
    findings: dict[str, list[Any]] = {}
    accepted: list[Any] = []
    reduced: list[tuple[Any, Decimal]] = []
    for line in rows:
        recorded = line.certified_recorded
        certified = _dec(line.certified_qty)
        if basis == BASIS_SUBMITTED and not recorded and _dec(line.period_completed_qty):
            accepted.append(line)
            recorded, certified = True, _dec(line.period_completed_qty)
        sov = sov_by_id.get(line.contract_line_id)
        if basis == BASIS_SUBMITTED and not recorded:
            # Billed by value alone: accepting the submission accepts the value, and there is no quantity to write.
            continue
        code = _line_finding(line, sov, certified=certified, recorded=recorded, quantum=quantum)
        if code in (QUANTITY_DIFFERS, AMOUNT_DIFFERS) and basis != BASIS_AMOUNT:
            value = _reduced_value(line, sov, certified=certified, quantum=quantum)
            if value is not None:
                reduced.append((line, value))
                continue
        if code is not None:
            findings.setdefault(code, []).append(line)
    if rows and not fixed:
        billed = sum((_dec(line.period_completed_value) for line in rows), ZERO)
        if abs(billed - _dec(claim.gross_amount)) > quantum:
            findings[GROSS_DIFFERS] = []
    if basis == BASIS_AMOUNT:
        findings = {code: named for code, named in findings.items() if code not in _SETTLED_BY_AMOUNT}
    return CertificationReview(basis=basis, findings=findings, accepted=accepted, reduced=reduced)


def open_choices(claim: Any, lines: Iterable[Any], sov_by_id: Mapping[Any, Any]) -> list[str]:
    """The explicit choices that would let the claim be certified as it stands."""
    rows = list(lines)
    # Without a single submitted or certified quantity there are none to accept, only the amount.
    quantities = any(_dec(line.period_completed_qty) or line.certified_recorded for line in rows)
    return [
        basis
        for basis in ((BASIS_SUBMITTED, BASIS_AMOUNT) if quantities or not rows else (BASIS_AMOUNT,))
        if review_certification(claim, rows, sov_by_id, basis=basis).passed
    ]
