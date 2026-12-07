"""Delta ledger: per condition quantities and per position money between two revisions."""

from __future__ import annotations

from app.modules.takeoff.revision_ledger import build_ledger


def row(change, old, new, *, group="Walls", unit="m2", pid="p1", deduction=False, review="confirmed", carry=None):
    return {
        "change_type": change,
        "old_value": old,
        "new_value": new,
        "group_name": group,
        "measurement_unit": unit,
        "linked_boq_position_id": pid,
        "is_deduction": deduction,
        "review_status": review,
        "carry_status": carry,
    }


RATES = {"p1": ("10.00", "EUR"), "p2": ("2.5", "EUR"), "p3": ("100", "USD")}
POS = {"p1": {"ordinal": "01.01", "description": "Wall", "unit": "m2", "quantity": "100"}}


def pos(ledger, pid):
    return next(p for p in ledger["positions"] if p["position_id"] == pid)


def test_added_and_removed_rows_are_priced_not_only_modified():
    led = build_ledger(
        [row("added", None, 12.0), row("removed", 5.0, None), row("modified", 20.0, 26.0)], POS, RATES
    )
    p = pos(led, "p1")
    assert p["old_quantity"] == "25.0000" and p["new_quantity"] == "38.0000"
    assert p["delta_quantity"] == "13.0000"
    assert p["cost_impact"] == "130.00" and p["cost_currency"] == "EUR"
    assert led["totals"] == [{"currency": "EUR", "cost_impact": "130.00"}]


def test_deduction_subtracts_and_is_priced_with_the_opposite_sign():
    led = build_ledger([row("modified", 4.0, 6.0, deduction=True)], POS, RATES)
    p = pos(led, "p1")
    assert p["delta_quantity"] == "-2.0000"
    assert p["cost_impact"] == "-20.00"
    cond = led["conditions"][0]
    assert cond["delta_quantity"] == "-2.0000" and cond["cost_impact"] == "-20.00"


def test_units_are_never_summed_across_a_condition_or_a_position():
    rows = [row("modified", 10.0, 12.0, unit="m2"), row("modified", 5.0, 6.0, unit="m")]
    led = build_ledger(rows, POS, RATES)
    assert sorted((c["unit"], c["delta_quantity"]) for c in led["conditions"]) == [("m", "1.0000"), ("m2", "2.0000")]
    p = pos(led, "p1")
    assert p["mixed_units"] is True and p["cost_impact"] is None
    assert led["totals"] == [] and led["unpriced_positions"] == 1


def test_currencies_are_never_blended():
    rows = [row("added", None, 1.0, pid="p1"), row("added", None, 1.0, pid="p3", group="Slab")]
    led = build_ledger(rows, POS, RATES)
    assert {t["currency"]: t["cost_impact"] for t in led["totals"]} == {"EUR": "10.00", "USD": "100.00"}


def test_unchanged_rows_cost_nothing_and_unlinked_rows_are_unpriced():
    rows = [row("unchanged", 5.0, 5.0), row("added", None, 3.0, pid=None, group="Loose")]
    led = build_ledger(rows, POS, RATES)
    walls = next(c for c in led["conditions"] if c["group_name"] == "Walls")
    assert walls["unchanged"] == 1 and walls["cost_impact"] is None
    loose = next(c for c in led["conditions"] if c["group_name"] == "Loose")
    assert loose["unpriced_rows"] == 1 and loose["cost_impact"] is None
    assert led["totals"] == [] and led["changed_rows"] == 1


def test_missing_zero_or_garbage_rate_leaves_the_position_unpriced():
    for rate in (None, "0", "n/a", ""):
        led = build_ledger([row("added", None, 3.0)], POS, {"p1": (rate, "EUR")})
        assert pos(led, "p1")["cost_impact"] is None, rate


def test_unaccepted_ai_proposals_are_not_a_quantity_of_either_revision():
    led = build_ledger([row("added", None, 9.0, review="proposed")], POS, RATES)
    assert led["positions"] == [] and led["conditions"] == []


def test_carried_pending_is_counted_per_position():
    led = build_ledger([row("modified", 1.0, 2.0, carry="needs_review"), row("modified", 1.0, 2.0)], POS, RATES)
    assert pos(led, "p1")["carried_pending"] == 1


def test_decimal_exactness_no_float_drift():
    rows = [row("modified", 0.1, 0.3), row("modified", 0.2, 0.4)]
    led = build_ledger(rows, POS, {"p1": ("0.01", "EUR")})
    assert pos(led, "p1")["delta_quantity"] == "0.4000" and pos(led, "p1")["cost_impact"] == "0.00"


def test_empty_input():
    assert build_ledger([])["conditions"] == []
