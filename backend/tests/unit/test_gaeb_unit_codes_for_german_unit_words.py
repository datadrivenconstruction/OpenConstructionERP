"""German unit words go out as their GAEB code instead of being cut to the 4-letter QU."""

from __future__ import annotations


def test_german_unit_words_are_written_as_their_gaeb_code_not_cut_to_four_letters() -> None:
    from app.modules.boq.units import to_gaeb_unit_code

    # "pauschal"[:4] is "paus", the Croatian lump-sum word; "Monat"[:4] reads "Mona".
    assert [to_gaeb_unit_code(u) for u in ("pauschal", "Stück", "Monat", "Woche", "Stunde")] == [
        "psch",
        "Stk",
        "Mo",
        "Wo",
        "h",
    ]
