# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Clause extraction and risk flags over a document's units, without a language model.

Each finding is a clause the document actually contains (payment terms, retention, liquidated
damages, change procedure, notice time bars, termination for convenience) with the values read
from it and a citation to the exact sentence. Risk flags are drawn only from findings and cite the
same sentence, so every flag can be checked against the paper in one click. Categories the agent
looked for and did not find are listed as ``not_found``; that is a statement about the search, not
about the contract, and carries no citation.

Thresholds are the commonly negotiated limits, kept in one table so a reviewer can see and change
them; they are signals for a person, not legal advice.
"""

from __future__ import annotations

import re
from typing import Any

from app.modules.doc_assistant.units import Unit

THRESHOLDS = {
    "retention_pct_medium": 5.0,
    "retention_pct_high": 10.0,
    "payment_days_medium": 45,
    "payment_days_high": 60,
    "ld_pct_per_day_medium": 0.5,
    "ld_cap_pct_medium": 10.0,
    "notice_days_high": 14,
    "notice_days_medium": 28,
}

CATEGORIES = (
    "payment_terms",
    "retention",
    "liquidated_damages",
    "change_procedure",
    "notice_time_bar",
    "termination_convenience",
)

_PCT = r"(\d{1,3}(?:[.,]\d{1,3})?)\s*(?:%|per\s*cent|percent)"
_DAYS = r"(\d{1,3})\s*(?:\(\w+(?:[- ]\w+)?\)\s*)?(calendar\s+|working\s+|business\s+|banking\s+)?days?"
_MONEY = r"(?:(EUR|USD|GBP|CHF|€|\$|£)\s?(\d[\d,. ]*\d|\d))|(?:(\d[\d,. ]*\d|\d)\s?(EUR|USD|GBP|CHF|€|£))"

_TRIGGERS: dict[str, re.Pattern[str]] = {
    "retention": re.compile(r"\bretention\b|\bretainage\b|\bretained\b|\bretain\b", re.I),
    "payment_terms": re.compile(
        r"\b(payment|pay|paid)\b.*\b(within|no later than|not later than|after)\b|\bpay[- ]when[- ]paid\b|\bpay[- ]if[- ]paid\b",
        re.I,
    ),
    "liquidated_damages": re.compile(r"liquidated\s+damages|delay\s+damages|\bLDs?\b", re.I),
    "change_procedure": re.compile(
        r"\bvariations?\b|\bchange\s+orders?\b|\bchange\s+requests?\b|\bchanges?\s+(?:to|in)\s+the\s+works\b|\bchange\s+instructions?\b",
        re.I,
    ),
    "notice_time_bar": re.compile(
        r"\bnotice\b.*\b(deemed|waive|waived|time[- ]barred|not be entitled|forfeit|lose)\b", re.I
    ),
    "termination_convenience": re.compile(r"\bterminat\w*\b.*\bconvenience\b|\bconvenience\b.*\bterminat\w*\b", re.I),
}
_PAY_WHEN_PAID = re.compile(
    r"pay(?:ment)?[- ]when[- ]paid|pay(?:ment)?[- ]if[- ]paid|"
    r"(?:only|not)\s+(?:be\s+)?(?:due|payable|paid)\s+(?:until|unless|upon|after)\s+(?:receipt\s+of\s+)?payment\s+(?:from|by)\s+the\s+(?:employer|owner|client)",
    re.I,
)
_CAP = re.compile(
    r"(?:cap(?:ped)?|maximum|max\.|not\s+exceed(?:ing)?|limited\s+to|shall\s+not\s+exceed|in\s+aggregate)[^.;]{0,80}?"
    + _PCT,
    re.I,
)
_PER_PERIOD = re.compile(r"per\s+(day|week|calendar day|working day)|each\s+(day|week)|a\s+(day|week)", re.I)
_RELEASE = re.compile(
    r"releas\w*|repaid|returned|practical completion|taking[- ]over|defects (?:liability|notification)", re.I
)
_WRITING = re.compile(r"in\s+writing|written\s+(?:instruction|order|notice)", re.I)


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.;])\s+(?=[A-Z(])", text)
    return [p.strip() for p in parts if p.strip()]


def _num(raw: str) -> float | None:
    try:
        return float(raw.replace(" ", "").replace(",", "."))
    except (TypeError, ValueError):
        return None


def _money(sentence: str) -> dict[str, Any] | None:
    m = re.search(_MONEY, sentence)
    if not m:
        return None
    cur = m.group(1) or m.group(4)
    raw = m.group(2) or m.group(3) or ""
    digits = raw.replace(" ", "")
    # "12,500.00" / "12.500,00" / "12500": the last separator followed by 1-2 digits is the decimal point.
    dec = re.search(r"[.,](\d{1,2})$", digits)
    whole = re.sub(r"[.,]", "", digits[: dec.start()] if dec else digits)
    value = float(f"{whole}.{dec.group(1)}" if dec else whole) if whole else None
    return {"amount": value, "currency": {"€": "EUR", "$": "USD", "£": "GBP"}.get(cur, cur)}


def _quote_for(unit: Unit, pattern: re.Pattern[str]) -> str:
    for s in _sentences(unit.text):
        if pattern.search(s):
            return s[:600]
    return unit.text[:600]


def _finding(category: str, unit: Unit, quote: str, values: dict[str, Any]) -> dict[str, Any]:
    cit = {"quote": quote, **unit.locator}
    return {"category": category, "values": values, "citations": [cit], "label": unit.label}


def extract_clauses(units: list[Unit]) -> list[dict[str, Any]]:
    """One finding per (category, unit) the triggers match, values read from the cited sentence."""
    findings: list[dict[str, Any]] = []
    for unit in units:
        text = unit.text
        for category, trig in _TRIGGERS.items():
            if category == "payment_terms" and not trig.search(text) and _PAY_WHEN_PAID.search(text):
                trig = _PAY_WHEN_PAID
            if not trig.search(text):
                continue
            quote = _quote_for(unit, trig)
            values: dict[str, Any] = {}
            if category == "retention":
                m = re.search(_PCT, quote, re.I)
                if not m:
                    continue  # "retain" without a rate is not a retention clause
                values["percent"] = _num(m.group(1))
                values["release_terms"] = bool(_RELEASE.search(text))
            elif category == "payment_terms":
                d = re.search(_DAYS, quote, re.I)
                values["days"] = int(d.group(1)) if d else None
                values["day_basis"] = (d.group(2) or "calendar").strip() if d else None
                values["pay_when_paid"] = bool(_PAY_WHEN_PAID.search(text))
                if values["days"] is None and not values["pay_when_paid"]:
                    continue
            elif category == "liquidated_damages":
                pct = re.search(_PCT, quote, re.I)
                per = _PER_PERIOD.search(quote)
                cap = _CAP.search(text)
                values["rate_percent"] = _num(pct.group(1)) if pct and per else None
                values["rate_money"] = _money(quote)
                values["per"] = next((g for g in per.groups() if g), None) if per else None
                values["cap_percent"] = _num(cap.group(1)) if cap else None
                if cap and values["rate_percent"] == values["cap_percent"] and not per:
                    values["rate_percent"] = None
            elif category == "change_procedure":
                values["in_writing"] = bool(_WRITING.search(text))
                d = re.search(_DAYS, text, re.I)
                values["days"] = int(d.group(1)) if d else None
            elif category == "notice_time_bar":
                d = re.search(_DAYS, text, re.I)
                values["days"] = int(d.group(1)) if d else None
                quote = _quote_for(unit, re.compile(r"\bnotice\b|deemed|waive", re.I))
            findings.append(_finding(category, unit, quote, values))
    return findings


def _flag(finding: dict[str, Any], code: str, severity: str, message: str) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "category": finding["category"],
        "message": message,
        "citations": finding["citations"],
    }


def risk_flags(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flags derived from findings; each cites the finding's sentence."""
    t = THRESHOLDS
    flags: list[dict[str, Any]] = []
    for f in findings:
        v = f["values"]
        cat = f["category"]
        if cat == "retention" and v.get("percent") is not None:
            pct = v["percent"]
            if pct > t["retention_pct_high"]:
                flags.append(_flag(f, "retention_high", "high", f"Retention of {pct:g} % is well above the usual 5 %."))
            elif pct > t["retention_pct_medium"]:
                flags.append(
                    _flag(f, "retention_above_usual", "medium", f"Retention of {pct:g} % is above the usual 5 %.")
                )
            if not v.get("release_terms"):
                flags.append(
                    _flag(
                        f,
                        "retention_no_release",
                        "medium",
                        "The retention clause says nothing about when it is released.",
                    )
                )
        elif cat == "payment_terms":
            if v.get("pay_when_paid"):
                flags.append(
                    _flag(
                        f,
                        "pay_when_paid",
                        "high",
                        "Payment depends on the paying party being paid first (pay-when-paid).",
                    )
                )
            days = v.get("days")
            if days is not None and days > t["payment_days_high"]:
                flags.append(_flag(f, "payment_slow", "high", f"Payment is due {days} days after the trigger."))
            elif days is not None and days > t["payment_days_medium"]:
                flags.append(_flag(f, "payment_slowish", "medium", f"Payment is due {days} days after the trigger."))
        elif cat == "liquidated_damages":
            if v.get("cap_percent") is None:
                flags.append(_flag(f, "ld_uncapped", "high", "No cap on liquidated damages is stated in this clause."))
            elif v["cap_percent"] > t["ld_cap_pct_medium"]:
                flags.append(
                    _flag(
                        f,
                        "ld_cap_high",
                        "medium",
                        f"Liquidated damages are capped at {v['cap_percent']:g} %, above the usual 10 %.",
                    )
                )
            rate = v.get("rate_percent")
            if rate is not None and (v.get("per") or "").startswith("day") and rate > t["ld_pct_per_day_medium"]:
                flags.append(_flag(f, "ld_rate_high", "medium", f"Liquidated damages accrue at {rate:g} % per day."))
        elif cat == "notice_time_bar" and v.get("days") is not None:
            days = v["days"]
            if days <= t["notice_days_high"]:
                flags.append(_flag(f, "time_bar_short", "high", f"A claim is lost unless notified within {days} days."))
            elif days <= t["notice_days_medium"]:
                flags.append(_flag(f, "time_bar", "medium", f"A claim is lost unless notified within {days} days."))
        elif cat == "termination_convenience":
            flags.append(_flag(f, "termination_convenience", "medium", "The contract can be ended for convenience."))
    order = {"high": 0, "medium": 1, "low": 2}
    flags.sort(key=lambda x: order.get(x["severity"], 3))
    return flags


def not_found(findings: list[dict[str, Any]]) -> list[str]:
    seen = {f["category"] for f in findings}
    return [c for c in CATEGORIES if c not in seen]
