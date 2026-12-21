# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Municipal charge calculation: arbitrios, patentes and the IVU stay separate and are never guessed.

Statuses: ``verified`` (reviewed rule), ``unverified`` (rule present, no amount), ``override`` (reviewed
override), ``exempt`` (a declared exemption the rule lists), ``missing`` (no rule in force).
"""

from __future__ import annotations

import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.modules.us_pr_pack.config import MUNICIPAL_CHARGE_KINDS

_DATA = Path(__file__).with_name("municipal_rules.json")
_CENT = Decimal("0.01")


@lru_cache(maxsize=1)
def _data() -> dict[str, Any]:
    return json.loads(_DATA.read_text(encoding="utf-8"))


def municipalities() -> list[dict[str, str]]:
    return list(_data()["municipalities"])


def shipped_rules() -> list[dict[str, Any]]:
    return list(_data()["rules"])


def _money(value: Decimal) -> str:
    return str(value.quantize(_CENT, rounding=ROUND_HALF_UP))


def _day(value: Any) -> date | None:
    return date.fromisoformat(value) if value else None


def _in_force(rule: dict[str, Any], on: date) -> bool:
    start, end = _day(rule.get("effective_from")), _day(rule.get("effective_to"))
    return (start is None or start <= on) and (end is None or on <= end)


def _result(municipality: str, charge: str, status: str, **extra: Any) -> dict[str, Any]:
    base = {
        "municipality": municipality,
        "charge": charge,
        "status": status,
        "rate_pct": None,
        "base": None,
        "amount": None,
        "source_ordinance": None,
    }
    return {**base, **extra}


def calculate(
    municipality: str,
    charge: str,
    base_amount: Decimal,
    on: date,
    *,
    rules: list[dict[str, Any]] | None = None,
    exemptions: list[str] | None = None,
    override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One charge for one municipality on one date.

    Raises:
        ValueError: unknown charge kind, or an override without ``rate_pct``, ``reviewed_by`` and
            ``source_ordinance``.
    """
    kinds = {k["code"]: k for k in MUNICIPAL_CHARGE_KINDS}
    if charge not in kinds:
        raise ValueError(f"unknown municipal charge {charge!r}")
    if override is not None:
        if not (override.get("rate_pct") and override.get("reviewed_by") and override.get("source_ordinance")):
            raise ValueError("an override needs rate_pct, reviewed_by and source_ordinance")
        rate = Decimal(str(override["rate_pct"]))
        return _result(
            municipality,
            charge,
            "override",
            rate_pct=str(rate),
            base=kinds[charge]["default_base"],
            amount=_money(base_amount * rate / 100),
            source_ordinance=override["source_ordinance"],
            reviewed_by=override["reviewed_by"],
        )
    pool = shipped_rules() if rules is None else rules
    live = [r for r in pool if r["municipality"] == municipality and r["charge"] == charge and _in_force(r, on)]
    if not live:
        return _result(municipality, charge, "missing")
    rule = max(live, key=lambda r: r.get("effective_from") or "")
    common = {"rate_pct": str(rule["rate_pct"]), "base": rule["base"], "source_ordinance": rule["source_ordinance"]}
    if set(exemptions or ()) & {e["code"] for e in rule.get("exemptions") or ()}:
        return _result(municipality, charge, "exempt", **{**common, "amount": _money(Decimal(0))})
    amount = _money(base_amount * Decimal(str(rule["rate_pct"])) / 100)
    if not rule.get("verified"):
        return _result(municipality, charge, "unverified", **common, indicative_amount=amount)
    return _result(municipality, charge, "verified", **{**common, "amount": amount})


def calculate_all(
    municipality: str,
    bases: dict[str, Decimal],
    on: date,
    *,
    rules: list[dict[str, Any]] | None = None,
    exemptions: list[str] | None = None,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Every charge kind for a municipality; the total sums only verified, override and exempt amounts."""
    charges = []
    for kind in MUNICIPAL_CHARGE_KINDS:
        code = kind["code"]
        base = bases.get(kind["default_base"], Decimal(0))
        charges.append(
            calculate(
                municipality,
                code,
                base,
                on,
                rules=rules,
                exemptions=exemptions,
                override=(overrides or {}).get(code),
            )
        )
    total = sum((Decimal(c["amount"]) for c in charges if c["amount"] is not None), Decimal(0))
    return {
        "municipality": municipality,
        "date": on.isoformat(),
        "charges": charges,
        "total_verified": _money(total),
        "needs_review": [c["charge"] for c in charges if c["status"] in {"missing", "unverified"}],
    }
