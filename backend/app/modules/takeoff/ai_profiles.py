# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Recognition profiles for the AI takeoff pipeline (R13).

A profile is data, not code: the element classes a trade wants measured, the
prompt that frames the model, the legend words that map a plan swatch to a class
and the default unit and depth per class. The built-ins below ship with the
platform; an admin edits or adds profiles in the database, exports them as JSON
and imports them elsewhere, and a country pack can drop more JSON files under
``packs/<pack>/takeoff_profiles/`` that load through :func:`discover_pack_profiles`.

Pure and DB-free so it tests without a session.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

EXPORT_SCHEMA = "oe.takeoff.recognition_profiles"
EXPORT_VERSION = 1

GEOMETRIES = ("area", "length", "count")
# What a profile may extract; "volume" is an area times the class's default depth.
EXTRACTS = ("area", "length", "count", "volume")
UNIT_SYSTEMS = ("metric", "imperial")
_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")
_UNIT_BY_GEOMETRY = {"area": "m2", "length": "m", "count": "pcs"}
# Target unit per quantity kind and unit system, and the factor from the metric base unit.
TARGET_UNITS: dict[str, dict[str, str]] = {
    "metric": {"area": "m2", "length": "m", "volume": "m3", "count": "pcs"},
    "imperial": {"area": "SF", "length": "LF", "volume": "CY", "count": "EA"},
}
UNIT_FACTORS: dict[str, float] = {
    "m2": 1.0,
    "m": 1.0,
    "m3": 1.0,
    "pcs": 1.0,
    "SF": 10.7639104,
    "LF": 3.2808399,
    "CY": 1.30795062,
    "EA": 1.0,
    "SY": 1.19599005,
    "CF": 35.3146667,
}
UNIT_KIND: dict[str, str] = {
    "m2": "area",
    "SF": "area",
    "SY": "area",
    "m": "length",
    "LF": "length",
    "m3": "volume",
    "CY": "volume",
    "CF": "volume",
    "pcs": "count",
    "EA": "count",
}


@dataclass
class ProfileClass:
    """One element class inside a profile."""

    key: str
    label: str
    geometry: str = "area"  # area | length | count
    unit: str = ""
    default_depth_m: float | None = None
    # Words that, found in a legend row or keynote text, map to this class.
    synonyms: list[str] = field(default_factory=list)
    # Fill colour hint ("#rrggbb") used only when the legend gives no swatch.
    colour_hint: str | None = None
    # Hatch or fill pattern names that mean this class ("ANSI31", "brick", "dots").
    hatch_patterns: list[str] = field(default_factory=list)
    # Legend symbol text or block name counted for a count class ("PL", "X1").
    symbol: str = ""
    # BOQ section the accepted quantity goes to; empty uses the profile default.
    boq_section: str = ""

    def resolved_unit(self) -> str:
        return self.unit or _UNIT_BY_GEOMETRY.get(self.geometry, "")

    def target_unit(self, unit_system: str) -> str:
        """Unit to report in: the class's own when it names one we know, else the system's."""
        if self.unit in UNIT_KIND:
            return self.unit
        kind = "volume" if self.geometry == "area" and self.default_depth_m else self.geometry
        return TARGET_UNITS.get(unit_system, TARGET_UNITS["metric"]).get(kind, "")


@dataclass
class RecognitionProfile:
    """A trade profile: classes, prompt, legend hints, thresholds."""

    key: str
    name: str
    trade: str
    classes: list[ProfileClass] = field(default_factory=list)
    prompt: str = ""
    legend_hints: list[str] = field(default_factory=list)
    # Candidates below this confidence are reported "unsure" and never accepted in bulk.
    min_confidence: float = 0.7
    builtin: bool = False
    enabled: bool = True
    version: int = 1
    # Own model and temperature; empty / None follow the company AI takeoff settings.
    model: str = ""
    temperature: float | None = None
    # Quantity kinds to extract, unit system ("" = the project's), deductions and minimum area.
    extract: list[str] = field(default_factory=lambda: ["area", "length", "count"])
    unit_system: str = ""
    deductions: bool = True
    min_area_m2: float = 0.0
    default_boq_group: str = ""
    # CAD layer or legend words that mark relevant geometry, and patterns to leave out.
    layer_keywords: list[str] = field(default_factory=list)
    ignore_patterns: list[str] = field(default_factory=list)

    def class_by_key(self, key: str | None) -> ProfileClass | None:
        return next((c for c in self.classes if c.key == key), None)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("builtin", None)
        return data


