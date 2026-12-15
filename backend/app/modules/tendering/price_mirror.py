# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The Preisspiegel of a package: bidders against positions, with the figures a buyer reads first.

Built from the bid comparison without a database. Per bill line: the lowest and
median unit price, which bidders are far from the median (the same 15% rule the
comparison screen and its Excel sheet use) and which sent no price. Per bidder:
how many lines it left unpriced and how many of its prices are outliers. A bid
quoted in another currency than most bids is shown but takes no part in the
statistics, since its figures are not comparable.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from app.modules.tendering.workbooks import OUTLIER_THRESHOLD, classify_rate

__all__ = ["build_price_mirror"]


def _dec(value: object) -> Decimal:
    try:
        d = Decimal(str(value))
    except Exception:  # noqa: BLE001 - an unreadable figure is no price
        return Decimal("0")
    return d if d.is_finite() else Decimal("0")


def _median(values: list[Decimal]) -> Decimal:
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


def build_price_mirror(comparison: Mapping[str, Any]) -> dict[str, Any]:
    """Lay a comparison out as rows of prices with min, median, outliers and gaps.

    Args:
        comparison: ``BidComparisonResponse`` as a dict (``rows``, ``bid_totals``).

    Returns:
        ``bidders`` (per bid: lines priced, missing, outliers, total), ``rows``
        (per line: ``min_rate``, ``median_rate``, per-bid ``rate``/``flag``/``priced``)
        and ``totals``. Money is Decimal text; a missing price is None, never 0.
    """
    totals = [t for t in comparison.get("bid_totals") or [] if isinstance(t, dict)]
    currencies = Counter(str(t.get("currency") or "").upper() for t in totals if t.get("currency"))
    base = currencies.most_common(1)[0][0] if currencies else ""
    comparable = {str(t["bid_id"]) for t in totals if not base or str(t.get("currency") or "").upper() == base}

    stats = {
        str(t["bid_id"]): {
            "bid_id": str(t["bid_id"]),
            "company_name": str(t.get("company_name") or ""),
            "currency": str(t.get("currency") or ""),
            "comparable": str(t["bid_id"]) in comparable,
            "total": str(t.get("total") if t.get("total") is not None else "0"),
            "lines": 0,
            "priced": 0,
            "missing": 0,
            "high": 0,
            "low": 0,
        }
        for t in totals
    }

    rows: list[dict[str, Any]] = []
    for row in comparison.get("rows") or []:
        entries = [e for e in row.get("bids") or [] if str(e.get("bid_id")) in stats]
        if not entries or not any(e.get("priced") is not None for e in entries):
            continue
        # A section header carries no price from anybody: not a line to rank.
        if not any(e.get("priced") for e in entries) and not _dec(row.get("budget_total")):
            continue
        rates = [_dec(e.get("unit_rate")) for e in entries if e.get("priced") and str(e["bid_id"]) in comparable]
        positive = [r for r in rates if r > 0]
        cells: list[dict[str, Any]] = []
        for e in entries:
            bid_id = str(e["bid_id"])
            s = stats[bid_id]
            s["lines"] += 1
            priced = bool(e.get("priced"))
            flag = None
            if priced:
                s["priced"] += 1
                if bid_id in comparable:
                    flag = classify_rate(_dec(e.get("unit_rate")), rates)
                    if flag:
                        s[flag] += 1
            else:
                s["missing"] += 1
            cells.append(
                {
                    "bid_id": bid_id,
                    "priced": priced,
                    "rate": str(e["unit_rate"]) if priced else None,
                    "total": str(e["total"]) if priced and e.get("total") is not None else None,
                    "flag": flag,
                    "lowest": bool(
                        priced
                        and bid_id in comparable
                        and len(positive) >= 2
                        and _dec(e.get("unit_rate")) == min(positive)
                    ),
                }
            )
        rows.append(
            {
                "position_id": row.get("position_id"),
                "ordinal": row.get("ordinal") or "",
                "description": row.get("description") or "",
                "unit": row.get("unit") or "",
                "quantity": row.get("budget_quantity") or 0,
                "budget_rate": str(row.get("budget_rate") or "0"),
                "min_rate": str(min(positive)) if positive else None,
                "median_rate": str(_median(positive)) if positive else None,
                "missing": sum(1 for c in cells if not c["priced"]),
                "bids": cells,
            }
        )

    bidders = list(stats.values())
    return {
        "package_id": str(comparison.get("package_id") or ""),
        "currency": base,
        "outlier_threshold_pct": int(OUTLIER_THRESHOLD * 100),
        "bidders": bidders,
        "rows": rows,
        "totals": {
            "line_count": len(rows),
            "missing_prices": sum(b["missing"] for b in bidders),
            "outliers": sum(b["high"] + b["low"] for b in bidders),
        },
    }
