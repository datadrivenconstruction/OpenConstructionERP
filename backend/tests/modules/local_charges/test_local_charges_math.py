# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Local-charge calculation. Every place and rate here is invented for the test."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.modules.local_charges.charge_math import (
    Bracket,
    ChargeRule,
    Place,
    bracket_problems,
    calculate_place,
    compute_amount,
    normalise,
    overlaps,
)

D = Decimal
ON = date(2026, 6, 1)
PLACE = Place("ZZ", "North", "Exampleton")
TIERS = (Bracket(D("15000000"), D("5")), Bracket(None, D("7")))


def _rule(**over: object) -> ChargeRule:
    fields: dict = {
        "id": "r1",
        "chain_id": "c1",
        "version": 1,
        "place": PLACE,
        "charge_code": "building_levy",
        "charge_name": "Building levy",
        "base": "construction_cost",
        "currency": "EUR",
        "method": "marginal",
        "valid_from": date(2026, 1, 1),
        "valid_until": None,
        "brackets": TIERS,
        "source_title": "Test ordinance 1",
        "reviewed": True,
    }
    return ChargeRule(**{**fields, **over})


def _calc(rules: list[ChargeRule], base: str = "18000000", on: date = ON, **kw: object) -> dict:
    return calculate_place(rules, PLACE, on, {"construction_cost": D(base)}, "EUR", **kw)


# ── The worked example ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("method", "base", "expected"),
    [
        ("whole_base", "18000000", "1260000.00"),
        ("marginal", "18000000", "960000.00"),
        ("whole_base", "14000000", "700000.00"),
        ("marginal", "14000000", "700000.00"),
        ("whole_base", "15000000", "750000.00"),
        ("marginal", "15000000", "750000.00"),
        ("whole_base", "15000000.01", "1050000.00"),
        ("marginal", "15000000.01", "750000.00"),
        ("whole_base", "0", "0.00"),
    ],
)
def test_worked_example(method: str, base: str, expected: str) -> None:
    assert compute_amount(_rule(method=method), D(base)).amount == D(expected)


def test_marginal_steps_show_each_bracket_and_add_up() -> None:
    got = compute_amount(_rule(), D("18000000"))
    assert [(s["on"], s["rate_pct"], s["amount"]) for s in got.steps] == [
        ("15000000", "5", "750000"),
        ("3000000", "7", "210000"),
    ]


def test_flat_and_fixed() -> None:
    assert compute_amount(_rule(method="flat", rate_pct=D("1.25"), brackets=()), D("1000")).amount == D("12.50")
    fixed = _rule(method="fixed", fixed_amount=D("340"), brackets=())
    assert compute_amount(fixed, D("5")).amount == D("340.00")
    assert compute_amount(fixed, D("0")).amount == D("340.00")


def test_exempt_amount_is_taken_off_before_the_brackets() -> None:
    # 18,000,000 less 3,000,000 leaves 15,000,000, which is still the first bracket.
    for method in ("whole_base", "marginal"):
        got = compute_amount(_rule(method=method, exempt_amount=D("3000000")), D("18000000"))
        assert got.chargeable == D("15000000")
        assert got.amount == D("750000.00")


def test_minimum_and_maximum() -> None:
    flat = {"method": "flat", "rate_pct": D("1"), "brackets": ()}
    low = compute_amount(_rule(**flat, minimum=D("100")), D("5000"))
    assert (low.amount, low.limited_by) == (D("100.00"), "minimum")
    high = compute_amount(_rule(**flat, maximum=D("200")), D("50000"))
    assert (high.amount, high.limited_by) == (D("200.00"), "maximum")
    # Nothing chargeable: a minimum must not turn an exempt job into a charge.
    assert compute_amount(_rule(**flat, minimum=D("100"), exempt_amount=D("9000")), D("5000")).amount == D("0.00")


