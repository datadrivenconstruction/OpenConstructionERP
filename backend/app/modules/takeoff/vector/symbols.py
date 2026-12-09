# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Symbol search on vector sheets: one example in, every occurrence out.

Deterministic geometric matching, no learned model:

1. The example is a box (or a click grown into a cluster) of ink: the strokes
   fully inside it. Longer strokes poking out are background (walls, grids).
2. Candidate poses (rotation, mirror, scale) come from aligning the example's
   rarest straight strokes onto page strokes of compatible length; full
   circles align by centre and radius.
3. Each pose is refined by a few similarity ICP steps, then scored by
   *forward* coverage (how much of the example's ink the page has there),
   *backward* coverage (how much of the page's local ink the example explains,
   so a symbol with an extra stroke is rejected) and fill agreement (solid vs
   hollow).
4. Overlapping poses are suppressed; hits carry rotation, mirror, scale and a
   confidence, and fall into tiers the review UI accepts or rejects in bulk.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from . import geometry as geo
from .model import VectorPage
from .spatial import FillIndex, PointIndex

_MIN_FWD = 0.85
_MIN_BWD = 0.85
_MIN_CELL = 0.55
_MIN_LOCAL_FWD = 0.65
_GRID = 4
_CELL_MIN_SAMPLES = 8
TIER_EXACT = 0.90
TIER_PROBABLE = 0.78


@dataclass(frozen=True)
class SearchParams:
    scale_tol: float = 0.15  # fixed mode: accepted |scale - 1|
    scale_mode: str = "fixed"  # "fixed" or "any" (0.4x to 2.5x)
    allow_mirror: bool = True
    allow_rotation: bool = True
    tolerance: float = 1.0  # multiplier on the automatic match radius
    min_confidence: float = 0.60
    max_hits: int = 2000
    max_poses: int = 400_000

    @property
    def scale_range(self) -> tuple[float, float]:
        if self.scale_mode == "any":
            return 0.4, 2.5
        return 1.0 - self.scale_tol, 1.0 + self.scale_tol


@dataclass
class Seed:
    bbox: tuple[float, float, float, float]
    segs: np.ndarray  # (K,4) strokes fully inside the example
    lines: np.ndarray  # merged straight strokes
    circles: np.ndarray  # (C,3) full circles cx cy r
    fills: list[list[np.ndarray]]
    diag: float
    stroke_w: float

    @property
    def center(self) -> tuple[float, float]:
        return (self.bbox[0] + self.bbox[2]) / 2.0, (self.bbox[1] + self.bbox[3]) / 2.0


@dataclass
class SymbolHit:
    x: float
    y: float
    bbox: tuple[float, float, float, float]
    quad: list[tuple[float, float]]
    rotation_deg: float
    mirrored: bool
    scale: float
    confidence: float
    forward: float
    backward: float
    fill: float
    is_seed: bool = False
    group: str = "review"

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": self.x,
            "y": self.y,
            "bbox_x0": self.bbox[0],
            "bbox_y0": self.bbox[1],
            "bbox_x1": self.bbox[2],
            "bbox_y1": self.bbox[3],
            "quad": [[p[0], p[1]] for p in self.quad],
            "rotation_deg": round(self.rotation_deg, 2),
            "mirrored": self.mirrored,
            "scale": round(self.scale, 4),
            "confidence": round(self.confidence, 3),
            "forward": round(self.forward, 3),
            "backward": round(self.backward, 3),
            "fill": round(self.fill, 3),
            "is_seed": self.is_seed,
            "group": self.group,
        }


@dataclass
class SearchResult:
    hits: list[SymbolHit] = field(default_factory=list)
    seed: Seed | None = None
    note: str | None = None
    stats: dict[str, Any] = field(default_factory=dict)

    def groups(self) -> list[dict[str, Any]]:
        out = []
        for name in ("exact", "probable", "review"):
            members = [i for i, h in enumerate(self.hits) if h.group == name]
            if members:
                out.append(
                    {
                        "id": name,
                        "count": len(members),
                        "min_confidence": round(min(self.hits[i].confidence for i in members), 3),
                        "hits": members,
                        "mirrored": sum(self.hits[i].mirrored for i in members),
                        "scaled": sum(abs(self.hits[i].scale - 1.0) > 0.06 for i in members),
                    }
                )
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "hits": [h.to_dict() for h in self.hits],
            "groups": self.groups(),
            "seed_found": self.seed is not None,
            "seed_bbox": list(self.seed.bbox) if self.seed else None,
            "note": self.note,
            "stats": self.stats,
        }


