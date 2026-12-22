# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Lien-waiver forms by US state: which states prescribe them and how a request is prepared.

The registry names the statute and the prescribed form of each state; it does not bundle
statutory wording. Wording is legal text that counsel signs off per state, so it is read from
``lien_waiver_texts/<STATE>.json`` (``{"<form_key>": "<verbatim text>"}``) when that file exists,
and the prepared request says plainly that the statutory wording is missing when it does not.

``confidence`` is ``high`` where the form set was checked against the statute heading and
``check`` where it comes from public summaries and counsel should confirm before use. Nothing
here changes whether a payment is released: the gate reads the agreement flag; this layer says
which form a waiver should be on.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

#: The four types the platform stores. ``partial`` is the stored name of a progress waiver.
WAIVER_TYPES = ("conditional_partial", "unconditional_partial", "conditional_final", "unconditional_final")
_ALIASES = {"conditional_progress": "conditional_partial", "unconditional_progress": "unconditional_partial"}
_TEXT_DIR = Path(__file__).parent / "lien_waiver_texts"

_ALL = ("conditional", "unconditional")


def _state(
    statute: str, forms: dict[str, str], confidence: str, conditionalities: tuple[str, ...] = _ALL
) -> dict[str, Any]:
    return {
        "statute_reference": statute,
        "mandate": "statutory_form",
        "conditionalities": conditionalities,
        "forms": forms,
        "confidence": confidence,
    }


#: States whose statute prescribes the waiver form. A state absent here accepts any written waiver.
STATE_RULES: dict[str, dict[str, Any]] = {
    "AZ": _state("Ariz. Rev. Stat. 33-1008", {"progress": "33-1008", "final": "33-1008"}, "high"),
    "CA": _state(
        "Cal. Civ. Code 8120-8138",
        {
            "conditional_partial": "8132",
            "unconditional_partial": "8134",
            "conditional_final": "8136",
            "unconditional_final": "8138",
        },
        "high",
    ),
    "FL": _state("Fla. Stat. 713.20(4)", {"progress": "713.20(4)", "final": "713.20(4)"}, "check", ("conditional",)),
    "GA": _state(
        "O.C.G.A. 44-14-366", {"progress": "44-14-366(b)", "final": "44-14-366(c)"}, "check", ("conditional",)
    ),
    "MI": _state("Mich. Comp. Laws 570.1115", {"progress": "570.1115", "final": "570.1115"}, "check"),
    "MO": _state("Mo. Rev. Stat. 429.005", {"progress": "429.005", "final": "429.005"}, "check"),
    "MS": _state("Miss. Code 85-7-435", {"progress": "85-7-435", "final": "85-7-435"}, "check"),
    "NV": _state("Nev. Rev. Stat. 108.2457", {"progress": "108.2457", "final": "108.2457"}, "high"),
    "TX": _state(
        "Tex. Prop. Code 53.281-53.287",
        {
            "conditional_partial": "53.284(a)",
            "unconditional_partial": "53.284(b)",
            "conditional_final": "53.284(c)",
            "unconditional_final": "53.284(d)",
        },
        "high",
    ),
    "UT": _state("Utah Code 38-1a-802", {"progress": "38-1a-802", "final": "38-1a-802"}, "high"),
    "WY": _state("Wyo. Stat. 29-1-208", {"progress": "29-1-208", "final": "29-1-208"}, "check"),
}


def normalise_waiver_type(value: str) -> str:
    """Map the progress spelling onto the stored ``partial`` name; other values pass through."""
    return _ALIASES.get(value, value)


def state_code(subdivision_code: str | None) -> str | None:
    """``US-CA`` -> ``CA``; anything outside the US (or empty) -> ``None``."""
    code = (subdivision_code or "").strip().upper()
    prefix, _, state = code.partition("-")
    return state if prefix == "US" and len(state) == 2 else None


def rule_for(subdivision_code: str | None) -> dict[str, Any] | None:
    state = state_code(subdivision_code)
    return STATE_RULES.get(state) if state else None


def _scope(waiver_type: str) -> str:
    return "final" if waiver_type.endswith("_final") else "progress"


def form_reference(state: str, waiver_type: str) -> str | None:
    """Statute section of the prescribed form for a waiver type, or ``None`` when none is prescribed."""
    rule = STATE_RULES.get(state)
    if rule is None:
        return None
    waiver_type = normalise_waiver_type(waiver_type)
    if waiver_type not in WAIVER_TYPES:
        return None
    if rule["forms"].get(waiver_type):
        return rule["forms"][waiver_type]
    conditionality = waiver_type.split("_")[0]
    if conditionality not in rule["conditionalities"]:
        return None
    return rule["forms"].get(_scope(waiver_type))


def statutory_text(state: str, waiver_type: str) -> str | None:
    """Verbatim statutory wording from the drop-in file, or ``None`` while counsel has not supplied it."""
    path = _TEXT_DIR / f"{state}.json"
    if not path.is_file():
        return None
    try:
        texts = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return texts.get(normalise_waiver_type(waiver_type)) if isinstance(texts, dict) else None


def describe(subdivision_code: str | None) -> dict[str, Any]:
    """What the project's state requires of a waiver; a neutral answer outside the registry."""
    state = state_code(subdivision_code)
    rule = STATE_RULES.get(state) if state else None
    if rule is None:
        return {"state": state, "mandate": "none", "statute_reference": None, "forms": [], "confidence": None}
    forms = []
    for wtype in WAIVER_TYPES:
        ref = form_reference(state, wtype)
        if ref:
            forms.append(
                {
                    "waiver_type": wtype,
                    "section": ref,
                    "statutory_wording_available": statutory_text(state, wtype) is not None,
                }
            )
    return {
        "state": state,
        "mandate": rule["mandate"],
        "statute_reference": rule["statute_reference"],
        "forms": forms,
        "confidence": rule["confidence"],
    }


def build_request(
    subdivision_code: str | None,
    waiver_type: str,
    *,
    claimant: str,
    owner: str,
    project: str,
    amount: Decimal,
    currency: str,
    through_date: date | None,
    payment_ref: str = "",
) -> dict[str, Any]:
    """The waiver a subcontractor is asked to sign, filled from the pay application.

    A state that prescribes a form gets that form's reference and wording when the wording is on
    file; anywhere else the request is the neutral waiver with the same filled fields.
    """
    waiver_type = normalise_waiver_type(waiver_type)
    if waiver_type not in WAIVER_TYPES:
        raise ValueError(f"waiver_type must be one of {', '.join(WAIVER_TYPES)}")
    state = state_code(subdivision_code)
    section = form_reference(state, waiver_type) if state else None
    wording = statutory_text(state, waiver_type) if section and state else None
    warnings: list[str] = []
    if state in STATE_RULES and section is None:
        warnings.append("state_has_no_form_for_this_type")
    elif section and wording is None:
        warnings.append("statutory_wording_not_loaded")
    return {
        "waiver_type": waiver_type,
        "conditional": waiver_type.startswith("conditional"),
        "final": waiver_type.endswith("_final"),
        "state": state,
        "mandate": STATE_RULES[state]["mandate"] if state in STATE_RULES else "none",
        "statute_reference": STATE_RULES[state]["statute_reference"] if state in STATE_RULES else None,
        "form_section": section,
        "wording": wording,
        "fields": {
            "claimant": claimant,
            "owner": owner,
            "project": project,
            "amount": str(amount),
            "currency": currency,
            "through_date": through_date.isoformat() if through_date else None,
            "payment_reference": payment_ref,
        },
        "warnings": warnings,
    }
