# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""How the budget of a bill is divided over the RFQs and tender packages raised from it.

Pure arithmetic over the bill and the ledger of the request workspace; there is
no register of its own. For every line

    line value = sum over requests of what they take - taken more than once + still open

so the contracts, the overlap and the open rest always add up to the direct cost.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, Decimal
from typing import Any

from app.modules.rfq_bidding.boq_resources import FALLBACK_UNIT, resource_key
from app.modules.rfq_bidding.request_workspace import Bill, BillNode, Ledger, RequestRef, _parts_of
from app.modules.tendering.package_contents import line_components, position_metadata

_ZERO = Decimal("0")
_ONE = Decimal("1")
#: Division noise relative to a line; not a business tolerance.
_NOISE = Decimal("1e-9")

_GOODS = frozenset({"material", "equipment"})
_SERVICES = frozenset({"labor", "machinery", "subcontractor"})


@dataclass
class Contract:
    """What one request takes of the budget."""

    request: RequestRef
    amount: Decimal = _ZERO
    #: The part of ``amount`` another request takes as well.
    shared: Decimal = _ZERO
    lines: set[str] = field(default_factory=set)
    kinds: set[str] = field(default_factory=set)
    unclassified: bool = False

    @property
    def nature(self) -> str | None:
        """``purchase``, ``service`` or ``mixed`` by the resources it covers; None when the bill does not say."""
        goods, services = bool(self.kinds & _GOODS), bool(self.kinds & _SERVICES)
        if goods and services:
            return "mixed"
        if self.unclassified or not (goods or services):
            return None
        return "purchase" if goods else "service"


@dataclass
class LineShare:
    """A bill line, or one resource of it, that is open or taken more than once."""

    position_id: str
    ordinal: str
    name: str
    amount: Decimal
    requests: list[RequestRef]


@dataclass
class BudgetSplit:
    """The budget of a bill by contract, in the currency of the project."""

    contracts: list[Contract]
    direct_cost: Decimal
    overlap: Decimal
    unassigned: Decimal
    #: Deductions and rows nobody can be asked to price.
    not_requestable: Decimal
    overlaps: list[LineShare]
    open_lines: list[LineShare]


def _weights(position: Any, line: BillNode, factor: Any) -> dict[str, Decimal] | None:
    """Component costs in the project currency, or None when the line prices in one currency only."""
    rows = line_components(position, None)
    if not any(row.currency for row in rows):
        return None
    out = dict.fromkeys(line.components, _ZERO)
    for row in rows:
        key = resource_key(row.kind, row.code, row.name, row.unit or FALLBACK_UNIT)
        rate = factor(row.currency)
        if key in out and rate is not None:
            out[key] += max(row.cost, _ZERO) * rate
    return out


