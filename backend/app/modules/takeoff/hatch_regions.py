"""Regions drawn as line hatching, and the callout text that names them.

CAD exports often draw a hatched area (driveway, paving, lawn) as hundreds of
separate one-segment paths with no closed outline. The closed-path detectors
see nothing there. A run of parallel, evenly spaced hatch lines does describe
the region, though: the line starts trace one side of the outline and the line
ends trace the other. This module rebuilds that outline and attaches the
callout label (a text block whose leader line points into the region, or text
inside it), including a quantity stated on the label such as ``375 SQF``.

Pure and DB-free. Input is ``PdfPage.drawings(displayed=True)`` and
``PdfPage.words(displayed=True)``, so the outline lands in the same rotated
space the viewer shows.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

Point = tuple[float, float]
Word = tuple[float, float, float, float, str]

_MIN_LINES = 6
_MIN_HATCH_LEN = 4.0
_MIN_AREA_PT2 = 2500.0
_MAX_FIRST_GAP = 30.0
_ANGLE_TOL_DEG = 1.0
_LEADER_TEXT_TOL = 8.0
_MAX_REGIONS = 40

_QTY_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(SQ\.?\s?FT\.?|SQ\.?\s?F\.?|SQF|SF|S\.F\.|LF|L\.F\.|LIN\.?\s?FT\.?|EA|M2|M²|LM)(?![A-Za-z])",
    re.IGNORECASE,
)
_UNIT_CANON = {"SQF": "SF", "SQFT": "SF", "SF": "SF", "LF": "LF", "LINFT": "LF", "EA": "EA", "M2": "m2", "M²": "m2"}
_AREA_UNITS = {"SF", "m2"}
_LETTERS_RE = re.compile(r"[^\W\d_]")
_SQFT_PER_M2 = 10.763910416709722


@dataclass
class HatchRegion:
    """One region rebuilt from a hatch run."""

    points: list[Point]
    area_pt2: float
    lines: int
    angle_deg: float
    cross: bool = False
    label: str = ""
    stated: dict[str, Any] | None = None
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    label_box: tuple[float, float, float, float] | None = field(default=None, repr=False)


def _xy(obj: Any) -> Point | None:
    if obj is None:
        return None
    if hasattr(obj, "x") and hasattr(obj, "y"):
        return (float(obj.x), float(obj.y))
    if isinstance(obj, (tuple, list)) and len(obj) >= 2:
        try:
            return (float(obj[0]), float(obj[1]))
        except (TypeError, ValueError):
            return None
    return None


def _shoelace(pts: list[Point]) -> float:
    s = 0.0
    for i, (x1, y1) in enumerate(pts):
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def _bbox(pts: list[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _inside(pt: Point, poly: list[Point]) -> bool:
    x, y = pt
    hit = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
            hit = not hit
    return hit


def _single_segments(drawings: list[Any]) -> list[tuple[Point, Point, tuple]]:
    """Unfilled paths made of exactly one straight segment: the raw material of hatching."""
    out: list[tuple[Point, Point, tuple]] = []
    for path in drawings or []:
        if not isinstance(path, dict) or path.get("fill") is not None:
            continue
        items = path.get("items") or []
        if len(items) != 1 or not items[0] or items[0][0] != "l":
            continue
        a, b = _xy(items[0][1]), _xy(items[0][2])
        if a is None or b is None or math.hypot(b[0] - a[0], b[1] - a[1]) < _MIN_HATCH_LEN:
            continue
        colour = tuple(round(float(c), 2) for c in (path.get("color") or ()))
        out.append((a, b, (colour, round(float(path.get("width") or 0.0), 2))))
    return out


@dataclass
class _Line:
    off: float
    s0: float
    s1: float
    segs: list[tuple[Point, Point]] = field(default_factory=list)


def _merge_pieces(lines: list[_Line]) -> list[_Line]:
    """Join collinear pieces of one hatch line that a region boundary chopped up."""
    out: list[_Line] = []
    for ln in sorted(lines, key=lambda x: (round(x.off * 2), x.s0)):
        last = out[-1] if out else None
        if last is not None and abs(ln.off - last.off) < 0.5 and ln.s0 - last.s1 < 2.0:
            last.s1 = max(last.s1, ln.s1)
            last.segs.extend(ln.segs)
        else:
            out.append(_Line(ln.off, ln.s0, ln.s1, list(ln.segs)))
    out.sort(key=lambda x: x.off)
    return out


def _runs(lines: list[_Line]) -> list[list[_Line]]:
    """Split parallel lines (sorted by offset) into runs of evenly spaced, overlapping lines."""
    runs: list[list[_Line]] = []
    for ln in lines:
        best: list[_Line] | None = None
        for run in runs:
            last = run[-1]
            gap = ln.off - last.off
            if gap <= 0.3 or ln.s0 >= last.s1 or ln.s1 <= last.s0:
                continue
            if len(run) >= 2:
                step = (run[-1].off - run[0].off) / (len(run) - 1)
                if not 0.5 * step <= gap <= 1.6 * step:
                    continue
            elif gap > _MAX_FIRST_GAP:
                continue
            if best is None or gap < ln.off - best[-1].off:
                best = run
        if best is None:
            runs.append([ln])
        else:
            best.append(ln)
    return runs


def _families(drawings: list[Any], min_lines: int) -> dict[tuple, list[tuple[list[tuple[Point, Point]], float, float]]]:
    """Per stroke style, the hatch families: (segments in evenly spaced parallel runs, spacing)."""
    by_style_raw: dict[tuple, list[tuple[float, Point, Point]]] = {}
    for a, b, style in _single_segments(drawings):
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0
        by_style_raw.setdefault(style, []).append((ang, a, b))
    out: dict[tuple, list[tuple[list[tuple[Point, Point]], float, float]]] = {}
    for style, items in by_style_raw.items():
        # Cluster directions; a bin edge would split lines drawn at exactly 45 degrees.
        items.sort(key=lambda t: t[0])
        clusters: list[list[tuple[float, Point, Point]]] = []
        for it in items:
            if clusters and it[0] - clusters[-1][-1][0] <= _ANGLE_TOL_DEG:
                clusters[-1].append(it)
            else:
                clusters.append([it])
        if len(clusters) > 1 and clusters[0][0][0] + 180.0 - clusters[-1][-1][0] <= _ANGLE_TOL_DEG:
            clusters[0] = [(t[0] - 180.0, t[1], t[2]) for t in clusters.pop()] + clusters[0]
        for cl in clusters:
            if len(cl) < min_lines:
                continue
            mean_deg = sum(t[0] for t in cl) / len(cl)
            theta = math.radians(mean_deg)
            u = (math.cos(theta), math.sin(theta))
            n = (-u[1], u[0])
            pieces = []
            for _, a, b in cl:
                sa, sb = a[0] * u[0] + a[1] * u[1], b[0] * u[0] + b[1] * u[1]
                off = ((a[0] + b[0]) * n[0] + (a[1] + b[1]) * n[1]) / 2.0
                pieces.append(_Line(off, min(sa, sb), max(sa, sb), [(a, b)]))
            segs: list[tuple[Point, Point]] = []
            steps: list[float] = []
            for run in _runs(_merge_pieces(pieces)):
                if len(run) < min_lines:
                    continue
                steps.append((run[-1].off - run[0].off) / (len(run) - 1))
                segs.extend(sg for ln in run for sg in ln.segs)
            if segs:
                steps.sort()
                out.setdefault(style, []).append((segs, steps[len(steps) // 2], mean_deg % 180.0))
    return out


def _flatten(items: list[Any]) -> list[tuple[Point, Point]]:
    segs: list[tuple[Point, Point]] = []
    for it in items:
        if not it:
            continue
        if it[0] == "re" and len(it) > 1:
            r = it[1]
            x0, y0, x1, y1 = (float(getattr(r, k)) for k in ("x0", "y0", "x1", "y1"))
            c = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            segs += [(c[i], c[(i + 1) % 4]) for i in range(4)]
        elif it[0] == "qu" and len(it) > 1:
            c = [_xy(getattr(it[1], k, None)) for k in ("ul", "ur", "lr", "ll")]
            if all(c):
                segs += [(c[i], c[(i + 1) % 4]) for i in range(4)]  # type: ignore[misc]
        elif it[0] == "l":
            a, b = _xy(it[1]), _xy(it[2])
            if a and b:
                segs.append((a, b))
        elif it[0] == "c":
            p = [_xy(x) for x in it[1:5]]
            if all(p):
                prev = p[0]
                for k in range(1, 9):
                    t = k / 8
                    mt = 1 - t
                    q = tuple(
                        mt**3 * p[0][i] + 3 * mt * mt * t * p[1][i] + 3 * mt * t * t * p[2][i] + t**3 * p[3][i]  # type: ignore[index]
                        for i in (0, 1)
                    )
                    segs.append((prev, q))  # type: ignore[arg-type]
                    prev = q  # type: ignore[assignment]
    return segs


def _is_dashed(path: dict[str, Any]) -> bool:
    d = str(path.get("dashes") or "").strip()
    return bool(d) and not d.startswith("[]")


def _is_leader(items: list[Any], word_boxes: list[tuple[float, float, float, float]]) -> bool:
    """An open polyline with an end at a text block is a callout leader or a dimension, not an edge."""
    if not 1 <= len(items) <= 4 or any(not it or it[0] not in ("l", "c") for it in items):
        return False
    ends = [_xy(items[0][1]), _xy(items[-1][-1])]
    return any(e is not None and any(_near_box(e, wb, _LEADER_TEXT_TOL) for wb in word_boxes) for e in ends)


def find_hatch_regions(
    drawings: list[Any], words: list[Word] | None = None, *, min_lines: int = _MIN_LINES
) -> list[HatchRegion]:
    """Outline the areas covered by hatch runs (single, cross or paver-joint grids).

    Each hatch family is painted on a mask and closed with a kernel a little
    wider than its spacing, so the strips between lines fill in. Where two
    families of one style overlap the area is cross-hatched; the rest is
    single-hatched (on many plans these are two legend classes). Other strokes
    (outlines, walls, curbs) are cut out as barriers, so neighbouring areas that
    share one continuous hatch still come out as separate regions.
    """
    import cv2  # noqa: PLC0415 - base dependency, imported lazily like raster_recognize
    import numpy as np  # noqa: PLC0415

    fams = _families(drawings, min_lines)
    if not fams:
        return []
    # Every stroke of a hatch style at a hatch angle is hatching, even one outside the accepted runs.
    hatch_ids: set[tuple[Point, Point]] = set()
    for a, b, style in _single_segments(drawings):
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0
        if any(min(abs(ang - f[2]), 180.0 - abs(ang - f[2])) <= 2 * _ANGLE_TOL_DEG for f in fams.get(style, ())):
            hatch_ids.add((a, b))
    xs: list[float] = []
    ys: list[float] = []
    for style in fams.values():
        for segs, *_ in style:
            for a, b in segs:
                xs += [a[0], b[0]]
                ys += [a[1], b[1]]
    ox, oy = min(xs) - 40.0, min(ys) - 40.0
    w, h = int(max(xs) - ox + 40) + 1, int(max(ys) - oy + 40) + 1
    if w * h > 40_000_000:
        return []

    def px(p: Point) -> tuple[int, int]:
        return (round(p[0] - ox), round(p[1] - oy))

    word_boxes = [w[:4] for w in words or []]
    open_paths: list[tuple[list[tuple[Point, Point]], bool]] = []
    for path in drawings or []:
        if not isinstance(path, dict) or path.get("fill") is not None or _is_dashed(path):
            continue
        items = path.get("items") or []
        segs = [
            sg
            for sg in _flatten(items)
            if sg not in hatch_ids and math.hypot(sg[1][0] - sg[0][0], sg[1][1] - sg[0][1]) >= 1.0
        ]
        if segs:
            open_paths.append((segs, _is_leader(items, word_boxes)))
    # A leader may branch off another leader (one label, several arrows): follow the chain.
    tips = [sg[k] for segs, lead in open_paths if lead for sg in segs for k in (0, 1)]
    barrier = np.zeros((h, w), dtype=np.uint8)
    for segs, lead in open_paths:
        if lead:
            continue
        if (
            len(segs) <= 4
            and tips
            and any(math.hypot(e[0] - t[0], e[1] - t[1]) < 2.0 for e in (segs[0][0], segs[-1][1]) for t in tips)
        ):
            continue
        for a, b in segs:
            cv2.line(barrier, px(a), px(b), 255, 1)
    # Short strokes are stipple, symbols or text: only a continuous stroke separates areas.
    n_lab, lab, stats, _ = cv2.connectedComponentsWithStats(barrier, connectivity=8)
    keep = np.maximum(stats[:, cv2.CC_STAT_WIDTH], stats[:, cv2.CC_STAT_HEIGHT]) >= 20
    keep[0] = False
    barrier = np.where(keep[lab], 255, 0).astype(np.uint8)
    del lab
    free = cv2.bitwise_not(barrier)

    found: list[HatchRegion] = []
    for style in fams.values():
        masks = []
        for segs, step, _ang in style:
            m = np.zeros((h, w), dtype=np.uint8)
            for a, b in segs:
                cv2.line(m, px(a), px(b), 255, 1)
            k = max(3, int(math.ceil(step * 1.4)) | 1)
            masks.append(
                (cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))), len(segs))
            )
        cover = np.zeros((h, w), dtype=np.uint8)
        for m, _ in masks:
            cover |= m
        for layer, _unused in ((cover, None),):
            n_c, comp = cv2.connectedComponents(layer & free, connectivity=4)
            for c in range(1, n_c):
                blob = (comp == c).astype(np.uint8) * 255
                if int(cv2.countNonZero(blob)) < _MIN_AREA_PT2:
                    continue
                contours, _ = cv2.findContours(blob, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                cnt = max(contours, key=cv2.contourArea)
                approx = cv2.approxPolyDP(cnt, 1.0, True)
                pts = [(float(p[0][0]) + ox, float(p[0][1]) + oy) for p in approx]
                if len(pts) < 3:
                    continue
                area = _shoelace(pts)
                if area < _MIN_AREA_PT2:
                    continue
                lines = sum(
                    1 for segs, *_ in style for a, b in segs if _inside(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), pts)
                )
                if lines < min_lines:
                    continue
                fam_hits = sum(
                    1
                    for segs, *_ in style
                    if any(_inside(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), pts) for a, b in segs)
                )
                found.append(HatchRegion(pts, area, lines, 0.0, cross=fam_hits > 1, bbox=_bbox(pts)))
    found.sort(key=lambda r: r.area_pt2, reverse=True)
    return found[:_MAX_REGIONS]


# ── callout labels ──────────────────────────────────────────────────────────


def _text_blocks(words: list[Word]) -> list[tuple[tuple[float, float, float, float], str]]:
    """Group words into lines, then stack lines into left-aligned or overlapping blocks."""
    rows: list[list[Word]] = []
    for w in sorted(words, key=lambda w: w[0]):
        h = max(w[3] - w[1], 1.0)
        cy = (w[1] + w[3]) / 2
        row = next(
            (
                r
                for r in rows
                if abs((r[-1][1] + r[-1][3]) / 2 - cy) < 0.5 * h and -0.3 * h <= w[0] - r[-1][2] < 1.5 * h
            ),
            None,
        )
        if row is None:
            rows.append([w])
        else:
            row.append(w)
    lines = [((r[0][0], min(w[1] for w in r), r[-1][2], max(w[3] for w in r)), " ".join(w[4] for w in r)) for r in rows]
    lines.sort(key=lambda ln: (ln[0][1], ln[0][0]))
    blocks: list[list[Any]] = []
    for box, text in lines:
        h = max(box[3] - box[1], 1.0)
        blk = next(
            (
                b
                for b in blocks
                if 0 <= box[1] - b[0][3] < 0.9 * h
                and (abs(box[0] - b[0][0]) < 1.5 * h or (box[0] < b[0][2] and box[2] > b[0][0]))
            ),
            None,
        )
        if blk is None:
            blocks.append([box, text])
        else:
            bb = blk[0]
            blk[0] = (min(bb[0], box[0]), min(bb[1], box[1]), max(bb[2], box[2]), max(bb[3], box[3]))
            blk[1] = f"{blk[1]} {text}"
    return [(b[0], b[1]) for b in blocks]


def _near_box(pt: Point, box: tuple[float, float, float, float], tol: float) -> bool:
    return box[0] - tol <= pt[0] <= box[2] + tol and box[1] - tol <= pt[1] <= box[3] + tol


def _leaders(drawings: list[Any]) -> list[tuple[Point, Point]]:
    """Open stroked polylines of one to four segments: the leader lines of callouts."""
    out: list[tuple[Point, Point]] = []
    for path in drawings or []:
        if not isinstance(path, dict) or path.get("fill") is not None:
            continue
        items = path.get("items") or []
        if not 1 <= len(items) <= 4 or any(not it or it[0] not in ("l", "c") for it in items):
            continue
        a = _xy(items[0][1])
        b = _xy(items[-1][-1])
        if a is None or b is None or math.hypot(b[0] - a[0], b[1] - a[1]) < 15.0:
            continue
        out.append((a, b))
    return out


def stated_quantity(text: str) -> dict[str, Any] | None:
    """The first quantity written on a label, e.g. ``375 SQF`` -> ``{"value": 375.0, "unit": "SF"}``."""
    m = _QTY_RE.search(text or "")
    if not m:
        return None
    raw_unit = re.sub(r"[.\s]", "", m.group(2)).upper()
    unit = _UNIT_CANON.get(raw_unit, raw_unit)
    try:
        value = float(m.group(1).replace(",", ""))
    except ValueError:
        return None
    out: dict[str, Any] = {"value": value, "unit": unit, "text": m.group(0)}
    if unit == "SF":
        out["value_m2"] = round(value / _SQFT_PER_M2, 4)
    elif unit == "m2":
        out["value_m2"] = value
    return out


def attach_labels(regions: list[HatchRegion], drawings: list[Any], words: list[Word]) -> None:
    """Name each region by the callout whose leader ends inside it, else by text inside it."""
    if not regions or not words:
        return
    # A label names something: grade marks, dimensions and sheet numbers carry no letters.
    blocks = [b for b in _text_blocks(words) if len(_LETTERS_RE.findall(b[1])) >= 3]
    leaders = _leaders(drawings)
    # Resolve each leader to its text block; a branch leader starts on another leader's end.
    named: list[tuple[Point, tuple[tuple[float, float, float, float], str]]] = []
    pending: list[tuple[Point, Point]] = []
    for a, b in leaders:
        for tip, tail in ((a, b), (b, a)):
            blk = next((bk for bk in blocks if _near_box(tail, bk[0], _LEADER_TEXT_TOL)), None)
            if blk is not None:
                named.append((tip, blk))
                named.append((tail, blk))
                break
        else:
            pending.append((a, b))
    for a, b in pending:
        for tip, tail in ((a, b), (b, a)):
            src = next((blk for pt, blk in named if math.hypot(pt[0] - tail[0], pt[1] - tail[1]) < 3.0), None)
            if src is not None:
                named.append((tip, src))
                break
    for r in regions:
        hits = [
            blk
            for tip, blk in named
            if _inside(tip, r.points)
            and not _inside(((blk[0][0] + blk[0][2]) / 2, (blk[0][1] + blk[0][3]) / 2), r.points)
        ]
        if not hits:
            hits = [bk for bk in blocks if _inside(((bk[0][0] + bk[0][2]) / 2, (bk[0][1] + bk[0][3]) / 2), r.points)]
        if not hits:
            continue
        # A callout that states an area outranks one stating a length or a count.
        hit = min(hits, key=lambda bk: 0 if (stated_quantity(bk[1]) or {}).get("unit") in _AREA_UNITS else 1)
        r.label = hit[1].strip()[:120]
        r.label_box = hit[0]
        r.stated = stated_quantity(hit[1])


def hatch_area_candidates(drawings: list[Any], words: list[Word] | None, scale: float | None) -> list[dict[str, Any]]:
    """Area candidates (recognizer shape) for every hatched region, labelled where a callout names it."""
    regions = find_hatch_regions(drawings, words)
    attach_labels(regions, drawings, words or [])
    out: list[dict[str, Any]] = []
    for r in regions:
        value = r.area_pt2 / (scale * scale) if scale and scale > 0 else None
        kind = "cross-hatched" if r.cross else "hatched"
        reason = f"Region {kind} with {r.lines} parallel lines"
        if r.label:
            reason += f", callout '{r.label}'"
        cand: dict[str, Any] = {
            "type": "area",
            "points": [{"x": p[0], "y": p[1]} for p in r.points],
            "value": value,
            "dimension": "area",
            "confidence": 0.8 if r.label else 0.7,
            "reason": reason,
            "label": r.label,
            "match": "hatch",
        }
        if r.stated:
            cand["stated_quantity"] = r.stated
            cand["reason"] += f"; the label states {r.stated['text']}"
        out.append(cand)
    return out
