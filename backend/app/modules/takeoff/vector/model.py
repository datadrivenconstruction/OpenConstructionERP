# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Normalised vector page: flat numpy tables other takeoff detectors share.

Coordinates are PDF points in unrotated top-left page space, the same space
``app.core.pdf_reader.PdfPage.drawings()`` returns and the viewer stores
measurement points in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

import numpy as np

from . import geometry as geo
from .spatial import BoxIndex, FillIndex


@dataclass
class VectorPage:
    """Everything a detector needs from one page, as arrays.

    ``seg``      (N, 4) x0 y0 x1 y1 of every stroke piece (lines, rectangle edges,
                 flattened curve chords).
    ``seg_path`` (N,) owning path row; ``seg_curve`` (N,) true for curve chords.
    ``path_*``   one row per painted path (bbox, stroke width, fill/stroke flags, rgb).
    ``circles``  (C, 5) fitted circles/arcs: cx cy r span_deg path_row.
    ``fills``    (path_row, [closed subpath polygons]) of filled paths.
    """

    width: float
    height: float
    seg: np.ndarray
    seg_path: np.ndarray
    seg_curve: np.ndarray
    path_bbox: np.ndarray
    path_width: np.ndarray
    path_filled: np.ndarray
    path_stroked: np.ndarray
    path_rgb: np.ndarray
    circles: np.ndarray
    fills: list[tuple[int, list[np.ndarray]]] = field(default_factory=list)

    @property
    def n_segments(self) -> int:
        return len(self.seg)

    @property
    def n_paths(self) -> int:
        return len(self.path_bbox)

    @cached_property
    def seg_len(self) -> np.ndarray:
        d = self.seg[:, 2:] - self.seg[:, :2]
        return np.hypot(d[:, 0], d[:, 1])

    @cached_property
    def seg_bbox(self) -> np.ndarray:
        s = self.seg
        return np.column_stack(
            [
                np.minimum(s[:, 0], s[:, 2]),
                np.minimum(s[:, 1], s[:, 3]),
                np.maximum(s[:, 0], s[:, 2]),
                np.maximum(s[:, 1], s[:, 3]),
            ]
        )

    @cached_property
    def seg_index(self) -> BoxIndex:
        return BoxIndex(self.seg_bbox)

    @cached_property
    def path_index(self) -> BoxIndex:
        return BoxIndex(self.path_bbox)

    @cached_property
    def fill_index(self) -> FillIndex:
        return FillIndex([subs for _, subs in self.fills])

    @cached_property
    def fill_box_diag(self) -> np.ndarray:
        if not self.fills:
            return np.zeros(0)
        b = self.fill_index.boxes
        return np.hypot(b[:, 2] - b[:, 0], b[:, 3] - b[:, 1])

    @cached_property
    def straight_lines(self) -> np.ndarray:
        """Deduplicated straight strokes with end-to-end splits joined (anchor candidates)."""
        lines = self.seg[~self.seg_curve]
        lines = lines[np.hypot(lines[:, 2] - lines[:, 0], lines[:, 3] - lines[:, 1]) > 1e-6]
        if len(lines) == 0:
            return lines.reshape(0, 4)
        return geo.union_collinear(lines)

    def bounds(self) -> tuple[float, float, float, float]:
        if not len(self.path_bbox):
            return (0.0, 0.0, self.width, self.height)
        b = self.path_bbox
        return float(b[:, 0].min()), float(b[:, 1].min()), float(b[:, 2].max()), float(b[:, 3].max())
