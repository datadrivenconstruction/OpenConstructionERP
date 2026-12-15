# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The Preisspiegel statistics: lowest and median price, outliers, missing prices, foreign currency.

Run:
    cd backend
    python -m pytest tests/modules/tendering/test_price_mirror.py -q
"""

from __future__ import annotations

from app.modules.tendering.price_mirror import build_price_mirror


def _entry(bid: str, rate: str | None) -> dict:
    return {"bid_id": bid, "unit_rate": rate, "total": rate, "priced": rate is not None}


def _comparison(rates: dict[str, list[str | None]], currencies: dict[str, str] | None = None) -> dict:
    bids = list(rates)
    n = len(next(iter(rates.values())))
    return {
        "package_id": "p",
        "bid_totals": [
            {"bid_id": b, "company_name": b.upper(), "currency": (currencies or {}).get(b, "EUR"), "total": "1"}
            for b in bids
        ],
        "rows": [
            {
                "position_id": f"l{i}",
                "ordinal": f"01.{i}",
                "budget_total": "100",
                "bids": [_entry(b, rates[b][i]) for b in bids],
            }
            for i in range(n)
        ],
    }


def test_min_median_and_outlier() -> None:
    m = build_price_mirror(_comparison({"a": ["10"], "b": ["10.5"], "c": ["20"]}))
    row = m["rows"][0]
    assert row["min_rate"] == "10" and row["median_rate"] == "10.5"
    assert [c["flag"] for c in row["bids"]] == [None, None, "high"]
    assert [c["lowest"] for c in row["bids"]] == [True, False, False]


def test_a_missing_price_is_not_a_zero_and_not_the_lowest() -> None:
    m = build_price_mirror(_comparison({"a": ["10", None], "b": ["12", "4"]}))
    assert m["rows"][1]["min_rate"] == "4" and m["rows"][1]["missing"] == 1
    assert m["rows"][1]["bids"][0]["rate"] is None
    a = next(b for b in m["bidders"] if b["bid_id"] == "a")
    assert (a["priced"], a["missing"]) == (1, 1)
    assert m["totals"]["missing_prices"] == 1


def test_a_foreign_currency_bid_takes_no_part_in_the_statistics() -> None:
    m = build_price_mirror(_comparison({"a": ["10"], "b": ["10.5"], "c": ["1000"]}, {"c": "USD"}))
    row = m["rows"][0]
    assert row["median_rate"] == "10.25"
    assert row["bids"][2]["flag"] is None
    assert next(b for b in m["bidders"] if b["bid_id"] == "c")["comparable"] is False
