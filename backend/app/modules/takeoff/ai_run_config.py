# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Scope, calibration, per-run overrides and review checks of an AI takeoff run.

* Scope: which pages run (all, selected, current) and an optional page region.
* Calibration: a page runs only with a scale, set by hand or read from the printed scale note;
  otherwise the run is refused with the page numbers so the estimator knows what to calibrate.
* Overrides: what a person typed for this run on top of the active profile (an item to count,
  depths, units, patterns to ignore, extra instructions). They are stored on the run and shown
  next to every candidate, so it is clear which profile and which overrides produced it.
* Review: the quantity in the target unit next to the label printed on the drawing
  ("375 SF"); a difference above the tolerance is flagged.

Pure: no database, no PDF.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from app.modules.takeoff.ai_profiles import (
    TARGET_UNITS,
    UNIT_FACTORS,
    UNIT_KIND,
    ProfileClass,
    RecognitionProfile,
)

PAGE_SCOPES = ("all", "selected", "current")
# PDF points per metre of paper; a 1:N drawing has 2834.6457 / N points per real metre.
_PT_PER_M = 72 / 0.0254
MAX_PAGES = 200


class RunConfigError(ValueError):
    """A run that must not start; ``code`` is stable, ``params`` fill the message."""

    def __init__(self, code: str, **params: Any) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


# ── scope ───────────────────────────────────────────────────────────────────


def resolve_pages(scope: str, *, current: int, selected: list[int] | None, page_count: int) -> list[int]:
    """Page numbers to run, 1-based and in order."""
    if scope not in PAGE_SCOPES:
        raise RunConfigError("page_scope_invalid")
    if scope == "current":
        pages = [current]
    elif scope == "all":
        pages = list(range(1, max(page_count, 1) + 1))
    else:
        pages = sorted({int(p) for p in (selected or [])})
        if not pages:
            raise RunConfigError("pages_required")
    bad = [p for p in pages if p < 1 or (page_count and p > page_count)]
    if bad:
        raise RunConfigError("page_out_of_range", pages=bad)
    if len(pages) > MAX_PAGES:
        raise RunConfigError("too_many_pages", limit=MAX_PAGES)
    return pages


def parse_pages(text: str) -> list[int]:
    """``"3-5, 8"`` -> ``[3, 4, 5, 8]``."""
    out: set[int] = set()
    for m in re.finditer(r"(\d+)(?:\s*(?:-|–|to|through)\s*(\d+))?", text):
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo
        if hi < lo:
            lo, hi = hi, lo
        out.update(range(lo, min(hi, lo + MAX_PAGES) + 1))
    return sorted(out)


def in_region(points: list[Any], region: list[float] | None) -> bool:
    """Whether the centroid of ``points`` lies in ``region`` = ``[x0, y0, x1, y1]`` (page points)."""
    if not region or not points:
        return True
    xs, ys = [], []
    for p in points:
        if isinstance(p, dict):
            xs.append(float(p.get("x", 0)))
            ys.append(float(p.get("y", 0)))
        else:
            xs.append(float(p[0]))
            ys.append(float(p[1]))
    cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
    x0, y0, x1, y1 = region
    return min(x0, x1) <= cx <= max(x0, x1) and min(y0, y1) <= cy <= max(y0, y1)


# ── calibration ─────────────────────────────────────────────────────────────


def printed_scale_px_per_m(ratio: int | float | None) -> float | None:
    """Points per real metre for a ``1:ratio`` sheet."""
    if not ratio or ratio <= 0:
        return None
    return _PT_PER_M / float(ratio)


def resolve_scales(
    pages: list[int],
    *,
    manual: dict[int, float | None],
    printed_ratios: dict[int, float | None],
    use_printed: bool,
    require_calibration: bool,
) -> dict[int, float | None]:
    """Scale per page: the manual calibration first, then the printed scale when allowed.

    Raises ``pages_uncalibrated`` naming every page without one when calibration is required.
    """
    out: dict[int, float | None] = {}
    missing: list[int] = []
    for p in pages:
        scale = manual.get(p)
        if not scale and use_printed:
            scale = printed_scale_px_per_m(printed_ratios.get(p))
        out[p] = scale or None
        if not scale:
            missing.append(p)
    if missing and require_calibration:
        raise RunConfigError("pages_uncalibrated", pages=missing)
    return out