# ── seed ────────────────────────────────────────────────────────────────────


def seed_from_box(page: VectorPage, box: tuple[float, float, float, float]) -> Seed | None:
    """Ink fully inside ``box`` (strokes poking out are background)."""
    x0, y0, x1, y1 = box
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    diag0 = math.hypot(x1 - x0, y1 - y0)
    pad = 0.02 * diag0 + 0.3
    ids = page.seg_index.query(x0 - pad, y0 - pad, x1 + pad, y1 + pad)
    if len(ids) == 0:
        return None
    sb = page.seg_bbox[ids]
    inside = (sb[:, 0] >= x0 - pad) & (sb[:, 1] >= y0 - pad) & (sb[:, 2] <= x1 + pad) & (sb[:, 3] <= y1 + pad)
    ids = ids[inside]
    if len(ids) == 0:
        return None
    segs = page.seg[ids]
    ink = (
        float(segs[:, [0, 2]].min()),
        float(segs[:, [1, 3]].min()),
        float(segs[:, [0, 2]].max()),
        float(segs[:, [1, 3]].max()),
    )
    diag = math.hypot(ink[2] - ink[0], ink[3] - ink[1])
    if diag < 1.0:
        return None
    straight = segs[~page.seg_curve[ids]]
    lines = geo.union_collinear(straight) if len(straight) else np.zeros((0, 4))
    rows = np.unique(page.seg_path[ids])
    circ = np.zeros((0, 3))
    if len(page.circles):
        c = page.circles
        m = np.isin(c[:, 4].astype(np.int64), rows) & (c[:, 3] >= 330.0)
        if m.any():
            circ = c[m][:, :3]
    fills = [subs for pid, subs in page.fills if pid in set(rows.tolist())]
    w = page.path_width[rows]
    w = w[w > 0]
    return Seed(ink, segs, lines, circ, fills, diag, float(np.median(w)) if len(w) else 0.3)


def _limits(page: VectorPage) -> tuple[float, float]:
    lmax = float(min(150.0, max(24.0, 0.05 * max(page.width, page.height))))
    return lmax, 1.6 * lmax


def seed_from_click(page: VectorPage, x: float, y: float) -> Seed | None:
    """Grow a click into the touching cluster of short strokes under it.

    Long strokes (walls, grids) never join a cluster, a closed shape around the
    cluster is preferred over its contents, and the result is the ink inside
    the final box. Returns ``None`` when nothing short is under the click or the
    cluster would be larger than a symbol, in which case the caller should ask
    for a drawn box instead.
    """
    lmax, dmax = _limits(page)
    probe = max(2.0, 0.004 * max(page.width, page.height))
    near = page.seg_index.query(x - dmax, y - dmax, x + dmax, y + dmax)
    near = near[page.seg_len[near] <= lmax]
    if len(near) == 0:
        return None
    segs = page.seg[near]
    d = _point_seg_dist(np.array([[x, y]]), segs)[0]
    j = int(np.argmin(d))
    if d[j] > probe:
        return None
    comp = _components(segs, gap=max(0.8, 2.0 * float(page.path_width[page.seg_path[near[j]]])))
    mine = comp == comp[j]
    box = _bbox_of(segs[mine])
    # Prefer the smallest other cluster that encloses this one and is still symbol sized.
    best = None
    for c in np.unique(comp):
        if c == comp[j]:
            continue
        cb = _bbox_of(segs[comp == c])
        if cb[0] <= box[0] and cb[1] <= box[1] and cb[2] >= box[2] and cb[3] >= box[3]:
            area = (cb[2] - cb[0]) * (cb[3] - cb[1])
            if best is None or area < best[0]:
                best = (area, cb)
    if best is not None:
        box = best[1]
    # Absorb loose clusters sitting inside the box (a dot inside a ring).
    if math.hypot(box[2] - box[0], box[3] - box[1]) > dmax:
        return None
    return seed_from_box(page, box)


def _bbox_of(segs: np.ndarray) -> tuple[float, float, float, float]:
    return (
        float(segs[:, [0, 2]].min()),
        float(segs[:, [1, 3]].min()),
        float(segs[:, [0, 2]].max()),
        float(segs[:, [1, 3]].max()),
    )


