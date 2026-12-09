# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Notation matrix + decision logic for scale detection (shared fixture with the frontend)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.modules.takeoff import scale_detect as sd

_MATRIX = json.loads((Path(__file__).parent / "data" / "scale_notes_matrix.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", _MATRIX, ids=[c["text"][:40] or "empty" for c in _MATRIX])
def test_notation_matrix(case: dict) -> None:
    found = sd.detect_scales_in_text(case["text"])
    assert sorted({c.ratio for c in found}) == sorted(set(case["ratios"]))
    if "paper" in case:
        assert {c.detail.get("paper") for c in found} == {case["paper"]}
    assert bool(sd.detect_nts(case["text"])) == bool(case.get("nts", False))


def test_two_papers_two_notes() -> None:
    found = sd.detect_scales_in_text("1:50 @A1  /  1:100 @A3")
    assert {(c.ratio, c.detail.get("paper")) for c in found} == {(50, "A1"), (100, "A3")}


def test_effective_ratio_rescales_for_other_paper() -> None:
    a3 = (297 / 25.4 * 72, 420 / 25.4 * 72)
    assert sd.effective_ratio(100, "A1", *a3) == (200, True) or sd.effective_ratio(100, "A1", *a3)[1]
    a1 = (594 / 25.4 * 72, 841 / 25.4 * 72)
    assert sd.effective_ratio(100, "A1", *a1) == (100, False)
    assert sd.effective_ratio(100, None, *a1) == (100, False)
    assert sd.effective_ratio(100, "A1", None, None) == (100, False)


def test_snap_ratio() -> None:
    assert sd.snap_ratio(101.9) == 100
    assert sd.snap_ratio(51.2) == 50
    assert sd.snap_ratio(48.7) == 48
    assert sd.snap_ratio(333) == 333
    assert sd.snap_ratio(0) == 0


# ── decision logic ──────────────────────────────────────────────────────────


def _sig(kind: str, ratio: float, conf: float = 0.9, region: str | None = None) -> sd.ScaleSignal:
    return sd.ScaleSignal(kind=kind, ratio=ratio, confidence=conf, region=region)


def test_two_independent_signals_agree_apply() -> None:
    d = sd.decide_scale([_sig("printed_note", 100), _sig("dimension", 101.5, 0.8)])
    assert (d.decision, d.reason, d.ratio) == ("apply", "agree", 100)
    assert d.agreeing == ["printed_note", "dimension"]
    assert d.confidence > 0.97


def test_same_kind_twice_is_not_agreement() -> None:
    d = sd.decide_scale([_sig("printed_note", 100, 0.7), _sig("printed_note", 100, 0.7)])
    assert d.decision == "ask" and d.reason == "low_confidence"


def test_single_strong_signal_applies_as_suggestion() -> None:
    d = sd.decide_scale([_sig("printed_note", 50, 0.95)])
    assert (d.decision, d.reason, d.ratio) == ("apply", "single_signal", 50)


def test_conflicting_single_signals_ask() -> None:
    d = sd.decide_scale([_sig("printed_note", 50, 0.95), _sig("dimension", 100, 0.9)])
    assert (d.decision, d.reason) == ("ask", "conflict")
    assert [c.ratio for c in d.choices] == [50, 100]


def test_majority_of_independent_kinds_wins_over_outlier() -> None:
    d = sd.decide_scale([_sig("printed_note", 100), _sig("scale_bar", 100, 0.9), _sig("dimension", 50, 0.8)])
    assert (d.decision, d.reason, d.ratio) == ("apply", "agree_over_minority", 100)
    assert len(d.choices) == 2


def test_multiple_views_ask_with_regions() -> None:
    d = sd.decide_scale([_sig("printed_note", 50, 0.95, "v1"), _sig("printed_note", 20, 0.95, "v2")])
    assert (d.decision, d.reason) == ("ask", "multiple_views")
    assert {r for c in d.choices for r in c.regions} == {"v1", "v2"}


def test_nts_without_scale_asks() -> None:
    assert sd.decide_scale([], nts=True).reason == "not_to_scale"
    d = sd.decide_scale([_sig("printed_note", 20, 0.95)], nts=True)
    assert (d.decision, d.reason) == ("ask", "not_to_scale")


def test_nts_overridden_by_two_signals() -> None:
    d = sd.decide_scale([_sig("printed_note", 20), _sig("scale_bar", 20)], nts=True)
    assert d.decision == "apply"


def test_nothing_found_keeps() -> None:
    d = sd.decide_scale([])
    assert (d.decision, d.reason) == ("keep", "no_signals")


def test_human_calibration_is_kept_unless_strongly_contradicted() -> None:
    assert sd.decide_scale([_sig("printed_note", 100)], human_ratio=100).decision == "keep"
    assert sd.decide_scale([], human_ratio=75).reason == "manual_no_evidence"
    weak = sd.decide_scale([_sig("printed_note", 100, 0.7)], human_ratio=50)
    assert weak.decision == "keep"
    strong = sd.decide_scale([_sig("printed_note", 100), _sig("dimension", 100)], human_ratio=50)
    assert (strong.decision, strong.reason, strong.conflicts_with_human) == ("ask", "conflict_with_manual", True)


def test_bad_signals_ignored() -> None:
    d = sd.decide_scale([_sig("printed_note", -5), _sig("bogus", 100), _sig("printed_note", 100, 1.5)])
    assert d.decision == "keep"


def test_analyze_document_per_page_and_extra_signals() -> None:
    pages = [{"page": 1, "text": "SCALE 1:100"}, {"page": 2, "text": "SCALE 1:50"}]
    d1, _, _ = sd.analyze_document(pages, page=1)
    d2, _, _ = sd.analyze_document(pages, page=2)
    assert (d1.ratio, d2.ratio) == (100, 50)
    d, _, _ = sd.analyze_document(pages, page=1, extra_signals=[_sig("dimension", 100.8, 0.8)])
    assert d.reason == "agree"
