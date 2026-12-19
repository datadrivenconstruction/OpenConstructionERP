"""Quantity and unit parsing for imported takeoff tables.

Pure functions, no I/O and no database. Quantities are read with
:class:`~decimal.Decimal` so an imported ``0.1 + 0.2`` never turns into
``0.30000000000000004``, and every result is expressed in the canonical metric
unit of its dimension: ``m``, ``m2``, ``m3`` or ``pcs``. The original text and
unit are returned beside the converted value so the audit trail can show what
the source file actually said.

Supported spellings:

* feet and inches: ``125' 6 1/2"``, ``125'-6 1/2"``, ``125ft 6in``, ``6 1/2"``,
  ``12.5'``, ``3/4"``, vulgar fractions (``1 ½"``), typographic marks (``′ ″ ’ ”``);
* metric and imperial plain numbers with a unit: ``1 234,56 m²``, ``1.234,56 m2``,
  ``12,345.6 sf``, ``1'234.50 m`` (Swiss), ``8 pcs``, ``шт``, ``Stk``;
* bare numbers, whose unit comes from a unit column, a header or a default.

The decimal convention of a *column* is inferred once from all its cells
(:func:`infer_decimal_style`) because ``1,234`` is ambiguous on its own.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Literal

DecimalStyle = Literal["dot", "comma"]
Dimension = Literal["length", "area", "volume", "count"]

# Exact definitions, never rounded floats.
_FT = Decimal("0.3048")
_IN = Decimal("0.0254")
_YD = Decimal("0.9144")
_MI = Decimal("1609.344")

#: A value past this magnitude is a data error, not a building.
MAX_ABS_VALUE = Decimal("1e12")


class QtyParseError(ValueError):
    """A cell could not be read as a quantity. ``code`` is machine readable."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class UnitInfo:
    """A recognised unit: its dimension and the factor to the canonical unit."""

    dimension: Dimension
    factor: Decimal  # source unit -> canonical metric unit
    canonical: str  # m | m2 | m3 | pcs
    label: str  # normalised spelling of the source unit, for display

    @property
    def is_imperial(self) -> bool:
        return self.label in _IMPERIAL_LABELS


_IMPERIAL_LABELS = frozenset({"ft", "in", "yd", "mi", "ft2", "in2", "yd2", "ft3", "in3", "yd3"})


@dataclass(frozen=True)
class ParsedQuantity:
    """One parsed cell: the canonical value plus where it came from."""

    value: Decimal  # canonical metric value
    dimension: Dimension | None  # None when the text carried no unit at all
    unit: str | None  # canonical unit, None when no unit was seen
    source_text: str
    source_value: Decimal  # the number as written, before conversion
    source_unit: str | None  # normalised label of the unit as written
    unit_assumed: bool = False  # True when the unit came from a default, not the text


def _u(dim: Dimension, factor: str | Decimal, canonical: str, label: str) -> UnitInfo:
    return UnitInfo(dim, Decimal(factor), canonical, label)


