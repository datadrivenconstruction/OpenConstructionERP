# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Join plan sheets split at match lines into one takeoff space.

Each sheet carries its vector segments and a calibrated scale (metres per sheet
unit). A join names the seam side on both sheets. The second sheet is placed by
matching linework along the seam: features that cross (abutting sheets) or lie in
the shared strip (overlapping sheets) vote for a translation, and the placement
is then *checked*: enough independent matches, a tight residual, no competing
alignment and no unexplained linework. A seam that cannot be checked is reported
as ``unverified`` with the reason; a seam whose geometry disagrees is ``failed``.
A check never reports ``verified`` on thin evidence.

Sheet coordinates are as supplied (y down for raster/screen, y up for PDF user
space); sides are named in that frame: left = min x, right = max x, top = min y,
bottom = max y. Poses are similarities ``world = s * R(theta) * p + t``.
"""

from __future__ import annotations

import math
import statistics
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from app.modules.takeoff.materials import geom
from app.modules.takeoff.materials.errors import MaterialsError

Status = Literal["verified", "unverified", "failed"]
Side = Literal["left", "right", "top", "bottom"]
_NORMALS: dict[str, tuple[float, float]] = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}
_MAX_FEATURES = 600
_MAX_SEGMENTS = 200_000

# thresholds of the seam check
MIN_MATCHES_ABUT = 3
MIN_MATCHES_OVERLAP = 6
MIN_COVERAGE = 0.8  # share of features on the thinner side that must be explained
AMBIGUITY_RATIO = 0.8  # a rival alignment this strong makes the result ambiguous
ANGLE_TOL_DEG = 3.0


@dataclass(frozen=True)
class Segment:
    x1: float
    y1: float
    x2: float
    y2: float
    layer: str = ""

    @property
    def length(self) -> float:
        return math.hypot(self.x2 - self.x1, self.y2 - self.y1)


@dataclass(frozen=True)
class Sheet:
    id: str
    width: float
    height: float
    scale: float  # metres per sheet unit
    segments: tuple[Segment, ...] = ()
    rotation_deg: float = 0.0

    def validate(self) -> None:
        if not self.id:
            raise MaterialsError("missing_field", "sheet id is required")
        for n in ("width", "height", "scale"):
            v = getattr(self, n)
            if not (math.isfinite(v) and v > 0):
                raise MaterialsError("non_positive_value", f"sheet {self.id}: {n} must be > 0")
        if not math.isfinite(self.rotation_deg):
            raise MaterialsError("invalid_value", f"sheet {self.id}: rotation must be finite")
        if len(self.segments) > _MAX_SEGMENTS:
            raise MaterialsError("too_many_segments", f"sheet {self.id}: too many segments")


@dataclass(frozen=True)
class Pose:
    """world = scale * R(theta) * local + (tx, ty); ``scale`` is metres per sheet unit."""

    scale: float
    theta_deg: float
    tx: float
    ty: float

    def apply(self, p: geom.Point) -> geom.Point:
        c, s = math.cos(math.radians(self.theta_deg)), math.sin(math.radians(self.theta_deg))
        return (self.scale * (c * p[0] - s * p[1]) + self.tx, self.scale * (s * p[0] + c * p[1]) + self.ty)

    def inverse(self, p: geom.Point) -> geom.Point:
        c, s = math.cos(math.radians(self.theta_deg)), math.sin(math.radians(self.theta_deg))
        x, y = (p[0] - self.tx) / self.scale, (p[1] - self.ty) / self.scale
        return (c * x + s * y, -s * x + c * y)

    def moved(self, dx: float, dy: float) -> Pose:
        return Pose(self.scale, self.theta_deg, self.tx + dx, self.ty + dy)

    def as_dict(self) -> dict[str, float]:
        return {"scale": self.scale, "theta_deg": self.theta_deg, "tx": self.tx, "ty": self.ty}


@dataclass(frozen=True)
class Join:
    a: str
    a_side: Side
    b: str
    b_side: Side
    mode: Literal["abut", "overlap"] = "abut"
    overlap_m: float = 0.0  # overlap mode: how far B reaches back over A (nominal)
    search_m: float = 2.0  # overlap mode: nominal placement uncertainty
    manual_along_m: float | None = None  # abut mode: operator-chosen shift along the seam
    tol_m: float = 0.02  # matching tolerance in metres
    band_m: float | None = None  # seam-adjacent strip examined (default: 2 % of the sheet)


@dataclass
class SeamCheck:
    a: str
    b: str
    status: Status
    reason: str
    message: str
    placed_by: Literal["geometry", "manual", "nominal"]
    translation: tuple[float, float]
    extra_rotation_deg: float
    matches: int
    features_a: int
    features_b: int
    coverage: float
    rms_m: float
    rival_matches: int
    seam: list[list[float]] = field(default_factory=list)  # world endpoints of the seam line
    pairs: list[dict[str, Any]] = field(default_factory=list)
    unmatched: list[dict[str, Any]] = field(default_factory=list)
    candidates: list[dict[str, Any]] = field(default_factory=list)  # best shifts along the seam, strongest first

    @property
    def verified(self) -> bool:
        return self.status == "verified"

    def as_dict(self) -> dict[str, Any]:
        return {
            "a": self.a, "b": self.b, "status": self.status, "verified": self.verified, "reason": self.reason,
            "message": self.message, "placed_by": self.placed_by, "translation": list(self.translation),
            "extra_rotation_deg": self.extra_rotation_deg, "matches": self.matches,
            "features_a": self.features_a, "features_b": self.features_b, "coverage": self.coverage,
            "rms_m": self.rms_m, "rival_matches": self.rival_matches, "seam": self.seam,
            "pairs": self.pairs, "unmatched": self.unmatched, "candidates": self.candidates,
        }  # fmt: skip


def _edge(sheet: Sheet, side: str) -> tuple[geom.Point, geom.Point]:
    w, h = sheet.width, sheet.height
    return {
        "left": ((0.0, 0.0), (0.0, h)),
        "right": ((w, 0.0), (w, h)),
        "top": ((0.0, 0.0), (w, 0.0)),
        "bottom": ((0.0, h), (w, h)),
    }[side]


def _norm_angle(deg: float) -> float:
    return deg % 180.0


def _angle_gap(a: float, b: float) -> float:
    d = abs(_norm_angle(a) - _norm_angle(b))
    return min(d, 180.0 - d)


@dataclass(frozen=True)
class _Feat:
    x: float
    y: float
    angle: float  # world angle of the carrying line, mod 180
    layer: str
    weight: float


def _features_abut(sheet: Sheet, pose: Pose, side: str, band_m: float) -> list[_Feat]:
    """Where linework meets the seam line, extended to it, in world metres."""
    e0, e1 = (pose.apply(p) for p in _edge(sheet, side))
    dx, dy = e1[0] - e0[0], e1[1] - e0[1]
    el = math.hypot(dx, dy)
    ux, uy = dx / el, dy / el
    nx, ny = -uy, ux
    feats: list[_Feat] = []
    for sg in sheet.segments:
        p, q = pose.apply((sg.x1, sg.y1)), pose.apply((sg.x2, sg.y2))
        dp, dq = (p[0] - e0[0]) * nx + (p[1] - e0[1]) * ny, (q[0] - e0[0]) * nx + (q[1] - e0[1]) * ny
        near = p if abs(dp) <= abs(dq) else q
        dn = dp if abs(dp) <= abs(dq) else dq
        if abs(dn) > band_m:
            continue
        vx, vy = q[0] - p[0], q[1] - p[1]
        vl = math.hypot(vx, vy)
        if vl < 1e-9:
            continue
        if abs(vx * nx + vy * ny) / vl < math.sin(math.radians(10)):  # (nearly) parallel to the seam: no information
            continue
        # extend the line to the seam line (distance dn along the normal)
        t = -dn / ((vx * nx + vy * ny) / vl)
        hit = (near[0] + t * vx / vl, near[1] + t * vy / vl)
        if abs(t) > 4 * band_m + 1e-9:
            continue
        s_along = (hit[0] - e0[0]) * ux + (hit[1] - e0[1]) * uy
        if s_along < -band_m or s_along > el + band_m:
            continue
        feats.append(_Feat(hit[0], hit[1], math.degrees(math.atan2(vy, vx)) % 180.0, sg.layer, min(vl, 1.0) + 0.1))
    return _cap(feats)


def _features_overlap(sheet: Sheet, pose: Pose, side: str, reach_m: float, edge_tol_m: float) -> list[_Feat]:
    e0, e1 = (pose.apply(p) for p in _edge(sheet, side))
    dx, dy = e1[0] - e0[0], e1[1] - e0[1]
    el = math.hypot(dx, dy)
    nx, ny = -dy / el, dx / el
    # inward normal: towards the sheet centre
    cx, cy = pose.apply((sheet.width / 2, sheet.height / 2))
    if (cx - e0[0]) * nx + (cy - e0[1]) * ny < 0:
        nx, ny = -nx, -ny
    border = [pose.apply(p) for p in geom.rect(0, 0, sheet.width, sheet.height)]
    feats: list[_Feat] = []
    for sg in sheet.segments:
        vl_local = sg.length
        if vl_local < 1e-12:
            continue
        ang = math.degrees(math.atan2(*(reversed(_dir(pose, sg))))) % 180.0
        for px, py in ((sg.x1, sg.y1), (sg.x2, sg.y2)):
            wx, wy = pose.apply((px, py))
            if (wx - e0[0]) * nx + (wy - e0[1]) * ny > reach_m:
                continue
            if _on_border(wx, wy, border, edge_tol_m):
                continue  # cut by the sheet edge, not a real end
            feats.append(_Feat(wx, wy, ang, sg.layer, min(vl_local * pose.scale, 1.0) + 0.1))
    return _cap(feats)


def _dir(pose: Pose, sg: Segment) -> tuple[float, float]:
    p, q = pose.apply((sg.x1, sg.y1)), pose.apply((sg.x2, sg.y2))
    return (q[0] - p[0], q[1] - p[1])


def _on_border(x: float, y: float, border: list[geom.Point], tol: float) -> bool:
    for i in range(4):
        a, b = border[i], border[(i + 1) % 4]
        l2 = (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2
        t = max(0.0, min(1.0, ((x - a[0]) * (b[0] - a[0]) + (y - a[1]) * (b[1] - a[1])) / l2))
        if math.hypot(x - (a[0] + t * (b[0] - a[0])), y - (a[1] + t * (b[1] - a[1]))) <= tol:
            return True
    return False


def _cap(feats: list[_Feat]) -> list[_Feat]:
    if len(feats) <= _MAX_FEATURES:
        return feats
    return sorted(feats, key=lambda f: -f.weight)[:_MAX_FEATURES]


def _inside(x: float, y: float, outline: list[geom.Point]) -> bool:
    n = len(outline)
    sign = 1.0 if geom.signed_area(outline) > 0 else -1.0
    return all(
        sign
        * (
            (outline[(i + 1) % n][0] - outline[i][0]) * (y - outline[i][1])
            - (outline[(i + 1) % n][1] - outline[i][1]) * (x - outline[i][0])
        )
        >= -1e-9
        for i in range(n)
    )


def _compatible(fa: _Feat, fb: _Feat) -> bool:
    if fa.layer and fb.layer and fa.layer != fb.layer:
        return False
    return _angle_gap(fa.angle, fb.angle) <= ANGLE_TOL_DEG


def _match_at(fa: list[_Feat], fb: list[_Feat], t: tuple[float, float], tol: float) -> list[tuple[int, int, float]]:
    """Greedy one-to-one matches of ``fb + t`` onto ``fa`` within ``tol``."""
    cand: list[tuple[float, int, int]] = []
    for j, b in enumerate(fb):
        bx, by = b.x + t[0], b.y + t[1]
        for i, a in enumerate(fa):
            if not _compatible(a, b):
                continue
            d = math.hypot(a.x - bx, a.y - by)
            if d <= tol:
                cand.append((d, i, j))
    cand.sort()
    used_i, used_j, out = set(), set(), []
    for d, i, j in cand:
        if i not in used_i and j not in used_j:
            used_i.add(i)
            used_j.add(j)
            out.append((i, j, d))
    return out


def _vote(
    fa: list[_Feat],
    fb: list[_Feat],
    tol: float,
    free: tuple[float, float] | None,
    window: tuple[float, float, float] | None,
) -> list[tuple[tuple[float, float], int]]:
    """Candidate translations with their match counts, best first, rivals separated by > 2*tol."""
    votes: dict[tuple[int, int], list[tuple[float, float]]] = {}
    cell = max(tol, 1e-6)
    for b in fb:
        for a in fa:
            if not _compatible(a, b):
                continue
            tx, ty = a.x - b.x, a.y - b.y
            if free is not None:
                s = tx * free[0] + ty * free[1]
                tx, ty = s * free[0], s * free[1]
            if window is not None and math.hypot(tx - window[0], ty - window[1]) > window[2]:
                continue
            votes.setdefault((round(tx / cell), round(ty / cell)), []).append((tx, ty))
    if not votes:
        return []
    scored: list[tuple[int, tuple[float, float]]] = []
    for key, pts in votes.items():
        # pool the neighbouring cells so a tolerance-wide cluster is not split across a cell boundary
        merged = list(pts)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if (dx or dy) and (key[0] + dx, key[1] + dy) in votes:
                    merged += votes[(key[0] + dx, key[1] + dy)]
        scored.append((len(merged), (statistics.fmean(p[0] for p in pts), statistics.fmean(p[1] for p in pts))))
    scored.sort(key=lambda s: -s[0])
    # evaluate the strongest few by true one-to-one matching
    out: list[tuple[tuple[float, float], int]] = []
    for _, t in scored[:12]:
        m = _match_at(fa, fb, t, tol)
        if m:
            out.append((t, len(m)))
    out.sort(key=lambda s: -s[1])
    return out


def _separated(t1: tuple[float, float], t2: tuple[float, float], tol: float) -> bool:
    return math.hypot(t1[0] - t2[0], t1[1] - t2[1]) > 2 * tol


def _unit(v: tuple[float, float]) -> tuple[float, float]:
    n = math.hypot(*v)
    return (v[0] / n, v[1] / n)


def place_sheet(
    sheet_a: Sheet, pose_a: Pose, sheet_b: Sheet, join: Join, a_to_b: bool = True
) -> tuple[Pose, SeamCheck]:
    """Pose of sheet B so its seam meets A's, plus the seam check (A is already placed)."""
    sheet_a.validate()
    sheet_b.validate()
    if join.a_side not in _NORMALS or join.b_side not in _NORMALS:
        raise MaterialsError("invalid_side", "side must be left, right, top or bottom")
    if join.mode not in ("abut", "overlap"):
        raise MaterialsError("invalid_value", "mode must be abut or overlap")
    if not (math.isfinite(join.tol_m) and join.tol_m > 0):
        raise MaterialsError("non_positive_value", "tolerance must be > 0")
    if join.overlap_m < 0 or join.search_m < 0:
        raise MaterialsError("negative_value", "overlap and search distances must be >= 0")

    # B's rotation: its seam normal must oppose A's seam normal in the world
    na_local = _NORMALS[join.a_side]
    ang_a = math.degrees(math.atan2(na_local[1], na_local[0])) + pose_a.theta_deg
    nb_local = _NORMALS[join.b_side]
    ang_b0 = math.degrees(math.atan2(nb_local[1], nb_local[0])) + sheet_b.rotation_deg
    extra = (ang_a + 180.0 - ang_b0) % 360.0
    extra = extra - 360.0 if extra > 180.0 else extra
    if abs(extra) < 1e-6:
        extra = 0.0
    theta_b = sheet_b.rotation_deg + extra
    base = Pose(sheet_b.scale, theta_b, 0.0, 0.0)

    ea0, ea1 = (pose_a.apply(p) for p in _edge(sheet_a, join.a_side))
    eb0, eb1 = (base.apply(p) for p in _edge(sheet_b, join.b_side))
    u = _unit((ea1[0] - ea0[0], ea1[1] - ea0[1]))
    n = (-u[1], u[0])  # across the seam
    # nominal placement: seam lines coincide, near ends line up
    na_w = (math.cos(math.radians(ang_a)), math.sin(math.radians(ang_a)))
    b_mid = ((eb0[0] + eb1[0]) / 2, (eb0[1] + eb1[1]) / 2)
    a_mid = ((ea0[0] + ea1[0]) / 2, (ea0[1] + ea1[1]) / 2)
    across = (a_mid[0] - b_mid[0]) * n[0] + (a_mid[1] - b_mid[1]) * n[1]
    # B reaches back over A by overlap_m, against A's outward normal
    back = join.overlap_m if join.mode == "overlap" else 0.0
    shift_n = across - back * (na_w[0] * n[0] + na_w[1] * n[1])
    a_lo = min((p[0] - ea0[0]) * u[0] + (p[1] - ea0[1]) * u[1] for p in (ea0, ea1))
    b_lo = min((p[0] - ea0[0]) * u[0] + (p[1] - ea0[1]) * u[1] for p in (eb0, eb1))
    shift_s = a_lo - b_lo
    nominal = (shift_s * u[0] + shift_n * n[0], shift_s * u[1] + shift_n * n[1])

    band_a = (
        join.band_m
        if join.band_m is not None
        else max(0.02 * min(sheet_a.width, sheet_a.height) * sheet_a.scale, 3 * join.tol_m)
    )
    band_b = (
        join.band_m
        if join.band_m is not None
        else max(0.02 * min(sheet_b.width, sheet_b.height) * sheet_b.scale, 3 * join.tol_m)
    )
    tol = join.tol_m

    if join.mode == "abut":
        placed_b = Pose(base.scale, base.theta_deg, nominal[0], nominal[1])
        fa = _features_abut(sheet_a, pose_a, join.a_side, band_a)
        fb = _features_abut(sheet_b, placed_b, join.b_side, band_b)
        min_matches = MIN_MATCHES_ABUT
        free: tuple[float, float] | None = u
        window = None
    else:
        placed_b = Pose(base.scale, base.theta_deg, nominal[0], nominal[1])
        reach_a = join.overlap_m + join.search_m + tol
        fa = _features_overlap(sheet_a, pose_a, join.a_side, reach_a, tol)
        fb = _features_overlap(sheet_b, placed_b, join.b_side, reach_a, tol)
        min_matches = MIN_MATCHES_OVERLAP
        free = None
        window = (0.0, 0.0, join.search_m + tol)

    seam_world = [list(ea0), list(ea1)]
    cand_out: list[dict[str, Any]] = []

    def in_scope(t: tuple[float, float]) -> tuple[list[int], list[int]]:
        """Features that the other sheet must explain: all of them when abutting, the shared strip when overlapping."""
        if join.mode == "abut":
            return list(range(len(fa))), list(range(len(fb)))
        ob = sheet_outline(sheet_b, placed_b.moved(t[0], t[1]))
        oa = sheet_outline(sheet_a, pose_a)
        ia = [i for i, f in enumerate(fa) if _inside(f.x, f.y, ob)]
        ib = [j for j, f in enumerate(fb) if _inside(f.x + t[0], f.y + t[1], oa)]
        return ia, ib

    def result(
        status: Status,
        reason: str,
        msg: str,
        by: str,
        t: tuple[float, float],
        m: list[tuple[int, int, float]],
        rival: int = 0,
    ) -> tuple[Pose, SeamCheck]:
        pb = placed_b.moved(t[0], t[1])
        shown_fb = [_Feat(f.x + t[0], f.y + t[1], f.angle, f.layer, f.weight) for f in fb]
        mi = {i for i, _, _ in m}
        mj = {j for _, j, _ in m}
        ia, ib = in_scope(t)
        denom = max(len(ia), len(ib))
        coverage = (len(m) / denom) if denom else 0.0
        rms = math.sqrt(sum(d * d for _, _, d in m) / len(m)) if m else 0.0
        pairs = [{"a": [fa[i].x, fa[i].y], "b": [shown_fb[j].x, shown_fb[j].y], "gap_m": d} for i, j, d in m]
        un = [{"sheet": join.a, "at": [fa[i].x, fa[i].y]} for i in ia if i not in mi]
        un += [{"sheet": join.b, "at": [shown_fb[j].x, shown_fb[j].y]} for j in ib if j not in mj]
        return pb, SeamCheck(
            a=join.a, b=join.b, status=status, reason=reason, message=msg, placed_by=by,  # type: ignore[arg-type]
            translation=(pb.tx, pb.ty), extra_rotation_deg=extra, matches=len(m), features_a=len(fa),
            features_b=len(fb), coverage=coverage, rms_m=rms, rival_matches=rival, seam=seam_world,
            pairs=pairs, unmatched=un[:200], candidates=list(cand_out),
        )  # fmt: skip

    if join.manual_along_m is not None:
        m = _match_at(fa, fb, (join.manual_along_m * u[0], join.manual_along_m * u[1]), tol)
        ia, ib = in_scope((join.manual_along_m * u[0], join.manual_along_m * u[1]))
        ok = len(m) >= min_matches and len(m) >= MIN_COVERAGE * max(len(ia), len(ib))
        if ok:
            return result(
                "verified",
                "ok",
                "Manual placement confirmed by matching linework.",
                "manual",
                (join.manual_along_m * u[0], join.manual_along_m * u[1]),
                m,
            )
        return result(
            "unverified", "manual_not_confirmed",
            "Placed where you said, but the linework does not confirm it.", "manual",
            (join.manual_along_m * u[0], join.manual_along_m * u[1]), m,
        )  # fmt: skip

    if not fa or not fb:
        return result(
            "unverified", "no_features",
            "No linework reaches this seam on " + ("either sheet" if not fa and not fb else (join.a if not fa else join.b)) + "; placed by the sheet edges only.",
            "nominal", (0.0, 0.0), [],
        )  # fmt: skip

    cands = _vote(fa, fb, tol, free, window)
    if free is not None:
        cand_out.extend({"along_m": round(t[0] * u[0] + t[1] * u[1], 4), "matches": c} for t, c in cands[:4])
    if not cands:
        if len(fa) >= min_matches and len(fb) >= min_matches:
            return result(
                "failed",
                "geometry_mismatch",
                "The linework on the two sheets does not line up at this seam.",
                "nominal",
                (0.0, 0.0),
                [],
            )
        return result(
            "unverified",
            "too_few_features",
            "Too little linework at the seam to check the placement.",
            "nominal",
            (0.0, 0.0),
            [],
        )
    best_t, best_n = cands[0]
    matches = _match_at(fa, fb, best_t, tol)
    if matches:  # refine on the inliers, then re-match
        if free is not None:
            s = statistics.median(((fa[i].x - fb[j].x) * u[0] + (fa[i].y - fb[j].y) * u[1]) for i, j, _ in matches)
            best_t = (s * u[0], s * u[1])
        else:
            best_t = (
                statistics.median(fa[i].x - fb[j].x for i, j, _ in matches),
                statistics.median(fa[i].y - fb[j].y for i, j, _ in matches),
            )
        matches = _match_at(fa, fb, best_t, tol)
    rival = max((c for t, c in cands[1:] if _separated(t, best_t, tol)), default=0)
    m = len(matches)
    ia, ib = in_scope(best_t)
    thin = max(len(ia), len(ib))  # linework either sheet shows at the seam that the other must continue
    if m < min_matches:
        if thin >= min_matches and m < 0.5 * thin:
            return result(
                "failed",
                "geometry_mismatch",
                "The linework on the two sheets does not line up at this seam.",
                "nominal",
                (0.0, 0.0),
                [],
            )
        return result(
            "unverified", "too_few_features",
            f"Only {m} matching feature(s) at the seam; at least {min_matches} are needed to verify it.",
            "geometry", best_t, matches, rival,
        )  # fmt: skip
    if rival >= AMBIGUITY_RATIO * m:
        return result(
            "unverified", "ambiguous",
            "More than one shift fits equally well (repeating geometry); choose the shift manually.",
            "geometry", best_t, matches, rival,
        )  # fmt: skip
    if m < MIN_COVERAGE * thin:
        return result(
            "failed" if m < 0.5 * thin else "unverified",
            "geometry_mismatch" if m < 0.5 * thin else "partial_match",
            f"{m} of {thin} features match; the rest of the linework disagrees.",
            "geometry", best_t, matches, rival,
        )  # fmt: skip
    return result(
        "verified",
        "ok",
        f"{m} of {thin} features match within {tol * 1000:.0f} mm.",
        "geometry",
        best_t,
        matches,
        rival,
    )


