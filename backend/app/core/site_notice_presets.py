# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Site notice presets per market: wording, fields, signature blocks, numbering.

Country-neutral engine over ``country_data/site_notice_presets.json``. A preset
names the document language, the remark fields it shows and requires, the
standard wording of each notice kind (title, intro, terms, closing and short
locked statements), the signature blocks and the number prefixes. A preset may
inherit another and overlay only what differs. An unknown code falls back to
the neutral ``ISO`` preset, never to another country's.

Standard library only. Nothing here may import from ``app.modules``.
"""

from __future__ import annotations

import copy
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

__all__ = [
    "DATA_PATH",
    "DEFAULT_PRESET",
    "NOTICE_KINDS",
    "all_presets",
    "get_preset",
    "kind_wording",
    "number_prefix",
    "photo_categories",
    "photo_remark",
    "preset_for_country",
    "preset_for_language",
    "required_fields",
]

DATA_PATH = Path(__file__).resolve().parent / "country_data" / "site_notice_presets.json"
DEFAULT_PRESET = "ISO"
NOTICE_KINDS: tuple[str, ...] = ("site_instruction", "nonconformance_notice", "stop_work_order", "defect_notice")
_LANGUAGE_PRESET = {"en": "ISO", "de": "DE", "fr": "FR", "ru": "RU"}


@lru_cache(maxsize=1)
def _raw() -> dict[str, Any]:
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


@lru_cache(maxsize=32)
def _resolved(code: str) -> dict[str, Any]:
    presets = _raw().get("presets") or {}
    chain: list[dict[str, Any]] = []
    seen: set[str] = set()
    current: str | None = code
    while current and current not in seen and current in presets:
        seen.add(current)
        chain.append(presets[current])
        current = presets[current].get("inherits")
    result: dict[str, Any] = {}
    for layer in reversed(chain):
        result = _merge(result, {k: v for k, v in layer.items() if k != "inherits"})
    result["code"] = code
    return result


def get_preset(code: str | None) -> dict[str, Any]:
    """The fully resolved preset *code* (inheritance applied); ``ISO`` when unknown.

    Returns a copy the caller may change.
    """
    key = (code or DEFAULT_PRESET).strip().upper()
    if key not in (_raw().get("presets") or {}):
        key = DEFAULT_PRESET
    return copy.deepcopy(_resolved(key))


def all_presets() -> list[dict[str, Any]]:
    """Every preset, resolved, in file order."""
    return [get_preset(code) for code in (_raw().get("presets") or {})]


def preset_for_country(country: str | None) -> str:
    """The preset code a project in *country* (ISO 3166 alpha-2) starts with."""
    wanted = (country or "").strip().upper()
    if wanted == "UK":
        wanted = "GB"
    for code, row in (_raw().get("presets") or {}).items():
        if wanted and row.get("country") == wanted:
            return code
    return DEFAULT_PRESET


def preset_for_language(lang: str | None) -> str:
    """The preset whose wording is the built-in text of a document language."""
    return _LANGUAGE_PRESET.get((lang or "en").split("-")[0].lower(), DEFAULT_PRESET)


def kind_wording(code: str | None, kind: str) -> dict[str, Any]:
    """``{title, intro, terms, closing, legal}`` of one notice kind in a preset."""
    return dict((get_preset(code).get("kinds") or {}).get(kind) or {})


def required_fields(code: str | None, kind: str) -> list[str]:
    """Remark fields a notice of *kind* may not be issued without under preset *code*."""
    return list((get_preset(code).get("required_fields") or {}).get(kind) or [])


def number_prefix(code: str | None, kind: str) -> str:
    """Register prefix of a notice kind, e.g. ``SI``."""
    return str((get_preset(code).get("number_prefix") or {}).get(kind) or "N")


def photo_categories() -> dict[str, list[str]]:
    """Defect categories with the lower-case words (any language) that point at them in photo tags or captions."""
    raw = _raw().get("photo_categories") or {}
    return {str(k): [str(w).lower() for w in v or []] for k, v in raw.items()}


def photo_remark(code: str | None, category: str) -> dict[str, Any]:
    """``{description, required_action, norm_terms}`` a photo of *category* drafts under preset *code*.

    Unknown categories use the preset's ``general`` template.
    """
    templates = get_preset(code).get("photo_remarks") or {}
    return dict(templates.get(category) or templates.get("general") or {})
