"""The estimate basis tells the estimator how a price was made; the client reads only the scope."""

from __future__ import annotations

from decimal import Decimal

from app.modules.estimate_basis.derivation import MarkupFact, MarkupPicture, _draft_markup_qualifications
from app.modules.offers.client_view import client_basis_texts


def _line(basis: str, text: str, **over) -> dict:
    return {"id": f"asm-{basis}", "text": text, "basis": basis, "source": "auto", "enabled": True, **over}


def test_drafted_markup_lines_never_reach_the_client() -> None:
    fact = MarkupFact(name="Overhead", category="overhead", markup_type="percentage", percentage=Decimal("9"))
    drafted = [q.to_dict() for q in _draft_markup_qualifications(MarkupPicture(lines=[fact]))]
    assert any("Overhead 9" in line["text"] for line in drafted)
    assert client_basis_texts(drafted) == []


def test_other_internal_lines_are_left_out_and_the_scope_is_printed() -> None:
    lines = [
        _line("provenance", "Of the estimate's value: 50.0% entered by hand."),
        _line("allowance", "Contingency of 40,000 EUR is included in the estimate total."),
        _line("preliminaries", "Preliminaries assumed: 90,000 EUR (4 items)."),
        _line("flag", "3 items carry no unit rate."),
        _line("flag", "Provisional sums are adjusted against actual cost.", id="asm-provisional"),
        _line("absent", "Landscaping is excluded."),
        _line("standard", "Work is carried out in normal hours."),
        _line("standard", "Switched off.", enabled=False),
    ]
    assert client_basis_texts(lines) == [
        "Provisional sums are adjusted against actual cost.",
        "Landscaping is excluded.",
        "Work is carried out in normal hours.",
    ]


def test_a_line_a_person_added_is_always_printed() -> None:
    line = _line("manual", "Crane by the client.", source="manual")
    assert client_basis_texts([line, {**line, "basis": "allowance"}]) == ["Crane by the client."] * 2
    assert client_basis_texts(None) == []