# ── overrides ───────────────────────────────────────────────────────────────

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slug(text: str) -> str:
    s = _SLUG_RE.sub("_", text.lower()).strip("_")[:47]
    return s if s and s[0].isalpha() else f"x_{s}"[:47]


def find_class(profile: RecognitionProfile, name: str) -> ProfileClass | None:
    """The class a person meant by ``name``: key, label or a synonym, singular or plural."""
    n = name.strip().lower()
    stems = {n, n.rstrip("s"), slug(n)}
    for c in profile.classes:
        words = {c.key, c.label.lower(), c.label.lower().rstrip("s"), *(s.lower() for s in c.synonyms)}
        if stems & words:
            return c
    return None


def apply_overrides(profile: RecognitionProfile, overrides: dict[str, Any] | None) -> RecognitionProfile:
    """The profile a run actually uses: the active one with the person's overrides laid on top."""
    prof = copy.deepcopy(profile)
    ov = overrides or {}
    for name, change in (ov.get("classes") or {}).items():
        cls = find_class(prof, name)
        if cls is None:
            cls = ProfileClass(
                key=slug(name),
                label=name.strip()[:80],
                geometry=str(change.get("geometry") or "count"),
                synonyms=[name.strip().lower()],
            )
            prof.classes.append(cls)
        for key in ("default_depth_m", "unit", "geometry", "symbol"):
            if change.get(key) is not None:
                setattr(cls, key, change[key])
        if change.get("hatch_patterns"):
            cls.hatch_patterns = [*cls.hatch_patterns, *change["hatch_patterns"]]
    if ov.get("only"):
        keep = {c.key for c in (find_class(prof, n) for n in ov["only"]) if c}
        prof.classes = [c for c in prof.classes if c.key in keep]
    if ov.get("ignore_patterns"):
        prof.ignore_patterns = [*prof.ignore_patterns, *ov["ignore_patterns"]]
    for key in ("unit_system", "deductions", "min_area_m2", "extract", "min_confidence"):
        if ov.get(key) is not None:
            setattr(prof, key, ov[key])
    extra = str(ov.get("instructions") or "").strip()
    if extra:
        prof.prompt = f"{prof.prompt}\nFor this run: {extra}"
    return prof


def compose_prompt(profile: RecognitionProfile, company_instructions: str) -> RecognitionProfile:
    """Add the company's standing takeoff instructions to the profile prompt."""
    text = (company_instructions or "").strip()
    if not text:
        return profile
    prof = copy.deepcopy(profile)
    prof.prompt = f"{prof.prompt}\nCompany instructions: {text}"
    return prof


# ── review ──────────────────────────────────────────────────────────────────

_LABEL_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(sq\.?\s*ft|sf|s\.f\.|ft2|ft²|sy|lf|l\.f\.|cy|cf|ea|m2|m²|m3|m³|pcs|m)(?![a-z0-9²³])",
    re.IGNORECASE,
)
_LABEL_UNIT = {
    "sqft": "SF",
    "sf": "SF",
    "ft2": "SF",
    "ft²": "SF",
    "sy": "SY",
    "lf": "LF",
    "cy": "CY",
    "cf": "CF",
    "ea": "EA",
    "m2": "m2",
    "m²": "m2",
    "m3": "m3",
    "m³": "m3",
    "pcs": "pcs",
    "m": "m",
}


def read_label(text: str | None) -> tuple[float, str] | None:
    """A quantity printed on the drawing, ``"375 SF"`` -> ``(375.0, "SF")``."""
    if not text:
        return None
    m = _LABEL_RE.search(text)
    if not m:
        return None
    unit = _LABEL_UNIT.get(re.sub(r"[\s.]", "", m.group(2).lower()))
    if unit is None:
        return None
    return float(m.group(1).replace(",", "")), unit