def split_budget(
    bill: Bill, ledger: Ledger, positions: Iterable[Any], values: Mapping[str, Decimal], factor: Any
) -> BudgetSplit:
    """Divide the values of the bill rows over the requests.

    Args:
        bill: the bill as the workspace reads it.
        ledger: every request of it.
        positions: the rows of the bill, for the currency of their resources.
        values: value of every priced row in the project currency, by id.
        factor: currency code -> multiplier into the project currency, or None without a rate.
    """
    contracts: dict[RequestRef, Contract] = {}
    out = BudgetSplit([], sum(values.values(), _ZERO), _ZERO, _ZERO, _ZERO, [], [])
    by_id = {str(p.id): p for p in positions}
    for pid, value in values.items():
        line = bill.lines.get(pid)
        if line is None or not line.requestable:
            out.not_requestable += value
            continue
        weights = _weights(by_id[pid], line, factor) if line.components else None
        parts = []
        for component, full, _, _, weight in _parts_of(line, ledger):
            parts.append((component, full, weights[component.key] if weights and component else weight))
        whole_weight = sum((weight for *_, weight in parts), _ZERO)
        if whole_weight == 0:
            parts = [(component, full, _ONE) for component, full, _ in parts]
            whole_weight = Decimal(len(parts))
        whole = ledger.whole.get(pid)
        for component, full, weight in parts:
            taken: dict[RequestRef, Decimal] = {}
            norm = component.norm if component else _ONE
            for request, quantity in (whole.amounts if whole else {}).items():
                taken[request] = taken.get(request, _ZERO) + norm * quantity
            own = ledger.parts.get((pid, component.key)) if component else None
            for request, quantity in (own.amounts if own else {}).items():
                taken[request] = taken.get(request, _ZERO) + quantity
            # Asking for more than the bill holds does not make the budget larger.
            shares = {r: min(q / full, _ONE) if full > 0 else _ONE for r, q in taken.items()}
            asked = sum(shares.values(), _ZERO)
            amount = value * weight / whole_weight
            covered = _ONE if _ONE - asked <= _NOISE else asked
            over = max(asked - _ONE, _ZERO)
            for request, share in shares.items():
                contract = contracts.setdefault(request, Contract(request))
                contract.amount += amount * share
                contract.shared += amount * min(share, over)
                contract.lines.add(pid)
                if component is None or component.category not in _GOODS | _SERVICES:
                    contract.unclassified = True
                else:
                    contract.kinds.add(component.category)
            name = component.name if component else line.description
            if over > _NOISE:
                out.overlap += amount * over
                out.overlaps.append(LineShare(pid, line.ordinal, name, amount * over, list(shares)))
            if covered < _ONE:
                out.unassigned += amount * (_ONE - covered)
                out.open_lines.append(LineShare(pid, line.ordinal, name, amount * (_ONE - covered), list(shares)))
    out.contracts = list(contracts.values())
    return out


def round_to_total(terms: list[Decimal], total: Decimal, step: Decimal) -> list[Decimal]:
    """Round every term to ``step`` so that they still add up to ``total``.

    The steps lost by rounding down go to the terms with the largest remainder.
    A term of zero stays zero.
    """
    floors = [(term / step).to_integral_value(ROUND_FLOOR) for term in terms]
    missing = int((total / step).to_integral_value() - sum(floors, _ZERO))
    order = sorted((i for i, t in enumerate(terms) if t != 0), key=lambda i: floors[i] - terms[i] / step)
    for i in order[: max(missing, 0)]:
        floors[i] += 1
    return [f * step for f in floors]


def unconverted_amounts(positions: Iterable[Any], base: str, factor: Any) -> dict[str, tuple[Decimal, int]]:
    """Money of the bill in a currency the project has no rate for: code -> (amount, lines).

    The bill leaves it out of its totals, so it is listed by itself and never added.
    """
    from app.modules.boq.gaeb_common import is_excluded_from_total
    from app.modules.boq.service import _is_section, _position_currency, _to_decimal

    out: dict[str, tuple[Decimal, int]] = {}
    for position in positions:
        if _is_section(position) or is_excluded_from_total(position):
            continue
        rows = position_metadata(position).get("resources")
        foreign: dict[str, Decimal] = {}
        priced = [r for r in rows if isinstance(r, Mapping)] if isinstance(rows, list) else []
        if any(str(r.get("currency") or "").strip().upper() not in ("", base) for r in priced):
            quantity = _to_decimal(position.quantity)
            for row in priced:
                code = str(row.get("currency") or "").strip().upper()
                if factor(code) is None:
                    cost = _to_decimal(row.get("quantity")) * _to_decimal(row.get("unit_rate"))
                    foreign[code] = foreign.get(code, _ZERO) + cost * quantity
        else:
            code = _position_currency(position)
            if factor(code) is None:
                foreign[code] = _to_decimal(position.total)
        for code, amount in foreign.items():
            total, lines = out.get(code, (_ZERO, 0))
            out[code] = (total + amount, lines + 1)
    return out