def _point_seg_dist(p: np.ndarray, s: np.ndarray) -> np.ndarray:
    a, b = s[:, :2][None], s[:, 2:][None]
    v = b - a
    L2 = (v**2).sum(-1)
    L2 = np.where(L2 < 1e-12, 1.0, L2)
    t = np.clip(((p[:, None, :] - a) * v).sum(-1) / L2, 0.0, 1.0)
    proj = a + t[..., None] * v
    return np.hypot(*(p[:, None, :] - proj).transpose(2, 0, 1))


def _components(segs: np.ndarray, gap: float) -> np.ndarray:
    n = len(segs)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    ends = np.vstack([segs[:, :2], segs[:, 2:]])
    for i in range(n):
        d = _point_seg_dist(ends, segs[i : i + 1])[:, 0]
        for k in np.nonzero(d <= gap)[0]:
            a, b = find(i), find(int(k) % n)
            if a != b:
                parent[a] = b
    return np.array([find(i) for i in range(n)])


# ── page ink ────────────────────────────────────────────────────────────────


def _page_ink(page: VectorPage, r: float) -> PointIndex:
    key = round(r, 3)
    cache = page.__dict__.setdefault("_ink_cache", {})
    if key not in cache:
        pts, owner = geo.sample_segments(page.seg, 0.75 * r)
        cache[key] = PointIndex(pts, 2.0 * r, payload=owner)
    return cache[key]