@dataclass
class StitchResult:
    poses: dict[str, Pose]
    checks: list[SeamCheck]
    unplaced: list[str]
    closure_errors: list[dict[str, Any]]

    @property
    def verified(self) -> bool:
        return (
            not self.unplaced
            and bool(self.checks)
            and all(c.verified for c in self.checks)
            and all(c["ok"] for c in self.closure_errors)
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "verified": self.verified,
            "poses": {k: v.as_dict() for k, v in self.poses.items()},
            "checks": [c.as_dict() for c in self.checks],
            "unplaced": self.unplaced,
            "closure_errors": self.closure_errors,
        }


def stitch(sheets: Sequence[Sheet], joins: Sequence[Join], root: str | None = None) -> StitchResult:
    """Place every reachable sheet in the root sheet's frame (metres)."""
    if not sheets:
        raise MaterialsError("no_sheets", "at least one sheet is required")
    by_id: dict[str, Sheet] = {}
    for s in sheets:
        s.validate()
        if s.id in by_id:
            raise MaterialsError("duplicate_sheet", f"duplicate sheet id {s.id!r}")
        by_id[s.id] = s
    for j in joins:
        if j.a not in by_id or j.b not in by_id:
            raise MaterialsError("unknown_sheet", f"join refers to an unknown sheet ({j.a}, {j.b})")
        if j.a == j.b:
            raise MaterialsError("self_join", "a sheet cannot be joined to itself")
    root_id = root or sheets[0].id
    if root_id not in by_id:
        raise MaterialsError("unknown_sheet", f"unknown root sheet {root_id!r}")
    rs = by_id[root_id]
    poses: dict[str, Pose] = {root_id: Pose(rs.scale, rs.rotation_deg, 0.0, 0.0)}
    checks: list[SeamCheck] = []
    closure: list[dict[str, Any]] = []
    pending = deque(joins)
    stalled = 0
    while pending and stalled <= len(pending):
        j = pending.popleft()
        if j.a in poses and j.b not in poses:
            pose, chk = place_sheet(by_id[j.a], poses[j.a], by_id[j.b], j)
            poses[j.b] = pose
            checks.append(chk)
            stalled = 0
        elif j.b in poses and j.a not in poses:
            flipped = Join(j.b, j.b_side, j.a, j.a_side, j.mode, j.overlap_m, j.search_m, None, j.tol_m, j.band_m)
            pose, chk = place_sheet(by_id[j.b], poses[j.b], by_id[j.a], flipped)
            poses[j.a] = pose
            checks.append(chk)
            stalled = 0
        elif j.a in poses and j.b in poses:
            # loop: the geometric placement must agree with the pose already fixed
            pose, chk = place_sheet(by_id[j.a], poses[j.a], by_id[j.b], j)
            have = poses[j.b]
            err = math.hypot(pose.tx - have.tx, pose.ty - have.ty)
            ok = chk.verified and err <= 2 * j.tol_m and abs(pose.theta_deg - have.theta_deg) < 1e-6
            closure.append({"a": j.a, "b": j.b, "error_m": err, "ok": ok, "seam_verified": chk.verified})
            stalled = 0
        else:
            pending.append(j)
            stalled += 1
    unplaced = [s.id for s in sheets if s.id not in poses]
    return StitchResult(poses, checks, unplaced, closure)


