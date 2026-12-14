# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""One AI takeoff pipeline: vector first, raster only as a fallback (R12, R14, R17).

Stages: ``quality`` (classify the drawing) -> ``vector`` (regions, legend and
keynote matching from the PDF's own geometry) -> ``label`` (optional model call
that names regions the legend could not) or ``raster`` (OpenCV fallback when the
page has no vector layer) -> ``gate`` (honest "unsure" below the confidence bar).

The model never produces a number. Geometry and quantities come from the vector
layer or the raster detector; the model only names regions, and a model label is
capped below a legend match. The module is pure and DB-free: the PDF primitives
(``drawings``, ``words``), the model call and the raster detector are all passed in,
so tests are deterministic and need no network.
"""

from __future__ import annotations

import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.modules.takeoff.ai_profiles import ProfileClass, RecognitionProfile

Point = tuple[float, float]
Color = tuple[float, float, float]

# Legend swatches are small; plan regions larger than this are measured.
_SWATCH_MIN, _SWATCH_MAX = 4.0, 42.0
_MIN_REGION_AREA_PT2 = 400.0
_COLOUR_TOL = 0.02
_LABEL_REACH_PT = 70.0
_LABEL_GAP_PT = 14.0
_MAX_UNCLASSIFIED = 20
# Confidence ceilings: a legend match is strong evidence, a model label is not.
CONF_FILL_AND_KEYNOTE = 0.95
CONF_FILL = 0.9
CONF_KEYNOTE = 0.82
CONF_HATCH = 0.8
CONF_MODEL_LABEL_CAP = 0.7
CONF_UNCLASSIFIED = 0.3
CONF_POOR_CAP = 0.6
CONF_RASTER_CAP = 0.55

_KEYNOTE_RE = re.compile(r"^\(?[A-Za-z]{0,2}\d{1,3}[.)]?$")
_DIM_RES = (
    re.compile(r"\d+\s?['’]\s?-?\s?\d*\s?\d*/?\d*\s?[\"”]?"),
    re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:m|mm|cm|ft|in)\b", re.IGNORECASE),
)
_SCALE_RE = re.compile(r"(?:scale\s*[:=]?\s*)?\b1\s?[:/]\s?\d{1,4}\b|\d+/\d+\s?\"\s?=\s?\d+'", re.IGNORECASE)


@dataclass
class Region:
    id: int
    points: list[Point]
    fill: Color | None
    stroke: Color | None
    dashes: str
    layer: str
    area: float = 0.0
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

    @property
    def centroid(self) -> Point:
        return ((self.bbox[0] + self.bbox[2]) / 2.0, (self.bbox[1] + self.bbox[3]) / 2.0)


@dataclass
class Stroke:
    points: list[Point]
    color: Color | None
    width: float


@dataclass
class LegendEntry:
    label: str
    keynote: str | None
    fill: Color | None
    stroke: Color | None
    dashes: str
    shape: str  # "area" | "line"
    bbox: tuple[float, float, float, float]
    class_key: str | None = None


@dataclass
class PipelineResult:
    candidates: list[dict[str, Any]] = field(default_factory=list)
    quality: dict[str, Any] = field(default_factory=dict)
    stages: list[dict[str, Any]] = field(default_factory=list)
    pipeline: str = "vector"  # vector | raster | none
    legend: list[dict[str, Any]] = field(default_factory=list)
    tokens: int = 0
    notes: list[str] = field(default_factory=list)


# ── geometry ────────────────────────────────────────────────────────────────


def _shoelace(pts: list[Point]) -> float:
    n = len(pts)
    if n < 3:
        return 0.0
    s = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
    return abs(s) / 2.0


def _bbox(pts: list[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _point_in_polygon(pt: Point, poly: list[Point]) -> bool:
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1:
            inside = not inside
    return inside


def _xy(obj: Any) -> Point | None:
    try:
        if hasattr(obj, "x") and hasattr(obj, "y"):
            return (float(obj.x), float(obj.y))
        if isinstance(obj, (list, tuple)) and len(obj) >= 2:
            return (float(obj[0]), float(obj[1]))
    except (TypeError, ValueError):
        return None
    return None


def _rect_pts(obj: Any) -> list[Point] | None:
    try:
        x0, y0, x1, y1 = float(obj[0]), float(obj[1]), float(obj[2]), float(obj[3])
    except (TypeError, ValueError, IndexError, KeyError):
        try:
            x0, y0, x1, y1 = float(obj.x0), float(obj.y0), float(obj.x1), float(obj.y1)
        except (AttributeError, TypeError, ValueError):
            return None
    return [
        (min(x0, x1), min(y0, y1)),
        (max(x0, x1), min(y0, y1)),
        (max(x0, x1), max(y0, y1)),
        (min(x0, x1), max(y0, y1)),
    ]


def _colour(raw: Any) -> Color | None:
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        try:
            return (float(raw[0]), float(raw[1]), float(raw[2]))
        except (TypeError, ValueError):
            return None
    return None


def _same_colour(a: Color | None, b: Color | None) -> bool:
    return a is not None and b is not None and max(abs(a[i] - b[i]) for i in range(3)) <= _COLOUR_TOL


# ── vector extraction ───────────────────────────────────────────────────────


def extract_geometry(drawings: list[Any]) -> tuple[list[Region], list[Stroke]]:
    """Closed regions (with fill/stroke/dash/layer) and open strokes from ``PdfPage.drawings()``."""
    regions: list[Region] = []
    strokes: list[Stroke] = []
    for path in drawings or []:
        if not isinstance(path, dict):
            continue
        items = path.get("items") or []
        fill = _colour(path.get("fill"))
        stroke = _colour(path.get("color"))
        dashes = str(path.get("dashes") or "")
        layer = str(path.get("layer") or "")
        width = float(path.get("width") or 0.0)
        chain: list[Point] = []
        loose: list[tuple[Point, Point]] = []
        polys: list[list[Point]] = []
        for it in items:
            if not it:
                continue
            op = it[0]
            if op == "re" and len(it) > 1:
                pts = _rect_pts(it[1])
                if pts:
                    polys.append(pts)
            elif op == "qu" and len(it) > 1:
                q = it[1]
                pts = [p for p in (_xy(getattr(q, a, None)) for a in ("ul", "ur", "lr", "ll")) if p is not None]
                if len(pts) == 4:
                    polys.append(pts)
            elif op in ("l", "c"):
                pts = [p for p in (_xy(x) for x in it[1:]) if p is not None]
                if len(pts) >= 2:
                    a, b = pts[0], pts[-1]
                    loose.append((a, b))
                    if not chain:
                        chain.append(a)
                    chain.append(b)
        closed = len(chain) >= 4 and math.hypot(chain[0][0] - chain[-1][0], chain[0][1] - chain[-1][1]) <= 1.5
        if closed:
            polys.append(chain[:-1])
        elif chain and len(chain) >= 2:
            strokes.append(Stroke(points=chain, color=stroke, width=width))
        for pts in polys:
            if len(pts) < 3:
                continue
            regions.append(
                Region(
                    id=len(regions),
                    points=pts,
                    fill=fill,
                    stroke=stroke,
                    dashes=dashes,
                    layer=layer,
                    area=_shoelace(pts),
                    bbox=_bbox(pts),
                )
            )
    return regions, strokes


# ── quality class (R17) ─────────────────────────────────────────────────────


def classify_quality(
    drawings: list[Any],
    words: list[tuple[float, float, float, float, str]],
    *,
    scale_known: bool,
) -> dict[str, Any]:
    """``good`` = vector layer, closed regions, dimension text and a scale; anything else is ``poor``."""
    regions, _ = extract_geometry(drawings)
    text = " ".join(w[4] for w in words)
    dim_hits = sum(len(rx.findall(text)) for rx in _DIM_RES)
    scale_in_text = bool(_SCALE_RE.search(text))
    signals = {
        "vector_paths": len(drawings or []),
        "closed_regions": len(regions),
        "dimension_tokens": dim_hits,
        "scale_known": bool(scale_known),
        "scale_text_found": scale_in_text,
        "text_words": len(words),
    }
    reasons: list[str] = []
    if not drawings:
        reasons.append("no_vector_layer")
    if len(regions) < 3:
        reasons.append("few_closed_regions")
    if dim_hits < 3:
        reasons.append("no_dimensions")
    if not (scale_known or scale_in_text):
        reasons.append("no_scale")
    return {"class": "good" if not reasons else "poor", "reasons": reasons, "signals": signals}


# ── legend and keynote matching (R14) ───────────────────────────────────────


def _words_on_row(words: list[tuple[float, float, float, float, str]], box: tuple[float, float, float, float]):
    y_mid = (box[1] + box[3]) / 2.0
    tol = max((box[3] - box[1]) * 0.8, 4.0)
    row = [
        w for w in words if abs((w[1] + w[3]) / 2.0 - y_mid) <= tol and box[2] - 1.0 <= w[0] <= box[2] + _LABEL_REACH_PT
    ]
    row.sort(key=lambda w: w[0])
    chain: list[tuple[float, float, float, float, str]] = []
    for w in row:
        if chain and w[0] - chain[-1][2] > _LABEL_GAP_PT:
            break
        chain.append(w)
    return chain


def _legend_class(label: str, profile: RecognitionProfile) -> str | None:
    tokens = [re.sub(r"s$", "", t) for t in re.findall(r"[a-z]+", label.lower())]
    best: tuple[int, str] | None = None
    for cls in profile.classes:
        for syn in [cls.key.replace("_", " "), cls.label, *cls.synonyms]:
            syn_tokens = [re.sub(r"s$", "", t) for t in re.findall(r"[a-z]+", syn.lower())]
            if syn_tokens and all(t in tokens for t in syn_tokens):
                score = sum(len(t) for t in syn_tokens)
                if best is None or score > best[0]:
                    best = (score, cls.key)
    return best[1] if best else None


def find_legend(
    regions: list[Region],
    strokes: list[Stroke],
    words: list[tuple[float, float, float, float, str]],
    profile: RecognitionProfile,
) -> tuple[list[LegendEntry], tuple[float, float, float, float] | None, set[int]]:
    """Legend rows: a small swatch with text on its right. Returns entries, legend block, swatch ids."""
    entries: list[LegendEntry] = []
    swatch_ids: set[int] = set()

    def _label(chain) -> tuple[str | None, str]:
        if not chain:
            return None, ""
        toks = [w[4] for w in chain]
        keynote = toks[0] if _KEYNOTE_RE.match(toks[0]) and len(toks) > 1 else None
        text = " ".join(toks[1:] if keynote else toks).strip(" -:")
        return keynote.strip("().") if keynote else None, text

    for r in regions:
        w, h = r.bbox[2] - r.bbox[0], r.bbox[3] - r.bbox[1]
        if not (_SWATCH_MIN <= w <= _SWATCH_MAX and _SWATCH_MIN <= h <= _SWATCH_MAX and 0.4 <= w / h <= 2.5):
            continue
        chain = _words_on_row(words, r.bbox)
        keynote, label = _label(chain)
        if len(re.findall(r"[A-Za-z]", label)) < 2:
            continue
        x_end = max(c[2] for c in chain)
        entries.append(
            LegendEntry(
                label=label,
                keynote=keynote,
                fill=r.fill,
                stroke=r.stroke,
                dashes=r.dashes,
                shape="area",
                bbox=(r.bbox[0], r.bbox[1], x_end, r.bbox[3]),
                class_key=_legend_class(label, profile),
            )
        )
        swatch_ids.add(r.id)

    for s in strokes:
        if len(s.points) != 2:
            continue
        (x0, y0), (x1, y1) = s.points
        length = math.hypot(x1 - x0, y1 - y0)
        if not (8.0 <= length <= 90.0) or abs(y1 - y0) > 1.5:
            continue
        box = (min(x0, x1), y0 - 3.0, max(x0, x1), y0 + 3.0)
        chain = _words_on_row(words, box)
        keynote, label = _label(chain)
        if len(re.findall(r"[A-Za-z]", label)) < 2:
            continue
        entries.append(
            LegendEntry(
                label=label,
                keynote=keynote,
                fill=None,
                stroke=s.color,
                dashes="",
                shape="line",
                bbox=(box[0], box[1], max(c[2] for c in chain), box[3]),
                class_key=_legend_class(label, profile),
            )
        )

    block = None
    if len(entries) >= 2:
        block = (
            min(e.bbox[0] for e in entries) - 6.0,
            min(e.bbox[1] for e in entries) - 6.0,
            max(e.bbox[2] for e in entries) + 6.0,
            max(e.bbox[3] for e in entries) + 6.0,
        )
    return entries, block, swatch_ids


def _in_block(pt: Point, block: tuple[float, float, float, float] | None) -> bool:
    return block is not None and block[0] <= pt[0] <= block[2] and block[1] <= pt[1] <= block[3]


def _entry_matches_fill(e: LegendEntry, r: Region) -> bool:
    return e.shape == "area" and e.fill is not None and _same_colour(e.fill, r.fill)


def _entry_matches_hatch(e: LegendEntry, r: Region) -> bool:
    # A hatch legend row is a stroked swatch (no fill) with a dash pattern.
    return (
        e.shape == "area"
        and e.fill is None
        and r.fill is None
        and e.dashes == r.dashes
        and _same_colour(e.stroke, r.stroke)
    )


def _area_value(area_pt2: float, scale: float | None) -> float | None:
    return area_pt2 / (scale * scale) if scale and scale > 0 else None


def _length_value(pts: list[Point], scale: float | None) -> float | None:
    if not scale or scale <= 0:
        return None
    return sum(math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]) for i in range(1, len(pts))) / scale


def _pts(points: list[Point]) -> list[dict[str, float]]:
    return [{"x": p[0], "y": p[1]} for p in points]


def match_legend(
    regions: list[Region],
    strokes: list[Stroke],
    words: list[tuple[float, float, float, float, str]],
    entries: list[LegendEntry],
    block: tuple[float, float, float, float] | None,
    swatch_ids: set[int],
    profile: RecognitionProfile,
    scale: float | None,
) -> tuple[list[dict[str, Any]], list[Region]]:
    """Assign plan regions and strokes to legend entries; returns candidates and unmatched regions."""
    keynote_words = [
        w for w in words if _KEYNOTE_RE.match(w[4]) and not _in_block(((w[0] + w[2]) / 2, (w[1] + w[3]) / 2), block)
    ]
    by_keynote = {e.keynote: e for e in entries if e.keynote}
    out: list[dict[str, Any]] = []
    unmatched: list[Region] = []
    count_groups: dict[int, list[tuple[Region, str]]] = {}

    plan_regions = [r for r in regions if r.id not in swatch_ids and not _in_block(r.centroid, block)]
    for r in plan_regions:
        fill_hits = [i for i, e in enumerate(entries) if _entry_matches_fill(e, r)]
        hatch_hits = [i for i, e in enumerate(entries) if _entry_matches_hatch(e, r)]
        tag = next(
            (
                w[4].strip("().")
                for w in keynote_words
                if by_keynote.get(w[4].strip("()."))
                and r.bbox[0] <= (w[0] + w[2]) / 2 <= r.bbox[2]
                and r.bbox[1] <= (w[1] + w[3]) / 2 <= r.bbox[3]
                and _point_in_polygon(((w[0] + w[2]) / 2, (w[1] + w[3]) / 2), r.points)
            ),
            None,
        )
        idx: int | None = None
        match = ""
        conf = 0.0
        if len(fill_hits) == 1:
            idx, match, conf = fill_hits[0], "fill", CONF_FILL
            if tag and entries[idx].keynote == tag:
                match, conf = "fill+keynote", CONF_FILL_AND_KEYNOTE
        elif len(fill_hits) > 1 and tag:
            # Several legend rows share a colour: the keynote tag breaks the tie.
            for i in fill_hits:
                if entries[i].keynote == tag:
                    idx, match, conf = i, "fill+keynote", CONF_FILL_AND_KEYNOTE
        elif len(hatch_hits) == 1:
            idx, match, conf = hatch_hits[0], "hatch", CONF_HATCH
        elif tag:
            idx = entries.index(by_keynote[tag])
            match, conf = "keynote", CONF_KEYNOTE
        if idx is None:
            if r.area >= _MIN_REGION_AREA_PT2:
                unmatched.append(r)
            continue
        e = entries[idx]
        cls = profile.class_by_key(e.class_key)
        if cls is not None and cls.geometry == "count":
            count_groups.setdefault(idx, []).append((r, match))
            continue
        if r.area < _MIN_REGION_AREA_PT2:
            continue
        if cls is None:
            conf = min(conf, 0.5)
        out.append(_area_candidate(r, e, cls, match, conf, scale))

    for idx, members in count_groups.items():
        e = entries[idx]
        cls = profile.class_by_key(e.class_key)
        cents = [m[0].centroid for m in members]
        out.append(
            {
                "type": "count",
                "dimension": "count",
                "points": _pts(cents),
                "value": float(len(cents)),
                "count": len(cents),
                "class_key": e.class_key,
                "label": e.label,
                "unit": cls.resolved_unit() if cls else "pcs",
                "confidence": min(
                    CONF_FILL, *(CONF_FILL_AND_KEYNOTE if m[1] == "fill+keynote" else CONF_FILL for m in members)
                ),
                "match": members[0][1],
                "reason": f"{len(cents)} symbols matching legend '{e.label}'",
                "stage": "vector",
            }
        )

    # Line classes: strokes with the legend line's colour become one length candidate.
    for e in entries:
        if e.shape != "line":
            continue
        cls = profile.class_by_key(e.class_key)
        hits = [
            s
            for s in strokes
            if _same_colour(s.color, e.stroke) and not _in_block(s.points[0], block) and len(s.points) >= 2
        ]
        if not hits:
            continue
        total = 0.0
        if scale and scale > 0:
            total = sum(_length_value(s.points, scale) or 0.0 for s in hits)
        pts = [p for s in hits for p in s.points[:2]]
        out.append(
            {
                "type": "distance",
                "dimension": "length",
                "points": _pts(pts),
                "value": total if scale and scale > 0 else None,
                "class_key": e.class_key,
                "label": e.label,
                "unit": cls.resolved_unit() if cls else "m",
                "confidence": CONF_FILL if cls else 0.5,
                "match": "stroke",
                "reason": f"{len(hits)} strokes matching legend line '{e.label}'",
                "stage": "vector",
            }
        )
    return out, unmatched


def _area_candidate(r: Region, e: LegendEntry, cls: ProfileClass | None, match: str, conf: float, scale: float | None):
    value = _area_value(r.area, scale)
    cand: dict[str, Any] = {
        "type": "area",
        "dimension": "area",
        "points": _pts(r.points),
        "value": value,
        "class_key": e.class_key,
        "label": e.label,
        "unit": cls.resolved_unit() if cls else "m2",
        "confidence": conf,
        "match": match,
        "region_id": r.id,
        "reason": f"{match} matches legend '{e.label}'",
        "stage": "vector",
    }
    if cls is not None and cls.default_depth_m is not None and value is not None:
        cand["depth_m"] = cls.default_depth_m
        cand["volume_m3"] = round(value * cls.default_depth_m, 4)
    return cand


# ── model labelling of leftover regions ─────────────────────────────────────

LabelFn = Callable[[str, str | None], Awaitable[tuple[str, int]]]


def build_label_prompt(profile: RecognitionProfile, unmatched: list[Region], scale: float | None) -> str:
    rows = []
    for r in unmatched[:_MAX_UNCLASSIFIED]:
        area = _area_value(r.area, scale)
        fill = "none" if r.fill is None else "#" + "".join(f"{round(c * 255):02x}" for c in r.fill)
        rows.append({"id": r.id, "area": round(area, 2) if area is not None else None, "fill": fill})
    classes = ", ".join(f"{c.key} ({c.label})" for c in profile.classes if c.geometry == "area")
    return (
        f"{profile.prompt}\nAllowed classes: {classes}, unknown.\n"
        "Regions (JSON): " + str(rows).replace("'", '"') + "\n"
        'Reply with JSON only: [{"id": <int>, "class": "<key or unknown>", "confidence": <0..1>}]'
    )


def parse_label_response(parsed: Any, valid_ids: set[int], profile: RecognitionProfile) -> dict[int, tuple[str, float]]:
    """Validate a model reply; ids or classes the model invented are dropped."""
    out: dict[int, tuple[str, float]] = {}
    keys = {c.key for c in profile.classes}
    if isinstance(parsed, dict):
        parsed = parsed.get("regions") or parsed.get("labels") or []
    if not isinstance(parsed, list):
        return out
    for item in parsed:
        if not isinstance(item, dict):
            continue
        try:
            rid = int(item.get("id"))
            conf = float(item.get("confidence", 0.0))
        except (TypeError, ValueError):
            continue
        cls = str(item.get("class", "")).strip()
        if rid in valid_ids and cls in keys:
            out[rid] = (cls, max(0.0, min(CONF_MODEL_LABEL_CAP, conf)))
    return out


# ── quality gate (R17) ──────────────────────────────────────────────────────


def apply_gate(
    candidates: list[dict[str, Any]],
    quality: dict[str, Any],
    min_confidence: float,
) -> list[dict[str, Any]]:
    """Cap confidence by drawing class and mark everything below the bar ``unsure``.

    An unsure candidate keeps its geometry so the reviewer can fix it, but the pipeline
    never presents it as a finding: it needs an explicit decision to be accepted.
    """
    poor = quality.get("class") != "good"
    for c in candidates:
        conf = float(c.get("confidence", 0.0))
        if poor:
            conf = min(conf, CONF_POOR_CAP)
        c["confidence"] = round(conf, 2)
        reasons: list[str] = []
        if conf < min_confidence:
            reasons.append("low_confidence")
        if not c.get("class_key"):
            reasons.append("no_class")
        if c.get("value") is None:
            reasons.append("no_scale")
        c["unsure"] = bool(reasons)
        c["unsure_reasons"] = reasons
    candidates.sort(key=lambda c: (c.get("unsure", False), -float(c.get("confidence", 0.0))))
    return candidates


def _box(points: list[dict[str, float]]) -> tuple[float, float, float, float]:
    xs = [p["x"] for p in points]
    ys = [p["y"] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _same_box(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    tol = 0.02 * max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1], 1.0)
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def geometry_candidates(
    drawings: list[Any], scale: float | None, existing: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Walls, long strokes and repeated symbols the legend does not name.

    The shape detectors of the offline recognition run as a pipeline step, so
    one reading covers legend rows and plain geometry. Areas the legend step
    already returned (same outline) are not repeated.
    """
    from app.modules.takeoff import recognize

    seen = [_box(c["points"]) for c in existing if c.get("type") == "area" and c.get("points")]
    out: list[dict[str, Any]] = []
    for c in recognize.recognize_candidates(drawings, scale):
        if c["type"] == "area" and c["points"] and any(_same_box(_box(c["points"]), b) for b in seen):
            continue
        out.append(
            {
                **c,
                "class_key": None,
                "label": "",
                "match": "geometry",
                "stage": "geometry",
                "unit": "m2" if c["type"] == "area" else ("pcs" if c["type"] == "count" else "m"),
            }
        )
    return out