def _page_fills(page: VectorPage, max_diag: float) -> FillIndex | None:
    cache = page.__dict__.setdefault("_fill_cache", {})
    key = int(max_diag // 8)
    if key not in cache:
        keep = [subs for (_, subs), d in zip(page.fills, page.fill_box_diag, strict=True) if d <= max_diag]
        cache[key] = FillIndex(keep) if keep else None
    return cache[key]


# ── search ──────────────────────────────────────────────────────────────────


def find_symbols(page: VectorPage, seed: Seed, params: SearchParams | None = None) -> SearchResult:  # noqa: C901
    """Find every occurrence of ``seed`` on ``page``."""
    params = params or SearchParams()
    t0 = time.perf_counter()
    res = SearchResult(seed=seed)
    if page.n_segments == 0:
        res.note = "no_vector_layer"
        return res
    r = float(np.clip(0.045 * seed.diag * params.tolerance, 0.35, 2.5))
    r = max(r, 0.6 * seed.stroke_w * params.tolerance)
    smin, smax = params.scale_range
    ink = _page_ink(page, r)
    s_pts, _ = geo.sample_segments(seed.segs, 0.75 * r)
    if len(s_pts) < 4:
        res.note = "seed_too_small"
        return res
    cx, cy = seed.center

    poses = _candidate_poses(page, seed, params, s_pts, r, (smin, smax))
    res.stats["poses"] = len(poses[0])
    if len(poses[0]) == 0:
        res.note = None
        res.stats["seconds"] = round(time.perf_counter() - t0, 3)
        return res
    amat, tvec, mir = poses

    # Stage 1: cheap coverage of a strided subset, vectorised over poses.
    k1 = min(len(s_pts), 28)
    sub = s_pts[np.linspace(0, len(s_pts) - 1, k1).astype(np.int64)]
    keep_idx: list[np.ndarray] = []
    chunk = max(1, 60_000 // k1)
    for lo in range(0, len(amat), chunk):
        a, t = amat[lo : lo + chunk], tvec[lo : lo + chunk]
        q = np.einsum("qj,nij->nqi", sub, a) + t[:, None, :]
        d, o = ink.nearest(q.reshape(-1, 2), with_payload=True)
        hit = d.reshape(len(a), k1) <= r
        scl = np.sqrt(np.abs(np.linalg.det(a)))[:, None]
        short = page.seg_len[np.where(o >= 0, o, 0)].reshape(len(a), k1) <= 1.3 * seed.diag * scl
        keep_idx.append(lo + np.nonzero((hit.mean(axis=1) >= 0.5) & ((hit & short).mean(axis=1) >= 0.35))[0])
    surv = np.concatenate(keep_idx) if keep_idx else np.zeros(0, dtype=np.int64)
    res.stats["survivors"] = int(len(surv))

    seed_fill = FillIndex(seed.fills) if seed.fills else None
    fill_idx = _page_fills(page, 3.0 * seed.diag) if page.fills else None
    grid = _fill_grid(seed, r)
    seed_fill_mask = seed_fill.covered(grid) if seed_fill is not None else np.zeros(len(grid), dtype=bool)
    half = np.array([(seed.bbox[2] - seed.bbox[0]) / 2.0, (seed.bbox[3] - seed.bbox[1]) / 2.0])
    center = np.array([cx, cy])

    # Stage 2: batched ICP refinement, then a vectorised full-coverage gate.
    icp_pts = s_pts[np.linspace(0, len(s_pts) - 1, min(len(s_pts), 72)).astype(np.int64)]
    amat, tvec, mir = _refine_batch(ink, icp_pts, amat[surv], tvec[surv], mir[surv], r, (smin, smax), iters=2)
    keep2: list[int] = []
    qn = len(s_pts)
    step = max(1, 40_000 // qn)
    for lo in range(0, len(amat), step):
        a_, t_ = amat[lo : lo + step], tvec[lo : lo + step]
        q_ = np.einsum("qj,nij->nqi", s_pts, a_) + t_[:, None, :]
        d_, o_ = ink.nearest(q_.reshape(-1, 2), with_payload=True)
        hit_ = d_.reshape(len(a_), qn) <= r
        scl = np.sqrt(np.abs(np.linalg.det(a_)))[:, None]
        short_ = page.seg_len[np.where(o_ >= 0, o_, 0)].reshape(len(a_), qn) <= 1.3 * seed.diag * scl
        ok_ = (hit_.mean(axis=1) >= _MIN_FWD) & ((hit_ & short_).mean(axis=1) >= _MIN_LOCAL_FWD)
        keep2.extend((lo + np.nonzero(ok_)[0]).tolist())
    res.stats["refined"] = len(keep2)
    cell_of = _cell_ids(s_pts - np.array([seed.bbox[0], seed.bbox[1]]), 2.0 * half)
    scored: list[tuple[float, SymbolHit]] = []
    for pi in keep2:
        a, t, mirror = amat[pi], tvec[pi], bool(mir[pi])
        sc = math.sqrt(abs(float(np.linalg.det(a))))
        if not (smin * 0.97 <= sc <= smax * 1.03):
            continue
        q = s_pts @ a.T + t
        dist, owner = ink.nearest(q, with_payload=True)
        hit_mask = dist <= r
        fwd = float(hit_mask.mean())
        if fwd < _MIN_FWD:
            continue
        # Credit from long background strokes (walls, grid lines) is capped: a hollow
        # square must not be "found" in the corner where four long lines happen to meet.
        short = page.seg_len[np.where(owner >= 0, owner, 0)] <= 1.3 * seed.diag * sc
        if float((hit_mask & short).mean()) < _MIN_LOCAL_FWD:
            continue
        f_cells = _cell_min(hit_mask, cell_of)
        if f_cells < _MIN_CELL:
            continue
        bwd, b_cells = _backward(ink, page, seed, a, t, sc, r, center, half)
        if bwd < _MIN_BWD or b_cells < _MIN_CELL:
            continue
        fill = _fill_iou(fill_idx, grid, seed_fill_mask, a, t)
        if fill < 0.6:
            continue
        conf = fwd * (bwd**0.7) * fill * (0.5 + 0.5 * min(f_cells, b_cells))
        if conf < params.min_confidence:
            continue
        theta, _, mir_ = geo.decompose(a)
        c_page = a @ center + t
        corners = np.array(
            [
                [seed.bbox[0], seed.bbox[1]],
                [seed.bbox[2], seed.bbox[1]],
                [seed.bbox[2], seed.bbox[3]],
                [seed.bbox[0], seed.bbox[3]],
            ]
        )
        quad = corners @ a.T + t
        hit = SymbolHit(
            x=float(c_page[0]),
            y=float(c_page[1]),
            bbox=(float(quad[:, 0].min()), float(quad[:, 1].min()), float(quad[:, 0].max()), float(quad[:, 1].max())),
            quad=[(float(p[0]), float(p[1])) for p in quad],
            rotation_deg=math.degrees(theta) % 360.0,
            mirrored=mir_,
            scale=sc,
            confidence=conf,
            forward=fwd,
            backward=bwd,
            fill=fill,
        )
        scored.append((conf, hit))

    scored.sort(key=lambda s: -s[0])
    kept: list[SymbolHit] = []
    nms = max(0.30 * seed.diag, 1.5 * r)
    ck = np.zeros((0, 2))
    for _, h in scored:
        if len(ck) and (np.hypot(ck[:, 0] - h.x, ck[:, 1] - h.y) < nms * max(h.scale, 0.5)).any():
            continue
        kept.append(h)
        ck = np.vstack([ck, [h.x, h.y]])
        if len(kept) >= params.max_hits:
            break
    for h in kept:
        h.is_seed = math.hypot(h.x - cx, h.y - cy) <= 0.25 * seed.diag
        h.group = "exact" if h.confidence >= TIER_EXACT else "probable" if h.confidence >= TIER_PROBABLE else "review"
    kept.sort(key=lambda h: (h.y, h.x))
    res.hits = kept
    res.stats.update({"radius": round(r, 3), "seconds": round(time.perf_counter() - t0, 3), "ink_points": len(ink)})
    return res


def _candidate_poses(page, seed, params, s_pts, r, srange):
    smin, smax = srange
    flips = (False, True) if params.allow_mirror else (False,)
    A: list[np.ndarray] = []
    T: list[np.ndarray] = []
    M: list[np.ndarray] = []
    budget = params.max_poses

    def push(a: np.ndarray, t: np.ndarray, m: bool) -> None:
        A.append(a)
        T.append(t)
        M.append(np.full(len(a), m))

    page_lines = page.straight_lines
    lines = seed.lines
    if len(lines):
        ll = np.hypot(lines[:, 2] - lines[:, 0], lines[:, 3] - lines[:, 1])
        # Tiny strokes (closing segments of curves) are not alignment anchors.
        lines = lines[ll >= max(3.0 * r, 0.2 * seed.diag)]
    if len(lines) and len(page_lines):
        plen = np.hypot(page_lines[:, 2] - page_lines[:, 0], page_lines[:, 3] - page_lines[:, 1])
        order = np.argsort(plen)
        sp = plen[order]
        slen = np.hypot(lines[:, 2] - lines[:, 0], lines[:, 3] - lines[:, 1])
        counts = np.searchsorted(sp, slen * smax) - np.searchsorted(sp, slen * smin)
        eligible = np.nonzero(slen >= 0.3 * slen.max())[0]
        pick = eligible[np.argsort(counts[eligible], kind="stable")][:3]
        for ai in pick:
            if counts[ai] == 0 or counts[ai] * 4 > budget:
                continue
            lo, hi = np.searchsorted(sp, slen[ai] * smin), np.searchsorted(sp, slen[ai] * smax)
            cand = page_lines[order[lo:hi]]
            a0, a1 = lines[ai, :2], lines[ai, 2:]
            va = a1 - a0
            for flip in flips:
                fva = np.array([-va[0], va[1]]) if flip else va
                for rev in (False, True):
                    b0 = cand[:, 2:] if rev else cand[:, :2]
                    b1 = cand[:, :2] if rev else cand[:, 2:]
                    vb = b1 - b0
                    s = np.hypot(vb[:, 0], vb[:, 1]) / np.hypot(*va)
                    if params.allow_rotation:
                        th = np.arctan2(vb[:, 1], vb[:, 0]) - math.atan2(fva[1], fva[0])
                    else:
                        th = np.zeros(len(cand))
                        # Upright only: keep poses whose direction already matches.
                        ok = np.abs(np.sin(np.arctan2(vb[:, 1], vb[:, 0]) - math.atan2(fva[1], fva[0]))) < 0.02
                        cand_ok = ok
                        if not cand_ok.any():
                            continue
                        b0, vb, s, th = b0[cand_ok], vb[cand_ok], s[cand_ok], th[cand_ok]
                    c, sn = np.cos(th), np.sin(th)
                    f = np.array([[-1.0, 0.0], [0.0, 1.0]]) if flip else np.eye(2)
                    rot = np.stack([np.stack([c, -sn], -1), np.stack([sn, c], -1)], axis=1)
                    a = s[:, None, None] * (rot @ f)
                    t = b0 - a @ a0
                    push(a, t, flip)
    elif len(seed.circles) and len(page.circles):
        # Circle-only example: align centres and radii; rotation is tried in steps
        # unless the example is rotation symmetric about the circle centre.
        sc = seed.circles[np.argmax(seed.circles[:, 2])]
        pc = page.circles[page.circles[:, 3] >= 330.0]
        pc = pc[(pc[:, 2] >= sc[2] * smin) & (pc[:, 2] <= sc[2] * smax)]
        if len(pc):
            steps = [0.0] if _rot_symmetric(s_pts, sc[:2], r) else list(np.radians(np.arange(0, 360, 5.0)))
            for flip in flips:
                for th in steps if params.allow_rotation else [0.0]:
                    s = pc[:, 2] / sc[2]
                    c, sn = math.cos(th), math.sin(th)
                    f = np.array([[-1.0, 0.0], [0.0, 1.0]]) if flip else np.eye(2)
                    rot = np.array([[c, -sn], [sn, c]]) @ f
                    a = s[:, None, None] * rot[None]
                    t = pc[:, :2] - a @ sc[:2]
                    push(a, t, flip)
    if not A:
        return np.zeros((0, 2, 2)), np.zeros((0, 2)), np.zeros(0, dtype=bool)
    a, t, m = np.concatenate(A), np.concatenate(T), np.concatenate(M)
    key = np.column_stack(
        [
            np.round(t / max(r, 0.3)),
            np.round(np.arctan2(a[:, 1, 0], a[:, 0, 0]) / 0.05),
            np.round(np.hypot(a[:, 0, 0], a[:, 1, 0]) / 0.04),
            m,
        ]
    )
    _, uniq = np.unique(key, axis=0, return_index=True)
    uniq = np.sort(uniq)[:budget]
    return a[uniq], t[uniq], m[uniq]


def _rot_symmetric(pts: np.ndarray, c, r: float) -> bool:
    idx = PointIndex(pts, 2.0 * r)
    for deg in (37.0, 90.0, 143.0, 211.0):
        th = math.radians(deg)
        rot = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]])
        q = (pts - c) @ rot.T + c
        if (idx.nearest(q) <= r).mean() < 0.95:
            return False
    return True


