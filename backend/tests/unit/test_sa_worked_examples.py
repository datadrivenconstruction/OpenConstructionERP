# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
"""The worked examples of docs/partner-packs/south-africa-calculations.md, run against the code."""

from __future__ import annotations

from decimal import Decimal

from app.modules.contracts.price_adjustment import compute_adjustment
from app.modules.sa_pack.config import PACK_CONFIG
from app.modules.sa_pack.service import score_pppfa


def test_cpap_haylett_example() -> None:
    weights = [("labour", "0.30"), ("plant", "0.10"), ("material", "0.40"), ("fuel", "0.20")]
    base = {"labour": 100, "plant": 100, "material": 100, "fuel": 100}
    current = {"labour": 108, "plant": 102, "material": 106, "fuel": 115}
    result = compute_adjustment("za_cpap_haylett", "2000000", weights, base, current)
    assert result.total == Decimal("136000.00")


def test_cpap_haylett_falling_indices_deduct() -> None:
    weights = [("labour", "0.30"), ("plant", "0.10"), ("material", "0.40"), ("fuel", "0.20")]
    base = {"labour": 100, "plant": 100, "material": 100, "fuel": 100}
    current = {"labour": 100, "plant": 100, "material": 90, "fuel": 100}
    assert compute_adjustment("za_cpap_haylett", "2000000", weights, base, current).total < 0


def test_pppfa_8020_example_preference_beats_price() -> None:
    a = score_pppfa(Decimal("10500000"), Decimal("10000000"), Decimal("18"))
    b = score_pppfa(Decimal("10000000"), Decimal("10000000"), Decimal("12"))
    assert (a["system"], a["price_points"], a["total_points"]) == ("80/20", "76.00", "94.00")
    assert (b["price_points"], b["total_points"]) == ("80.00", "92.00")
    assert Decimal(a["total_points"]) > Decimal(b["total_points"])


def test_pppfa_9010_example() -> None:
    r = score_pppfa(Decimal("73500000"), Decimal("70000000"), Decimal("8"), Decimal("80000000"))
    assert (r["system"], r["price_points"], r["total_points"]) == ("90/10", "85.50", "93.50")


def test_cidb_grade_ceilings_example() -> None:
    ceilings = {
        g["grade"]: g["tender_value_ceiling"]
        for g in PACK_CONFIG["contractor_grading"]["grade_value_ceilings_zar_indicative"]
    }
    tender = Decimal("8000000")
    assert Decimal(ceilings[4]) < tender <= Decimal(ceilings[5])
