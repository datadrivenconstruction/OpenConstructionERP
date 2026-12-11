# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site energy balance and invoice-to-CO2 suggestion (pure functions, no I/O).

A site is a project. Every energy carrier has a GHG scope, a default emission
factor and a conversion to kWh. An invoice text is read into a carrier, a
quantity, a unit and a period; the result is only a suggestion with a
confidence, a person confirms it before it reaches any report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

D = Decimal

# carrier -> scope, canonical unit, kWh per canonical unit, kgCO2e per canonical unit, factor source.
# Generic defaults; replace with a national grid / supplier factor via ``emission_factor`` on the request.
CARRIERS: dict[str, dict[str, Any]] = {
    "electricity": {"scope": 2, "unit": "kWh", "kwh": D("1"), "factor": D("0.380"), "dq": "calculated"},
    "district_heat": {"scope": 2, "unit": "kWh", "kwh": D("1"), "factor": D("0.180"), "dq": "calculated"},
    "natural_gas": {"scope": 1, "unit": "kWh", "kwh": D("1"), "factor": D("0.201"), "dq": "calculated"},
    "diesel": {"scope": 1, "unit": "L", "kwh": D("10.0"), "factor": D("2.66"), "dq": "calculated"},
    "heating_oil": {"scope": 1, "unit": "L", "kwh": D("10.0"), "factor": D("2.68"), "dq": "calculated"},
}
FACTOR_SOURCE = "Generic combustion and grid defaults (2023), needs expert review per country"
GAS_KWH_PER_M3 = D("10.3")

_UNITS = {
    "kwh": "kWh",
    "mwh": "MWh",
    "l": "L",
    "liter": "L",
    "litre": "L",
    "liters": "L",
    "litres": "L",
    "m3": "m3",
    "m³": "m3",
    "cbm": "m3",
}
_TO_CANONICAL = {"MWh": D("1000")}

_CARRIER_WORDS = (
    ("heating_oil", ("heizöl", "heizoel", "heating oil", "fuel oil")),
    ("district_heat", ("fernwärme", "fernwaerme", "district heat", "nahwärme", "nahwaerme")),
    ("natural_gas", ("erdgas", "natural gas", "gasabrechnung", "gas ")),
    ("diesel", ("diesel", "tankbeleg", "kraftstoff")),
    ("electricity", ("strom", "electricity", "stromrechnung", "elektrizität")),
)
_QTY = re.compile(
    r"(\d{1,3}(?:[.\s]\d{3})*(?:,\d+)?|\d+(?:[.,]\d+)?)\s*(kwh|mwh|liter|litres?|liters|l|m³|m3|cbm)\b", re.I
)
_PERIOD_ISO = re.compile(r"\b(20\d{2})-(0[1-9]|1[0-2])\b")
_PERIOD_DE = re.compile(r"\b(0?[1-9]|1[0-2])[./](20\d{2})\b")
_PERIOD_DATE = re.compile(r"\b(?:0?[1-9]|[12]\d|3[01])\.(0?[1-9]|1[0-2])\.(20\d{2})\b")
_DOC_REF = re.compile(
    r"(?:rechnungs?|invoice|beleg)[\s-]*(?:nr\.?|nummer|no\.?|number)\s*[:#]?\s*([A-Z0-9][\w/-]{3,})", re.I
)


@dataclass
class InvoiceReading:
    carrier: str = ""
    amount: Decimal | None = None
    unit: str = ""
    period: str = ""
    document_ref: str = ""
    confidence: Decimal = D("0")


def _num(raw: str) -> Decimal:
    raw = raw.strip().replace(" ", "")
    if "," in raw:  # German decimal comma, dot as thousands separator
        raw = raw.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", raw):
        raw = raw.replace(".", "")
    return D(raw)


def read_invoice_text(text: str) -> InvoiceReading:
    """Best-effort reading of carrier, quantity, period and document number from invoice text."""
    low = (text or "").lower() + " "
    out = InvoiceReading()
    score = D("0")
    for carrier, words in _CARRIER_WORDS:
        if any(w in low for w in words):
            out.carrier = carrier
            score += D("0.35")
            break
    qty = [(_num(m.group(1)), _UNITS[m.group(2).lower()]) for m in _QTY.finditer(text or "")]
    if qty:
        out.amount, out.unit = max(qty, key=lambda q: q[0])  # the consumption line is the largest quantity
        score += D("0.35")
    if m := _PERIOD_ISO.search(text or ""):
        out.period = f"{m.group(1)}-{m.group(2)}"
    elif (m := _PERIOD_DE.search(text or "")) or (m := _PERIOD_DATE.search(text or "")):
        out.period = f"{m.group(2)}-{int(m.group(1)):02d}"
    if out.period:
        score += D("0.15")
    if m := _DOC_REF.search(text or ""):
        out.document_ref = m.group(1)[:255]
        score += D("0.15")
    out.confidence = score
    return out


def to_canonical(carrier: str, amount: Decimal, unit: str) -> tuple[Decimal, str, Decimal]:
    """Convert a read quantity to the carrier's canonical unit; returns (amount, unit, kWh)."""
    spec = CARRIERS[carrier]
    canon = spec["unit"]
    if unit in _TO_CANONICAL and canon == "kWh":
        amount, unit = amount * _TO_CANONICAL[unit], "kWh"
    if carrier == "natural_gas" and unit == "m3":
        amount, unit = amount * GAS_KWH_PER_M3, "kWh"
    if unit != canon:
        raise ValueError(f"unit {unit} does not fit carrier {carrier} (expected {canon})")
    return amount, canon, amount * spec["kwh"]