# ── orchestration (R12) ─────────────────────────────────────────────────────

RasterFn = Callable[[], list[dict[str, Any]]]


async def run_pipeline(
    *,
    drawings: list[Any],
    words: list[tuple[float, float, float, float, str]],
    profile: RecognitionProfile,
    scale: float | None,
    raster_fn: RasterFn | None = None,
    label_fn: LabelFn | None = None,
    image_b64: str | None = None,
    extract_json: Callable[[str], Any] | None = None,
) -> PipelineResult:
    """Run the stages in order. Raster is used only when the page has no vector layer."""
    res = PipelineResult()
    quality = classify_quality(drawings, words, scale_known=bool(scale))
    res.quality = quality
    res.stages.append({"name": "quality", "status": "done", "detail": quality["class"]})

    if drawings:
        regions, strokes = extract_geometry(drawings)
        entries, block, swatch_ids = find_legend(regions, strokes, words, profile)
        res.legend = [
            {"label": e.label, "keynote": e.keynote, "class_key": e.class_key, "shape": e.shape} for e in entries
        ]
        cands, unmatched = match_legend(regions, strokes, words, entries, block, swatch_ids, profile, scale)
        res.stages.append({"name": "vector", "status": "done", "count": len(cands), "legend_rows": len(entries)})
        res.pipeline = "vector"

        if unmatched and label_fn is not None and extract_json is not None:
            try:
                raw, tokens = await label_fn(build_label_prompt(profile, unmatched, scale), image_b64)
                res.tokens += int(tokens or 0)
                labels = parse_label_response(extract_json(raw), {r.id for r in unmatched}, profile)
            except Exception:  # noqa: BLE001 - a failed model call must not lose the vector result
                labels = {}
                res.notes.append("label_stage_failed")
                res.stages.append({"name": "label", "status": "failed"})
            else:
                res.stages.append({"name": "label", "status": "done", "count": len(labels)})
            labelled: set[int] = set()
            for r in unmatched[:_MAX_UNCLASSIFIED]:
                got = labels.get(r.id)
                if not got:
                    continue
                cls = profile.class_by_key(got[0])
                fake = LegendEntry(
                    cls.label if cls else got[0], None, r.fill, r.stroke, r.dashes, "area", r.bbox, got[0]
                )
                cand = _area_candidate(r, fake, cls, "model", got[1], scale)
                cand["reason"] = f"model label '{got[0]}' (geometry from the vector layer)"
                cand["stage"] = "label"
                cands.append(cand)
                labelled.add(r.id)
            unmatched = [r for r in unmatched if r.id not in labelled]
        for r in unmatched[:_MAX_UNCLASSIFIED]:
            fake = LegendEntry("", None, r.fill, r.stroke, r.dashes, "area", r.bbox, None)
            cand = _area_candidate(r, fake, None, "none", CONF_UNCLASSIFIED, scale)
            cand["reason"] = "closed region with no legend match"
            cands.append(cand)
        # A page with a legend is read by the legend; the plain shape detectors take over when
        # nothing in it names a class, which is what the offline recognition did for every page.
        geo = [] if any(c.get("class_key") for c in cands) else geometry_candidates(drawings, scale, cands)
        res.stages.append({"name": "geometry", "status": "done", "count": len(geo)})
        cands.extend(geo)
        res.candidates = cands
    elif raster_fn is not None:
        res.pipeline = "raster"
        cands = raster_fn()
        for c in cands:
            c["confidence"] = min(float(c.get("confidence", 0.0)), CONF_RASTER_CAP)
            c["stage"] = "raster"
            c.setdefault("class_key", None)
            c.setdefault("label", "")
            c.setdefault("match", "raster")
            if c.get("type") == "area":
                c.setdefault("unit", "m2")
        res.candidates = cands
        res.stages.append({"name": "raster", "status": "done", "count": len(cands)})
    else:
        res.pipeline = "none"
        res.notes.append("no_vector_layer")
        res.stages.append({"name": "raster", "status": "skipped"})

    apply_gate(res.candidates, quality, profile.min_confidence)
    res.stages.append({"name": "gate", "status": "done", "unsure": sum(1 for c in res.candidates if c.get("unsure"))})
    return res