def _build_units() -> dict[str, UnitInfo]:
    units: dict[str, UnitInfo] = {}

    def add(names: str, info: UnitInfo) -> None:
        for name in names.split("|"):
            units[_unit_key(name)] = info

    # length
    add(
        "m|meter|metre|meters|metres|lm|lfm|rm|rmt|ml|lin m|linear m|laufende meter|м|метр|метров|пм|п м|пог м",
        _u("length", 1, "m", "m"),
    )
    add("mm|millimeter|millimetre|millimeters|millimetres|мм", _u("length", "0.001", "m", "mm"))
    add("cm|centimeter|centimetre|centimeters|centimetres|см", _u("length", "0.01", "m", "cm"))
    add("dm", _u("length", "0.1", "m", "dm"))
    add("km|kilometer|kilometre|км", _u("length", 1000, "m", "km"))
    add("ft|feet|foot|lf|lft|lin ft|linear ft|linear feet|linear foot|rft|′|'|’|`|фут", _u("length", _FT, "m", "ft"))
    add("in|inch|inches|″|\"|”|“|''|’’|дюйм", _u("length", _IN, "m", "in"))
    add("yd|yard|yards|ярд", _u("length", _YD, "m", "yd"))
    add("mi|mile|miles", _u("length", _MI, "m", "mi"))
    # area
    add(
        "m2|m^2|m**2|sqm|sq m|sq meter|sq metre|square meter|square metre|square meters|square metres|qm|кв м|квм|м2|кв.м|кв м.",
        _u("area", 1, "m2", "m2"),
    )
    add("cm2|sqcm|sq cm|кв см", _u("area", "0.0001", "m2", "cm2"))
    add("mm2|sqmm|sq mm", _u("area", "0.000001", "m2", "mm2"))
    add("ha|hectare|hectares", _u("area", 10000, "m2", "ha"))
    add("km2|sqkm|sq km", _u("area", 1000000, "m2", "km2"))
    add(
        "ft2|ft^2|ft**2|sf|sqft|sq ft|sq feet|sq foot|square feet|square foot|sft|sf.",
        _u("area", _FT * _FT, "m2", "ft2"),
    )
    add("in2|sqin|sq in|square inch|square inches", _u("area", _IN * _IN, "m2", "in2"))
    add("yd2|sy|sqyd|sq yd|square yard|square yards", _u("area", _YD * _YD, "m2", "yd2"))
    # volume
    add(
        "m3|m^3|m**3|cbm|cum|cu m|cubic m|cubic meter|cubic metre|cubic meters|cubic metres|м3|куб м|кубм",
        _u("volume", 1, "m3", "m3"),
    )
    add("l|lt|ltr|liter|litre|liters|litres|л", _u("volume", "0.001", "m3", "l"))
    add("ft3|ft^3|ft**3|cf|cuft|cu ft|cubic ft|cubic feet|cubic foot|cft", _u("volume", _FT**3, "m3", "ft3"))
    add("yd3|cy|cuyd|cu yd|cubic yard|cubic yards|cyd", _u("volume", _YD**3, "m3", "yd3"))
    add("in3|cuin|cu in|cubic inch|cubic inches", _u("volume", _IN**3, "m3", "in3"))
    # count
    add(
        "pcs|pc|piece|pieces|ea|each|no|nr|number|stk|st|stck|stuck|stück|stueck|unit|units|ud|uds|un|count|qty|шт|штук|ст",
        _u("count", 1, "pcs", "pcs"),
    )
    return units