# ── measurements across sheets ─────────────────────────────────────────────
def sheet_outline(sheet: Sheet, pose: Pose) -> list[geom.Point]:
    return [pose.apply(p) for p in geom.rect(0, 0, sheet.width, sheet.height)]


def _owner_intervals(
    p: geom.Point, q: geom.Point, outlines: list[tuple[str, list[geom.Point]]]
) -> list[tuple[str, float, float]]:
    """Split segment p->q between sheets; a stretch lying on several sheets goes to the first."""
    taken: list[tuple[float, float]] = []
    out: list[tuple[str, float, float]] = []
    for sid, ol in outlines:
        iv = geom.segment_interval_in_convex(p, q, ol)
        if iv is None:
            continue
        pieces = [iv]
        for t0, t1 in taken:
            nxt: list[tuple[float, float]] = []
            for a, b in pieces:
                if b <= t0 or a >= t1:
                    nxt.append((a, b))
                else:
                    if a < t0:
                        nxt.append((a, t0))
                    if b > t1:
                        nxt.append((t1, b))
            pieces = nxt
        for a, b in pieces:
            if b - a > 1e-12:
                out.append((sid, a, b))
        taken.append(iv)
    return out


def split_polyline(
    points: Sequence[Sequence[float]], sheets: Sequence[Sheet], poses: dict[str, Pose]
) -> dict[str, Any]:
    """Length of a world-space polyline per sheet. Stretches on a shared strip count once.

    Returns per-sheet length (m), the total, and ``off_sheet`` (length outside all sheets).
    """
    pts = geom.as_points(points, "polyline")
    if len(pts) < 2:
        raise MaterialsError("polyline_too_small", "a polyline needs at least 2 points")
    outlines = [(s.id, sheet_outline(s, poses[s.id])) for s in sheets if s.id in poses]
    per: dict[str, float] = {sid: 0.0 for sid, _ in outlines}
    total = 0.0
    for p, q in zip(pts, pts[1:], strict=False):
        ln = math.dist(p, q)
        total += ln
        for sid, a, b in _owner_intervals(p, q, outlines):
            per[sid] += (b - a) * ln
    on = sum(per.values())
    return {"per_sheet": per, "total_m": total, "off_sheet_m": max(0.0, total - on)}