def _cls(key: str, label: str, geometry: str, synonyms: list[str], depth: float | None = None) -> ProfileClass:
    return ProfileClass(key=key, label=label, geometry=geometry, synonyms=synonyms, default_depth_m=depth)


def _trade(key: str, name: str, classes: list[ProfileClass], hints: list[str]) -> RecognitionProfile:
    return RecognitionProfile(
        key=key,
        name=name,
        trade=key,
        builtin=True,
        prompt=(
            f"You label regions, strokes and symbols of a {name.lower()} drawing. Choose the class that fits "
            "the legend or the plan context, or answer unknown. Never invent geometry."
        ),
        legend_hints=["legend", "key", "keynotes", *hints],
        classes=classes,
    )


LANDSCAPE = RecognitionProfile(
    key="landscape",
    name="Landscape",
    trade="landscape",
    builtin=True,
    prompt=(
        "You label regions of a landscape site plan. Each region has an id, an area and a fill colour. "
        "Choose the class that fits the legend or the plan context, or answer unknown. Never invent regions."
    ),
    legend_hints=["legend", "key", "schedule of materials", "keynotes", "plant schedule"],
    classes=[
        _cls("driveway", "Driveway", "area", ["driveway", "drive", "parking", "asphalt", "vehicular paving"], 0.15),
        _cls("walkway", "Walkway", "area", ["walkway", "walk", "path", "footpath", "sidewalk", "pavers"], 0.1),
        _cls("lawn", "Lawn", "area", ["lawn", "turf", "sod", "grass", "seeded area"], 0.1),
        _cls(
            "planting_bed",
            "Planting bed",
            "area",
            ["planting", "bed", "shrub", "perennial", "groundcover", "mulch"],
            0.3,
        ),
        _cls("wall", "Wall", "length", ["wall", "retaining", "seat wall", "garden wall", "fence"], None),
        _cls("steps", "Steps", "count", ["steps", "stairs", "stair", "riser"], None),
        _cls("deck", "Deck", "area", ["deck", "patio", "terrace", "boardwalk", "timber platform"], 0.05),
        _cls("lighting", "Lighting", "count", ["light", "lighting", "luminaire", "bollard", "uplight"], None),
    ],
)

BUILDING = RecognitionProfile(
    key="building",
    name="Building",
    trade="building",
    builtin=True,
    prompt=(
        "You label regions and strokes of a building floor plan. Choose the class that fits the legend or "
        "the plan context, or answer unknown. Never invent geometry."
    ),
    legend_hints=["legend", "key", "room finish schedule", "door schedule", "window schedule", "keynotes"],
    classes=[
        _cls("wall", "Walls", "length", ["wall", "partition", "masonry", "stud"], None),
        _cls("door", "Doors", "count", ["door", "dr", "entrance"], None),
        _cls("window", "Windows", "count", ["window", "glazing", "wdw"], None),
        _cls("slab", "Slabs", "area", ["slab", "floor", "concrete", "screed"], 0.2),
        _cls("room", "Rooms", "area", ["room", "office", "bedroom", "kitchen", "bath", "corridor", "hall"], None),
    ],
)

