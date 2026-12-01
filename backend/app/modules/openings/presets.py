# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Fire-rating and penetration-seal presets per market, read from country data.

The core never names a country's classes: they live in
``app/core/country_data/opening_fire_ratings.json`` and a project may replace both
lists in its opening settings.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

PRESETS_PATH = Path(__file__).resolve().parents[2] / "core" / "country_data" / "opening_fire_ratings.json"
GENERIC = "ISO"
CUSTOM = "CUSTOM"
_ALIASES = {"UK": "GB"}


@lru_cache(maxsize=1)
def load_presets() -> dict[str, dict[str, Any]]:
    """Every preset keyed by its code; ``_doc`` and other underscore keys are dropped."""
    raw = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
    return {code: value for code, value in raw.items() if not code.startswith("_")}


def preset_code(code: str | None) -> str:
    """Normalise a country or preset code to a known preset; unknown codes read the generic one."""
    key = (code or "").strip().upper()
    key = _ALIASES.get(key, key)
    return key if key in load_presets() else GENERIC


def effective_preset(
    preset: str | None,
    country: str | None,
    *,
    fire_rating_classes: list | None = None,
    seal_systems: list | None = None,
) -> dict[str, Any]:
    """The preset a project uses: its chosen code, else its country, with its own lists on top."""
    code = preset_code(preset or country)
    base = load_presets()[code]
    return {
        "code": code,
        "name": base.get("name", code),
        "fire_standard": base.get("fire_standard", ""),
        "rating_format": base.get("rating_format", ""),
        "classes": list(fire_rating_classes) if fire_rating_classes is not None else list(base.get("classes", [])),
        "seal_standards": list(seal_systems) if seal_systems is not None else list(base.get("seal_standards", [])),
        "status": base.get("status", "to_verify"),
        "overridden": fire_rating_classes is not None or seal_systems is not None,
    }


def list_presets() -> list[dict[str, Any]]:
    """Code and name of every preset, generic first and custom last."""
    presets = load_presets()
    order = [GENERIC, *sorted(c for c in presets if c not in (GENERIC, CUSTOM)), CUSTOM]
    return [{"code": c, "name": presets[c].get("name", c)} for c in order if c in presets]