def test_rounding_is_half_up_to_the_currency_unit() -> None:
    flat = {"method": "flat", "rate_pct": D("0.5"), "brackets": ()}
    assert compute_amount(_rule(**flat), D("101")).amount == D("0.51")  # 0.505
    assert str(compute_amount(_rule(**flat, currency="JPY"), D("300")).amount) == "2"  # 1.5


@pytest.mark.parametrize(
    "rule",
    [
        _rule(method=None),
        _rule(method="flat", brackets=(), rate_pct=None),
        _rule(method="fixed", brackets=(), fixed_amount=None),
        _rule(brackets=()),
        _rule(brackets=(Bracket(D("10"), D("5")),)),
    ],
)
def test_an_incomplete_rule_gives_no_amount(rule: ChargeRule) -> None:
    assert compute_amount(rule, D("100")) is None
    line = _calc([rule])["charges"][0]
    assert (line["status"], line["amount"]) == ("incomplete", None)


# ── Brackets ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("brackets", "problem"),
    [
        ((), "empty"),
        ((Bracket(D("10"), D("5")),), "open_top"),
        ((Bracket(None, D("5")), Bracket(None, D("7"))), "order"),
        ((Bracket(D("20"), D("5")), Bracket(D("10"), D("6")), Bracket(None, D("7"))), "order"),
        ((Bracket(D("10"), D("5")), Bracket(D("10"), D("6")), Bracket(None, D("7"))), "order"),
        ((Bracket(D("10"), None), Bracket(None, D("7"))), "rate"),
    ],
)
def test_bracket_problems(brackets: tuple[Bracket, ...], problem: str) -> None:
    assert problem in bracket_problems(brackets)


def test_a_complete_ladder_has_no_problems() -> None:
    assert bracket_problems(TIERS) == []


# ── Choosing the rule ───────────────────────────────────────────────────────


def test_no_rule_is_missing_and_never_zero() -> None:
    out = _calc([], expected=[("building_levy", "Building levy")])
    assert [(c["status"], c["amount"]) for c in out["charges"]] == [("missing", None)]
    assert out["complete"] is False
    assert out["total"] == "0.00"


def test_unreviewed_amount_is_provisional_and_outside_the_total() -> None:
    out = _calc([_rule(reviewed=False), _rule(id="r2", chain_id="c2", charge_code="permit", charge_name="Permit")])
    by = {c["charge_code"]: c for c in out["charges"]}
    assert by["building_levy"]["status"] == "provisional"
    assert by["building_levy"]["amount"] == "960000.00"
    assert out["total"] == "960000.00"
    assert out["provisional_total"] == "960000.00"
    assert out["complete"] is False


def test_two_rules_on_one_day_stop_without_an_amount() -> None:
    later = _rule(id="r2", chain_id="c2", valid_from=date(2026, 3, 1))
    out = _calc([_rule(), later])
    line = out["charges"][0]
    assert (line["status"], line["amount"]) == ("conflict", None)
    assert {r["rule_id"] for r in line["rules"]} == {"r1", "r2"}
    assert out["total"] == "0.00" and out["complete"] is False
    # Before the second one starts there is one rule, so there is an amount.
    assert _calc([_rule(), later], on=date(2026, 2, 1))["charges"][0]["status"] == "reviewed"


def test_the_same_charge_on_two_levels_is_a_conflict_not_a_guess() -> None:
    region = _rule(id="r2", chain_id="c2", place=Place("ZZ", "North", ""))
    assert _calc([_rule(), region])["charges"][0]["status"] == "conflict"


def test_an_unreviewed_duplicate_waits_beside_the_reviewed_amount() -> None:
    draft = _rule(id="r2", chain_id="c2", reviewed=False)
    for rules in ([_rule(), draft], [draft, _rule()]):
        out = _calc(rules)
        line = out["charges"][0]
        assert (line["status"], line["rule_id"], line["amount"]) == ("reviewed", "r1", "960000.00")
        assert [d["rule_id"] for d in line["duplicates"]] == ["r2"]
        assert out["total"] == "960000.00"
    # Without a reviewed one there is nothing to prefer.
    assert _calc([_rule(reviewed=False), draft])["charges"][0]["status"] == "conflict"


