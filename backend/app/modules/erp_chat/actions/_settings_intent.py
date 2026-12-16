# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Plain-language AI takeoff and chat settings into a concrete, reviewable change.

"count all path lights on pages 3-5", "pavers: use 8 in base depth, report in SF",
"ignore the existing hardscape hatch", "save this as our landscape profile". The parser is
deterministic so the same words always give the same change; the model may also pass the
change as structured fields, which go through the same checks. Nothing is written here.

Result shape::

    {"target": "run" | "profile" | "company",
     "overrides": {...},        # per-run overrides, also what a profile change is made of
     "pages": [3, 4, 5] | None,
     "save_as": "landscape" | None,
     "company_patch": {"ai_takeoff.min_confidence": 0.8, ...},
     "lines": ["Count: path lights", ...]}   # English preview lines
"""

from __future__ import annotations

import re
from typing import Any

from app.modules.takeoff.ai_profiles import UNIT_FACTORS, UNIT_KIND
from app.modules.takeoff.ai_run_config import parse_pages, slug

_DEPTH_TO_M = {"in": 0.0254, "inch": 0.0254, "inches": 0.0254, '"': 0.0254, "ft": 0.3048, "feet": 0.3048,
               "foot": 0.3048, "'": 0.3048, "mm": 0.001, "cm": 0.01, "m": 1.0}  # fmt: skip
_UNIT_WORDS = {
    "sf": "SF", "sqft": "SF", "ft2": "SF", "lf": "LF", "cy": "CY", "ea": "EA", "each": "EA", "sy": "SY",
    "m2": "m2", "m²": "m2", "sqm": "m2", "m": "m", "m3": "m3", "m³": "m3", "pcs": "pcs", "pieces": "pcs",
}  # fmt: skip
_COMPANY_WORDS = re.compile(r"\b(always|from now on|by default|company default|for our company|for everyone)\b", re.I)
_PAGES = re.compile(r"\bpages?\s+([\d\s,\-–]+(?:\s*(?:to|through)\s*\d+)?)", re.I)
_COUNT = re.compile(r"\bcount\s+(?:all\s+)?(?:the\s+)?(.+?)(?=\s+(?:on|in|from)\s+pages?\b|[,;.]|$)", re.I)
_MEASURE = re.compile(
    r"\b(?:measure|take\s*off|takeoff)\s+(?:all\s+)?(?:the\s+)?(.+?)(?=\s+(?:on|in|from)\s+pages?\b|[,;.]|$)", re.I
)
_DEPTH = re.compile(
    r"(\d+(?:\.\d+)?)\s*(inches|inch|in|\"|feet|foot|ft|'|mm|cm|m)\s*(?:of\s+)?(?:base\s*)?"
    r"(?:base|depth|deep|thick(?:ness)?)",
    re.I,
)
_DEPTH_AFTER = re.compile(
    r"(?:depth|base|thickness)\s*(?:of|to|=|:)?\s*(\d+(?:\.\d+)?)\s*(inches|inch|in|\"|feet|foot|ft|'|mm|cm|m)\b",
    re.I,
)
_REPORT = re.compile(r"\b(?:report|show|quantities|units?)\s+(?:it\s+|them\s+)?in\s+([a-z0-9²³]+)\b", re.I)
_IGNORE = re.compile(
    r"\b(?:ignore|skip|exclude)\s+(?:the\s+|all\s+)?(.+?)(?:\s+(?:hatch|fill|layer|pattern)s?)?\s*$", re.I
)
_SAVE_AS = re.compile(r"\bsave\s+(?:this|it|that)?\s*as\s+(?:our|my|the|a)?\s*(.+?)\s+profile\b", re.I)
_MIN_AREA = re.compile(r"\bmin(?:imum)?\s+area\s*(?:of|to|=)?\s*(\d+(?:\.\d+)?)\s*([a-z0-9²]+)?", re.I)
_STRICT = re.compile(r"\b(?:strictness|min(?:imum)?\s+confidence)\s*(?:to|=|of)?\s*(\d+(?:\.\d+)?)\s*(%?)", re.I)
_CHAT_INSTR = re.compile(r"\b(?:chat|assistant)\s+instructions?\s*[:=]\s*(.+)$", re.I)
_TAKEOFF_INSTR = re.compile(r"\btakeoff\s+instructions?\s*[:=]\s*(.+)$", re.I)
_ITEM_PREFIX = re.compile(r"^\s*([a-z][a-z0-9 \-/]{1,60}?)\s*:\s*(.+)$", re.I)


def _unit(word: str) -> str | None:
    return _UNIT_WORDS.get(word.strip().lower().rstrip("."))


def _clauses(text: str) -> list[str]:
    return [c.strip() for c in re.split(r"[;\n]+", text) if c.strip()]


def parse(text: str) -> dict[str, Any]:
    """Turn a person's words into a change; an empty ``lines`` list means nothing was understood."""
    out: dict[str, Any] = {"target": "run", "overrides": {}, "pages": None, "save_as": None, "company_patch": {}}
    lines: list[str] = []
    ov = out["overrides"]
    classes: dict[str, dict[str, Any]] = {}
    company = bool(_COMPANY_WORDS.search(text))

    for clause in _clauses(text):
        m = _CHAT_INSTR.search(clause)
        if m:
            out["company_patch"]["document_chat.instructions+"] = m.group(1).strip()
            lines.append(f"Chat instructions add: {m.group(1).strip()}")
            continue
        m = _TAKEOFF_INSTR.search(clause)
        if m:
            out["company_patch"]["ai_takeoff.instructions+"] = m.group(1).strip()
            lines.append(f"Takeoff instructions add: {m.group(1).strip()}")
            continue
        m = _SAVE_AS.search(clause)
        if m:
            out["save_as"] = slug(m.group(1))
            lines.append(f"Save as profile: {out['save_as']}")
            continue
        m = _STRICT.search(clause)
        if m:
            v = float(m.group(1))
            v = v / 100 if m.group(2) or v > 1 else v
            out["company_patch"]["ai_takeoff.min_confidence"] = round(v, 3)
            lines.append(f"Minimum confidence: {round(v, 3)}")
            continue

        item = None
        body = clause
        m = _ITEM_PREFIX.match(clause)
        if m:
            item, body = m.group(1).strip().lower(), m.group(2)
        m = _PAGES.search(body)
        if m:
            out["pages"] = parse_pages(m.group(1))
            lines.append(f"Pages: {', '.join(str(p) for p in out['pages'])}")
        m = _COUNT.search(body)
        if m:
            item = m.group(1).strip().lower()
            classes.setdefault(item, {})["geometry"] = "count"
            ov.setdefault("only", []).append(item)
            lines.append(f"Count: {item}")
        else:
            m = _MEASURE.search(body)
            if m and not item:
                item = m.group(1).strip().lower()
                ov.setdefault("only", []).append(item)
                lines.append(f"Measure: {item}")
        m = _DEPTH.search(body) or _DEPTH_AFTER.search(body)
        if m and item:
            depth = round(float(m.group(1)) * _DEPTH_TO_M[m.group(2).lower()], 4)
            classes.setdefault(item, {})["default_depth_m"] = depth
            lines.append(f"{item}: depth {m.group(1)} {m.group(2)} ({depth} m)")
        m = _REPORT.search(body)
        if m and _unit(m.group(1)):
            unit = _unit(m.group(1))
            if item:
                classes.setdefault(item, {})["unit"] = unit
                lines.append(f"{item}: report in {unit}")
            else:
                ov["unit_system"] = "imperial" if unit in ("SF", "LF", "CY", "EA", "SY") else "metric"
                lines.append(f"Unit system: {ov['unit_system']}")
        m = _MIN_AREA.search(body)
        if m:
            unit = _unit(m.group(2) or "m2") or "m2"
            if UNIT_KIND.get(unit) == "area":
                ov["min_area_m2"] = round(float(m.group(1)) / UNIT_FACTORS[unit], 4)
                lines.append(f"Minimum area: {m.group(1)} {unit}")
        if re.search(r"\b(no deductions|deductions off|don'?t deduct|do not deduct)\b", body, re.I):
            ov["deductions"] = False
            lines.append("Deductions: off")
        elif re.search(r"\b(deduct (holes|openings)|deductions on)\b", body, re.I):
            ov["deductions"] = True
            lines.append("Deductions: on")
        m = _IGNORE.search(body)
        if m:
            pattern = m.group(1).strip().lower()
            ov.setdefault("ignore_patterns", []).append(pattern)
            lines.append(f"Ignore: {pattern}")

    if classes:
        ov["classes"] = classes
    if out["save_as"]:
        out["target"] = "profile"
    elif out["company_patch"] and not ov and out["pages"] is None:
        out["target"] = "company"
    elif company and ov:
        out["target"] = "profile"
    out["lines"] = lines
    return out
