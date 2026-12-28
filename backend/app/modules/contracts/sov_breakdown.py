# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Payment breakdown arithmetic: BOQ positions shared out over payment lines. Pure, no session.

A payment line can cover several BOQ positions, and one position can be split
over several payment lines. Two sums have to hold:

* the shares of a position add up to the whole position, to the last cent;
* a payment line is complete at the value-weighted percent of its positions.

Worked example. Position 01 is worth 100.00 and is split 33.33 / 33.33 / 33.34
percent over lines A, B and C: 33.33, 33.33 and 33.34, together 100.00.
Line A also takes all of position 02, worth 300.00. With 01 at 50 % and 02 at
20 %, line A stands at (33.33 x 50 + 300 x 20) / 333.33 = 22.9997 %, which is
applied to the line's own contract value. That value never changes here: the
mapped amounts are weights, the contract sum stays what was agreed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any

ZERO = Decimal("0")
HUNDRED = Decimal("100")
Q4 = Decimal("0.0001")
Q6 = Decimal("0.000001")

BASIS_PERCENT = "percent"
BASIS_AMOUNT = "amount"
#: The share takes whatever the position's other shares leave.
BASIS_REST = "rest"

NOT_FULL = "not_full"
OVER = "over"
TWO_RESTS = "two_rests"
BAD_SHARE = "bad_share"


@dataclass(frozen=True)
class Share:
    """One share as a person stated it. ``value`` is unused for the rest."""

    basis: str
    value: Decimal = ZERO


@dataclass
class PositionSplit:
    """A position's shares worked out, or why they do not add up."""

    amounts: list[Decimal] = field(default_factory=list)
    percents: list[Decimal] = field(default_factory=list)
    problem: str = ""
    #: What the stated shares add up to, as a percent of the position.
    stated_percent: Decimal = ZERO


def allocate_exact(total: Decimal, weights: Sequence[Decimal], quantum: Decimal) -> list[Decimal]:
    """Split ``total`` in proportion to ``weights`` so the parts add up to it exactly.

    Each part is rounded down to ``quantum``; the steps left over go to the
    parts that lost most by it, the first one on a tie. A total finer than the
    quantum leaves its tail on the heaviest part.

    Raises:
        ValueError: a weight is negative or all of them are zero.
    """
    whole = sum(weights, ZERO)
    if whole <= ZERO or any(w < ZERO for w in weights):
        raise ValueError("weights must be non-negative and not all zero")
    sign = -1 if total < ZERO else 1
    size = abs(total)
    exact = [size * w / whole for w in weights]
    parts = [(x / quantum).to_integral_value(rounding=ROUND_DOWN) * quantum for x in exact]
    left = size - sum(parts, ZERO)
    steps = int(left / quantum)
    order = sorted(range(len(parts)), key=lambda i: (parts[i] - exact[i], i))
    for i in order[:steps]:
        parts[i] += quantum
    tail = size - sum(parts, ZERO)
    if tail:
        parts[max(range(len(parts)), key=lambda i: (weights[i], -i))] += tail
    return [p * sign for p in parts]


def split_position(value: Decimal, shares: Sequence[Share], quantum: Decimal) -> PositionSplit:
    """Work out a position's shares; they must take the whole position, no more and no less.

    Percents and amounts may be mixed, and at most one share may be the rest.
    A stated amount is kept as typed; the percent shares and the rest divide
    what is left, rounding remainder included. A position without a value can
    be split by percent only.
    """
    if sum(1 for s in shares if s.basis == BASIS_REST) > 1:
        return PositionSplit(problem=TWO_RESTS)
    size = abs(value)
    sign = -1 if value < ZERO else 1
    stated: list[Decimal | None] = []  # each share's size in money, or in percent when there is no value
    for s in shares:
        if s.basis == BASIS_REST:
            stated.append(None)
            continue
        amount = s.value * sign if s.basis == BASIS_AMOUNT else s.value
        if amount <= ZERO or (s.basis == BASIS_AMOUNT and not size):
            return PositionSplit(problem=BAD_SHARE)
        stated.append(amount if s.basis == BASIS_AMOUNT or not size else size * amount / HUNDRED)
    whole = size or HUNDRED
    taken = sum((x for x in stated if x is not None), ZERO)
    percent = (taken * HUNDRED / whole).quantize(Q4)
    if taken > whole or (None in stated and taken == whole):
        return PositionSplit(problem=OVER, stated_percent=percent)
    sizes = [whole - taken if x is None else x for x in stated]
    if sum(sizes, ZERO) != whole:
        return PositionSplit(problem=NOT_FULL, stated_percent=percent)
    if not size:
        return PositionSplit([ZERO] * len(sizes), [x.quantize(Q6) for x in sizes], stated_percent=HUNDRED)
    open_ones = [i for i, s in enumerate(shares) if s.basis != BASIS_AMOUNT]
    amounts = [x if shares[i].basis == BASIS_AMOUNT else ZERO for i, x in enumerate(sizes)]
    if open_ones:
        parts = allocate_exact(size - sum(amounts, ZERO), [sizes[i] for i in open_ones], quantum)
        for i, part in zip(open_ones, parts, strict=True):
            amounts[i] = part
    percents = [
        s.value.quantize(Q6) if s.basis == BASIS_PERCENT else (amounts[i] * HUNDRED / size).quantize(Q6)
        for i, s in enumerate(shares)
    ]
    return PositionSplit([a * sign for a in amounts], percents, stated_percent=HUNDRED)


