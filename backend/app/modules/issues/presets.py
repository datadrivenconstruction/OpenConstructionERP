# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Country presets of the issues register (``core/country_data/issue_register.json``)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_PATH = Path(__file__).resolve().parents[2] / "core" / "country_data" / "issue_register.json"


@lru_cache(maxsize=1)
def presets() -> dict[str, dict[str, Any]]:
    """Every preset, keyed by ISO country code plus ``generic`` and ``custom``."""
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))["presets"]


def preset_for(country_code: str | None) -> dict[str, Any]:
    """The preset of a project's country, or ``generic``."""
    code = (country_code or "").strip().upper()
    if code == "UK":
        code = "GB"
    return presets().get(code) or presets()["generic"]


def week_bounds(as_of: date, week_start: int) -> tuple[date, date]:
    """First and last day of the working week containing ``as_of``."""
    offset = (as_of.isoweekday() - week_start) % 7
    start = as_of - timedelta(days=offset)
    return start, start + timedelta(days=6)
