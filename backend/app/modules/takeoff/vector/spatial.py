# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Numpy-only spatial indexes: point nearest-distance, box overlap, polygon fill."""

from __future__ import annotations

import numpy as np

_OFF = 1 << 20
_K = 1 << 22


def _cell_keys(ix: np.ndarray, iy: np.ndarray) -> np.ndarray:
    return (ix + _OFF) * _K + (iy + _OFF)


class PointIndex:
    """Uniform-grid index over points; vectorised nearest distance within one cell."""

    def __init__(self, pts: np.ndarray, cell: float, *, payload: np.ndarray | None = None) -> None:
        self.cell = float(cell)
        pts = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
        keys = _cell_keys(np.floor(pts[:, 0] / cell).astype(np.int64), np.floor(pts[:, 1] / cell).astype(np.int64))
        order = np.argsort(keys, kind="stable")
        self.keys = keys[order]
        self.pts = pts[order]
        self.payload = None if payload is None else np.asarray(payload)[order]

    def __len__(self) -> int:
        return len(self.pts)

    def nearest(self, q: np.ndarray, *, cap: int = 12, with_points: bool = False, with_payload: bool = False):
        """Distance from each query point to the nearest indexed point, ``inf`` beyond one cell.

        With ``with_points`` also returns the matched points (``nan`` where none);
        with ``with_payload`` the payload of the match (``-1`` where none).
        At most ``cap`` points per grid cell are examined.
        """
        q = np.asarray(q, dtype=np.float64).reshape(-1, 2)
        n = len(q)
        if len(self.pts) == 0 or n == 0:
            best = np.full(n, np.inf)
            return (best, np.full((n, 2), np.nan)) if with_points else best
        if n > 40_000:  # bound the gather matrix
            parts = [
                self.nearest(q[i : i + 40_000], cap=cap, with_points=with_points, with_payload=with_payload)
                for i in range(0, n, 40_000)
            ]
            if with_points or with_payload:
                return np.concatenate([p[0] for p in parts]), np.concatenate([p[1] for p in parts])
            return np.concatenate(parts)
        ix = np.floor(q[:, 0] / self.cell).astype(np.int64)
        iy = np.floor(q[:, 1] / self.cell).astype(np.int64)
        offs = np.array([(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)])
        keys = _cell_keys(ix[:, None] + offs[None, :, 0], iy[:, None] + offs[None, :, 1])  # (n, 9)
        lo = np.searchsorted(self.keys, keys.ravel(), side="left").reshape(n, 9)
        hi = np.searchsorted(self.keys, keys.ravel(), side="right").reshape(n, 9)
        span = int(min(cap, (hi - lo).max()))
        if span == 0:
            best = np.full(n, np.inf)
            return (best, np.full((n, 2), np.nan)) if with_points else best
        idx = lo[:, :, None] + np.arange(span)[None, None, :]  # (n, 9, span)
        valid = idx < hi[:, :, None]
        p = self.pts[np.where(valid, idx, 0)]  # (n, 9, span, 2)
        d = np.hypot(p[..., 0] - q[:, None, None, 0], p[..., 1] - q[:, None, None, 1])
        d = np.where(valid, d, np.inf).reshape(n, -1)
        j = d.argmin(axis=1)
        best = d[np.arange(n), j]
        if with_payload:
            sel = np.where(valid, idx, 0).reshape(n, -1)[np.arange(n), j]
            return best, np.where(np.isfinite(best), self.payload[sel], -1)
        if not with_points:
            return best
        bp = p.reshape(n, -1, 2)[np.arange(n), j]
        bp = np.where(np.isfinite(best)[:, None], bp, np.nan)
        return best, bp

    def within(self, center: tuple[float, float], radius: float) -> np.ndarray:
        """Indices (into the sorted arrays) of points within ``radius`` of ``center``."""
        c = self.cell
        x0, x1 = int(np.floor((center[0] - radius) / c)), int(np.floor((center[0] + radius) / c))
        y0, y1 = int(np.floor((center[1] - radius) / c)), int(np.floor((center[1] + radius) / c))
        gx, gy = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1), indexing="ij")
        k = _cell_keys(gx.ravel(), gy.ravel())
        lo = np.searchsorted(self.keys, k, side="left")
        hi = np.searchsorted(self.keys, k, side="right")
        cnt = hi - lo
        if cnt.sum() == 0:
            return np.zeros(0, dtype=np.int64)
        idx = np.concatenate([np.arange(a, b) for a, b in zip(lo[cnt > 0], hi[cnt > 0], strict=True)])
        d = np.hypot(self.pts[idx, 0] - center[0], self.pts[idx, 1] - center[1])
        return idx[d <= radius]