def weighted_percent(sources: Iterable[tuple[Decimal, Decimal | None]]) -> Decimal | None:
    """Percent complete of a line from ``(weight, percent)`` of its positions.

    A position nobody has measured yet counts as nothing done. ``None`` when
    no position has a reading, or when several positions carry no value to
    weigh them by.

    A credit weighs by its size, as in the spend plan. With signed weights
    +100 at 50 % and -90 at 0 % would read 500 %; by size the result always
    lies between the lowest and the highest reading, so it cannot over-bill.
    """
    rows = list(sources)
    if not any(pct is not None for _w, pct in rows):
        return None
    if len(rows) == 1:
        return (rows[0][1] or ZERO).quantize(Q4)
    whole = sum((abs(w) for w, _p in rows), ZERO)
    if not whole:
        return None
    return (sum((abs(w) * (pct or ZERO) for w, pct in rows), ZERO) / whole).quantize(Q4)


# ── Table import ───────────────────────────────────────────────────────────

#: The columns of an exported breakdown, which is also the import template.
TABLE_COLUMNS = ("line_code", "line_description", "line_value", "boq_position", "share_percent", "share_amount")

_THOUSANDS = re.compile(r"^-?\d{1,3}(,\d{3})+$")
#: One dot and three digits: 12.500 is twelve and a half or twelve thousand five hundred.
_DOT_THOUSANDS = re.compile(r"^-?[1-9]\d{0,2}\.\d{3}$")


class UnclearNumberError(ValueError):
    """A number that reads two ways, such as ``1,234`` or ``12.500``."""


def read_number(raw: Any) -> Decimal | None:
    """A cell as a Decimal, ``None`` when empty. A typed number is taken as it is.

    Raises:
        UnclearNumberError: the text is no number, or reads two ways.
    """
    if raw is None or isinstance(raw, bool):
        return None
    text = re.sub(r"[\s\u00a0\u202f'%]", "", str(raw))
    if not text:
        return None
    if isinstance(raw, int | float | Decimal):
        pass
    elif "," in text and "." in text:
        thousands, decimal = (",", ".") if text.rfind(".") > text.rfind(",") else (".", ",")
        text = text.replace(thousands, "").replace(decimal, ".")
    elif _THOUSANDS.match(text) or _DOT_THOUSANDS.match(text):
        raise UnclearNumberError(text)
    elif text.count(".") > 1:
        text = text.replace(".", "")
    else:
        text = text.replace(",", ".")
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise UnclearNumberError(text) from None
    if not value.is_finite():
        raise UnclearNumberError(text)
    return value


@dataclass
class TableRow:
    """One readable row of an imported breakdown."""

    row: int
    line_code: str
    line_description: str = ""
    line_value: Decimal | None = None
    boq_position: str = ""
    share: Share = field(default_factory=lambda: Share(BASIS_REST))


def _cell_text(raw: Any) -> str:
    if isinstance(raw, float) and raw.is_integer():
        return str(int(raw))
    return "" if raw is None else str(raw).strip()


def read_table(rows: Sequence[Sequence[Any]]) -> tuple[list[TableRow], list[dict[str, Any]]]:
    """Read an imported breakdown. Returns the rows and what could not be read, by file row."""
    header: dict[str, int] = {}
    start = 0
    for number, raw in enumerate(rows[:20]):
        names = {re.sub(r"[\s-]+", "_", _cell_text(c).lower()): i for i, c in enumerate(raw)}
        if "line_code" in names:
            header = {name: names[name] for name in TABLE_COLUMNS if name in names}
            start = number + 1
            break
    if not header:
        return [], [{"row": 1, "key": "no_header", "params": {"columns": ", ".join(TABLE_COLUMNS)}}]
    out: list[TableRow] = []
    problems: list[dict[str, Any]] = []
    for number, raw in enumerate(rows[start:], start=start + 1):

        def cell(name: str, raw: Sequence[Any] = raw) -> Any:
            at = header.get(name)
            return raw[at] if at is not None and at < len(raw) else None

        if not any(_cell_text(c) for c in raw):
            continue
        code = _cell_text(cell("line_code"))
        if not code:
            problems.append({"row": number, "key": "no_line_code", "params": {}})
            continue
        try:
            value = read_number(cell("line_value"))
            percent = read_number(cell("share_percent"))
            amount = read_number(cell("share_amount"))
        except UnclearNumberError as exc:
            problems.append({"row": number, "key": "number_unclear", "params": {"value": str(exc)}})
            continue
        if percent is not None and amount is not None:
            problems.append({"row": number, "key": "two_shares", "params": {}})
            continue
        share = Share(BASIS_REST)
        if percent is not None:
            share = Share(BASIS_PERCENT, percent)
        elif amount is not None:
            share = Share(BASIS_AMOUNT, amount)
        out.append(
            TableRow(
                row=number,
                line_code=code,
                line_description=_cell_text(cell("line_description")),
                line_value=value,
                boq_position=_cell_text(cell("boq_position")),
                share=share,
            )
        )
    return out, problems


__all__ = [
    "BASIS_AMOUNT",
    "BASIS_PERCENT",
    "BASIS_REST",
    "TABLE_COLUMNS",
    "PositionSplit",
    "Share",
    "TableRow",
    "UnclearNumberError",
    "allocate_exact",
    "read_number",
    "read_table",
    "split_position",
    "weighted_percent",
]
