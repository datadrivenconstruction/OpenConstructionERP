"""Quantities written on the drawing ("DRIVEWAY 375 SF", "Rasen 120 m²").

Designers often print the quantity of an area, run or item next to it. This
module reads the positioned text layer of a PDF (PDFium, the same reader the
dense-sheet path uses, so a CAD sheet never goes through the table finder) and
returns every ``<number> <unit>`` note with the description beside it, its unit
normalised to the platform code and its box in displayed page space (rotation
applied, top-left origin, PDF points), the space takeoff measurements live in.

Nothing is stored here: the estimator confirms each note in the viewer.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path

from app.modules.takeoff.text_analyze import _to_float, normalize_unit

# Spelling on the sheet -> (platform unit code, kind, factor to m / m2 / m3 / pcs).
_SQ_FT = 0.3048**2
_CU_YD = (0.9144) ** 3
_UNITS: dict[str, tuple[str, str, float]] = {
    "ft2": ("ft2", "area", _SQ_FT),
    "yd2": ("yd2", "area", 0.83612736),
    "m2": ("m2", "area", 1.0),
    "ft": ("ft", "length", 0.3048),
    "m": ("m", "length", 1.0),
    "yd3": ("yd3", "volume", _CU_YD),
    "m3": ("m3", "volume", 1.0),
    "pcs": ("pcs", "count", 1.0),
}

# Bare "m" and "ft" are left out on purpose: they are dimension strings, not quantities.
_UNIT_PATTERN = (
    r"sq\.?\s?ft\.?|sq\.?\s?feet|sq\.?\s?f\.?|sq\.?\s?yds?\.?|sq\.?\s?m\.?|s\.\s?f\.?|s\.\s?y\.?|sf|sy|ft²|ft2"
    r"|sqft|sqf|sqm|qm|m²|m2"
    r"|lin\.?\s?ft\.?|lineal\s+feet|linear\s+feet|l\.\s?f\.?|lf|lfm|lm|rm"
    r"|cu\.?\s?yds?\.?|c\.\s?y\.?|cy|cu\.?\s?m\.?|cbm|m³|m3"
    r"|ea\.?|each|pcs|pc|nr|stk\.?|stck\.?"
)
_NUM = r"\d{1,3}(?:[,.]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
_QTY_RE = re.compile(rf"(?<![\w.,/'])({_NUM})\s?({_UNIT_PATTERN})(?![\w²³])", re.IGNORECASE)
# A unit alone on its own text run, for a number and unit split across runs or lines.
_UNIT_ONLY_RE = re.compile(rf"^({_UNIT_PATTERN})(?![\w²³])", re.IGNORECASE)
_NUM_ONLY_RE = re.compile(rf"^({_NUM})$")
# Spellings compacted (lowercase, no dots or spaces) -> unit code; normalize_unit covers the rest.
_COMPACT_ALIASES = {
    "sqft": "ft2",
    "sqf": "ft2",
    "sqfeet": "ft2",
    "sf": "ft2",
    "sqyd": "yd2",
    "sqyds": "yd2",
    "sy": "yd2",
    "sqm": "m2",
    "qm": "m2",
    "linft": "ft",
    "linealfeet": "ft",
    "linearfeet": "ft",
    "lf": "ft",
    "cuyd": "yd3",
    "cuyds": "yd3",
    "cy": "yd3",
    "cum": "m3",
    "cbm": "m3",
    "ea": "pcs",
    "each": "pcs",
    "pc": "pcs",
    "nr": "pcs",
    "stk": "pcs",
    "stck": "pcs",
}
_TRIM = " \t:;,-=–()[]*#"


@dataclass(frozen=True)
class QuantityNote:
    """One quantity note found on a page."""

    page: int
    description: str
    quantity: float
    unit: str
    kind: str
    si_value: float
    text: str
    bbox: tuple[float, float, float, float]
    confidence: float


@dataclass
class _Line:
    words: list[tuple[float, float, float, float, str]]

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return (
            min(w[0] for w in self.words),
            min(w[1] for w in self.words),
            max(w[2] for w in self.words),
            max(w[3] for w in self.words),
        )

    @property
    def text(self) -> str:
        return " ".join(w[4] for w in self.words)


def _platform_unit(raw: str) -> str | None:
    key = re.sub(r"\s+", " ", raw.strip().lower()).rstrip(".")
    code = _COMPACT_ALIASES.get(re.sub(r"[.\s]+", "", key)) or normalize_unit(re.sub(r"[.\s]+", " ", key).strip())
    return code if code in _UNITS else None


def to_display(
    box: tuple[float, float, float, float], rotation: int, width: float, height: float
) -> tuple[float, float, float, float]:
    """Unrotated top-left box -> displayed box; ``width``/``height`` are the unrotated page size."""
    x0, y0, x1, y1 = box
    if rotation == 90:
        pts = [(height - y0, x0), (height - y1, x1)]
    elif rotation == 180:
        pts = [(width - x0, height - y0), (width - x1, height - y1)]
    elif rotation == 270:
        pts = [(y0, width - x0), (y1, width - x1)]
    else:
        return box
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def group_lines(words: list[tuple[float, float, float, float, str]]) -> list[_Line]:
    """Join displayed word boxes into text lines (same baseline band, small gaps)."""
    lines: list[_Line] = []
    for w in sorted(words, key=lambda w: (w[0], w[1])):
        h = max(w[3] - w[1], 1.0)
        cy = (w[1] + w[3]) / 2
        target = None
        for line in reversed(lines[-400:]):
            lx0, ly0, lx1, ly1 = line.bbox
            if abs((ly0 + ly1) / 2 - cy) <= 0.5 * h and -h <= w[0] - lx1 <= 1.5 * h:
                target = line
                break
        if target is None:
            lines.append(_Line([w]))
        else:
            target.words.append(w)
    return lines


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(_TRIM)


def _has_letters(text: str) -> bool:
    return sum(ch.isalpha() for ch in text) >= 3


def _label_near(lines: list[_Line], line: _Line, *, below: bool = False, depth: int = 3) -> str:
    """The label stacked just above (or below) ``line``: up to ``depth`` overlapping text lines."""
    parts: list[str] = []
    cur = line
    for _ in range(depth):
        found = _nearest_line(lines, cur, below=below)
        if found is None:
            break
        cur, text = found
        parts.append(text)
    return " ".join(parts if below else reversed(parts))


def _nearest_line(lines: list[_Line], line: _Line, *, below: bool) -> tuple[_Line, str] | None:
    """The nearest text line just above (or below) ``line`` that overlaps it horizontally."""
    x0, y0, x1, y1 = line.bbox
    h = max(y1 - y0, 1.0)
    best: tuple[float, _Line, str] | None = None
    for other in lines:
        if other is line:
            continue
        ox0, oy0, ox1, oy1 = other.bbox
        gap = oy0 - y1 if below else y0 - oy1
        if not (-0.2 * h <= gap <= 1.5 * h) or ox1 < x0 or ox0 > x1:
            continue
        text = _clean(other.text)
        if _has_letters(text) and not _QTY_RE.search(text) and (best is None or gap < best[0]):
            best = (gap, other, text)
    return (best[1], best[2]) if best else None


def _join_split_quantities(lines: list[_Line]) -> list[_Line]:
    """Join a number-only line with the unit that starts the line just below it ("375" / "SQF")."""
    out: list[_Line] = []
    used: set[int] = set()
    for line in lines:
        if id(line) in used:
            continue
        if _NUM_ONLY_RE.match(line.text.strip()):
            x0, y0, x1, y1 = line.bbox
            h = max(y1 - y0, 1.0)
            for other in lines:
                if other is line or id(other) in used:
                    continue
                ox0, oy0, ox1, _ = other.bbox
                if 0 <= oy0 - y1 <= 1.0 * h and ox0 <= x1 and ox1 >= x0 and _UNIT_ONLY_RE.match(other.text.strip()):
                    used.add(id(other))
                    line = _Line([*line.words, *other.words])
                    break
        out.append(line)
    return out


def notes_from_words(page_no: int, words: list[tuple[float, float, float, float, str]]) -> list[QuantityNote]:
    """Quantity notes of one page from its displayed word boxes."""
    lines = _join_split_quantities(group_lines(words))
    out: list[QuantityNote] = []
    for line in lines:
        text = line.text
        for m in _QTY_RE.finditer(text):
            unit = _platform_unit(m.group(2))
            value = _to_float(m.group(1))
            if unit is None or value is None or value <= 0:
                continue
            code, kind, factor = _UNITS[unit]
            desc = _clean(_QTY_RE.sub(" ", text))
            confidence = 0.9
            if not _has_letters(desc):
                desc = _label_near(lines, line) or _label_near(lines, line, below=True)
                confidence = 0.75 if desc else 0.5
            if kind == "count" and not desc:
                confidence = 0.4
            out.append(
                QuantityNote(
                    page=page_no,
                    description=desc[:200],
                    quantity=value,
                    unit=code,
                    kind=kind,
                    si_value=value * factor,
                    text=m.group(0),
                    bbox=tuple(round(v, 2) for v in _match_bbox(line, m.start(), m.end())),  # type: ignore[arg-type]
                    confidence=confidence,
                )
            )
    return out


def _match_bbox(line: _Line, start: int, end: int) -> tuple[float, float, float, float]:
    """Union of the word boxes that the character span ``start:end`` of ``line.text`` touches."""
    pos = 0
    hit: list[tuple[float, float, float, float, str]] = []
    for w in line.words:
        w_end = pos + len(w[4])
        if w_end > start and pos < end:
            hit.append(w)
        pos = w_end + 1
    hit = hit or line.words
    return (min(w[0] for w in hit), min(w[1] for w in hit), max(w[2] for w in hit), max(w[3] for w in hit))


def extract_quantity_notes(source: str | Path | bytes, max_pages: int | None = None) -> list[dict]:
    """Every quantity note of a PDF, page by page, as plain dicts.

    Returns:
        One dict per page that has notes: ``{"page", "width", "height", "notes": [...]}``.
    """
    from app.core import pdf_reader

    data = Path(source).read_bytes() if isinstance(source, str | Path) else source
    pages: list[dict] = []
    with pdf_reader.open_pdf(data) as doc:
        limit = doc.page_count if not max_pages or max_pages <= 0 else min(max_pages, doc.page_count)
        for i in range(limit):
            page = doc[i]
            try:
                raw_w = page.cropbox[2] - page.cropbox[0]
                raw_h = page.cropbox[3] - page.cropbox[1]
                words = [(*to_display(w[:4], page.rotation, raw_w, raw_h), w[4]) for w in page.words()]
                notes = notes_from_words(i + 1, words)  # type: ignore[arg-type]
                if notes:
                    pages.append(
                        {
                            "page": i + 1,
                            "width": page.width,
                            "height": page.height,
                            "notes": [asdict(n) for n in notes],
                        }
                    )
            finally:
                page.close()
    return pages
