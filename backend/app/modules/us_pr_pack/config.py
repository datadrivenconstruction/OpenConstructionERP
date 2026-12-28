# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Regional configuration for Puerto Rico.

The national US layer (``app.modules.us_pack.config``) owns what is federal. This pack adds what a Puerto
Rico bid needs on top: municipal charges that a generic US set-up lacks, the shape of local rate data, and
the survey default. It declares ``vat_rates`` empty like the US pack: the IVU is a sales and use tax, not a
VAT, and is carried as a separate municipal charge kind below.

No municipal rate is shipped. The pack only names the charges (``local_charge_kinds``); the rates are entered,
sourced and reviewed in the ``local_charges`` module, and what is not there is reported as missing or
unverified instead of being guessed.
"""

from __future__ import annotations

from typing import Any

MUNICIPAL_CHARGE_KINDS: list[dict[str, Any]] = [
    {
        "code": "arbitrio_construccion",
        "name": "Construction excise (arbitrio de construccion)",
        "name_es": "Arbitrio de construccion",
        "default_base": "construction_cost",
        "statute_reference": "Codigo Municipal de Puerto Rico, Ley 107-2020 (arbitrios de construccion)",
        "effective_date": None,
    },
    {
        "code": "patente_municipal",
        "name": "Municipal licence tax (patente)",
        "name_es": "Patente municipal",
        "default_base": "gross_receipts",
        "statute_reference": "Codigo Municipal de Puerto Rico, Ley 107-2020 (patentes municipales)",
        "effective_date": None,
    },
    {
        "code": "ivu_municipal",
        "name": "Municipal share of the sales and use tax (IVU)",
        "name_es": "IVU municipal",
        "default_base": "taxable_sales",
        "statute_reference": "Codigo de Rentas Internas de Puerto Rico, Subtitulo DD (impuesto sobre ventas y uso)",
        "effective_date": None,
    },
]

CHARGE_BASES: tuple[str, ...] = ("construction_cost", "gross_receipts", "taxable_sales")

RATE_CATEGORIES: tuple[str, ...] = ("labor", "material", "equipment", "freight", "subcontractor")

PACK_CONFIG: dict[str, Any] = {
    "region_code": "US_PR",
    "subdivision_code": "US-PR",
    "subdivision_name": "Puerto Rico",
    "countries": ["PR"],
    "parent_pack": "oe_us_pack",
    "default_currency": "USD",
    "default_locale": "es-PR",
    "measurement_system": "imperial",
    "paper_size": "Letter",
    "date_format": "MM/DD/YYYY",
    "number_format": "1,234.56",
    "municipal_charge_kinds": MUNICIPAL_CHARGE_KINDS,
    # Read by the neutral local_charges module: the names it offers and expects for this country.
    "local_charge_kinds": MUNICIPAL_CHARGE_KINDS,
    "charge_bases": list(CHARGE_BASES),
    "estimating_data": {
        "categories": list(RATE_CATEGORIES),
        "required_fields": ["category", "description", "unit", "rate", "effective_date", "source", "geography"],
        "geography": "PR for island-wide, or a municipality slug",
        "benchmarks": "Verified historical bid lines are shown as benchmarks, never as a substitute for a current quote.",
    },
    "survey_defaults": {
        "horizontal_epsg": 32161,
        "name": "NAD83 / Puerto Rico & Virgin Islands (m)",
        "overridable": True,
        "applies_to": "new_projects",
    },
    "vat_rates": {},
}
