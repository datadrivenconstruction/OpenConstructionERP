"""Indonesia: PPN 12% on a DPP of 11/12 (PMK 131/2024), filed at its 11% effective rate."""

from __future__ import annotations

import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

from app.core.tax import get_vat_rate

_SEED = Path(__file__).resolve().parents[2] / "app/modules/i18n_foundation/seed_data/tax_configurations.json"


def _id_rows() -> dict[str, dict]:
    rows = json.loads(_SEED.read_text(encoding="utf-8"))
    return {r["tax_code"]: r for r in rows if r["country_code"] == "ID"}


def test_the_default_row_charges_twelve_percent_of_eleven_twelfths() -> None:
    row = _id_rows()["PPN"]
    meta = row["metadata"]
    assert row["is_default"] is True
    effective = Fraction(meta["nominal_rate_pct"]) * Fraction(meta["taxable_base_fraction"])
    assert Decimal(row["rate_pct"]) == Decimal(effective.numerator) / Decimal(effective.denominator) == Decimal("11")
    assert meta["review"]["status"] == "needs_expert_review"


def test_luxury_goods_pay_the_full_twelve_percent() -> None:
    row = _id_rows()["PPN_LUX"]
    assert row["is_default"] is False
    assert Decimal(row["rate_pct"]) == Decimal("12")


def test_the_core_table_answers_the_effective_rate() -> None:
    assert get_vat_rate("ID") == Decimal("0.11")