def _unit_key(raw: str) -> str:
    """Fold a unit spelling to its lookup key (case, dots, superscripts, spaces)."""
    text = unicodedata.normalize("NFKC", raw).strip().lower()
    text = text.replace("²", "2").replace("³", "3")
    text = text.replace(".", " ").replace("_", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text


_UNITS = _build_units()


def lookup_unit(raw: str | None) -> UnitInfo | None:
    """Resolve a unit spelling (``"m²"``, ``"Sq Ft"``, ``"lfm"``) or ``None``."""
    if raw is None:
        return None
    key = _unit_key(raw)
    if not key:
        return None
    hit = _UNITS.get(key)
    if hit is not None:
        return hit
    # "sq. ft." -> "sq ft"; "m 2" -> "m2"; trailing punctuation
    compact = key.replace(" ", "")
    hit = _UNITS.get(compact)
    if hit is not None:
        return hit
    return _UNITS.get(key.strip(",;:()[]"))


# ── Numbers ──────────────────────────────────────────────────────────────

_VULGAR = {
    "½": Fraction(1, 2),
    "⅓": Fraction(1, 3),
    "⅔": Fraction(2, 3),
    "¼": Fraction(1, 4),
    "¾": Fraction(3, 4),
    "⅕": Fraction(1, 5),
    "⅖": Fraction(2, 5),
    "⅗": Fraction(3, 5),
    "⅘": Fraction(4, 5),
    "⅙": Fraction(1, 6),
    "⅚": Fraction(5, 6),
    "⅛": Fraction(1, 8),
    "⅜": Fraction(3, 8),
    "⅝": Fraction(5, 8),
    "⅞": Fraction(7, 8),
}
_VULGAR_RE = "".join(_VULGAR)

_SPACE_CHARS = "       "


_QUOTES = str.maketrans({"′": "'", "’": "'", "‘": "'", "″": '"', "”": '"', "“": '"'})


def _clean(text: str) -> str:
    if text.isascii():  # no quote, space, dash or width variants can be present
        return text.strip()
    out = text.translate(_QUOTES)
    if not any(c in _VULGAR for c in out):
        out = unicodedata.normalize("NFKC", out)
    for ch in "​‎‏﻿":
        out = out.replace(ch, "")
    for ch in _SPACE_CHARS:
        out = out.replace(ch, " ")
    out = out.replace("−", "-").replace("–", "-").replace("—", "-")
    return out.strip()


def infer_decimal_style(samples: list[str]) -> tuple[DecimalStyle, bool]:
    """Infer a column's decimal convention from its numeric-looking cells.

    Returns ``(style, certain)``. ``certain`` is False when every cell was
    consistent with both conventions (``1,234`` / ``1.234`` only) and the
    default (dot) had to be assumed; the wizard shows that as a warning.

    Rules, strongest first: a cell with both separators decides by the *last*
    one; a separator repeated in one cell is a thousands mark; a lone separator
    followed by a number of digits other than three is decimal.
    """
    dot_votes = 0
    comma_votes = 0
    for raw in samples:
        text = _clean(raw)
        # strip any trailing unit so "1.234,5 m2" is judged on its number only
        m = re.match(r"^[-+(]?\s*([\d][\d.,' ]*|[.,]\d+)", text)
        if not m:
            continue
        num = m.group(1).strip().replace("'", "").replace(" ", "")
        has_dot = "." in num
        has_comma = "," in num
        if has_dot and has_comma:
            if num.rfind(".") > num.rfind(","):
                dot_votes += 2
            else:
                comma_votes += 2
        elif has_dot or has_comma:
            sep = "." if has_dot else ","
            if num.count(sep) > 1:
                # repeated: thousands separator, so the OTHER symbol is the decimal
                if sep == ",":
                    dot_votes += 1
                else:
                    comma_votes += 1
            else:
                digits_after = len(num) - num.rfind(sep) - 1
                if digits_after != 3 or num.startswith(sep) or num.startswith("0" + sep):
                    if sep == ".":
                        dot_votes += 1
                    else:
                        comma_votes += 1
    if dot_votes > comma_votes:
        return "dot", True
    if comma_votes > dot_votes:
        return "comma", True
    return "dot", False


_PLAIN_NUMBER = re.compile(r"[\d.,' ]+")


def parse_number(text: str, style: DecimalStyle = "dot") -> Decimal:
    """Parse a plain number in the given decimal convention.

    Accepts ``1,234.56`` / ``1.234,56`` / ``1 234,56`` / ``1'234.50`` and
    accounting negatives ``(12.5)``. Raises :class:`QtyParseError`.
    """
    raw = _clean(text)
    if not raw:
        raise QtyParseError("empty")
    negative = False
    if raw.startswith("(") and raw.endswith(")"):
        negative = True
        raw = raw[1:-1].strip()
    if raw.startswith("-"):
        negative = not negative
        raw = raw[1:].strip()
    elif raw.startswith("+"):
        raw = raw[1:].strip()
    if raw.endswith("-"):  # trailing minus (some exports)
        negative = True
        raw = raw[:-1].strip()
    if not raw or not _PLAIN_NUMBER.fullmatch(raw) or not any(c.isdigit() for c in raw):
        raise QtyParseError("bad_number", text)
    dec_sep, thou_sep = (".", ",") if style == "dot" else (",", ".")
    body = raw.replace("'", "").replace(" ", "")
    if dec_sep in body:
        head, _, tail = body.rpartition(dec_sep)
        if thou_sep in tail or dec_sep in head:
            raise QtyParseError("bad_number", text)
        head_digits = head.replace(thou_sep, "")
        _check_groups(head, thou_sep, text)
        body = f"{head_digits or '0'}.{tail}"
    else:
        _check_groups(body, thou_sep, text)
        body = body.replace(thou_sep, "")
    try:
        value = Decimal(body)
    except InvalidOperation as exc:
        raise QtyParseError("bad_number", text) from exc
    if not value.is_finite() or abs(value) > MAX_ABS_VALUE:
        raise QtyParseError("out_of_range", text)
    return -value if negative else value


def _check_groups(part: str, thou_sep: str, original: str) -> None:
    """Thousands groups must be 1-3 digits then 3-digit groups (``12,345,678``)."""
    if thou_sep not in part:
        return
    groups = part.split(thou_sep)
    if not groups[0] or len(groups[0]) > 3 or any(len(g) != 3 or not g.isdigit() for g in groups[1:]):
        raise QtyParseError("bad_number", original)


# ── Feet and inches ──────────────────────────────────────────────────────

_FRAC = rf"(?:\d+\s*[-\s]\s*\d+/\d+|\d+/\d+|\d*\s*[{_VULGAR_RE}]|\d+(?:\.\d+)?)"
_FOOT_MARK = r"(?:'|′|’|ft\.?|feet|foot)"
_INCH_MARK = r"(?:\"|″|”|''|’’|in\.?|inch(?:es)?)"

# 125' 6 1/2"   125'-6 1/2"   125ft 6in   125'   6 1/2"   3/4"
_FTIN_RE = re.compile(
    rf"""^\s*(?P<neg>[-+])?\s*
        (?:(?P<ft>\d+(?:\.\d+)?)\s*{_FOOT_MARK}\s*(?:-\s*|\s+)?)?
        (?:(?P<in>{_FRAC})\s*(?P<inmark>{_INCH_MARK})?)?
        \s*$""",
    re.IGNORECASE | re.VERBOSE,
)


def _parse_inches(token: str) -> Fraction:
    token = token.strip()
    total = Fraction(0)
    # vulgar fractions, possibly glued to a whole part ("1½")
    for ch, fr in _VULGAR.items():
        if ch in token:
            whole = token.replace(ch, "").strip()
            if whole:
                total += Fraction(Decimal(whole))
            return total + fr
    m = re.fullmatch(r"(\d+)\s*[-\s]\s*(\d+)/(\d+)", token)
    if m:
        den = int(m.group(3))
        if den == 0:
            raise QtyParseError("bad_number", token)
        return Fraction(int(m.group(1))) + Fraction(int(m.group(2)), den)
    m = re.fullmatch(r"(\d+)/(\d+)", token)
    if m:
        den = int(m.group(2))
        if den == 0:
            raise QtyParseError("bad_number", token)
        return Fraction(int(m.group(1)), den)
    try:
        return Fraction(Decimal(token))
    except InvalidOperation as exc:
        raise QtyParseError("bad_number", token) from exc


def parse_feet_inches(text: str) -> tuple[Decimal, Decimal] | None:
    """Parse a feet-and-inches length. Returns ``(metres, total_inches)`` or ``None``.

    ``None`` means the text is not a feet-inches expression at all (so the
    caller can fall back to the plain number path); a malformed expression
    raises :class:`QtyParseError`.
    """
    raw = _clean(text)
    if (
        not raw
        or not any(m in raw for m in ("'", "′", "’", '"', "″", "”"))
        and not re.search(r"\d\s*(?:ft|feet|foot|in|inch|inches)\b", raw, re.IGNORECASE)
    ):
        return None
    m = _FTIN_RE.match(raw)
    if not m or (m.group("ft") is None and m.group("in") is None):
        return None
    feet_txt = m.group("ft")
    inch_txt = m.group("in")
    inch_mark = m.group("inmark")
    if feet_txt is None and inch_mark is None:
        return None  # bare "3/4" with no mark is not a length
    inches = Fraction(0)
    if feet_txt is not None:
        inches += Fraction(Decimal(feet_txt)) * 12
    if inch_txt is not None:
        part = _parse_inches(inch_txt)
        # "1'234.50 m" (Swiss thousands) must not be read as 1 ft 234.5 in:
        # inches after a feet mark and without an inch mark have to be < 12.
        if feet_txt is not None and inch_mark is None and part >= 12:
            return None
        inches += part
    total = (
        Decimal(inches.numerator) / Decimal(inches.denominator)
        if inches.denominator != 1
        else Decimal(inches.numerator)
    )
    if m.group("neg") == "-":
        total = -total
    metres = total * _IN
    if abs(metres) > MAX_ABS_VALUE:
        raise QtyParseError("out_of_range", text)
    return metres, total


# ── Public entry point ───────────────────────────────────────────────────

# number, then optional unit text
_NUM_UNIT_RE = re.compile(
    r"^\s*(?P<num>[-+(]?\s*(?:\d[\d.,' ]*|[.,]\d+)\)?-?)\s*(?P<unit>[^\d\s.,'\-+()].*?)?\s*$",
    re.UNICODE,
)
_UNIT_FIRST_RE = re.compile(
    r"^\s*(?P<unit>[A-Za-zА-Яа-я][A-Za-zА-Яа-я.\s²³/^*]*?)\s*[:=]?\s*(?P<num>[-+(]?\s*\d[\d.,' ]*\)?)\s*$"
)


def split_header_unit(header: str) -> str | None:
    """Pull a unit out of a column header: ``Area (m²)``, ``Length [ft]``, ``Qty, sq ft``."""
    for pat in (r"\(([^()]+)\)\s*$", r"\[([^\[\]]+)\]\s*$", r",\s*([^,]+)$", r"[-/]\s*([^-/]+)$"):
        m = re.search(pat, header.strip())
        if m and lookup_unit(m.group(1)) is not None:
            return m.group(1).strip()
    return None


def _inch_only(text: str) -> bool:
    """True when the cell names inches and no feet (``6"``, ``3/4"``, ``0.5 in``)."""
    text = re.sub(r"(?:''|\u2019\u2019)", '"', text)
    return not re.search(r"[\u2032'`\u2019]|\d\s*(?:ft|feet|foot)\b", text, re.IGNORECASE)


def parse_quantity(
    text: object,
    *,
    style: DecimalStyle = "dot",
    default_unit: str | None = None,
    unit_hint: str | None = None,
) -> ParsedQuantity:
    """Parse one cell into a canonical quantity.

    Resolution order for the unit: the unit written in the cell, then
    ``unit_hint`` (a unit column / header), then ``default_unit`` (the wizard's
    assumption, flagged via ``unit_assumed``). When none is available the result
    has ``dimension=None`` and the caller decides (typically from the
    measurement-type column).

    A numeric ``text`` (an XLSX cell) is accepted and read exactly through its
    shortest decimal repr, not via binary float noise.
    """
    if isinstance(text, bool):
        raise QtyParseError("bad_number", str(text))
    if isinstance(text, int | float | Decimal):
        number = Decimal(repr(text)) if isinstance(text, float) else Decimal(text)
        if not number.is_finite() or abs(number) > MAX_ABS_VALUE:
            raise QtyParseError("out_of_range", str(text))
        return _finish(number, str(text), None, unit_hint, default_unit)
    source = "" if text is None else str(text)
    raw = _clean(source)
    if not raw:
        raise QtyParseError("empty")

    ftin = parse_feet_inches(raw)
    if ftin is not None:
        metres, total_in = ftin
        inch_only = _inch_only(raw)
        return ParsedQuantity(
            value=metres,
            dimension="length",
            unit="m",
            source_text=source,
            source_value=total_in if inch_only else total_in / 12,
            source_unit="in" if inch_only else "ft",
        )

    m = _NUM_UNIT_RE.match(raw)
    if m:
        number = parse_number(m.group("num"), style)
        return _finish(number, source, m.group("unit"), unit_hint, default_unit)
    m = _UNIT_FIRST_RE.match(raw)
    if m:
        number = parse_number(m.group("num"), style)
        return _finish(number, source, m.group("unit"), unit_hint, default_unit)
    raise QtyParseError("bad_number", source)


def _finish(
    number: Decimal, source: str, cell_unit: str | None, unit_hint: str | None, default_unit: str | None
) -> ParsedQuantity:
    info: UnitInfo | None = None
    assumed = False
    if cell_unit and cell_unit.strip():
        info = lookup_unit(cell_unit)
        if info is None:
            raise QtyParseError("unit_unknown", cell_unit.strip())
    elif unit_hint:
        info = lookup_unit(unit_hint)
        if info is None:
            raise QtyParseError("unit_unknown", unit_hint)
    elif default_unit:
        info = lookup_unit(default_unit)
        assumed = info is not None
    if info is None:
        return ParsedQuantity(number, None, None, source, number, None)
    return ParsedQuantity(
        value=number * info.factor,
        dimension=info.dimension,
        unit=info.canonical,
        source_text=source,
        source_value=number,
        source_unit=info.label,
        unit_assumed=assumed,
    )


def fmt_decimal(value: Decimal, places: int = 6) -> str:
    """Plain (non-exponent) string of ``value`` rounded to ``places`` and trimmed."""
    q = Decimal(1).scaleb(-places)
    text = format(value.quantize(q), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"