@pytest.mark.parametrize("site", [Place("ZZ"), Place("ZZ", "North"), Place("ZZ", "", "Exampleton")])
def test_a_rule_for_a_narrower_place_asks_for_the_place(site: Place) -> None:
    bases = {"construction_cost": D("18000000")}
    out = calculate_place([_rule()], site, ON, bases, "EUR")
    line = out["charges"][0]
    assert (line["status"], line["amount"], line["rules"][0]["rule_id"]) == ("place_incomplete", None, "r1")
    assert out["complete"] is False
    # The wider rule might be one of two for this site, so its amount is not certain either.
    wide = _rule(id="r2", chain_id="c2", place=Place("ZZ"))
    line = calculate_place([_rule(), wide], site, ON, bases, "EUR")["charges"][0]
    assert (line["status"], len(line["rules"])) == ("place_incomplete", 2)
    # An unreviewed narrower rule cannot take a reviewed amount away; it is only named.
    line = calculate_place([_rule(reviewed=False), wide], site, ON, bases, "EUR")["charges"][0]
    assert (line["status"], [d["rule_id"] for d in line["duplicates"]]) == ("reviewed", ["r1"])


def test_a_rule_for_another_municipality_does_not_ask_for_the_region() -> None:
    assert calculate_place([_rule()], Place("ZZ", "", "Otherville"), ON, {}, "EUR")["charges"] == []


def test_wider_places_apply_and_other_places_do_not() -> None:
    region = _rule(id="r2", chain_id="c2", place=Place("ZZ", "North", ""), charge_code="permit", charge_name="Permit")
    other = _rule(id="r3", chain_id="c3", place=Place("ZZ", "North", "Otherville"))
    out = _calc([region, other])
    assert [c["charge_code"] for c in out["charges"]] == ["permit"]


def test_place_and_charge_names_are_compared_without_accents_or_case() -> None:
    assert normalise("  Santa  María ") == "santa-maria"
    assert normalise("St. John's") == "st-john-s"
    assert normalise("東京都") == "東京都"
    rule = _rule(place=Place("zz", "NORTH", "Exámpleton"))
    assert _calc([rule])["charges"][0]["status"] == "reviewed"


# ── Versions ────────────────────────────────────────────────────────────────


def test_a_reviewed_new_version_replaces_the_old_one_from_its_first_day() -> None:
    v2 = _rule(id="r2", version=2, method="whole_base", valid_from=date(2026, 5, 1))
    assert _calc([_rule(), v2])["charges"][0]["amount"] == "1260000.00"
    before = _calc([_rule(), v2], on=date(2026, 4, 30))["charges"][0]
    assert (before["rule_id"], before["amount"]) == ("r1", "960000.00")


def test_an_unreviewed_new_version_waits_beside_the_reviewed_one() -> None:
    v2 = _rule(id="r2", version=2, method="whole_base", reviewed=False)
    line = _calc([_rule(), v2])["charges"][0]
    assert (line["status"], line["rule_id"], line["amount"]) == ("reviewed", "r1", "960000.00")
    assert line["pending_rule_id"] == "r2"


def test_a_repealed_version_does_not_bring_the_old_rate_back() -> None:
    v2 = _rule(id="r2", version=2, valid_from=date(2026, 2, 1), valid_until=date(2026, 3, 31))
    out = _calc([_rule(), v2], expected=[("building_levy", "Building levy")])
    line = out["charges"][0]
    assert (line["status"], line["amount"], [r["rule_id"] for r in line["rules"]]) == ("expired", None, ["r2"])


