# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Municipal charges of Puerto Rico, read from the ``local_charges`` rules: kept apart and never guessed.

The pack names the three charges; rates, brackets, dates and sources come from the rules entered and
reviewed in ``local_charges``. Statuses: ``verified`` (reviewed rule), ``unverified`` (rule not reviewed,
only an ``indicative_amount``), ``override`` (reviewed override), ``exempt`` (a declared exemption the rule
lists), ``missing`` (no rule), ``expired`` (the last rule has ended), ``place_incomplete`` (a rule asks for
the region), ``conflict`` (two rules on one day) and ``incomplete``, ``currency`` or ``base_missing``.
Only ``verified``, ``override`` and ``exempt`` carry an ``amount``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.modules.local_charges.charge_math import ChargeRule, Place, calculate_place, round_money
from app.modules.us_pr_pack.config import MUNICIPAL_CHARGE_KINDS, PACK_CONFIG

_DATA = Path(__file__).with_name("municipal_rules.json")
COUNTRY = "PR"
_CURRENCY: str = PACK_CONFIG["default_currency"]
_STATUS = {"reviewed": "verified", "provisional": "unverified"}
_SETTLED = frozenset({"verified", "override", "exempt"})


@lru_cache(maxsize=1)
def _data() -> dict[str, Any]:
    return json.loads(_DATA.read_text(encoding="utf-8"))


def municipalities() -> list[dict[str, str]]:
    return list(_data()["municipalities"])


def shipped_rules() -> list[dict[str, Any]]:
    """Always empty: the pack ships no rate. Kept so a test can hold it to that."""
    return list(_data()["rules"])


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


def _override(
    municipality: str, kind: dict[str, Any], base_amount: Decimal | None, override: dict[str, Any]
) -> dict[str, Any]:
    if not (override.get("rate_pct") and override.get("reviewed_by") and override.get("source_ordinance")):
        raise ValueError("an override needs rate_pct, reviewed_by and source_ordinance")
    rate = Decimal(str(override["rate_pct"]))
    return _result(
        municipality,
        kind["code"],
        "base_missing" if base_amount is None else "override",
        rate_pct=str(rate),
        base=kind["default_base"],
        amount=None if base_amount is None else str(round_money(base_amount * rate / 100, _CURRENCY)),
        source_ordinance=override["source_ordinance"],
        reviewed_by=override["reviewed_by"],
    )


def _from_line(municipality: str, line: dict[str, Any]) -> dict[str, Any]:
    status = _STATUS.get(line["status"], line["status"])
    steps = line["steps"]
    extra: dict[str, Any] = {}
    if line["rule_id"]:
        extra = {
            # One rate only when one rate was applied; a bracketed result is explained by its steps.
            "rate_pct": steps[0]["rate_pct"] if len(steps) == 1 else None,
            "base": line["base"],
            "source_ordinance": ", ".join(p for p in (line["source_title"], line["source_article"]) if p) or None,
            "method": line["method"],
            "steps": steps,
            "rule_id": line["rule_id"],
            "rule_version": line["version"],
            "duplicates": line["duplicates"],
        }
    if status in _SETTLED:
        extra["amount"] = line["amount"]
    elif status == "unverified":
        extra["indicative_amount"] = line["amount"]
    elif line["rules"] and not line["rule_id"]:
        extra["rules"] = line["rules"]
    return _result(municipality, line["charge_code"], status, **extra)


def calculate_all(
    municipality: str,
    bases: dict[str, Decimal],
    on: date,
    *,
    rules: Sequence[ChargeRule],
    region: str = "",
    exemptions: list[str] | None = None,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Every charge kind for a municipality; the total sums only verified, override and exempt amounts.

    ``bases`` holds the known amounts only: a base left out is reported, not read as zero.

    Raises:
        ValueError: an override for an unknown charge, or without ``rate_pct``, ``reviewed_by`` and
            ``source_ordinance``.
    """
    overrides = overrides or {}
    kinds = {k["code"]: k for k in MUNICIPAL_CHARGE_KINDS}
    if unknown := sorted(overrides.keys() - kinds.keys()):
        raise ValueError(f"unknown municipal charge {unknown[0]!r}")
    result = calculate_place(
        rules,
        Place(COUNTRY, region, municipality),
        on,
        bases,
        _CURRENCY,
        exemptions=exemptions or [],
        expected=[(k["code"], k["name"]) for k in MUNICIPAL_CHARGE_KINDS],
    )
    charges = [
        _override(municipality, kinds[code], bases.get(kinds[code]["default_base"]), overrides[code])
        if (code := line["charge_code"]) in overrides
        else _from_line(municipality, line)
        for line in result["charges"]
    ]
    total = sum((Decimal(c["amount"]) for c in charges if c["amount"] is not None), Decimal(0))
    return {
        "municipality": municipality,
        "region": region,
        "date": on.isoformat(),
        "charges": charges,
        "total_verified": str(round_money(total, _CURRENCY)),
        "needs_review": [c["charge"] for c in charges if c["status"] not in _SETTLED],
    }
