# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Bar-mark callouts read from drawing text, as bar bending schedule suggestions.

A reinforcement drawing labels its bars with short callouts such as ``12 T16-200``,
``12H16-01-200 B1``, ``5 Ø12 L=3400``, ``Ø12/20`` or ``#5 @ 12"``. This module finds
those callouts in the text entities of a converted drawing and turns each into a
suggested schedule row: count, diameter, spacing, length, unit weight and weight,
with a confidence score and the assumptions it made. Nothing is stored here; the
estimator checks each suggestion and adds it to the schedule.

Pure and ORM-free, so it can be unit tested on any interpreter.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.modules.rebar_schedule.bbs import unit_weight

#: Nominal diameters of US inch-pound bar sizes (ASTM A615), in mm.
US_BAR_SIZES: dict[int, Decimal] = {
    3: Decimal("9.5"),
    4: Decimal("12.7"),
    5: Decimal("15.9"),
    6: Decimal("19.1"),
    7: Decimal("22.2"),
    8: Decimal("25.4"),
    9: Decimal("28.7"),
    10: Decimal("32.3"),
    11: Decimal("35.8"),
    14: Decimal("43.0"),
    18: Decimal("57.3"),
}
#: Soft-metric ASTM sizes, written #13, #16 and so on; the number is the diameter in mm.
US_METRIC_SIZES = frozenset({13, 16, 19, 22, 25, 29, 36, 43, 57})
#: Canadian metric sizes (CSA G30.18), written 15M, in mm.
CA_BAR_SIZES: dict[int, Decimal] = {
    10: Decimal("11.3"),
    15: Decimal("16.0"),
    20: Decimal("19.5"),
    25: Decimal("25.2"),
    30: Decimal("29.9"),
    35: Decimal("35.7"),
    45: Decimal("43.7"),
    55: Decimal("56.4"),
}

MIN_DIAMETER = Decimal("5")
MAX_DIAMETER = Decimal("60")
MIN_SPACING_MM = Decimal("40")
MAX_SPACING_MM = Decimal("1000")
MAX_LENGTH_MM = Decimal("30000")

# Diameter sign spellings: AutoCAD control code, the diameter sign, Greek phi, Scandinavian o-slash.
_DIA_SIGNS = (("%%C", "Ø"), ("⌀", "Ø"), ("Φ", "Ø"), ("φ", "Ø"), ("ø", "Ø"))