def test_a_charge_that_ran_out_is_reported_and_keeps_the_result_open() -> None:
    ended = _rule(id="r2", chain_id="c2", charge_code="permit", valid_until=date(2026, 3, 31))
    out = _calc([_rule(), ended])
    assert {c["charge_code"]: c["status"] for c in out["charges"]} == {"building_levy": "reviewed", "permit": "expired"}
    assert (out["total"], out["complete"]) == ("960000.00", False)
    # A successor entered as its own charge settles it, and a rule that has not started says nothing.
    follows = _rule(id="r3", chain_id="c3", charge_code="permit", valid_from=date(2026, 4, 1))
    assert _calc([_rule(), ended, follows])["complete"] is True
    assert _calc([_rule(valid_from=date(2026, 7, 1))])["charges"] == []


def test_a_withdrawn_rule_is_ignored() -> None:
    assert _calc([_rule(), _rule(id="r2", chain_id="c2", withdrawn=True)])["charges"][0]["status"] == "reviewed"


@pytest.mark.parametrize(("on", "count"), [(date(2025, 12, 31), 0), (date(2026, 1, 1), 1), (date(2026, 12, 31), 1)])
def test_first_and_last_day_count(on: date, count: int) -> None:
    rule = _rule(valid_until=date(2026, 12, 31))
    assert len(_calc([rule], on=on)["charges"]) == count
    assert _calc([rule], on=date(2027, 1, 1))["charges"][0]["status"] == "expired"


# ── Inputs ──────────────────────────────────────────────────────────────────


def test_a_base_nobody_gave_is_not_read_as_zero() -> None:
    line = _calc([_rule(base="gross_receipts")])["charges"][0]
    assert (line["status"], line["amount"]) == ("base_missing", None)


def test_another_currency_gives_no_amount() -> None:
    line = _calc([_rule(currency="USD")])["charges"][0]
    assert (line["status"], line["amount"]) == ("currency", None)


def test_a_listed_exemption_zeroes_the_charge_and_an_unlisted_one_does_not() -> None:
    rule = _rule(exemptions=("Public housing",))
    out = _calc([rule], exemptions=["public housing"])
    assert (out["charges"][0]["status"], out["charges"][0]["amount"]) == ("exempt", "0.00")
    assert out["complete"] is True
    assert _calc([rule], exemptions=["made up"])["charges"][0]["status"] == "reviewed"
    # Nobody has checked the list on an unreviewed rule, so it cannot settle the charge.
    draft = _calc([_rule(exemptions=("Public housing",), reviewed=False)], exemptions=["public housing"])
    assert draft["charges"][0]["status"] == "provisional" and draft["complete"] is False


# ── Overlaps ────────────────────────────────────────────────────────────────


def test_overlaps_finds_only_real_ones() -> None:
    rows = [
        _rule(valid_until=date(2026, 6, 30)),
        _rule(id="r2", chain_id="c2", valid_from=date(2026, 6, 30)),
        _rule(id="r3", chain_id="c3", charge_code="permit"),
        _rule(id="r4", chain_id="c4", place=Place("ZZ", "North", "Otherville")),
        _rule(id="r5", chain_id="c2", version=2, valid_from=date(2026, 8, 1)),
    ]
    assert {frozenset((a.id, b.id)) for a, b in overlaps(rows)} == {frozenset(("r1", "r2"))}
    rows[1] = _rule(id="r2", chain_id="c2", valid_from=date(2026, 7, 1))
    assert overlaps(rows) == []


def test_overlap_respects_the_day_a_newer_version_takes_over() -> None:
    # c1 v1 is open-ended but v2 closes the charge in March; c2 starts in April.
    v2 = _rule(id="r2", version=2, valid_from=date(2026, 2, 1), valid_until=date(2026, 3, 31))
    other = _rule(id="r3", chain_id="c2", valid_from=date(2026, 4, 1))
    assert overlaps([_rule(), v2, other]) == []
