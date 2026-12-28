# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Puerto Rico pack: municipal charges kept apart, dated local rates, survey default."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.regional_packs import packs_for_country
from app.modules.local_charges.charge_math import Bracket, ChargeRule, Place
from app.modules.survey_core import crs as crs_lib
from app.modules.us_pr_pack import municipal, rates
from app.modules.us_pr_pack.config import PACK_CONFIG

D = Decimal
crs_lib.load_survey_reference()
ON = date(2026, 6, 1)


def _rule(**over: object) -> ChargeRule:
    """An invented rate; no real one belongs in the repository."""
    fields: dict = {
        "id": "r1",
        "chain_id": "c1",
        "version": 1,
        "place": Place("PR", "", "San Juan"),
        "charge_code": "arbitrio_construccion",
        "charge_name": "Arbitrio",
        "base": "construction_cost",
        "currency": "USD",
        "method": "flat",
        "rate_pct": D("3.0"),
        "valid_from": date(2025, 1, 1),
        "exemptions": ("public_housing",),
        "source_title": "Ordenanza de prueba 1, serie 2024-25",
        "reviewed": True,
    }
    return ChargeRule(**{**fields, **over})


def _arbitrio(rules: list[ChargeRule], on: date = ON, base: str = "1000", **kw: object) -> dict:
    out = municipal.calculate_all("san-juan", {"construction_cost": D(base)}, on, rules=rules, **kw)
    return next(c for c in out["charges"] if c["charge"] == "arbitrio_construccion")


def test_pack_identity_and_survey_default() -> None:
    assert PACK_CONFIG["region_code"] == "US_PR"
    assert PACK_CONFIG["countries"] == ["PR"]
    assert PACK_CONFIG["parent_pack"] == "oe_us_pack"
    assert PACK_CONFIG["default_currency"] == "USD"
    assert PACK_CONFIG["vat_rates"] == {}
    assert PACK_CONFIG["survey_defaults"]["horizontal_epsg"] == 32161
    assert [c["code"] for c in PACK_CONFIG["municipal_charge_kinds"]] == [
        "arbitrio_construccion",
        "patente_municipal",
        "ivu_municipal",
    ]


def test_pack_is_reachable_by_country_only_for_puerto_rico() -> None:
    assert [c["region_code"] for c in packs_for_country("PR")] == ["US_PR"]
    assert "US_PR" not in [c["region_code"] for c in packs_for_country("US")]


@pytest.mark.parametrize(
    ("markets", "expected"),
    [(["PR"], 32161), (["US", "PR"], 32161), (["US"], None), (["DE"], None), (["*"], None), ([], None)],
)
def test_survey_default_only_when_the_pack_is_selected(markets: list[str], expected: int | None) -> None:
    got = crs_lib.pack_default_epsg(markets)
    assert (got[0] if got else None) == expected


def test_epsg_32161_is_known_to_the_reference() -> None:
    assert crs_lib.describe(32161).unit == "metre"
    assert any(s.epsg == 32161 for s, c in crs_lib.national_crs_for(["PR"]))


def test_the_pack_offers_its_charge_names_to_the_neutral_module() -> None:
    assert PACK_CONFIG["local_charge_kinds"] is PACK_CONFIG["municipal_charge_kinds"]


def test_missing_rule_is_flagged_not_guessed() -> None:
    out = municipal.calculate_all("ponce", {"gross_receipts": D("100000")}, ON, rules=[_rule()])
    assert [(c["status"], c["amount"], c["rate_pct"]) for c in out["charges"]] == [("missing", None, None)] * 3
    assert out["needs_review"] == ["arbitrio_construccion", "patente_municipal", "ivu_municipal"]


def test_verified_rule_computes_and_charges_stay_separate() -> None:
    patente = _rule(id="r2", chain_id="c2", charge_code="patente_municipal", rate_pct=D("0.5"), base="gross_receipts")
    out = municipal.calculate_all(
        "san-juan", {"construction_cost": D("1000000"), "gross_receipts": D("400000")}, ON, rules=[_rule(), patente]
    )
    by = {c["charge"]: c for c in out["charges"]}
    assert by["arbitrio_construccion"]["amount"] == "30000.00"
    assert by["arbitrio_construccion"]["rate_pct"] == "3"
    assert by["arbitrio_construccion"]["source_ordinance"] == "Ordenanza de prueba 1, serie 2024-25"
    assert by["patente_municipal"]["amount"] == "2000.00"
    assert by["ivu_municipal"]["status"] == "missing"
    assert out["total_verified"] == "32000.00"


def test_unverified_rule_gives_no_amount() -> None:
    r = _arbitrio([_rule(reviewed=False)])
    assert r["status"] == "unverified" and r["amount"] is None
    assert r["indicative_amount"] == "30.00"


def test_effective_dates_select_the_rule() -> None:
    old = _rule(id="r0", chain_id="c0", rate_pct=D("2"), valid_from=date(2020, 1, 1), valid_until=date(2024, 12, 31))
    assert _arbitrio([old, _rule()], date(2024, 6, 1))["amount"] == "20.00"
    assert _arbitrio([old, _rule()], date(2026, 6, 1))["amount"] == "30.00"
    assert _arbitrio([old, _rule()], date(2019, 6, 1))["status"] == "missing"


def test_two_rules_on_one_day_stop_instead_of_the_later_one_winning() -> None:
    r = _arbitrio([_rule(), _rule(id="r2", chain_id="c2", rate_pct=D("5"), valid_from=date(2026, 1, 1))])
    assert (r["status"], r["amount"], len(r["rules"])) == ("conflict", None, 2)


