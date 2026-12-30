# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bring amounts to one currency with the project's rates before adding them.

An amount whose currency has no rate is left out of the total and its
currency is named; it is never added at 1:1.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation


class ProjectRates:
    """``Project.fx_rates``: units of the base currency per 1 unit of a foreign one."""

    def __init__(self, base: str | None, fx_rates: object, *, fallback: str = "") -> None:
        self.base = (base or "").strip().upper() or (fallback or "").strip().upper()
        self.missing: set[str] = set()
        self._rates: dict[str, Decimal] = {}
        for entry in fx_rates if isinstance(fx_rates, list) else []:
            if not isinstance(entry, dict):
                continue
            try:
                rate = Decimal(str(entry.get("rate")))
            except InvalidOperation:
                continue
            code = str(entry.get("code") or "").strip().upper()
            if code and rate.is_finite() and rate > 0:
                self._rates[code] = rate

    def convert(self, amount: Decimal, currency: str | None) -> Decimal | None:
        """``amount`` in the base currency, or ``None`` when there is no rate."""
        code = (currency or "").strip().upper()
        if not code or code == self.base:
            return amount
        rate = self._rates.get(code)
        if rate is None:
            self.missing.add(code)
            return None
        return (amount * rate).quantize(Decimal("0.0001"))

    def total(self, amounts: list[tuple[Decimal, str | None]]) -> Decimal:
        """Sum of the amounts that can be converted."""
        converted = (self.convert(amount, code) for amount, code in amounts)
        return sum((value for value in converted if value is not None), Decimal("0"))