CONCRETE = _trade(
    "concrete",
    "Concrete",
    [
        _cls("slab", "Slab on grade", "area", ["slab", "sog", "concrete slab"], 0.15),
        _cls("footing", "Strip footing", "length", ["footing", "strip footing", "foundation"], None),
        _cls("pad", "Pad footing", "count", ["pad", "pier", "spread footing"], None),
    ],
    ["foundation plan", "general notes"],
)
ROOFING = _trade(
    "roofing",
    "Roofing",
    [
        _cls("roof_area", "Roof area", "area", ["roof", "membrane", "shingle", "tile", "roofing"], None),
        _cls("ridge", "Ridge and hip", "length", ["ridge", "hip"], None),
        _cls("gutter", "Gutter and eave", "length", ["gutter", "eave", "fascia"], None),
        _cls("penetration", "Penetrations", "count", ["vent", "drain", "penetration", "skylight"], None),
    ],
    ["roof plan"],
)
FLOORING = _trade(
    "flooring",
    "Flooring",
    [
        _cls("tile", "Tile", "area", ["tile", "porcelain", "ceramic"], None),
        _cls("carpet", "Carpet", "area", ["carpet", "cpt"], None),
        _cls("resilient", "Resilient", "area", ["vinyl", "lvt", "linoleum", "resilient"], None),
        _cls("base", "Base / skirting", "length", ["base", "skirting", "cove"], None),
    ],
    ["finish schedule", "floor finish plan"],
)
DRYWALL = _trade(
    "drywall",
    "Drywall",
    [
        _cls("partition", "Partitions", "length", ["partition", "stud wall", "drywall", "gypsum"], None),
        _cls("ceiling", "Ceilings", "area", ["ceiling", "soffit", "act"], None),
        _cls("opening", "Openings", "count", ["door", "opening", "window"], None),
    ],
    ["partition types", "reflected ceiling plan"],
)
ELECTRICAL = _trade(
    "electrical",
    "Electrical counts",
    [
        _cls("receptacle", "Receptacles", "count", ["receptacle", "outlet", "socket", "duplex"], None),
        _cls("switch", "Switches", "count", ["switch"], None),
        _cls("fixture", "Light fixtures", "count", ["fixture", "luminaire", "light", "downlight"], None),
        _cls("conduit", "Conduit runs", "length", ["conduit", "cable tray", "homerun"], None),
    ],
    ["symbol legend", "lighting fixture schedule", "panel schedule"],
)

BUILTIN_PROFILES: dict[str, RecognitionProfile] = {
    p.key: p for p in (LANDSCAPE, BUILDING, CONCRETE, ROOFING, FLOORING, DRYWALL, ELECTRICAL)
}


def validate_profile(profile: RecognitionProfile) -> list[str]:
    """Return error codes for a profile; empty list when it is usable."""
    errors: list[str] = []
    if not _KEY_RE.match(profile.key or ""):
        errors.append("profile_key_invalid")
    if not (profile.name or "").strip():
        errors.append("profile_name_missing")
    if not profile.classes:
        errors.append("profile_has_no_classes")
    if not 0.0 <= float(profile.min_confidence) <= 1.0:
        errors.append("min_confidence_out_of_range")
    seen: set[str] = set()
    for c in profile.classes:
        if not _KEY_RE.match(c.key or ""):
            errors.append(f"class_key_invalid:{c.key}")
        elif c.key in seen:
            errors.append(f"class_key_duplicate:{c.key}")
        seen.add(c.key)
        if c.geometry not in GEOMETRIES:
            errors.append(f"class_geometry_invalid:{c.key}")
        if c.default_depth_m is not None and c.default_depth_m < 0:
            errors.append(f"class_depth_negative:{c.key}")
        if c.colour_hint is not None and not re.match(r"^#[0-9a-fA-F]{6}$", c.colour_hint):
            errors.append(f"class_colour_invalid:{c.key}")
        if c.unit and c.unit not in UNIT_KIND and c.unit not in ("m2", "m", "pcs"):
            errors.append(f"class_unit_unknown:{c.key}")
    if any(e not in EXTRACTS for e in profile.extract) or not profile.extract:
        errors.append("extract_invalid")
    if profile.unit_system and profile.unit_system not in UNIT_SYSTEMS:
        errors.append("unit_system_invalid")
    if profile.temperature is not None and not 0.0 <= float(profile.temperature) <= 1.0:
        errors.append("temperature_out_of_range")
    if profile.min_area_m2 < 0:
        errors.append("min_area_negative")
    return errors