# T/Y/H high-yield (UK, IN), R plain round, N (AU), D deformed (US metric), Ø anywhere, # US bar size.
_DIA_TOKEN = re.compile(
    r"(?:(?<![A-Z])(?P<prefix>[TYHRND])\s?|(?P<sign>[Ø#])\s?)(?P<dia>\d{1,2}(?:[.,]\d)?)(?![\d.,]*\d)"
    r"|(?<![\d.,A-Z])(?P<dia2>\d{1,2}(?:[.,]\d)?)\s?(?:MM\s?)?(?:Ø(?!\s?\d)|DIA\b)"
    r"|(?<![A-Z0-9=.,])(?P<cdn>[1-5][05])M(?![A-Z0-9])"
)
# A count is a bare number before the bar; a number after -, @, / or = is a spacing or length instead.
_COUNT_BEFORE = re.compile(r"(?<![-@/=\d.,A-Z])(?P<count>\d{1,4})\s*(?:NOS?\.?|NO\.|PCS\.?|STK\.?|X|×|-)?\s*$")
_COUNT_AFTER = re.compile(r"(?:\b|^)(?:X|×)\s*(?P<a>\d{1,4})\b|\b(?P<b>\d{1,4})\s*(?:NOS?\b\.?|NO\.|PCS\b|STK\b)")
_BS_MARK_SPACING = re.compile(r"^\s*-\s*(?P<mark>[A-Z]?\d{1,3}[A-Z]?)\s*-\s*(?P<spacing>\d{2,4})(?!\d)")
_DASH_VALUE = re.compile(r"^\s*-\s*(?P<value>[A-Z]?\d{1,4}[A-Z]?)(?![\d.])")
_NUM = r"\d+(?:[.,]\d+)?"
_LEN_UNIT = r"(?:MM|CM|M|IN|\"|'(?:\s*-?\s*\d+(?:\.\d+)?\s*\"?)?)?"
_SPACING = re.compile(
    rf"(?:@|C/C|S\s*=|E\s*=|/)\s*(?P<value>{_NUM})\s*(?P<unit>{_LEN_UNIT})(?![A-Z])|(?P<value2>{_NUM})\s*(?P<unit2>MM|CM)?\s*C/C"
)
_LENGTH = re.compile(rf"\bL(?:G|EN|ENGTH)?\s*[=:]?\s*(?P<value>{_NUM})\s*(?P<unit>{_LEN_UNIT})(?![A-Z])")
_MARK_PAREN = re.compile(r"[(\[]\s*(?P<mark>[A-Z]{0,2}\d{1,3}[A-Z]?)\s*[)\]]")
_FEET_INCHES = re.compile(r"'\s*-?\s*(?P<inches>\d+(?:\.\d+)?)?")
_WORD = re.compile(r"[A-Z]{3,}")
# Words a callout carries besides its numbers: layer and face codes, spacing and count words.
_CALLOUT_WORDS = frozenset(
    {"NOS", "PCS", "STK", "EACH", "WAY", "FACE", "TOP", "BOT", "BTM", "BOTTOM", "MM", "EF", "NF"}
)


@dataclass
class BarMarkSuggestion:
    """One bar-mark callout read from a drawing, for the estimator to confirm."""

    text: str
    diameter_mm: Decimal
    bar_type: str
    count: int | None = None
    spacing_mm: Decimal | None = None
    length_mm: Decimal | None = None
    bar_mark: str | None = None
    unit_weight_kg_m: Decimal = Decimal("0")
    total_length_m: Decimal | None = None
    weight_kg: Decimal | None = None
    confidence: float = 0.0
    assumptions: list[str] = field(default_factory=list)
    occurrences: int = 1
    layer: str | None = None
    position: list[float] | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_text(text: str) -> str:
    """Upper-case the text, spell every diameter sign as Ø and collapse whitespace."""
    out = text.upper()
    for src, dst in _DIA_SIGNS:
        out = out.replace(src.upper(), dst)
    return re.sub(r"\s+", " ", out.replace("\\P", " ")).strip()


def _dec(raw: str) -> Decimal:
    return Decimal(raw.replace(",", "."))


def _to_mm(value: str, unit: str, *, kind: str, assumptions: list[str]) -> Decimal:
    """A length or spacing in mm; a bare number is read by its size and the guess is recorded."""
    mm = _raw_mm(value, unit, kind=kind, assumptions=assumptions)
    return mm.quantize(Decimal("1")) if mm == mm.to_integral_value() else mm


def _raw_mm(value: str, unit: str, *, kind: str, assumptions: list[str]) -> Decimal:
    v = _dec(value)
    unit = unit.strip()
    if unit.startswith("'"):
        m = _FEET_INCHES.match(unit)
        inches = _dec(m.group("inches")) if m and m.group("inches") else Decimal("0")
        return ((v * 12 + inches) * Decimal("25.4")).quantize(Decimal("1"), ROUND_HALF_UP)
    if unit in ('"', "IN"):
        return (v * Decimal("25.4")).quantize(Decimal("1"), ROUND_HALF_UP)
    if unit == "MM":
        return v
    if unit == "CM":
        return v * 10
    if unit == "M":
        return v * 1000
    if kind == "spacing" and v < 50:
        assumptions.append("spacing_in_cm")
        return v * 10
    if kind == "length" and v < 50:
        assumptions.append("length_in_m")
        return v * 1000
    return v