def _refine_batch(ink, s_pts, a, t, mir, r, srange, iters: int = 3):
    """Similarity ICP over many poses at once (mirror state fixed per pose)."""
    n, q = len(a), len(s_pts)
    if n == 0:
        return a, t, mir
    a, t = a.copy(), t.copy()
    flip = np.where(mir, -1.0, 1.0)
    sf = s_pts[None, :, :] * np.stack([flip, np.ones(n)], axis=1)[:, None, :]  # (n,q,2) flipped sources
    step = max(1, 30_000 // q)
    for _ in range(iters):
        for lo in range(0, n, step):
            sl = slice(lo, lo + step)
            an, tn = a[sl], t[sl]
            pts = np.einsum("qj,nij->nqi", s_pts, an) + tn[:, None, :]
            d, nn = ink.nearest(pts.reshape(-1, 2), with_points=True)
            d = d.reshape(len(an), q)
            nn = nn.reshape(len(an), q, 2)
            w = (d <= 1.6 * r).astype(np.float64)
            cnt = w.sum(axis=1)
            ok = cnt >= 6
            if not ok.any():
                continue
            wc = np.maximum(cnt, 1.0)[:, None]
            nn = np.nan_to_num(nn)
            ms = (sf[sl] * w[..., None]).sum(axis=1) / wc
            md = (nn * w[..., None]).sum(axis=1) / wc
            sc_ = (sf[sl] - ms[:, None, :]) * w[..., None]
            dc_ = nn - md[:, None, :]
            cov = np.einsum("nqi,nqj->nij", dc_ * w[..., None], sc_) / wc[:, :, None]
            u, sv, vt = np.linalg.svd(cov)
            sgn = np.sign(np.linalg.det(u) * np.linalg.det(vt))
            sgn = np.where(sgn == 0, 1.0, sgn)
            dmat = np.zeros_like(cov)
            dmat[:, 0, 0] = 1.0
            dmat[:, 1, 1] = sgn
            rot = u @ dmat @ vt
            var = (sc_**2).sum(axis=(1, 2)) / cnt.clip(1)
            scale = (sv[:, 0] + sv[:, 1] * sgn) / np.maximum(var, 1e-12)
            good = ok & (scale >= srange[0] * 0.97) & (scale <= srange[1] * 1.03)
            fm = np.zeros_like(cov)
            fm[:, 0, 0] = flip[sl]
            fm[:, 1, 1] = 1.0
            new_a = scale[:, None, None] * (rot @ fm)
            new_t = md - np.einsum("nij,nj->ni", scale[:, None, None] * rot, ms)
            an[good], tn[good] = new_a[good], new_t[good]
            a[sl], t[sl] = an, tn
    return a, t, mir


def _refine(ink, s_pts, a, t, mirror, r, srange, params):
    for _ in range(3):
        q = s_pts @ a.T + t
        d, nn = ink.nearest(q, with_points=True)
        ok = d <= 1.6 * r
        if ok.sum() < 6:
            break
        a2, t2 = geo.similarity_from_pairs(
            s_pts[ok], nn[ok], mirror=mirror, fit_scale=params.scale_mode == "any" or True
        )
        sc = math.sqrt(abs(float(np.linalg.det(a2))))
        if not (srange[0] * 0.97 <= sc <= srange[1] * 1.03):
            break
        a, t = a2, t2
    return a, t


def _backward(
    ink: PointIndex, page: VectorPage, seed: Seed, a, t, sc: float, r: float, center, half
) -> tuple[float, float]:
    """Share of the page's local ink around the pose that the example explains."""
    inv = np.linalg.inv(a)
    rad = float(np.hypot(*half)) * sc + 2.0 * r
    c_page = a @ center + t
    idx = ink.within((float(c_page[0]), float(c_page[1])), rad)
    if len(idx) == 0:
        return 1.0, 1.0
    owner = ink.payload[idx]
    pts = ink.pts[idx]
    pad = 1.5 * r / sc
    lim = half + pad

    def inside(p: np.ndarray) -> np.ndarray:
        q = (p - t) @ inv.T - center
        return (np.abs(q[:, 0]) <= lim[0]) & (np.abs(q[:, 1]) <= lim[1])

    segs = page.seg[owner]
    local = inside(pts) & inside(segs[:, :2]) & inside(segs[:, 2:])
    if not local.any():
        return 1.0, 1.0
    s_pts, _ = geo.sample_segments(seed.segs, 0.75 * r)
    mine = PointIndex(s_pts @ a.T + t, 2.0 * r)
    lp = pts[local]
    ok = mine.nearest(lp) <= r
    rel = (lp - t) @ inv.T - center + half
    return float(ok.mean()), _cell_min(ok, _cell_ids(rel, 2.0 * half))


def _cell_ids(rel: np.ndarray, size: np.ndarray) -> np.ndarray:
    """Cell index on a coarse grid over the example box; ``rel`` is relative to its corner."""
    g = np.clip(np.floor(rel / np.maximum(size, 1e-9) * _GRID).astype(np.int64), 0, _GRID - 1)
    return g[:, 0] * _GRID + g[:, 1]


def _cell_min(ok: np.ndarray, cells: np.ndarray) -> float:
    """Worst coverage over cells holding enough samples (a missing sub-structure shows here)."""
    tot = np.bincount(cells, minlength=_GRID * _GRID)
    hit = np.bincount(cells, weights=ok.astype(np.float64), minlength=_GRID * _GRID)
    m = tot >= _CELL_MIN_SAMPLES
    return float((hit[m] / tot[m]).min()) if m.any() else 1.0


def _fill_grid(seed: Seed, r: float) -> np.ndarray:
    x0, y0, x1, y1 = seed.bbox
    step = max(r, max(x1 - x0, y1 - y0) / 24.0)
    gx = np.arange(x0 + step / 2, x1, step)
    gy = np.arange(y0 + step / 2, y1, step)
    if len(gx) == 0 or len(gy) == 0:
        return np.zeros((0, 2))
    return np.column_stack([np.repeat(gx, len(gy)), np.tile(gy, len(gx))])


def _fill_iou(fill_idx: FillIndex | None, grid: np.ndarray, seed_mask: np.ndarray, a, t) -> float:
    if len(grid) == 0:
        return 1.0
    cand = fill_idx.covered(grid @ a.T + t) if fill_idx is not None else np.zeros(len(grid), dtype=bool)
    union = (cand | seed_mask).sum()
    if union == 0:
        return 1.0
    return float((cand & seed_mask).sum() / union)
