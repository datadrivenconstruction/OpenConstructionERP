"""Scale notes whose title-block font is subset with a shifted code page."""

from app.modules.takeoff.scale_detect import analyze_document, detect_scales_in_text


def test_foot_mark_as_control_char_is_read() -> None:
    # Text layer as extracted from a real sheet: "=" mapped to "!", foot mark to U+000B.
    text = 'Notes: Title: Residence 3/32" ! 1\x0b- 0" VICINITY MAP SHEET INDEX'
    found = detect_scales_in_text(text, page=1)
    assert [c.ratio for c in found] == [128]
    assert found[0].source == "imperial"


def test_shifted_digits_are_read() -> None:
    # "1/4\" = 1'-0\"" with "4" shifted to U+0018 and the foot mark to U+000B.
    found = detect_scales_in_text('SCALE: 1/\x18" = 1\x0b-0"', page=3)
    assert [c.ratio for c in found] == [48]


def test_clean_text_is_unchanged() -> None:
    assert [c.ratio for c in detect_scales_in_text('Residence 3/32" = 1\'- 0" 09/21/2026')] == [128]
    assert detect_scales_in_text('Sheet Size 2\x18"X3\x1a" no scale here') == []


def test_page_decision_uses_repaired_note() -> None:
    pages = [{"page": 1, "text": 'Title: Residence 3/32" ! 1\x0b- 0" 09/21/2026'}]
    decision, ranked, _ = analyze_document(pages, page=1)
    assert ranked and ranked[0].ratio == 128
    assert decision.ratio == 128