def convert(value: float, from_unit: str, to_unit: str) -> float | None:
    """Convert between units of the same kind through the metric base unit."""
    if UNIT_KIND.get(from_unit) != UNIT_KIND.get(to_unit):
        return None
    return value / UNIT_FACTORS[from_unit] * UNIT_FACTORS[to_unit]


def review_fields(
    *,
    value_metric: float | None,
    kind: str,
    cls: ProfileClass | None,
    unit_system: str,
    drawing_text: str | None,
    tolerance_pct: float,
) -> dict[str, Any]:
    """Quantity in the target unit, the drawing's own label and whether they disagree."""
    system = unit_system if unit_system in TARGET_UNITS else "metric"
    unit = cls.target_unit(system) if cls else TARGET_UNITS[system].get(kind, "")
    base = {"area": "m2", "length": "m", "volume": "m3", "count": "pcs"}.get(UNIT_KIND.get(unit, kind), "")
    qty = convert(value_metric, base, unit) if value_metric is not None and base else None
    out: dict[str, Any] = {
        "quantity": round(qty, 3) if qty is not None else None,
        "unit": unit,
        "drawing_label": None,
        "label_diff_pct": None,
        "label_flag": False,
    }
    label = read_label(drawing_text)
    if label is None:
        return out
    out["drawing_label"] = f"{label[0]:g} {label[1]}"
    lv = convert(label[0], label[1], unit) if qty is not None else None
    if lv is not None and lv > 0:
        pct = abs(qty - lv) / lv * 100
        out["label_diff_pct"] = round(pct, 2)
        out["label_flag"] = pct > tolerance_pct
    return out


def keep_candidate(cand: dict[str, Any], profile: RecognitionProfile, region: list[float] | None) -> bool:
    """Profile and scope filters on one pipeline candidate."""
    kind = "length" if cand.get("type") == "distance" else cand.get("type")
    extract = set(profile.extract or [])
    if kind == "area" and not ({"area", "volume"} & extract):
        return False
    if kind in ("length", "count") and kind not in extract:
        return False
    if cand.get("deduction") and not profile.deductions:
        return False
    value = cand.get("value")
    if kind == "area" and profile.min_area_m2 and value is not None and value < profile.min_area_m2:
        return False
    text = " ".join(str(cand.get(k) or "") for k in ("label", "class_key", "hatch", "layer")).lower()
    if any(p.lower() in text for p in profile.ignore_patterns if p.strip()):
        return False
    return in_region(cand.get("points") or [], region)


def group_candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Candidates grouped by item with the summed quantity per unit, for the review list."""
    groups: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = r.get("class_key") or r.get("group_name") or "unclassified"
        g = groups.setdefault(
            key, {"key": key, "label": r.get("group_name") or key, "unit": r.get("unit"), "total": 0.0, "items": []}
        )
        g["items"].append(r)
        if r.get("quantity") is not None:
            g["total"] = round(g["total"] + float(r["quantity"]), 3)
        g["flagged"] = g.get("flagged", 0) + (1 if r.get("label_flag") else 0)
    return list(groups.values())


def text_inside(points: list[Any], words: list[Any]) -> str:
    """Words whose centre lies in the bounding box of ``points``, in reading order."""
    if not points or not words:
        return ""
    xs = [float(p["x"] if isinstance(p, dict) else p[0]) for p in points]
    ys = [float(p["y"] if isinstance(p, dict) else p[1]) for p in points]
    box = [min(xs), min(ys), max(xs), max(ys)]
    hits = []
    for w in words:
        try:
            x0, y0, x1, y1, text = float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4])
        except (TypeError, ValueError, IndexError):
            continue
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if box[0] <= cx <= box[2] and box[1] <= cy <= box[3]:
            hits.append((round(cy), cx, text))
    return " ".join(t for _, _, t in sorted(hits))
