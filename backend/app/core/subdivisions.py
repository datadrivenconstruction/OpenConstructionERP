"""Subdivisions (states, provinces) a project can be placed in, per country.

The lists are data in ``country_data/subdivisions.json`` (ISO 3166-2 codes and
names). A country with no row has no subdivision field in the project forms.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_DATA_PATH = Path(__file__).parent / "country_data" / "subdivisions.json"


@lru_cache(maxsize=1)
def _table() -> dict[str, tuple[dict[str, str], ...]]:
    data = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    return {
        str(cc).strip().upper(): tuple({"code": r["code"], "name": r["name"]} for r in rows)
        for cc, rows in data.get("countries", {}).items()
    }


def subdivisions_for(country_code: str | None) -> list[dict[str, str]]:
    """Return ``[{"code", "name"}]`` for a country, empty when none are listed."""
    code = (country_code or "").strip().upper()
    return [dict(r) for r in _table().get(code, ())]


__all__ = ["subdivisions_for"]
