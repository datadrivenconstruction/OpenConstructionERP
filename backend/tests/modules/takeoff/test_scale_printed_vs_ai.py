"""Printed scale vs AI vision reading, symbol-font notes and run-to-run determinism."""

from app.modules.takeoff.scale_detect import (
    ScaleSignal,
    analyze_document,
    decide_scale,
    detect_scales_in_text,
    tidy_evidence,
)


def test_ai_reading_never_outranks_the_printed_scale() -> None:
    signals = [
        ScaleSignal("printed_note", 128, 0.7, 1, '3/32" = 1\'-0"'),
        ScaleSignal("ai_vision", 48, 0.8, 1, "vision"),
    ]
    d = decide_scale(signals)
    assert d.decision == "ask"
    assert d.reason == "ai_disagrees_with_printed"
    assert d.choices[0].ratio == 128
    assert d.choices[0].kinds == ["printed_note"]
    assert d.choices[1].kinds == ["ai_vision"]


def test_ai_agreeing_with_printed_strengthens_it() -> None:
    signals = [ScaleSignal("printed_note", 128, 0.7), ScaleSignal("ai_vision", 128, 0.6)]
    d = decide_scale(signals)
    assert (d.decision, d.ratio) == ("apply", 128)


def test_symbol_font_equals_is_read_and_displayed_as_equals() -> None:
    found = detect_scales_in_text('SCALE: 1/4" ! 1\'- 0"', page=1)
    assert any(c.ratio == 48 for c in found)
    ev = next(c.evidence for c in found if c.ratio == 48)
    assert "!" not in ev
    assert ev == tidy_evidence('1/4" ! 1\'- 0"') == '1/4" = 1\'-0"'


def test_detection_is_deterministic_across_reruns() -> None:
    pages = [{"page": 1, "text": 'FLOOR PLAN  SCALE: 3/32" = 1\'-0"  A-101'}]
    runs = [analyze_document(pages, page=1)[0] for _ in range(5)]
    assert {(r.decision, r.ratio) for r in runs} == {(runs[0].decision, runs[0].ratio)}
    assert runs[0].choices[0].ratio == 128
