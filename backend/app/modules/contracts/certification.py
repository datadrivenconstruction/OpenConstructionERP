# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""What a certificate rests on: the valuation behind a progress claim's amount.

A claim is certified for the amount it was submitted with, and that amount
raises an invoice. This module says whether the certified quantities on its
lines support it. Pure: the service loads the rows and writes the outcome.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.core.currency_registry import money_quantum
from app.modules.contracts.payment_plan import GROSS_FIXED_BASES

ZERO = Decimal("0")

#: The certified quantities recorded on the lines carry the amount.
BASIS_LINES = "lines"
#: The certifier takes the submitted quantity on every line nobody valued.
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


def _line_finding(line: Any, sov: Any, *, certified: Decimal, recorded: bool, quantum: Decimal) -> str | None:
    submitted = _dec(line.period_completed_qty)
    value = _dec(line.period_completed_value)
    if not recorded:
        # A line billed by value alone has no quantity to certify.
        return NOT_RECORDED if submitted and value else None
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

    A claim whose gross was agreed or taken from cost, and one with no lines,
    is an amount already: only a quantity recorded against it can object.
    """
    rows = list(lines)
    fixed = claim.gross_basis in GROSS_FIXED_BASES
    if fixed or not rows:
        basis = BASIS_AMOUNT
    quantum = money_quantum(claim.currency or "")
    findings: dict[str, list[Any]] = {}
    accepted: list[Any] = []
    for line in rows:
        recorded = line.certified_recorded
        certified = _dec(line.certified_qty)
        if basis == BASIS_SUBMITTED and not recorded and _dec(line.period_completed_qty):
            accepted.append(line)
            recorded, certified = True, _dec(line.period_completed_qty)
        code = _line_finding(
            line, sov_by_id.get(line.contract_line_id), certified=certified, recorded=recorded, quantum=quantum
        )
        if code is not None:
            findings.setdefault(code, []).append(line)
    if rows and not fixed:
        billed = sum((_dec(line.period_completed_value) for line in rows), ZERO)
        if abs(billed - _dec(claim.gross_amount)) > quantum:
            findings[GROSS_DIFFERS] = []
    if basis == BASIS_AMOUNT:
        findings = {code: named for code, named in findings.items() if code not in _SETTLED_BY_AMOUNT}
    return CertificationReview(basis=basis, findings=findings, accepted=accepted)


def open_choices(claim: Any, lines: Iterable[Any], sov_by_id: Mapping[Any, Any]) -> list[str]:
    """The explicit choices that would let the claim be certified as it stands."""
    rows = list(lines)
    return [
        basis
        for basis in (BASIS_SUBMITTED, BASIS_AMOUNT)
        if review_certification(claim, rows, sov_by_id, basis=basis).passed
    ]
