"""Number grounding: answers must not state figures their data lacks; claims must trace to sources."""

from __future__ import annotations

from decimal import Decimal

from app.modules.mcp.grounding import extract_numbers, ground_claims, numeric_pool, untraced_numbers
from app.modules.mcp.provenance import EvidenceCheck, EvidenceRef

D = Decimal


def test_extract_skips_ids_dates_units_ordinals_and_quoted_names() -> None:
    text = "BOQ 'Level 3': 12 positions, total 1,234.50 EUR on 2026-12-07, 45% done, m3, 2.3.1, id 3fa85f64-5717-4562-b3fc-2c963f66afa6"
    assert extract_numbers(text) == [D("12"), D("1234.50"), D("45")]


def test_decimal_forms_are_equal_and_rounding_traces_to_its_source() -> None:
    assert untraced_numbers("total 100", {"t": "100.0000"}) == []
    assert untraced_numbers("area 12.5 m2", {"v": "12.4567"}) == []
    assert untraced_numbers("area 12.6 m2", {"v": "12.4567"}) == ["12.6"]


def test_counts_of_lists_are_traceable_and_invented_numbers_are_not() -> None:
    data = {"items": [1, 2, 3]}
    assert untraced_numbers("3 items", data) == []
    assert untraced_numbers("4 items", data) == ["4"]


def test_pool_holds_numbers_nested_in_strings_and_collections() -> None:
    pool = numeric_pool({"a": {"b": ["7", 8.5]}})
    assert {D("7"), D("8.5")} <= pool


def _check(kind: str, number: str | None, status: str = "verified") -> EvidenceCheck:
    return EvidenceCheck(EvidenceRef(kind=kind, id="x"), status, number=D(number) if number else None)  # type: ignore[arg-type]


def test_claim_matching_a_verified_source_is_grounded() -> None:
    report = ground_claims({"quantity": D("42.5")}, [_check("measurement", "42.5")])
    assert report.claims[0].status == "verified" and not report.ungrounded and report.level == "verified"


def test_claim_equal_to_the_sum_of_cited_measurements_is_grounded() -> None:
    report = ground_claims({"quantity": D("30")}, [_check("measurement", "10"), _check("measurement", "20")])
    assert report.claims[0].source == "sum of the cited measurements"


def test_claim_with_no_source_is_ungrounded() -> None:
    report = ground_claims({"quantity": D("99")}, [_check("measurement", "42.5")])
    assert [c.field for c in report.ungrounded] == ["quantity"]


def test_claim_resting_on_an_unverified_quote_is_flagged_not_refused() -> None:
    report = ground_claims({"unit_rate": D("120")}, [_check("sheet_text", "120", status="unverified")])
    assert not report.ungrounded and report.claims[0].status == "flagged" and report.level == "flagged"


def test_server_computed_value_grounds_a_claim() -> None:
    report = ground_claims({"quantity": D("12.5")}, [], computed={"quantity": D("12.5")})
    assert report.claims[0].status == "verified"


def test_rationale_numbers_must_trace_too() -> None:
    ok = ground_claims({"quantity": D("42.5")}, [_check("measurement", "42.5")], rationale="Walls total 42.5 m2")
    bad = ground_claims({"quantity": D("42.5")}, [_check("measurement", "42.5")], rationale="Walls total 77 m2")
    assert ok.untraced_in_rationale == [] and bad.untraced_in_rationale == ["77"]
