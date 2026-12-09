# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Reading lengths, sizes, quantities and fire ratings out of schedule cells.

Metric and imperial both show up in the same set: ``900``, ``0,9 m``, ``3'-0"``,
``2'-6 1/2"``, ``36 in``, ``900 x 2100``, ``3'-0" x 6'-8"``. A bare number has no
unit of its own; the column header says it (``(mm)``, ``[in]``) and, without
that, only values that cannot be anything else are accepted (a bare ``900`` is
millimetres, a bare ``0.9`` is metres, a bare ``36`` is refused). Results are in
millimetres together with the system the text was written in, so a column can
be shown back to the person in the units they drew.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MM_PER_IN = 25.4
MM_PER_FT = 304.8

_NUM = r"\d+(?:[.,]\d+)?"
_FRAC = r"(?:\d+\s*[-\s]\s*)?\d+\s*/\s*\d+"

_FEET = re.compile(r"(?P<ft>\d+(?:\.\d+)?)\s*(?:'|\u2032|ft\.?|feet|foot)", re.I)
_INCH = re.compile(rf"(?P<in>(?:\d+\s*[-\s]\s*)?\d+\s*/\s*\d+|{_NUM})\s*(?:\"|\u2033|''|in\.?|inch(?:es)?)", re.I)
_FT_IN_SHORT = re.compile(r"^(?P<ft>\d{1,2})\s*[-\u2013]\s*(?P<in>\d{1,2})(?:\s+(?P<fr>\d+/\d+))?$")
_METRIC = re.compile(rf"^(?P<v>{_NUM})\s*(?P<u>mm|cm|m|meters?|metres?)?$", re.I)
_SPLIT = re.compile(r"\s*[x\u00d7*]\s*|\s+by\s+", re.I)

# unit words a header can carry
_HINTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[\(\[]\s*mm\s*[\)\]]|\bmm\b|\bmillimet", re.I), "mm"),
    (re.compile(r"[\(\[]\s*cm\s*[\)\]]|\bcm\b", re.I), "cm"),
    (re.compile(r"[\(\[]\s*m\s*[\)\]]|\bmeters?\b|\bmetres?\b|\(m\)", re.I), "m"),
    (re.compile(r"[\(\[]\s*(?:in|inch|inches)\s*[\)\]]|\binch(?:es)?\b|\"", re.I), "in"),
    (re.compile(r"[\(\[]\s*(?:ft|feet)\s*[\)\]]|\bft[-\s]?in\b|\bfeet\b|'", re.I), "ft"),
]


@dataclass(frozen=True, slots=True)
class Length:
    mm: float
    system: str  # "metric" | "imperial"
    raw: str
    assumed: bool = False  # the unit came from a guess about magnitude, not from the text or header


def unit_hint(header: str | None) -> str | None:
    """Unit a column header names: ``mm``, ``cm``, ``m``, ``in`` or ``ft``."""
    if not header:
        return None
    for pat, unit in _HINTS:
        if pat.search(header):
            return unit
    return None


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def _frac(s: str) -> float:
    s = s.strip()
    m = re.match(r"^(?:(\d+)\s*[-\s]\s*)?(\d+)\s*/\s*(\d+)$", s)
    if m:
        whole = float(m.group(1) or 0)
        den = float(m.group(3))
        return whole + (float(m.group(2)) / den if den else 0.0)
    return _num(s)