def split_polygon(points: Sequence[Sequence[float]], sheets: Sequence[Sheet], poses: dict[str, Pose]) -> dict[str, Any]:
    """Area of a world-space polygon per sheet. A shared strip counts once (first sheet wins)."""
    poly = geom.validate_polygon(points)
    outlines = [(s.id, sheet_outline(s, poses[s.id])) for s in sheets if s.id in poses]
    per: dict[str, float] = {}
    earlier: list[list[geom.Point]] = []
    for sid, ol in outlines:
        piece = geom.clip_convex(poly, ol)
        parts = [piece] if len(piece) >= 3 else []
        for prev in earlier:  # subtract each earlier sheet by half-plane decomposition of its outline
            nxt: list[list[geom.Point]] = []
            pc = prev if geom.signed_area(prev) > 0 else list(reversed(prev))
            for part in parts:
                inside = list(part)
                for k in range(4):
                    a, b = pc[k], pc[(k + 1) % 4]
                    out_side = geom.clip_halfplane(inside, a, b, keep_left=False)
                    if len(out_side) >= 3 and geom.area(out_side) > 1e-12:
                        nxt.append(out_side)
                    inside = geom.clip_halfplane(inside, a, b, keep_left=True)
                    if len(inside) < 3:
                        break
            parts = nxt
        per[sid] = sum(geom.area(p) for p in parts)
        earlier.append(ol)
    total = geom.area(poly)
    return {"per_sheet": per, "total_m2": total, "off_sheet_m2": max(0.0, total - sum(per.values()))}
