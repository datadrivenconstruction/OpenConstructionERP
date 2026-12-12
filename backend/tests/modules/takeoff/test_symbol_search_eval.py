# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Evaluation gate for symbol search and the synthetic corpus it is scored on.

The corpus builds every sheet from a known layout, so the truth is exact. The
gate runs a fixed subset of the quick suite and fails when search quality drops
below the floor, or stops beating the size-signature baseline by a wide margin.
"""

from __future__ import annotations

import pytest

from tests.takeoff_eval import runner, scene

GATE_PRESETS = {"clean", "rot90", "any_angle", "imperial", "multiscale", "touching"}
FLOOR_F1 = 0.97
FLOOR_RECALL = 0.97


def test_scene_is_deterministic_and_has_truth():
    a = scene.generate(11, "clean")
    b = scene.generate(11, "clean")
    assert a.pdf == b.pdf
    assert a.truth == b.truth
    assert a.truth["rooms"] and a.truth["walls"] and a.truth["symbols"]
    assert scene.generate(12, "clean").truth != a.truth


@pytest.mark.parametrize("preset", ["imperial", "rot90"])
def test_presets_cover_units_and_rotation(preset):
    sc = scene.generate(11, preset)
    assert sc.truth["scale"]["ratio"] > 0
    assert sc.pdf.startswith(b"%PDF")


@pytest.fixture(scope="module")
def result():
    return runner.run(
        suite="quick", split="dev", tasks=("symbols", "scale"), baseline=True, real=False, presets=GATE_PRESETS
    )


def test_symbol_search_quality_floor(result):
    for name, m in result["symbols"]["box"].items():
        assert m["f1"] >= FLOOR_F1, (name, m)
        assert m["recall"] >= FLOOR_RECALL, (name, m)


def test_symbol_search_beats_size_signature_baseline(result):
    ours = result["symbols"]["box"]["ALL"]
    base = result["symbols_baseline"]["ALL"]
    assert ours["f1"] >= base["f1"] + 0.25
    assert ours["precision"] >= 0.95


def test_scale_text_is_read_or_abstained(result):
    assert result["scale"]["exact_rate"] >= 0.85