def profile_from_dict(raw: dict[str, Any]) -> RecognitionProfile:
    """Build a profile from untrusted JSON; unknown keys are ignored."""
    classes = []
    for c in raw.get("classes") or []:
        if not isinstance(c, dict):
            continue
        depth = c.get("default_depth_m")
        classes.append(
            ProfileClass(
                key=str(c.get("key", "")),
                label=str(c.get("label", c.get("key", ""))),
                geometry=str(c.get("geometry", "area")),
                unit=str(c.get("unit", "") or ""),
                default_depth_m=float(depth) if isinstance(depth, (int, float)) else None,
                synonyms=[str(s) for s in (c.get("synonyms") or []) if str(s).strip()],
                colour_hint=c.get("colour_hint") if isinstance(c.get("colour_hint"), str) else None,
                hatch_patterns=_strs(c.get("hatch_patterns")),
                symbol=str(c.get("symbol", "") or "")[:40],
                boq_section=str(c.get("boq_section", "") or "")[:200],
            )
        )
    try:
        min_conf = float(raw.get("min_confidence", 0.7))
    except (TypeError, ValueError):
        min_conf = -1.0
    return RecognitionProfile(
        key=str(raw.get("key", "")),
        name=str(raw.get("name", "")),
        trade=str(raw.get("trade", "") or ""),
        classes=classes,
        prompt=str(raw.get("prompt", "") or ""),
        legend_hints=[str(s) for s in (raw.get("legend_hints") or [])],
        min_confidence=min_conf,
        enabled=bool(raw.get("enabled", True)),
        version=int(raw.get("version", 1) or 1),
        model=str(raw.get("model", "") or "")[:120],
        temperature=_num(raw.get("temperature")),
        extract=_strs(raw.get("extract")) or ["area", "length", "count"],
        unit_system=str(raw.get("unit_system", "") or ""),
        deductions=bool(raw.get("deductions", True)),
        min_area_m2=_num(raw.get("min_area_m2")) or 0.0,
        default_boq_group=str(raw.get("default_boq_group", "") or "")[:200],
        layer_keywords=_strs(raw.get("layer_keywords")),
        ignore_patterns=_strs(raw.get("ignore_patterns")),
    )


def _strs(value: Any) -> list[str]:
    return [str(s).strip() for s in (value or []) if str(s).strip()] if isinstance(value, list) else []


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def export_profiles(profiles: list[RecognitionProfile]) -> dict[str, Any]:
    """JSON-serialisable export document."""
    return {"schema": EXPORT_SCHEMA, "version": EXPORT_VERSION, "profiles": [p.to_dict() for p in profiles]}


def parse_import(doc: Any) -> tuple[list[RecognitionProfile], dict[str, list[str]]]:
    """Parse an export document; returns valid profiles and ``{key: errors}`` for the rest."""
    if not isinstance(doc, dict) or doc.get("schema") != EXPORT_SCHEMA:
        return [], {"_document": ["import_schema_mismatch"]}
    ok: list[RecognitionProfile] = []
    bad: dict[str, list[str]] = {}
    for i, raw in enumerate(doc.get("profiles") or []):
        if not isinstance(raw, dict):
            bad[f"#{i}"] = ["profile_not_an_object"]
            continue
        prof = profile_from_dict(raw)
        errs = validate_profile(prof)
        if errs:
            bad[prof.key or f"#{i}"] = errs
        else:
            ok.append(prof)
    return ok, bad


def discover_pack_profiles(packs_root: Path) -> list[RecognitionProfile]:
    """Load ``packs/*/takeoff_profiles/*.json``; malformed files are skipped."""
    out: list[RecognitionProfile] = []
    if not packs_root.is_dir():
        return out
    for path in sorted(packs_root.glob("*/takeoff_profiles/*.json")):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        profiles, _bad = parse_import(doc)
        out.extend(profiles)
    return out