def _diameter(match: re.Match[str], assumptions: list[str]) -> tuple[Decimal, str] | None:
    if match.group("cdn"):
        return CA_BAR_SIZES.get(int(match.group("cdn"))), "M"  # type: ignore[return-value]
    if match.group("dia2"):
        return _dec(match.group("dia2")), "Ø"
    sign = match.group("sign")
    raw = match.group("dia")
    if sign == "#":
        if "." in raw or "," in raw:
            return None
        size = int(raw)
        if size in US_BAR_SIZES:
            return US_BAR_SIZES[size], "#"
        if size in US_METRIC_SIZES:
            assumptions.append("soft_metric_size")
            return Decimal(size), "#"
        return None
    return _dec(raw), sign or match.group("prefix")


def _parse_tail(tail: str, s: BarMarkSuggestion) -> str:
    """Mark, spacing, length and a trailing count from the text after the diameter; returns the rest."""
    m = _BS_MARK_SPACING.match(tail)
    if m:
        s.bar_mark = m.group("mark")
        s.spacing_mm = _dec(m.group("spacing"))
        tail = tail[m.end() :]
    else:
        m = _DASH_VALUE.match(tail)
        if m:
            value = m.group("value")
            if value.isdigit() and int(value) >= 50:
                s.spacing_mm = Decimal(value)
            else:
                s.bar_mark = value
            tail = tail[m.end() :]
    if s.spacing_mm is None:
        m = _SPACING.search(tail)
        if m:
            value, unit = (
                (m.group("value"), m.group("unit")) if m.group("value") else (m.group("value2"), m.group("unit2"))
            )
            s.spacing_mm = _to_mm(value, unit or "", kind="spacing", assumptions=s.assumptions)
            tail = tail[: m.start()] + " " + tail[m.end() :]
    m = _LENGTH.search(tail)
    if m:
        s.length_mm = _to_mm(m.group("value"), m.group("unit") or "", kind="length", assumptions=s.assumptions)
        tail = tail[: m.start()] + " " + tail[m.end() :]
    if s.count is None:
        m = _COUNT_AFTER.search(tail)
        if m:
            s.count = int(m.group("a") or m.group("b"))
            tail = tail[: m.start()] + " " + tail[m.end() :]
    if s.bar_mark is None:
        m = _MARK_PAREN.search(tail)
        if m:
            s.bar_mark = m.group("mark")
            tail = tail[: m.start()] + " " + tail[m.end() :]
    return tail


def _score(s: BarMarkSuggestion, leftover: str) -> float:
    score = 0.45
    if s.count is not None:
        score += 0.2
    if s.spacing_mm is not None:
        score += 0.15
    if s.length_mm is not None:
        score += 0.15
    if s.bar_mark is not None:
        score += 0.05
    score -= 0.1 * len(s.assumptions)
    words = [w for w in _WORD.findall(leftover) if w not in _CALLOUT_WORDS]
    if len(words) > 2:
        # A sentence that happens to name a bar size is a note, not a callout.
        score -= 0.25
    return round(min(max(score, 0.05), 0.99), 2)


def _finish(s: BarMarkSuggestion) -> BarMarkSuggestion:
    if s.spacing_mm is not None and not MIN_SPACING_MM <= s.spacing_mm <= MAX_SPACING_MM:
        s.spacing_mm = None
        s.assumptions.append("spacing_out_of_range")
    if s.length_mm is not None and not 0 < s.length_mm <= MAX_LENGTH_MM:
        s.length_mm = None
        s.assumptions.append("length_out_of_range")
    s.unit_weight_kg_m = unit_weight(s.diameter_mm)
    if s.count is not None and s.length_mm is not None:
        s.total_length_m = (s.length_mm * s.count / 1000).quantize(Decimal("0.001"), ROUND_HALF_UP)
        s.weight_kg = (s.total_length_m * s.unit_weight_kg_m).quantize(Decimal("0.001"), ROUND_HALF_UP)
    return s