def parse_length(text: str | None, hint: str | None = None) -> Length | None:
    """Parse one length. ``hint`` is the column unit (see :func:`unit_hint`)."""
    if text is None:
        return None
    s = text.strip().replace("\u2013", "-").replace("\u2014", "-").replace("\u201d", '"').replace("\u2019", "'")
    s = s.replace("\u201c", '"').replace("\u2018", "'")
    if not s:
        return None
    ft = _FEET.search(s)
    inch = _INCH.search(s)
    if ft or inch:
        total = 0.0
        if ft:
            total += float(ft.group("ft")) * MM_PER_FT
        if inch:
            total += _frac(inch.group("in")) * MM_PER_IN
        elif ft:
            # feet then a bare inches part: 3'-6, 3' 6 1/2
            tail = s[ft.end() :].strip(" -")
            m = re.match(rf"^({_FRAC}|{_NUM})$", tail)
            if m:
                total += _frac(m.group(1)) * MM_PER_IN
        return Length(round(total, 2), "imperial", text)
    m = _FT_IN_SHORT.match(s)
    if m and hint in ("ft", "in"):
        mm = int(m.group("ft")) * MM_PER_FT + int(m.group("in")) * MM_PER_IN
        if m.group("fr"):
            mm += _frac(m.group("fr")) * MM_PER_IN
        return Length(round(mm, 2), "imperial", text)
    m = _METRIC.match(s)
    if not m:
        return None
    raw_v = m.group("v")
    unit = (m.group("u") or "").lower()
    if unit.startswith("met"):
        unit = "m"
    explicit = bool(unit)
    if not unit:
        unit = hint or ""
    if re.match(r"^\d{1,3}(\.\d{3})+$", raw_v) and unit in ("mm", ""):  # 1.200 as written in a thousands style
        v = float(raw_v.replace(".", ""))
    else:
        v = _num(raw_v)
    if unit == "mm":
        return Length(v, "metric", text)
    if unit == "cm":
        return Length(v * 10, "metric", text)
    if unit == "m":
        return Length(v * 1000, "metric", text)
    if unit == "in":
        return Length(round(v * MM_PER_IN, 2), "imperial", text, assumed=not explicit and hint is None)
    if unit == "ft":
        return Length(round(v * MM_PER_FT, 2), "imperial", text)
    # no unit anywhere: only values that cannot be misread
    if v >= 100:
        return Length(v, "metric", text, assumed=True)
    if v < 10 and ("." in raw_v or "," in raw_v):
        return Length(v * 1000, "metric", text, assumed=True)
    return None


def parse_size(text: str | None, hint: str | None = None) -> tuple[Length, ...] | None:
    """Parse ``W x H`` or ``W x H x T``. A trailing unit applies to every part (``900 x 2100 mm``)."""
    if not text:
        return None
    parts = [p for p in _SPLIT.split(text.strip()) if p.strip()]
    if len(parts) < 2 or len(parts) > 3:
        return None
    # a unit written once at the end covers the parts before it
    m_tail = re.search(r"(mm|cm|m)\s*$", parts[-1], re.I)
    tail_unit = m_tail.group(1).lower() if m_tail else None
    out: list[Length] = []
    for k, p in enumerate(parts):
        ln = parse_length(p, hint or tail_unit)
        if ln is None and k == 2 and out and out[0].system == "metric" and re.fullmatch(_NUM, p.strip()):
            ln = Length(_num(p.strip()), "metric", p)  # a thickness after two metric sizes is in the same unit
        if ln is None:
            # imperial parts after a split can lose their mark: "3'-0\" x 6'-8\"" is fine, "36 x 80" is not
            return None
        out.append(ln)
    systems = {p.system for p in out}
    if len(systems) > 1:
        return None
    return tuple(out)


_QTY = re.compile(
    r"^(?:x\s*)?(?P<n>\d{1,6})(?:\s*(?:ea\.?|pcs?\.?|nos?\.?|st\.?|stk\.?|szt\.?|шт\.?|u\.?|un\.?))?$", re.I
)


def parse_quantity(text: str | None) -> int | None:
    if not text:
        return None
    m = _QTY.match(text.strip())
    return int(m.group("n")) if m else None


_FIRE = re.compile(
    r"(?:(?P<pre>EI|REI|E|R|FD|F|T)\s*[-]?\s*(?P<a>\d{2,3}))|(?P<b>\d{1,3})\s*(?P<u>min|minutes?|hr|hrs|h|hour|hours|')\b",
    re.I,
)


def parse_fire_minutes(text: str | None) -> int | None:
    """Fire resistance in minutes from ``EI30``, ``FD60``, ``60 min``, ``1 hr``, ``1.5 h``; None for none or unknown."""
    if not text:
        return None
    s = text.strip()
    if re.fullmatch(r"[-\u2013\u2014/]|none|n/?a|no|nr|---?", s, re.I):
        return None
    m = re.match(r"^(?P<h>\d+(?:[.,]\d+)?)\s*(?:hr|hrs|h|hour|hours)\b", s, re.I)
    if m:
        return int(round(_num(m.group("h")) * 60))
    m = _FIRE.search(s)
    if not m:
        return None
    if m.group("a"):
        return int(m.group("a"))
    n = int(m.group("b"))
    return n if (m.group("u") or "").lower().startswith(("m", "'")) else n * 60
