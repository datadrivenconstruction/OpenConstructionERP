# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bar-mark callouts read from drawing text, in the notations drawings actually use."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.modules.rebar_schedule.bar_marks import normalize_text, parse_bar_marks, suggest_from_entities

D = Decimal


def _one(text: str):
    found = parse_bar_marks(text)
    assert len(found) == 1, f"{text!r} gave {found}"
    return found[0]


@pytest.mark.parametrize(
    ("text", "count", "dia", "spacing", "length", "mark"),
    [
        # UK and Indian high-yield callouts, count before the bar, spacing after a dash or @
        ("12 T16-200", 12, "16", "200", None, None),
        ("12T16-200", 12, "16", "200", None, None),
        ("12-T16-200", 12, "16", "200", None, None),
        ("10 Y12 @ 150", 10, "12", "150", None, None),
        ("T16 @ 200 C/C", None, "16", "200", None, None),
        ("T10 200 C/C", None, "10", "200", None, None),
        ("8 NOS T20 @ 175 C/C", 8, "20", "175", None, None),
        # BS 8666 callout: count, type and size, mark, spacing, layer
        ("12H16-01-200 B1", 12, "16", "200", None, "01"),
        ("6H25-A3-150 T2", 6, "25", "150", None, "A3"),
        ("4 H20-07", 4, "20", None, None, "07"),
        # Diameter sign, with length in mm or m, the AutoCAD %%c code and Greek phi
        ("5 Ø12 L=3400", 5, "12", None, "3400", None),
        ("5Ø12 L=3400MM", 5, "12", None, "3400", None),
        ("5 %%c12 L=3.4m", 5, "12", None, "3400", None),
        ("5 ⌀12 L=340CM", 5, "12", None, "3400", None),
        ("12 φ 10 @ 200", 12, "10", "200", None, None),
        ("2Ø16 L=4500 (03)", 2, "16", None, "4500", "03"),
        ("(A1) 6 Y20 @ 250", 6, "20", "250", None, "A1"),
        ("Ø16 x 4 L=6000", 4, "16", None, "6000", None),
        # Number before the sign or the word dia
        ("8 nos 12 dia @ 150 c/c", 8, "12", "150", None, None),
        ("6-10Ø @ 200", 6, "10", "200", None, None),
        # Continental spacing written in cm after a slash or e=
        ("Ø12/20", None, "12", "200", None, None),
        ("Ø10 e=15", None, "10", "150", None, None),
        ("Ø12/200", None, "12", "200", None, None),
        # Australian N bars, plain round R bars
        ("N12-200", None, "12", "200", None, None),
        ("R8 @ 150", None, "8", "150", None, None),
        # US inch-pound and Canadian metric sizes
        ('4 #5 @ 12"', 4, "15.9", "305", None, None),
        ("4 x #8 L=12'-6\"", 4, "25.4", None, "3810", None),
        ("10-15M@300", 10, "16.0", "300", None, None),
        ("6-20M L=4500", 6, "19.5", None, "4500", None),
    ],
)
def test_notations(text, count, dia, spacing, length, mark) -> None:
    s = _one(text)
    assert s.count == count
    assert s.diameter_mm == D(dia)
    assert s.spacing_mm == (D(spacing) if spacing else None)
    assert s.length_mm == (D(length) if length else None)
    assert s.bar_mark == mark


@pytest.mark.parametrize(
    "text",
    [
        "D10",  # a door tag
        "T16",  # bare tag: nothing marks it as a bar
        "H100",  # three digits is no bar size
        "R1",  # a revision
        "B1",  # a layer code
        "USE T16 BARS WHERE SHOWN",  # a note
        "FFL +3.400",
        "GRID 12",
        "LAP 50 DIA",  # a lap length in diameters
        "ANCHORAGE 40Ø",
        "#40 @ 200",  # no such bar size
        "",
    ],
)
def test_texts_that_are_not_callouts(text) -> None:
    assert parse_bar_marks(text) == []


def test_two_callouts_in_one_text_split_at_the_second_count() -> None:
    first, second = parse_bar_marks("12T16-200 B1\n10T12-150 T1")
    assert (first.text, first.count, first.spacing_mm) == ("12T16-200 B1", 12, D("200"))
    assert (second.text, second.count, second.diameter_mm) == ("10T12-150 T1", 10, D("12"))


def test_spacing_after_a_dash_is_not_the_next_count() -> None:
    first, second = parse_bar_marks("12T16-200 T12-150")
    assert first.spacing_mm == D("200")
    assert second.count is None
    assert second.spacing_mm == D("150")


def test_weight_needs_count_and_length() -> None:
    s = _one("5 Ø12 L=3400")
    assert s.unit_weight_kg_m == D("0.8889")
    assert s.total_length_m == D("17.000")
    assert s.weight_kg == D("15.111")
    assert _one("12 T16-200").weight_kg is None


def test_us_bar_weight_uses_nominal_diameter() -> None:
    s = _one("4 x #8 L=12'-6\"")
    assert s.total_length_m == D("15.240")
    assert s.unit_weight_kg_m == D("3.9825")


def test_confidence_rises_with_what_the_callout_states() -> None:
    bare = _one("Ø16")
    spaced = _one("T16 @ 200")
    full = _one("2Ø16 L=4500 (03)")
    assert bare.confidence < spaced.confidence < full.confidence
    assert 0 < bare.confidence < 0.5
    assert full.confidence >= 0.8


def test_guesses_are_recorded_and_cost_confidence() -> None:
    guessed = _one("Ø12/20")
    stated = _one("Ø12/200")
    assert guessed.assumptions == ["spacing_in_cm"]
    assert stated.assumptions == []
    assert guessed.confidence < stated.confidence
    assert _one("5 Ø12 L=3.4").assumptions == ["length_in_m"]


def test_a_sentence_naming_a_bar_scores_low() -> None:
    note = _one("ALL LAPS TO BE 50 DIA UNLESS NOTED OTHERWISE Ø12 @ 200")
    assert note.confidence < _one("Ø12 @ 200").confidence


def test_out_of_range_spacing_is_dropped() -> None:
    s = _one("12 T16 @ 5000")
    assert s.spacing_mm is None
    assert "spacing_out_of_range" in s.assumptions


def test_normalize_spells_every_diameter_sign_as_one() -> None:
    assert normalize_text("%%c12 ⌀12 φ12 Φ12 ø12") == "Ø12 Ø12 Ø12 Ø12 Ø12"


def test_suggestions_from_entities_merge_repeats_and_skip_other_entities() -> None:
    entities = [
        {"type": "TEXT", "text": "12 T16-200", "layer": "S-REINF", "start": [10.0, 20.0]},
        {"type": "TEXT", "text": "12 t16-200", "layer": "S-SECTION", "start": [90.0, 20.0]},
        {"entity_type": "MTEXT", "layer": "S-REINF", "geometry_data": {"text": "5 Ø12 L=3400", "insert": [1, 2]}},
        {"type": "TEXT", "text": "D10", "layer": "A-DOOR"},
        {"type": "LINE", "start": [0, 0], "end": [1, 1]},
        {"type": "TEXT", "text": None},
    ]
    out = suggest_from_entities(entities)
    assert [s.text for s in out] == ["5 Ø12 L=3400", "12 T16-200"]
    assert out[1].occurrences == 2
    assert out[1].layer == "S-REINF"
    assert out[1].position == [10.0, 20.0]
    assert out[0].position == [1.0, 2.0]
    assert out[0].as_dict()["diameter_mm"] == D("12")
