"""Default display unit system for a project, decided by its country.

The list of imperial countries is data in ``country_data/unit_systems.json``.
The result is only a starting value: a project stores its own
``metadata.unit_system`` and a user can override the display per account.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_DATA_PATH = Path(__file__).parent / "country_data" / "unit_systems.json"


@lru_cache(maxsize=1)
def _imperial_countries() -> frozenset[str]:
    data = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    return frozenset(str(c).strip().upper() for c in data.get("imperial", []))


def default_unit_system(country_code: str | None) -> str:
    """Return ``"imperial"`` for a listed country, otherwise ``"metric"``.

    Args:
        country_code: ISO 3166-1 alpha-2 code; blank or unknown means metric.
    """
    code = (country_code or "").strip().upper()
    return "imperial" if code in _imperial_countries() else "metric"


__all__ = ["default_unit_system"]