def parse_bar_marks(text: str) -> list[BarMarkSuggestion]:
    """Every bar-mark callout in one drawing text, in reading order.

    A text with no bar diameter in it gives an empty list. Several callouts in one
    multi-line text give one suggestion each. A bare letter tag such as ``D10`` or
    ``T16`` with nothing else around it is skipped: door tags and radii look the same.
    """
    norm = normalize_text(text)
    valid: list[tuple[re.Match[str], Decimal, str, list[str]]] = []
    for tok in _DIA_TOKEN.finditer(norm):
        assumptions: list[str] = []
        found = _diameter(tok, assumptions)
        if found is None or found[0] is None or not MIN_DIAMETER <= found[0] <= MAX_DIAMETER:
            continue
        valid.append((tok, found[0], found[1], assumptions))

    # Where each callout starts: at its count when one stands right before the bar.
    starts: list[tuple[int, int | None]] = []
    prev_end = 0
    for tok, *_ in valid:
        m = _COUNT_BEFORE.search(norm, prev_end, tok.start())
        starts.append((m.start(), int(m.group("count"))) if m else (tok.start(), None))
        prev_end = tok.end()

    out: list[BarMarkSuggestion] = []
    emitted_end = 0
    for i, (tok, diameter, bar_type, assumptions) in enumerate(valid):
        start, count = starts[i]
        end = starts[i + 1][0] if i + 1 < len(valid) else len(norm)
        # Text no callout claimed (a skipped tag, a note) counts against the next one.
        head = norm[emitted_end:start]
        s = BarMarkSuggestion(text="", diameter_mm=diameter, bar_type=bar_type, count=count, assumptions=assumptions)
        m = _MARK_PAREN.search(head)
        if m:
            s.bar_mark = m.group("mark")
            head = head[: m.start()] + head[m.end() :]
        leftover = _parse_tail(norm[tok.end() : end], s)
        bare = s.count is None and s.spacing_mm is None and s.length_mm is None and s.bar_mark is None
        # A bare size is kept only behind a diameter sign: "T16" is a tag, "50 DIA" a lap note.
        if bare and tok.group("sign") != "Ø":
            continue
        s.text = norm[start:end].strip(" ,;")
        s.confidence = _score(s, head + " " + leftover)
        out.append(_finish(s))
        emitted_end = end
    return out


def suggest_from_entities(entities: list[dict[str, Any]]) -> list[BarMarkSuggestion]:
    """Bar-mark suggestions from a drawing's entities, one per distinct callout.

    Reads ``TEXT`` and ``MTEXT`` entities, flat (``type``, ``text``) or as stored
    (``entity_type``, ``geometry_data.text``). The same callout written more than
    once (a plan and its section) is one suggestion with its occurrence count, so
    the estimator decides whether the bars are the same or repeated.
    """
    merged: dict[str, BarMarkSuggestion] = {}
    for ent in entities:
        kind = str(ent.get("type") or ent.get("entity_type") or "").upper()
        if kind not in ("TEXT", "MTEXT"):
            continue
        gd = ent.get("geometry_data") or {}
        text = ent.get("text") or gd.get("text") or ""
        if not isinstance(text, str) or not text.strip():
            continue
        pos = ent.get("start") or gd.get("insert") or gd.get("insertion_point")
        for s in parse_bar_marks(text):
            key = s.text
            if key in merged:
                merged[key].occurrences += 1
                continue
            s.layer = ent.get("layer")
            if isinstance(pos, dict):
                pos = [pos.get("x"), pos.get("y")]
            if isinstance(pos, (list, tuple)) and len(pos) >= 2:
                try:
                    s.position = [float(pos[0]), float(pos[1])]
                except (TypeError, ValueError):
                    s.position = None
            merged[key] = s
    return sorted(merged.values(), key=lambda s: (-s.confidence, s.diameter_mm, s.text))
