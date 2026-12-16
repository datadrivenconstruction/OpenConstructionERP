# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Regional data shared by the WAEMU/UEMOA states and the OHADA treaty states.

The data lives in ``country_data/uemoa_ohada.json``. A national pack for one
member (Senegal first) composes it with its own rows, and a neighbour pack
reuses it instead of copying it: the XOF peg, the VAT directive bands, the
SYSCOHADA account classes and the OHADA trade register number shape are the
same across the member states. Nothing here names a national rate.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

__all__ = [
    "is_ohada",
    "is_uemoa",
    "ohada_members",
    "rccm_pattern",
    "reduced_rate_band",
    "standard_rate_band",
    "uemoa_members",
    "xof_per_eur",
]

DATA_PATH = Path(__file__).resolve().parent / "country_data" / "uemoa_ohada.json"


@lru_cache(maxsize=1)
def _data() -> dict[str, Any]:
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def uemoa_members() -> tuple[str, ...]:
    """ISO 3166-1 alpha-2 codes of the WAEMU/UEMOA member states."""
    return tuple(_data()["uemoa"]["members"])


def ohada_members() -> tuple[str, ...]:
    """ISO 3166-1 alpha-2 codes of the OHADA treaty states (SYSCOHADA applies)."""
    return tuple(_data()["ohada"]["members"])


def is_uemoa(country: str | None) -> bool:
    """Whether the country is a WAEMU/UEMOA member; case and spaces are ignored."""
    return (country or "").strip().upper() in uemoa_members()


def is_ohada(country: str | None) -> bool:
    """Whether the country is an OHADA treaty state; case and spaces are ignored."""
    return (country or "").strip().upper() in ohada_members()


def xof_per_eur() -> Decimal:
    """The fixed parity: XOF for one euro."""
    return Decimal(_data()["uemoa"]["peg"]["xof_per_eur"])


def _band(key: str) -> tuple[Decimal, Decimal]:
    low, high = _data()["uemoa"]["vat_directive"][key]
    return Decimal(low), Decimal(high)


def standard_rate_band() -> tuple[Decimal, Decimal]:
    """Lowest and highest standard VAT rate in percent the directive allows."""
    return _band("standard_rate_band_pct")


def reduced_rate_band() -> tuple[Decimal, Decimal]:
    """Lowest and highest reduced VAT rate in percent the directive allows."""
    return _band("reduced_rate_band_pct")


def rccm_pattern() -> re.Pattern[str]:
    """Full-match pattern of a normalised OHADA RCCM number (separators removed, upper case)."""
    return re.compile(_data()["ohada"]["rccm"]["pattern"])