def test_a_bracketed_rule_explains_itself_by_steps() -> None:
    ladder = _rule(method="marginal", rate_pct=None, brackets=(Bracket(D("600"), D("5")), Bracket(None, D("7"))))
    r = _arbitrio([ladder])
    assert (r["amount"], r["rate_pct"], len(r["steps"])) == ("58.00", None, 2)


def test_declared_exemption_zeroes_the_charge() -> None:
    r = _arbitrio([_rule()], exemptions=["public_housing"])
    assert r["status"] == "exempt" and r["amount"] == "0.00"
    r = _arbitrio([_rule()], exemptions=["made_up"])
    assert r["status"] == "verified" and r["amount"] == "30.00"


def test_a_rule_for_a_region_needs_the_region() -> None:
    rule = _rule(place=Place("PR", "North", "San Juan"))
    r = _arbitrio([rule])
    assert (r["status"], r["amount"], len(r["rules"])) == ("place_incomplete", None, 1)
    assert _arbitrio([rule], region="north")["amount"] == "30.00"


def test_an_override_without_its_base_is_not_zero() -> None:
    ov = {"rate_pct": "1.5", "reviewed_by": "u1", "source_ordinance": "Ord. 7"}
    out = municipal.calculate_all("san-juan", {}, ON, rules=[], overrides={"arbitrio_construccion": ov})
    assert (out["charges"][0]["status"], out["charges"][0]["amount"]) == ("base_missing", None)
    assert "arbitrio_construccion" in out["needs_review"]


def test_reviewed_override_wins_and_needs_a_reviewer_and_source() -> None:
    ov = {"rate_pct": "1.5", "reviewed_by": "ana", "source_ordinance": "Ord. 7"}
    r = _arbitrio([_rule()], overrides={"arbitrio_construccion": ov})
    assert r["status"] == "override" and r["amount"] == "15.00" and r["source_ordinance"] == "Ord. 7"
    with pytest.raises(ValueError, match="an override needs"):
        _arbitrio([_rule()], overrides={"arbitrio_construccion": {"rate_pct": "1"}})
    with pytest.raises(ValueError, match="unknown municipal charge"):
        _arbitrio([_rule()], overrides={"made_up": ov})


def test_the_pack_ships_no_rate() -> None:
    assert municipal.shipped_rules() == []


def test_rate_rows_are_validated_and_keep_source_and_geography() -> None:
    good = {
        "category": "labor",
        "description": "Peon",
        "unit": "h",
        "rate": "14.50",
        "currency": "USD",
        "effective_date": "2026-03-01",
        "source": "Vendor list 2026-03",
        "geography": "san-juan",
    }
    bad = [
        {**good, "category": "gold"},
        {**good, "source": ""},
        {**good, "rate": "-1"},
        {**good, "effective_date": "03/2026"},
        {k: v for k, v in good.items() if k != "geography"},
    ]
    accepted, rejected = rates.normalize_rows([good, *bad])
    assert len(accepted) == 1 and len(rejected) == 5
    assert accepted[0]["geography"] == "san-juan" and accepted[0]["rate"] == "14.50"
    assert {i for r in rejected for i in [r["index"]]} == {1, 2, 3, 4, 5}


def test_latest_rate_prefers_local_geography_then_island_wide() -> None:
    rows = [
        {
            "category": "material",
            "description": "Cement",
            "unit": "bag",
            "rate": "10",
            "currency": "USD",
            "effective_date": "2026-01-01",
            "source": "s",
            "geography": "PR",
        },
        {
            "category": "material",
            "description": "Cement",
            "unit": "bag",
            "rate": "11",
            "currency": "USD",
            "effective_date": "2026-02-01",
            "source": "s",
            "geography": "ponce",
        },
        {
            "category": "material",
            "description": "Cement",
            "unit": "bag",
            "rate": "12",
            "currency": "USD",
            "effective_date": "2027-01-01",
            "source": "s",
            "geography": "ponce",
        },
    ]
    acc, _ = rates.normalize_rows(rows)
    assert rates.latest_rate(acc, "material", "cement", "bag", date(2026, 6, 1), "ponce")["rate"] == "11"
    assert rates.latest_rate(acc, "material", "cement", "bag", date(2026, 6, 1), "arecibo")["rate"] == "10"
    assert rates.latest_rate(acc, "material", "cement", "bag", date(2025, 6, 1), "ponce") is None


def test_historical_bid_lines_are_benchmarks_not_quotes() -> None:
    lines = [
        {
            "description": "Cement",
            "unit": "bag",
            "unit_price": "9.8",
            "currency": "USD",
            "verified": True,
            "source": "Bid tab 1",
        },
        {
            "description": "Cement",
            "unit": "bag",
            "unit_price": "99",
            "currency": "USD",
            "verified": False,
            "source": "Bid tab 2",
        },
        {
            "description": "Cement",
            "unit": "kg",
            "unit_price": "1",
            "currency": "USD",
            "verified": True,
            "source": "Bid tab 3",
        },
        {
            "description": "Cement",
            "unit": "bag",
            "unit_price": "9",
            "currency": "EUR",
            "verified": True,
            "source": "Bid tab 4",
        },
    ]
    out = rates.benchmarks_from_bid_lines(lines, "Cement", "bag", "USD")
    assert [b["source"] for b in out] == ["Bid tab 1"]
    assert out[0]["kind"] == "benchmark" and out[0]["substitute_for_quote"] is False
