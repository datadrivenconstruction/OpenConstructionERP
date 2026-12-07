# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure numpy geometry helpers for vector drawings: flattening, merging, sampling."""

from __future__ import annotations

import math

import numpy as np

EPS = 1e-9


def flatten_cubic(p0, c1, c2, p1, *, max_steps: int = 32) -> np.ndarray:
    """Flatten one cubic bezier to a polyline (end points included)."""
    p0, c1, c2, p1 = (np.asarray(p, dtype=np.float64) for p in (p0, c1, c2, p1))
    ctrl = float(np.hypot(*(c1 - p0)) + np.hypot(*(c2 - c1)) + np.hypot(*(p1 - c2)))
    n = int(min(max_steps, max(4, math.ceil(math.sqrt(max(ctrl, 0.0)) * 1.4))))
    t = np.linspace(0.0, 1.0, n + 1)[:, None]
    mt = 1.0 - t
    return mt**3 * p0 + 3 * mt**2 * t * c1 + 3 * mt * t**2 * c2 + t**3 * p1


def fit_circle(pts: np.ndarray) -> tuple[float, float, float, float] | None:
    """Least-squares circle through ``pts`` -> ``(cx, cy, r, max_residual)``."""
    if len(pts) < 4:
        return None
    m = pts.mean(axis=0)
    q = pts - m
    a = np.column_stack([2 * q[:, 0], 2 * q[:, 1], np.ones(len(q))])
    b = (q**2).sum(axis=1)
    try:
        sol, *_ = np.linalg.lstsq(a, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx, cy = sol[0], sol[1]
    r2 = sol[2] + cx * cx + cy * cy
    if not np.isfinite(r2) or r2 <= 0:
        return None
    r = math.sqrt(r2)
    res = float(np.abs(np.hypot(q[:, 0] - cx, q[:, 1] - cy) - r).max())
    return float(cx + m[0]), float(cy + m[1]), r, res


def arc_span_deg(pts: np.ndarray, cx: float, cy: float) -> float:
    """Angular coverage of ``pts`` around ``(cx, cy)`` in degrees (max gap removed)."""
    ang = np.sort(np.arctan2(pts[:, 1] - cy, pts[:, 0] - cx))
    gaps = np.diff(np.concatenate([ang, [ang[0] + 2 * math.pi]]))
    return float(math.degrees(2 * math.pi - gaps.max()))


def dedupe_segments(seg: np.ndarray, tol: float) -> np.ndarray:
    """Indices of segments to keep after dropping exact duplicates (either direction)."""
    if len(seg) == 0:
        return np.zeros(0, dtype=np.int64)
    a = np.round(seg[:, :2] / tol).astype(np.int64)
    b = np.round(seg[:, 2:] / tol).astype(np.int64)
    swap = (a[:, 0] > b[:, 0]) | ((a[:, 0] == b[:, 0]) & (a[:, 1] > b[:, 1]))
    lo = np.where(swap[:, None], b, a)
    hi = np.where(swap[:, None], a, b)
    key = np.column_stack([lo, hi])
    _, idx = np.unique(key, axis=0, return_index=True)
    return np.sort(idx)


def merge_collinear(seg: np.ndarray, *, gap: float, ang_deg: float = 2.0, max_rounds: int = 4) -> np.ndarray:
    """Join straight segments that touch end to end along one direction.

    A CAD export routinely splits one visual line into several; anchors and
    lengths must not depend on where it was cut. Only end-to-end joins at a
    point shared by exactly two segments are made, so T-junctions survive.
    """
    segs = [tuple(map(float, s)) for s in seg]
    cos_tol = math.cos(math.radians(ang_deg))
    for _ in range(max_rounds):
        buckets: dict[tuple[int, int], list[tuple[int, int]]] = {}
        for i, s in enumerate(segs):
            for end in (0, 1):
                x, y = s[2 * end], s[2 * end + 1]
                buckets.setdefault((round(x / gap), round(y / gap)), []).append((i, end))
        used: set[int] = set()
        merged: list[tuple[float, float, float, float]] = []
        changed = False
        for ends in buckets.values():
            if len(ends) != 2:
                continue
            (i, ei), (j, ej) = ends
            if i == j or i in used or j in used:
                continue
            si, sj = segs[i], segs[j]
            ai = (si[2] - si[0], si[3] - si[1]) if ei == 1 else (si[0] - si[2], si[1] - si[3])
            aj = (sj[0] - sj[2], sj[1] - sj[3]) if ej == 1 else (sj[2] - sj[0], sj[3] - sj[1])
            la, lb = math.hypot(*ai), math.hypot(*aj)
            if la < EPS or lb < EPS or (ai[0] * aj[0] + ai[1] * aj[1]) / (la * lb) < cos_tol:
                continue
            far_i = (si[0], si[1]) if ei == 1 else (si[2], si[3])
            far_j = (sj[2], sj[3]) if ej == 1 else (sj[0], sj[1])
            merged.append((far_i[0], far_i[1], far_j[0], far_j[1]))
            used.update((i, j))
            changed = True
        if not changed:
            break
        segs = [s for k, s in enumerate(segs) if k not in used] + merged
    return np.asarray(segs, dtype=np.float64).reshape(-1, 4)


def sample_segments(seg: np.ndarray, step: float) -> tuple[np.ndarray, np.ndarray]:
    """Points spaced about ``step`` along each segment, plus the source segment index."""
    if len(seg) == 0:
        return np.zeros((0, 2)), np.zeros(0, dtype=np.int64)
    d = seg[:, 2:] - seg[:, :2]
    ln = np.hypot(d[:, 0], d[:, 1])
    n = np.maximum(1, np.ceil(ln / step)).astype(np.int64) + 1
    owner = np.repeat(np.arange(len(seg)), n)
    start = np.cumsum(n) - n
    k = np.arange(n.sum()) - np.repeat(start, n)
    t = (k / np.repeat(n - 1, n))[:, None]
    pts = seg[owner, :2] + d[owner] * t
    return pts, owner


def similarity_from_pairs(src: np.ndarray, dst: np.ndarray, *, mirror: bool, fit_scale: bool = True):
    """Umeyama similarity ``dst ~ s * R @ src (+ t)``; ``mirror`` flips src's x first.

    Returns ``(a, t)`` with ``a`` a 2x2 matrix (scale and rotation, mirror
    included) so that ``dst ~ src @ a.T + t``.
    """
    flip = np.array([[-1.0, 0.0], [0.0, 1.0]]) if mirror else np.eye(2)
    s = src @ flip.T
    ms, md = s.mean(axis=0), dst.mean(axis=0)
    sc, dc = s - ms, dst - md
    cov = dc.T @ sc / len(s)
    u, sv, vt = np.linalg.svd(cov)
    d = np.eye(2)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:
        d[1, 1] = -1.0
    rot = u @ d @ vt
    var = (sc**2).sum() / len(s)
    scale = float((sv * np.diag(d)).sum() / var) if fit_scale and var > EPS else 1.0
    a = scale * rot @ flip
    t = md - a @ ms
    return a, t


def pose_matrix(theta: float, scale: float, mirror: bool) -> np.ndarray:
    c, s = math.cos(theta), math.sin(theta)
    r = np.array([[c, -s], [s, c]])
    flip = np.array([[-1.0, 0.0], [0.0, 1.0]]) if mirror else np.eye(2)
    return scale * r @ flip


def decompose(a: np.ndarray) -> tuple[float, float, bool]:
    """Matrix from :func:`pose_matrix` -> ``(theta_rad, scale, mirror)``."""
    det = float(np.linalg.det(a))
    mirror = det < 0
    scale = math.sqrt(abs(det))
    if mirror:
        a = a @ np.array([[-1.0, 0.0], [0.0, 1.0]])
    return math.atan2(a[1, 0], a[0, 0]), scale, mirror
