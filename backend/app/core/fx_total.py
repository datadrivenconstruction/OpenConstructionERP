# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bring amounts to one currency with the project's rates before adding them.

An amount whose currency has no rate is left out of the total and its
currency is named; it is never added at 1:1.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal, InvalidOperation


def _code(currency: str | None) -> str:
    return (currency or "").strip().upper()


def _sums(amounts: Iterable[tuple[Decimal, str | None]]) -> list[dict[str, object]]:
    """One sum per currency, in code order."""
    out: dict[str, Decimal] = {}
    for amount, currency in amounts:
        out[_code(currency)] = out.get(_code(currency), Decimal("0")) + amount
    return [{"currency": code, "amount": value} for code, value in sorted(out.items())]


class ProjectRates:
    """``Project.fx_rates``: units of the base currency per 1 unit of a foreign one.

    ``codes`` are the currencies of everything about to be added. A project
    with no currency of its own adds nothing across them: ``separate`` is set
    and each currency is reported on its own.
    """

    def __init__(self, base: str | None, fx_rates: object, *, codes: Iterable[str | None] = ()) -> None:
        self.base = _code(base)
        seen = {_code(code) for code in codes}
        self.separate = not self.base and len(seen) > 1
        if not self.base and len(seen) == 1:
            self.base = seen.pop()
        self.missing: set[str] = set()
        self._rates: dict[str, Decimal] = {}
        for entry in fx_rates if isinstance(fx_rates, list) else []:
            if not isinstance(entry, dict):
                continue
            try:
                rate = Decimal(str(entry.get("rate")))
            except InvalidOperation:
                continue
            code = _code(entry.get("code"))
            if code and rate.is_finite() and rate > 0:
                self._rates[code] = rate

    def _rateless(self, code: str) -> bool:
        return bool(code) and code != self.base and code not in self._rates

    def convert(self, amount: Decimal, currency: str | None) -> Decimal | None:
        """``amount`` in the base currency, or ``None`` when it cannot be stated there."""
        code = _code(currency)
        if self.separate:
            return None
        if not code or code == self.base:
            return amount
        if self._rateless(code):
            self.missing.add(code)
            return None
        return (amount * self._rates[code]).quantize(Decimal("0.0001"))

    def total(self, amounts: list[tuple[Decimal, str | None]]) -> Decimal:
        """Sum of the amounts that can be converted."""
        converted = (self.convert(amount, code) for amount, code in amounts)
        return sum((value for value in converted if value is not None), Decimal("0"))

    def left_out(self, amounts: list[tuple[Decimal, str | None]]) -> list[dict[str, object]]:
        """What :meth:`total` leaves out for want of a rate, per currency."""
        if self.separate:
            return []
        return _sums((amount, code) for amount, code in amounts if self._rateless(_code(code)))

    def by_currency(self, amounts: list[tuple[Decimal, str | None]]) -> list[dict[str, object]]:
        """Each currency's own sum, when there is no currency to add them in."""
        return _sums(amounts) if self.separate else []
