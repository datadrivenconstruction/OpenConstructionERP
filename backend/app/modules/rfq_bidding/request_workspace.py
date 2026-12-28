# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""What of a bill is out for prices, what is still open, and what is asked for twice.

Pure arithmetic for the request workspace; no session, no ORM writes.

A request (an RFQ or a tender package) asks either for a whole bill line or for
one resource of it. Both are quantities, so they add up:

    requested of a resource = asked for by itself + norm x quantity of the whole line asked for

A line is covered by the cost-weighted share of its resources that is requested
(never more than once), and the bill by the sum of those shares of its totals.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from app.modules.rfq_bidding.boq_resources import FALLBACK_UNIT, resource_key
from app.modules.tendering.package_contents import base_line, line_components

_ZERO = Decimal("0")
_ONE = Decimal("1")
_CENT = Decimal("0.01")
#: Line quantities are stored with four decimals.
LINE_QUANTUM = Decimal("0.0001")
#: Division noise of a scaled portion, relative to the bill quantity; not a business tolerance.
_NOISE = Decimal("1e-9")
_DESCRIPTION_CHARS = 300


@dataclass(frozen=True)
class RequestRef:
    """The RFQ or tender package that asks for something."""

    kind: str
    id: str
    title: str
    status: str


@dataclass
class Component:
    """One resource of a bill line, summed when the line names it more than once."""

    key: str
    name: str
    code: str | None
    category: str
    unit: str
    norm: Decimal
    cost: Decimal
    quantity: Decimal = _ZERO


@dataclass
class BillNode:
    """A row of the bill: a heading, or a line somebody can price."""

    id: str
    parent_id: str | None
    ordinal: str
    description: str
    unit: str
    quantity: Decimal
    total: Decimal
    is_line: bool
    #: False for a deduction: nobody can be asked to price a negative quantity.
    requestable: bool = False
    components: dict[str, Component] = field(default_factory=dict)
    cost_line_id: Any = None


@dataclass
class Bill:
    """The rows of a bill in bill order, and its lines by id."""

    nodes: list[BillNode]
    lines: dict[str, BillNode]


def _components(position: Any, quantity: Decimal) -> dict[str, Component]:
    out: dict[str, Component] = {}
    for row in line_components(position, None):
        if row.quantity < 0:
            continue
        unit = row.unit or FALLBACK_UNIT
        key = resource_key(row.kind, row.code, row.name, unit)
        component = out.get(key)
        if component is None:
            component = out[key] = Component(key, row.name, row.code, row.kind, unit, _ZERO, _ZERO)
        component.norm += row.quantity
        component.cost += max(row.cost, _ZERO)
    for component in out.values():
        component.quantity = component.norm * quantity
    return out


def build_bill(positions: Iterable[Any]) -> Bill:
    """Turn the rows of a BOQ, in bill order, into headings and requestable lines.

    Placeholder rows without text and quantity are left out. A line that a flat
    import left without a parent hangs under the heading above it, unless that
    heading has rows of its own.
    """
    from app.modules.boq.gaeb_common import is_excluded_from_total
    from app.modules.boq.service import _to_decimal, is_empty_position
    from app.modules.tendering.service import is_heading_row

    rows = list(positions)
    known = {str(p.id) for p in rows}
    parents = {str(p.parent_id) for p in rows if p.parent_id is not None}
    nodes: list[BillNode] = []
    lines: dict[str, BillNode] = {}
    flat_heading: str | None = None
    for p in rows:
        pid = str(p.id)
        parent = str(p.parent_id) if p.parent_id is not None and str(p.parent_id) in known else None
        is_line = pid not in parents and not is_heading_row(p)
        if is_line and is_empty_position(p):
            continue
        if parent is None:
            if is_line:
                parent = flat_heading
            else:
                flat_heading = None if pid in parents else pid
        quantity = _to_decimal(p.quantity)
        node = BillNode(
            id=pid,
            parent_id=parent,
            ordinal=p.ordinal or "",
            description=(p.description or "").strip()[:_DESCRIPTION_CHARS],
            unit=(p.unit or "").strip() if is_line else "",
            quantity=quantity if is_line else _ZERO,
            total=base_line(p)[1] if is_line and not is_excluded_from_total(p) else _ZERO,
            is_line=is_line,
        )
        if is_line:
            node.unit = node.unit or FALLBACK_UNIT
            node.requestable = quantity >= 0
            node.components = _components(p, quantity) if node.requestable else {}
            node.cost_line_id = getattr(p, "cost_line_id", None)
            lines[pid] = node
        nodes.append(node)
    return Bill(nodes, lines)


@dataclass
class _Asked:
    quantity: Decimal = _ZERO
    by: list[RequestRef] = field(default_factory=list)
    amounts: dict[RequestRef, Decimal] = field(default_factory=dict)


class Ledger:
    """Every quantity asked for, per bill line and per resource of a line."""

    def __init__(self) -> None:
        self.whole: dict[str, _Asked] = {}
        self.parts: dict[tuple[str, str], _Asked] = {}

    def add(self, request: RequestRef, position_id: str, key: str | None, quantity: Decimal) -> None:
        """Record that ``request`` asks for ``quantity`` of a line (``key`` None) or of one resource of it."""
        if key is None:
            asked = self.whole.setdefault(position_id, _Asked())
        else:
            asked = self.parts.setdefault((position_id, key), _Asked())
        asked.quantity += quantity
        asked.by.append(request)
        asked.amounts[request] = asked.amounts.get(request, _ZERO) + quantity