class BoxIndex:
    """Uniform-grid index over axis-aligned boxes; returns candidate ids for a query box."""

    def __init__(self, boxes: np.ndarray, cell: float | None = None) -> None:
        self.boxes = np.asarray(boxes, dtype=np.float64).reshape(-1, 4)
        n = len(self.boxes)
        if cell is None:
            if n:
                ext = float(max(np.ptp(self.boxes[:, [0, 2]]), np.ptp(self.boxes[:, [1, 3]]), 1.0))
                med = float(
                    np.median(np.maximum(self.boxes[:, 2] - self.boxes[:, 0], self.boxes[:, 3] - self.boxes[:, 1]))
                )
                cell = max(med * 2.0, ext / 512.0, 1.0)
            else:
                cell = 1.0
        self.cell = float(cell)
        self._cells: dict[int, list[int]] = {}
        c = self.cell
        for i, (x0, y0, x1, y1) in enumerate(self.boxes):
            gx0, gx1 = int(x0 // c), int(x1 // c)
            gy0, gy1 = int(y0 // c), int(y1 // c)
            if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 4096:  # huge box: keep in the overflow bucket
                self._cells.setdefault(-1, []).append(i)
                continue
            for gx in range(gx0, gx1 + 1):
                for gy in range(gy0, gy1 + 1):
                    self._cells.setdefault(int(_cell_keys(np.int64(gx), np.int64(gy))), []).append(i)

    def query(self, x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
        c = self.cell
        out: set[int] = set(self._cells.get(-1, ()))
        gx0, gx1, gy0, gy1 = int(x0 // c), int(x1 // c), int(y0 // c), int(y1 // c)
        if (gx1 - gx0 + 1) * (gy1 - gy0 + 1) > 65536:
            return np.nonzero(self._overlap(x0, y0, x1, y1))[0]
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                out.update(self._cells.get(int(_cell_keys(np.int64(gx), np.int64(gy))), ()))
        if not out:
            return np.zeros(0, dtype=np.int64)
        ids = np.fromiter(out, dtype=np.int64)
        b = self.boxes[ids]
        ok = (b[:, 0] <= x1) & (b[:, 2] >= x0) & (b[:, 1] <= y1) & (b[:, 3] >= y0)
        return np.sort(ids[ok])

    def _overlap(self, x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
        b = self.boxes
        return (b[:, 0] <= x1) & (b[:, 2] >= x0) & (b[:, 1] <= y1) & (b[:, 3] >= y0)


class FillIndex:
    """Point-in-fill test over filled polygons (even-odd across a path's subpaths)."""

    def __init__(self, paths: list[list[np.ndarray]]) -> None:
        self.paths = paths
        boxes = []
        for subs in paths:
            allp = np.vstack(subs)
            boxes.append([allp[:, 0].min(), allp[:, 1].min(), allp[:, 0].max(), allp[:, 1].max()])
        self.boxes = np.asarray(boxes, dtype=np.float64).reshape(-1, 4)
        self._index = BoxIndex(self.boxes) if paths else None

    def covered(self, q: np.ndarray) -> np.ndarray:
        q = np.asarray(q, dtype=np.float64).reshape(-1, 2)
        out = np.zeros(len(q), dtype=bool)
        if self._index is None or len(q) == 0:
            return out
        ids = self._index.query(q[:, 0].min(), q[:, 1].min(), q[:, 0].max(), q[:, 1].max())
        for pid in ids:
            b = self.boxes[pid]
            m = (q[:, 0] >= b[0]) & (q[:, 0] <= b[2]) & (q[:, 1] >= b[1]) & (q[:, 1] <= b[3])
            if not m.any():
                continue
            inside = np.zeros(int(m.sum()), dtype=bool)
            pts = q[m]
            for poly in self.paths[pid]:
                inside ^= _point_in_polygon(pts, poly)
            out[m] |= inside
        return out


def _point_in_polygon(pts: np.ndarray, poly: np.ndarray) -> np.ndarray:
    x, y = pts[:, 0][:, None], pts[:, 1][:, None]
    x1, y1 = poly[:, 0][None, :], poly[:, 1][None, :]
    nxt = np.roll(poly, -1, axis=0)
    x2, y2 = nxt[:, 0][None, :], nxt[:, 1][None, :]
    straddle = (y1 > y) != (y2 > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        xin = (x2 - x1) * (y - y1) / (y2 - y1) + x1
    return ((straddle & (x < xin)).sum(axis=1) % 2) == 1
