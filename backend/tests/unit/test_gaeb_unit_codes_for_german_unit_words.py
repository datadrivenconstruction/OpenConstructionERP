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


def test_the_qu_is_four_characters_as_the_official_schema_types_it() -> None:
    from app.modules.boq.units import GAEB_QU_MAX_CHARS, to_gaeb_qu

    # GAEB DA XML types <QU> as tgNormalizedString4; a longer unit text is cut, never widened.
    assert GAEB_QU_MAX_CHARS == 4
    assert [to_gaeb_qu(u) for u in ("m3/h", "pallets", "lsum", "")] == ["m3/h", "pall", "psch", ""]


def test_the_profile_schemas_hold_the_qu_to_four_characters() -> None:
    from pathlib import Path

    profile = Path(__file__).resolve().parents[2] / "app" / "modules" / "boq" / "gaeb_profile"
    for name in ("oce-gaeb-3.3-x83.xsd", "oce-gaeb-3.3-x84.xsd"):
        text = (profile / name).read_text(encoding="utf-8")
        start = text.index('<xs:simpleType name="UnitOfMeasure">')
        assert '<xs:maxLength value="4"/>' in text[start : start + 200], name