def scale_portions(portions: Mapping[str, Decimal], line_quantity: Decimal | None) -> dict[str, Decimal]:
    """Spread the quantity of a request line over the bill lines it comes from.

    A buyer may round or cut the quantity of a line; each bill line then carries
    its share of the new figure.
    """
    total = sum(portions.values(), _ZERO)
    if line_quantity is None or total.quantize(LINE_QUANTUM) == line_quantity.quantize(LINE_QUANTUM):
        return dict(portions)
    if total == 0:
        return {pid: line_quantity / len(portions) for pid in portions}
    return {pid: quantity * line_quantity / total for pid, quantity in portions.items()}


@dataclass
class Excess:
    """A quantity asked for more often than the bill holds it."""

    position_id: str
    ordinal: str
    name: str
    resource_key: str | None
    unit: str
    bill_quantity: Decimal
    requested_quantity: Decimal
    requests: list[RequestRef]


def _parts_of(
    line: BillNode, ledger: Ledger
) -> list[tuple[Component | None, Decimal, Decimal, list[RequestRef], Decimal]]:
    """``(resource, bill quantity, requested, requests, cost weight)`` per priced part of a line."""
    whole = ledger.whole.get(line.id)
    whole_qty = whole.quantity if whole else _ZERO
    whole_by = whole.by if whole else []
    if not line.components:
        return [(None, line.quantity, whole_qty, whole_by, _ONE)]
    costed = any(c.cost > 0 for c in line.components.values())
    out = []
    for component in line.components.values():
        own = ledger.parts.get((line.id, component.key))
        out.append(
            (
                component,
                component.quantity,
                component.norm * whole_qty + (own.quantity if own else _ZERO),
                [*whole_by, *(own.by if own else [])],
                component.cost if costed else _ONE,
            )
        )
    return out


def _share(full: Decimal, requested: Decimal, by: list[RequestRef]) -> Decimal:
    """The requested part of a quantity, 0 to 1; a line without a quantity is requested once somebody asks."""
    if full <= 0:
        return _ONE if by else _ZERO
    share = min(requested / full, _ONE)
    return _ONE if _ONE - share <= _NOISE else share


def line_share(line: BillNode, ledger: Ledger) -> Decimal:
    """The cost-weighted share of one line that is requested, 0 to 1."""
    parts = _parts_of(line, ledger)
    shares = [(_share(full, requested, by), weight) for _, full, requested, by, weight in parts]
    # Full only when every part is, a resource without a cost included.
    if all(share == _ONE for share, _ in shares):
        return _ONE
    weight = sum((w for _, w in shares), _ZERO)
    # A resource without a cost may be the open one: the line is then not finished.
    return min(sum((share * w for share, w in shares), _ZERO) / weight, _ONE - _NOISE)


def excesses(bill: Bill, ledger: Ledger, only: set[str] | None = None) -> list[Excess]:
    """The quantities requested beyond what the bill holds, in bill order."""
    out: list[Excess] = []
    for line in bill.lines.values():
        if only is not None and line.id not in only:
            continue
        for component, full, requested, by, _ in _parts_of(line, ledger):
            over = requested > full * (_ONE + _NOISE) if full > 0 else len(by) > 1 or requested > 0
            if by and over:
                out.append(
                    Excess(
                        position_id=line.id,
                        ordinal=line.ordinal,
                        name=component.name if component else line.description,
                        resource_key=component.key if component else None,
                        unit=component.unit if component else line.unit,
                        bill_quantity=full,
                        requested_quantity=requested,
                        requests=list(dict.fromkeys(by)),
                    )
                )
    return out


@dataclass
class Coverage:
    """How much of a bill is out for prices."""

    lines_total: int
    lines_full: int
    lines_partial: int
    lines_open: int
    lines_not_counted: int
    value_total: Decimal
    value_requested: Decimal
    value_not_counted: Decimal
    percent: Decimal
    #: ``value``, or ``lines`` when no line of the bill has a price yet.
    basis: str


def coverage(bill: Bill, ledger: Ledger) -> Coverage:
    """Sum the requested share of every line into one figure of the bill."""
    full = partial = opened = skipped = 0
    total = requested = left_out = share_sum = _ZERO
    for line in bill.lines.values():
        if not line.requestable:
            skipped += 1
            left_out += line.total
            continue
        share = line_share(line, ledger)
        full += share == _ONE
        has_request = share > 0 or line.id in ledger.whole or any((line.id, k) in ledger.parts for k in line.components)
        partial += share < _ONE and has_request
        opened += share < _ONE and not has_request
        share_sum += share
        total += line.total
        requested += line.total * share
    count = full + partial + opened
    if total > 0:
        percent, basis = requested / total * 100, "value"
    else:
        percent, basis = (share_sum / count * 100 if count else _ZERO), "lines"
    return Coverage(
        lines_total=count,
        lines_full=full,
        lines_partial=partial,
        lines_open=opened,
        lines_not_counted=skipped,
        value_total=total.quantize(_CENT),
        value_requested=requested.quantize(_CENT),
        value_not_counted=left_out.quantize(_CENT),
        percent=percent.quantize(Decimal("0.1")),
        basis=basis,
    )
