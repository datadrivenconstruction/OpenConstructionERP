# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""_triangulate hands OpenCV an integer rect while keeping float points (#868)."""

from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("cv2")

from app.modules.surfaces_volumes.tin import _triangulate  # noqa: E402


def test_three_fractional_negative_points_make_one_triangle():
    pts = np.array([[-2.3, -1.6], [0.2, 5.1], [6.1, 0.9]])
    tris = _triangulate(pts)
    assert tris.shape == (1, 3)
    assert sorted(tris[0].tolist()) == [0, 1, 2]


def test_all_negative_and_tiny_extent():
    pts = np.array([[-10.7, -20.2], [-10.1, -20.2], [-10.4, -19.6], [-10.4, -20.0]])
    tris = _triangulate(pts)
    assert len(tris) >= 2
    assert set(tris.ravel().tolist()) == {0, 1, 2, 3}


def test_rect_is_integer_and_encloses_points(monkeypatch):
    """OpenCV 4.10 rejects a float rect; emulate that whatever build is installed."""
    import cv2

    real = cv2.Subdiv2D
    seen = []

    def strict(rect):
        seen.append(rect)
        if not all(isinstance(v, int) for v in rect):
            raise TypeError("Can't parse 'rect'. Sequence item with index 0 has a wrong type")
        return real(rect)

    monkeypatch.setattr(cv2, "Subdiv2D", strict)
    pts = np.array([[-2.3, -1.6], [0.2, 5.1], [6.1, 0.9]])
    assert len(_triangulate(pts)) == 1
    x, y, w, h = seen[0]
    assert x < -2.3 and y < -1.6 and x + w > 6.1 and y + h > 5.1
