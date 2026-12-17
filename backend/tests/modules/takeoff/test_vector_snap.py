# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Server-side snap of proposed points, and how its score caps a shape's confidence."""

from __future__ import annotations

import pytest

from app.modules.takeoff.vector_snap import combined_confidence, geometry_of, snap_points


class _Prim:
    def __init__(self, kind: str, points: list[tuple[float, float]]) -> None:
        self.kind = kind
        self.points = points


ROOM = _Prim("loop", [(0.0, 0.0), (100.0, 0.0), (100.0, 50.0), (0.0, 50.0)])


def test_points_land_on_vertices_then_segments_and_misses_score_zero() -> None:
    vertices, segments = geometry_of([ROOM])
    assert len(segments) == 4  # the loop is closed
    snap = snap_points([(2, 1), (50, 3), (300, 300)], vertices, segments, tolerance=6)
    assert snap.points[0] == (0.0, 0.0) and snap.scores[0] > 0.8
    assert snap.points[1] == (50.0, 0.0) and 0 < snap.scores[1] <= 0.8
    assert snap.points[2] == (300, 300) and snap.scores[2] == 0
    assert snap.snapped == 2
    assert snap.score == pytest.approx(sum(snap.scores) / 3)


def test_confidence_is_the_weakest_of_model_snap_and_detector() -> None:
    assert combined_confidence(0.95, 0.85, None) == 0.85
    assert combined_confidence(0.4, 0.9) == 0.4
    assert combined_confidence(None, None) == 0.0
    assert combined_confidence(1.7) == 1.0
