# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Dated Puerto Rico rate rows: validation, lookup by geography, and bid-line benchmarks."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from app.modules.us_pr_pack.config import PACK_CONFIG, RATE_CATEGORIES

ISLAND_WIDE = "PR"
_REQUIRED = PACK_CONFIG["estimating_data"]["required_fields"]


def normalize_rows(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split ``rows`` into normalised accepted rows and ``{index, errors}`` rejections (index is 0-based)."""
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        errors = [f"{f} is required" for f in _REQUIRED if not str(row.get(f) or "").strip()]
        if row.get("category") and row["category"] not in RATE_CATEGORIES:
            errors.append("category is not one of " + ", ".join(RATE_CATEGORIES))
        rate: Decimal | None = None
        try:
            rate = Decimal(str(row.get("rate")))
            if rate <= 0:
                errors.append("rate must be positive")
        except (InvalidOperation, ValueError):
            if row.get("rate") not in (None, ""):
                errors.append("rate is not a number")
        try:
            if row.get("effective_date"):
                date.fromisoformat(str(row["effective_date"]))
        except ValueError:
            errors.append("effective_date must be an ISO date")
        if errors:
            rejected.append({"index": index, "errors": errors})
            continue
        accepted.append(
            {
                "category": row["category"],
                "description": str(row["description"]).strip(),
                "unit": str(row["unit"]).strip(),
                "rate": str(rate),
                "currency": str(row.get("currency") or PACK_CONFIG["default_currency"]).upper(),
                "effective_date": str(row["effective_date"]),
                "source": str(row["source"]).strip(),
                "geography": str(row["geography"]).strip(),
                "verified": bool(row.get("verified", False)),
            }
        )
    return accepted, rejected


def latest_rate(
    rows: list[dict[str, Any]], category: str, description: str, unit: str, on: date, geography: str
) -> dict[str, Any] | None:
    """The newest row in force on ``on``: the municipality's own, else the island-wide one."""
    key = description.strip().casefold()
    fit = [
        r
        for r in rows
        if r["category"] == category
        and r["description"].casefold() == key
        and r["unit"] == unit
        and date.fromisoformat(r["effective_date"]) <= on
    ]
    for scope in (geography, ISLAND_WIDE):
        local = [r for r in fit if r["geography"] == scope]
        if local:
            return max(local, key=lambda r: r["effective_date"])
    return None


def benchmarks_from_bid_lines(
    lines: list[dict[str, Any]], description: str, unit: str, currency: str
) -> list[dict[str, Any]]:
    """Verified, comparable (same item, unit and currency) historical bid lines as benchmarks only."""
    key = description.strip().casefold()
    return [
        {
            "kind": "benchmark",
            "substitute_for_quote": False,
            "description": line["description"],
            "unit": line["unit"],
            "unit_price": line["unit_price"],
            "currency": line["currency"],
            "source": line.get("source", ""),
        }
        for line in lines
        if line.get("verified")
        and str(line.get("description", "")).strip().casefold() == key
        and line.get("unit") == unit
        and line.get("currency") == currency
    ]
