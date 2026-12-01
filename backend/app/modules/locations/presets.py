# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Location coding presets read from ``core/country_data/location_presets.json``."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

PRESETS_PATH = Path(__file__).resolve().parents[2] / "core" / "country_data" / "location_presets.json"
DEFAULT_PRESET = "iso19650"
_NUMBER = re.compile(r"-?\d+")


@lru_cache(maxsize=1)
def load_presets() -> dict[str, dict[str, Any]]:
    """All presets keyed by code, without the ``_doc`` entry."""
    raw = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def get_preset(code: str | None) -> dict[str, Any]:
    """The preset for ``code``, falling back to the generic ISO 19650 one."""
    presets = load_presets()
    return presets.get(code or DEFAULT_PRESET) or presets[DEFAULT_PRESET]


def level_code(storey: str, preset: str | None = None) -> str:
    """Code for a model storey name under ``preset``; the cleaned name when no pattern matches."""
    name = (storey or "").strip()
    low = name.lower()
    match = _NUMBER.search(low)
    number = abs(int(match.group())) if match else None
    for pattern, template in get_preset(preset).get("level_codes", []):
        if not re.search(pattern, low):
            continue
        if "{n" not in template:
            return template
        if number is None:
            # A bare number code needs a number; a prefixed one ("B{n}") reads as the first.
            if template.startswith("{"):
                continue
            number = 1
        return template.format(n=number)
    cleaned = re.sub(r"[^0-9A-Za-zЀ-ӿ+-]+", "-", name).strip("-")
    return (cleaned or "LEVEL")[:64].upper()