def valid_period(period: str) -> bool:
    return bool(re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])", period or ""))


def energy_balance(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate confirmed activity rows into a site x carrier balance.

    Row keys: site_id, site_name, carrier, period, amount, unit, energy_kwh, co2e_kg, scope.
    Sites sort by name; carriers by CARRIERS order; a trailing group total is added.
    """
    order = list(CARRIERS)
    sites: dict[str, dict[str, Any]] = {}
    for r in rows:
        sid = r["site_id"] or ""
        site = sites.setdefault(
            sid, {"site_id": sid or None, "site_name": r["site_name"], "carriers": {}, "months": {}}
        )
        c = site["carriers"].setdefault(
            r["carrier"],
            {"carrier": r["carrier"], "amount": D("0"), "unit": r["unit"], "energy_kwh": D("0"), "co2e_kg": D("0")},
        )
        c["amount"] += D(str(r["amount"]))
        c["energy_kwh"] += D(str(r["energy_kwh"]))
        c["co2e_kg"] += D(str(r["co2e_kg"]))
        if r.get("period"):
            m = site["months"].setdefault(r["period"], D("0"))
            site["months"][r["period"]] = m + D(str(r["energy_kwh"]))
    out_sites = []
    total = {"energy_kwh": D("0"), "co2e_kg": D("0")}
    by_carrier: dict[str, dict[str, Decimal]] = {}
    for site in sorted(sites.values(), key=lambda s: s["site_name"].lower()):
        cs = sorted(site["carriers"].values(), key=lambda c: order.index(c["carrier"]) if c["carrier"] in order else 99)
        site_kwh = sum((c["energy_kwh"] for c in cs), D("0"))
        site_co2 = sum((c["co2e_kg"] for c in cs), D("0"))
        for c in cs:
            g = by_carrier.setdefault(c["carrier"], {"energy_kwh": D("0"), "co2e_kg": D("0")})
            g["energy_kwh"] += c["energy_kwh"]
            g["co2e_kg"] += c["co2e_kg"]
        total["energy_kwh"] += site_kwh
        total["co2e_kg"] += site_co2
        out_sites.append(
            {
                "site_id": site["site_id"],
                "site_name": site["site_name"],
                "energy_kwh": str(site_kwh),
                "co2e_kg": str(site_co2),
                "carriers": [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in c.items()} for c in cs],
                "months": {k: str(v) for k, v in sorted(site["months"].items())},
            }
        )
    return {
        "sites": out_sites,
        "by_carrier": {k: {kk: str(vv) for kk, vv in v.items()} for k, v in by_carrier.items()},
        "total": {k: str(v) for k, v in total.items()},
    }


def rollup_branches(branches: list[dict[str, Any]]) -> dict[str, Any]:
    """Branch report: own scope 1/2 energy plus construction projects; group total is the plain sum.

    Branch keys: id, name, own_kwh, own_co2e_kg, own_scope1_kg, own_scope2_kg, own_activity_ids,
    projects (id, name, embodied_kg, inventory_id, entries, site_energy_kwh, site_energy_co2e_kg,
    activity_ids). A project's confirmed energy activities are booked on the project and are never
    part of the branch's own figures, so no number is counted twice.
    """
    out, total = [], {"own_co2e_kg": D("0"), "projects_co2e_kg": D("0"), "co2e_kg": D("0"), "energy_kwh": D("0")}
    for b in sorted(branches, key=lambda x: x["name"].lower()):
        projects = []
        p_co2 = D("0")
        p_kwh = D("0")
        for p in sorted(b["projects"], key=lambda x: x["name"].lower()):
            emb, ene = D(str(p["embodied_kg"])), D(str(p["site_energy_co2e_kg"]))
            kwh = D(str(p["site_energy_kwh"]))
            p_co2 += emb + ene
            p_kwh += kwh
            projects.append(
                {
                    **{
                        k: v for k, v in p.items() if k not in ("embodied_kg", "site_energy_kwh", "site_energy_co2e_kg")
                    },
                    "embodied_co2e_kg": str(emb),
                    "site_energy_kwh": str(kwh),
                    "site_energy_co2e_kg": str(ene),
                    "co2e_kg": str(emb + ene),
                }
            )
        own = D(str(b["own_co2e_kg"]))
        own_kwh = D(str(b["own_kwh"]))
        out.append(
            {
                "id": b["id"],
                "name": b["name"],
                "own": {
                    "energy_kwh": str(own_kwh),
                    "scope1_co2e_kg": str(b["own_scope1_kg"]),
                    "scope2_co2e_kg": str(b["own_scope2_kg"]),
                    "co2e_kg": str(own),
                    "activity_ids": b["own_activity_ids"],
                },
                "projects": projects,
                "projects_co2e_kg": str(p_co2),
                "energy_kwh": str(own_kwh + p_kwh),
                "co2e_kg": str(own + p_co2),
            }
        )
        total["own_co2e_kg"] += own
        total["projects_co2e_kg"] += p_co2
        total["co2e_kg"] += own + p_co2
        total["energy_kwh"] += own_kwh + p_kwh
    return {"branches": out, "total": {k: str(v) for k, v in total.items()}}
