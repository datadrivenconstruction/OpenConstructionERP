"""Pareto / ABC report of a bill's positions by cost.

The resource summary already ranks resources; an estimator reviewing a bill
also asks which *positions* drive the price. Positions are ranked by total,
and the running share decides the class: A reaches about 80 % of the cost,
B the next 15 %, C the rest.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from pydantic import BaseModel

from app.core.currency_registry import money_quantum
from app.modules.boq.schemas import TotalFlags

#: A position starts class B once the ranked cost before it reaches this share, and class C at the second.
CLASS_A_LIMIT = Decimal("80")
CLASS_B_LIMIT = Decimal("95")

_PCT = Decimal("0.01")


class AbcPosition(BaseModel):
    """One ranked position of the report."""

    position_id: str
    ordinal: str = ""
    description: str = ""
    unit: str = ""
    total: Decimal
    share_pct: Decimal
    cumulative_pct: Decimal
    abc_class: str


class AbcClassSummary(BaseModel):
    """Positions and cost per class."""

    abc_class: str
    positions: int
    total: Decimal
    share_pct: Decimal


class AbcReport(TotalFlags):
    """Positions ranked by cost with their class, plus a summary per class."""

    #: Currency of every amount in the report.
    currency: str = ""
    grand_total: Decimal
    positions: list[AbcPosition]
    classes: list[AbcClassSummary]


def build_abc_report(rows: list[dict[str, Any]], currency: str = "", flags: dict[str, Any] | None = None) -> AbcReport:
    """Rank priced positions by total and classify them.

    ``rows`` carry ``id``, ``ordinal``, ``description``, ``unit`` and ``total``,
    every total in ``currency``; ``flags`` say what the ranking leaves out.
    Positions without a positive total are left out; with nothing priced the
    report is empty rather than dividing by zero. The class is taken from the
    share *before* a position, so the one that crosses 80 % still belongs to A.
    """
    step = money_quantum(currency) if currency else _PCT
    priced = [r for r in rows if Decimal(str(r.get("total") or 0)) > 0]
    priced.sort(key=lambda r: (-Decimal(str(r["total"])), str(r.get("ordinal") or "")))
    grand = sum((Decimal(str(r["total"])) for r in priced), start=Decimal("0"))
    ranked: list[AbcPosition] = []
    before = Decimal("0")
    exact = {"A": Decimal("0"), "B": Decimal("0"), "C": Decimal("0")}
    for r in priced:
        total = Decimal(str(r["total"]))
        share = total * 100 / grand
        cls = "A" if before < CLASS_A_LIMIT else "B" if before < CLASS_B_LIMIT else "C"
        before += share
        exact[cls] += total
        ranked.append(
            AbcPosition(
                position_id=str(r["id"]),
                ordinal=str(r.get("ordinal") or ""),
                description=str(r.get("description") or ""),
                unit=str(r.get("unit") or ""),
                total=total.quantize(step, rounding=ROUND_HALF_UP),
                share_pct=share.quantize(_PCT, rounding=ROUND_HALF_UP),
                cumulative_pct=min(before, Decimal("100")).quantize(_PCT, rounding=ROUND_HALF_UP),
                abc_class=cls,
            )
        )
    classes = []
    for cls in ("A", "B", "C"):
        members = [p for p in ranked if p.abc_class == cls]
        # Summed unrounded, or the shares drift past 100 in a currency without cents.
        total = exact[cls]
        classes.append(
            AbcClassSummary(
                abc_class=cls,
                positions=len(members),
                total=total.quantize(step, rounding=ROUND_HALF_UP),
                share_pct=(total * 100 / grand).quantize(_PCT, rounding=ROUND_HALF_UP) if grand else Decimal("0"),
            )
        )
    return AbcReport(
        grand_total=grand.quantize(step, rounding=ROUND_HALF_UP),
        currency=currency,
        positions=ranked,
        classes=classes,
        **(flags or {}),
    )
