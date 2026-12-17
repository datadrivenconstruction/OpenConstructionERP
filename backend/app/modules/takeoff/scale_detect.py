# DDC-CWICR-OE: DataDrivenConstruction - OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Tier-1 drawing-scale detection from an already-extracted PDF text layer.

This is the deterministic, AI-free complement to the vision plan-reader's
scale proposal (``plan_read.scale_ratio_from_plan_scale``). Where the vision
path *looks at the pixels*, this path simply *reads the text the architect
already typed on the sheet* - the explicit scale note (``SCALE 1:100``,
``1/4" = 1'-0"``) that almost every drawing carries in its title block.

Nothing here calls a network, an AI provider, a database, or a PDF reader. It is a
pure string -> candidate function so it unit-tests with no dependency at all
(mirrors :mod:`recognize` and :mod:`plan_read`). The service layer feeds it the
per-page ``text`` already stored in ``TakeoffDocument.page_data`` and turns the
top candidate into a one-click calibration the user confirms (CLAUDE.md rule 7:
augmented, human-confirmed - we never auto-apply a detected scale).

Coordinate / unit contract (matches the frontend ``scale-helpers``):
a paper scale ``1:N`` means one paper unit represents ``N`` real-world units.
The frontend renders the PDF at 72 points-per-inch, so the canonical
pixels-per-metre is ``72 / (0.0254 * N)`` - but this module only ever returns
the integer ratio ``N`` and a human-readable label; the px/m derivation stays
in the frontend's single-sourced ``presetScale`` so there is one definition.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Inches per foot - the metric/imperial bridge for the imperial notations.
_INCHES_PER_FOOT = 12

# Plausible architectural / engineering ratio band. A ratio outside this band
# is almost never a real drawing scale: ``1:1`` is a rare detail callout we
# still allow, while ``1:100000`` is map/page-coordinate noise and ``1:0`` is
# malformed. The upper bound (10000) comfortably covers civil site plans
# (1:2500, 1:5000) without admitting the six-figure values that show up in
# geographic coordinate strings or part numbers.
_MIN_RATIO = 1
_MAX_RATIO = 10_000

# How close (in characters) the literal word "scale" must sit before a ratio
# token for the candidate to earn the keyword-proximity confidence boost. A
# small window keeps "...at a scale suitable for ... 1:100 year flood" from
# falsely binding the boost to an unrelated ratio far down the line.
_SCALE_KEYWORD_WINDOW = 24

# Confidence tiers. A ratio adjacent to the word "scale" is the strongest
# signal; a bare ``1:100`` somewhere on the sheet is good but weaker; an
# imperial equation (``1/4" = 1'-0"``) is itself an explicit scale statement so
# it ranks with the keyword tier even without the word "scale".
_CONF_SCALE_KEYWORD = 0.95
_CONF_IMPERIAL = 0.9
_CONF_BARE_RATIO = 0.7

# Words that, appearing immediately before a ``1:N`` token, mark it as a
# drawing scale even without the literal "scale" (covers common title-block and
# localized abbreviations seen in multi-country sheets).
_SCALE_WORDS: tuple[str, ...] = (
    "scale",
    "scaled",
    "sc",
    "scl",
    "ech",  # echelle (FR)
    "echelle",
    "échelle",  # echelle (FR, accented)
    "escala",  # ES / PT
    "massstab",  # DE
    "maßstab",  # massstab (DE, sharp-s)
    "mst",
    "masstab",
    "schaal",  # NL
    "skala",  # PL / SE
    "масштаб",  # masshtab (RU)
)

# Pre-compiled patterns ------------------------------------------------------

# Ratio token: "1:100", "1 : 50", "1:1 000" (some locales space-group the
# right-hand side). We capture the left and right numbers separately and reject
# anything but a unit antecedent (left side must be 1..few - a "16:9" aspect
# ratio or a "2:34" timestamp is filtered downstream by the antecedent check).
_RATIO_RE = re.compile(r"(?<![\d.])(\d{1,3})\s*[:\uff1a]\s*(\d{1,3}(?:[ \u00a0]\d{3})*|\d{1,6})(?![\d.])")

# Imperial fraction or whole inch on the LEFT of an equals sign:
#   1/4" = 1'-0"      3/8" = 1'-0"      1/2 in = 1 ft       1" = 20'
# Left side: a whole and/or fraction measure captured as one ``lmeas`` token
# ("1", "1/4", "1 1/2") then parsed in Python so a missing space before the
# inch mark ("1\"") is handled the same as a spaced one. The inch mark
# (``"`` / ``in``) is mandatory so a bare "1 = 20" never matches.
# Right side: feet (with ' or ft) and optional residual inches.
_IMPERIAL_RE = re.compile(
    r"""
    (?<![\d.])
    (?P<lmeas>\d+(?:\s+\d+)?(?:\s*/\s*\d+)?)   # 1 | 1/4 | 1 1/2
    \s*(?P<lunit>"|''|\u2033|\u201d|in\b\.?|inch\b\.?|inches\b\.?)  # inch mark on the left
    # Title blocks set in symbol fonts often map "=" to "!" or U+FFFD in the
    # text layer; those count only when a foot mark follows.
    \s*(?:=|[!\ufffd](?=\s*\d+(?:\.\d+)?\s*(?:'|\u2019|\u2018|\u2032)))\s*
    (?:(?P<rf>\d+(?:\.\d+)?)\s*(?:'|\u2019|\u2018|ft\b|foot\b|feet\b|\u2032))?   # feet (\u2019: the glyph a PDF text layer gives a typed apostrophe)
    # Separator before residual inches may be a hyphen or a unicode en-dash
    # (some sheets render 1'-6" with an en-dash); both are matched via escape
    # so the source file carries no literal long-dash character.
    (?:\s*[-\u2013]?\s*(?P<ri>\d+(?:\.\d+)?)\s*(?:"|''|\u2033|\u201d)?)?  # residual inches
    """,
    re.IGNORECASE | re.VERBOSE,
)


def _parse_left_inches(lmeas: str) -> tuple[int, int | None, int | None]:
    """Parse a left-hand inch measure into ``(whole, frac_num, frac_den)``.

    Accepts ``"1"`` -> (1, None, None), ``"1/4"`` -> (0, 1, 4), and the mixed
    ``"1 1/2"`` -> (1, 1, 2). Returns ``(0, None, None)`` for an unparseable
    string so the caller skips it.
    """
    text = lmeas.strip()
    whole = 0
    num: int | None = None
    den: int | None = None
    frac_part = ""
    if "/" in text:
        head, _, frac_part = text.rpartition("/")
        # head is "1 1" (whole + frac-numerator) or just the numerator "1".
        head_tokens = head.split()
        if len(head_tokens) == 2 and head_tokens[0].isdigit() and head_tokens[1].isdigit():
            whole = int(head_tokens[0])
            num = int(head_tokens[1])
        elif len(head_tokens) == 1 and head_tokens[0].isdigit():
            num = int(head_tokens[0])
        if frac_part.strip().isdigit():
            den = int(frac_part.strip())
        else:
            den = None
    elif text.isdigit():
        whole = int(text)
    return whole, num, den


@dataclass
class ScaleCandidate:
    """One detected drawing-scale candidate with its supporting evidence.

    ``ratio`` is the integer ``N`` of a ``1:N`` paper scale (one paper unit =
    ``N`` real-world units). ``label`` is the human-readable form for the UI
    ("1:100"). ``evidence`` is the exact matched substring from the sheet and
    ``page`` the 1-based page it was found on. ``confidence`` orders candidates
    so the caller can offer the strongest one first.
    """

    ratio: int
    label: str
    confidence: float
    page: int
    evidence: str
    source: str  # "ratio" | "imperial" | "metric"
    # The raw notation kind kept for deduplication / debugging; not surfaced.
    detail: dict[str, object] = field(default_factory=dict)


# Words that make a nearby "1:N" a gradient / probability, never a drawing scale.
_NOT_SCALE_WORDS: tuple[str, ...] = (
    "slope",
    "fall",
    "falls",
    "gradient",
    "pitch",
    "grade",
    "ramp",
    "incline",
    "gefalle",
    "gef\u00e4lle",
    "neigung",
    "pente",
    "pendiente",
    "pendenza",
    "\u0443\u043a\u043b\u043e\u043d",
)
_NOT_SCALE_AFTER_RE = re.compile(
    r"^\s*(?:year|yr|yrs|jahr|ans|a\u00f1os|\u043b\u0435\u0442|slope|fall|gradient)", re.IGNORECASE
)

# "1/100" and "1=100" are only trusted right after a scale word.
_SLASH_RE = re.compile(r"(?<![\d./])1\s*/\s*(\d{2,5})(?![\d/.])")
_EQUALS_RE = re.compile(r"(?<![\d.])1\s*=\s*(\d{1,5})(?![\d.'\"\u2032\u2033]|\s*(?:mm|cm|m|km|in|ft)\b)", re.IGNORECASE)

# Metric equation: "1 cm = 5 m", "1mm = 1m", "2 cm = 1 m".
_UNIT_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "km": 1_000_000.0}
_METRIC_EQ_RE = re.compile(
    r"(?<![\d.,])(?P<p>\d+(?:[.,]\d+)?)\s*(?P<pu>mm|cm|m)\s*=\s*(?P<r>\d+(?:[.,]\d+)?)\s*(?P<ru>mm|cm|m|km)\b",
    re.IGNORECASE,
)

# Paper size a scale was printed for: "1:100 @ A1", "1:50 (A3)", "1:100 bei A1".
_PAPER_MM = {
    "A0": (841.0, 1189.0),
    "A1": (594.0, 841.0),
    "A2": (420.0, 594.0),
    "A3": (297.0, 420.0),
    "A4": (210.0, 297.0),
    "ARCH A": (229.0, 305.0),
    "ARCH B": (305.0, 457.0),
    "ARCH C": (457.0, 610.0),
    "ARCH D": (610.0, 914.0),
    "ARCH E": (914.0, 1219.0),
    "ANSI A": (216.0, 279.0),
    "ANSI B": (279.0, 432.0),
    "ANSI C": (432.0, 559.0),
    "ANSI D": (559.0, 864.0),
    "ANSI E": (864.0, 1118.0),
}
_PAPER_AFTER_RE = re.compile(
    r"^\s*[(\[@]\s*(?:at\s+|bei\s+|en\s+|paper\s+)?(?P<p>A[0-4]|(?:ARCH|ANSI)\s?[A-E])\b", re.IGNORECASE
)
_PAPER_AFTER_AT_RE = re.compile(r"^\s*(?:at|bei)\s+(?P<p>A[0-4]|(?:ARCH|ANSI)\s?[A-E])\b", re.IGNORECASE)

# "No scale" statements. The sheet is then explicitly not scalable.
_NTS_RE = re.compile(
    r"(?<![A-Za-z])(?:n\.?\s?t\.?\s?s\.?|not\s+to\s+scale|no\s+scale|nicht\s+ma(?:ss|\u00df)st\u00e4blich|"
    r"nicht\s+ma(?:ss|\u00df)stabsgetreu|sin\s+escala|sans\s+\u00e9chelle|hors\s+\u00e9chelle|"
    r"senza\s+scala|geen\s+schaal|bez\s+skali|\u0431\u0435\u0437\s+\u043c\u0430\u0441\u0448\u0442\u0430\u0431\u0430|"
    r"\u043c\u0430\u0441\u0448\u0442\u0430\u0431\u0430\s+\u043d\u0435\s+\u0441\u043e\u0431\u043b\u044e\u0434\u0430\u0435\u0442\u0441\u044f)(?![A-Za-z])",
    re.IGNORECASE,
)
_VARIES_RE = re.compile(
    r"(?<![A-Za-z])(?:as\s+shown|scales?\s+as\s+noted|various\s+scales|varies|verschiedene\s+ma(?:ss|\u00df)st\u00e4be)(?![A-Za-z])",
    re.IGNORECASE,
)


def detect_nts(text: str) -> str | None:
    """Return the matched "not to scale" phrase, or ``None``."""
    if not text:
        return None
    m = _NTS_RE.search(text)
    return m.group(0).strip() if m else None


def detect_varies(text: str) -> str | None:
    """Return the matched "scales as noted / as shown" phrase, or ``None``."""
    if not text:
        return None
    m = _VARIES_RE.search(text)
    return m.group(0).strip() if m else None


def _paper_after(text: str, end: int) -> str | None:
    tail = text[end : end + 24]
    m = _PAPER_AFTER_RE.match(tail) or _PAPER_AFTER_AT_RE.match(tail)
    if not m:
        return None
    return (
        re.sub(r"\s+", " ", m.group("p").upper())
        .replace("ARCH", "ARCH ")
        .replace("ANSI", "ANSI ")
        .replace("  ", " ")
        .strip()
    )


def _keyword_before(text: str, start: int) -> bool:
    if _word_before(text, start) in _SCALE_WORDS:
        return True
    window = text[max(0, start - _SCALE_KEYWORD_WINDOW) : start].lower()
    return any(
        w in window
        for w in (
            "scale",
            "\u00e9chelle",
            "echelle",
            "massstab",
            "ma\u00dfstab",
            "escala",
            "schaal",
            "skala",
            "\u043c\u0430\u0441\u0448\u0442\u0430\u0431",
        )
    )


def _is_gradient(text: str, start: int, end: int) -> bool:
    if _word_before(text, start) in _NOT_SCALE_WORDS:
        return True
    window = text[max(0, start - _SCALE_KEYWORD_WINDOW) : start].lower()
    if any(w in window.split() or w in window for w in ("slope", "gradient", "gef\u00e4lle", "pendiente")):
        return True
    return bool(_NOT_SCALE_AFTER_RE.match(text[end : end + 12]))


def paper_dims_mm(paper: str) -> tuple[float, float] | None:
    return _PAPER_MM.get(paper.upper())


def effective_ratio(
    ratio: int, paper: str | None, page_w_pt: float | None, page_h_pt: float | None
) -> tuple[int, bool]:
    """Ratio that is true for the page as stored when the note names a paper size.

    A ``1:100 @ A1`` note on an A3 export is really ``1:200``. Returns
    ``(ratio, rescaled)``. Unknown paper or page size leaves the ratio unchanged.
    """
    if not paper or not page_w_pt or not page_h_pt:
        return ratio, False
    dims = paper_dims_mm(paper)
    if dims is None:
        return ratio, False
    page_long_mm = max(page_w_pt, page_h_pt) * 25.4 / 72.0
    paper_long_mm = max(dims)
    if abs(page_long_mm - paper_long_mm) / paper_long_mm <= 0.04:
        return ratio, False
    return round(ratio * paper_long_mm / page_long_mm), True


def _normalize_group(num_text: str) -> int | None:
    """Parse a possibly space-grouped integer ("1 000" -> 1000)."""
    cleaned = num_text.replace("\u00a0", "").replace(" ", "")
    if not cleaned.isdigit():
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


def _word_before(text: str, start: int) -> str:
    """Return the lowercased alphabetic word ending just before ``start``.

    Skips intervening spaces, colons and punctuation so "Scale: 1:100" still
    resolves the antecedent to "scale". Returns "" when no word precedes.
    """
    i = start
    # Skip separators between the word and the token.
    while i > 0 and text[i - 1] in " \t:\uff1a=.-\u00a0":
        i -= 1
    end = i
    while i > 0 and (text[i - 1].isalpha() or text[i - 1] in "éèëà"):
        i -= 1
    return text[i:end].lower()


def _ratio_is_plausible(ratio: int) -> bool:
    """True when ``ratio`` falls in the architectural/engineering band."""
    return _MIN_RATIO <= ratio <= _MAX_RATIO


def _scan_ratios(text: str, page: int) -> list[ScaleCandidate]:
    """Find ``1:N`` / ``1/N`` / ``1=N`` ratio scales and metric equations in one page's text."""
    out: list[ScaleCandidate] = []
    for m in _RATIO_RE.finditer(text):
        left = _normalize_group(m.group(1))
        right = _normalize_group(m.group(2))
        if left is None or right is None:
            continue
        # A drawing ratio's antecedent is unity (1:N). "16:9", "2:34" (a time),
        # "3:1" mix ratios are not page scales.
        if left != 1 or not _ratio_is_plausible(right):
            continue
        if _is_gradient(text, m.start(), m.end()):
            continue
        near_keyword = _keyword_before(text, m.start())
        out.append(_ratio_candidate(right, page, m.group(0).strip(), near_keyword, text, m.end(), "ratio"))
    for rx, kind in ((_SLASH_RE, "ratio"), (_EQUALS_RE, "ratio")):
        for m in rx.finditer(text):
            right = _normalize_group(m.group(1))
            if right is None or not _ratio_is_plausible(right) or right < 2:
                continue
            # Ambiguous without the word "scale" (dates, fractions, quantities).
            if not _keyword_before(text, m.start()) or _is_gradient(text, m.start(), m.end()):
                continue
            out.append(_ratio_candidate(right, page, m.group(0).strip(), True, text, m.end(), kind))
    for m in _METRIC_EQ_RE.finditer(text):
        try:
            paper = float(m.group("p").replace(",", ".")) * _UNIT_MM[m.group("pu").lower()]
            real = float(m.group("r").replace(",", ".")) * _UNIT_MM[m.group("ru").lower()]
        except (ValueError, KeyError):
            continue
        if paper <= 0 or real <= 0:
            continue
        ratio = round(real / paper)
        if not _ratio_is_plausible(ratio) or ratio < 2:
            continue
        cand = _ratio_candidate(ratio, page, m.group(0).strip(), True, text, m.end(), "metric")
        cand.confidence = _CONF_IMPERIAL
        out.append(cand)
    return out


def _ratio_candidate(
    ratio: int, page: int, evidence: str, near_keyword: bool, text: str, end: int, source: str
) -> ScaleCandidate:
    detail: dict[str, object] = {"near_keyword": near_keyword}
    paper = _paper_after(text, end)
    if paper:
        detail["paper"] = paper
    return ScaleCandidate(
        ratio=ratio,
        label=f"1:{ratio}",
        confidence=_CONF_SCALE_KEYWORD if near_keyword else _CONF_BARE_RATIO,
        page=page,
        evidence=evidence,
        source=source,
        detail=detail,
    )


def _imperial_ratio(
    left_whole: int,
    frac_num: int | None,
    frac_den: int | None,
    feet: float,
    inches: float,
) -> float | None:
    """Compute the integer-style ratio N for an imperial scale equation.

    paper_inches = left_whole + frac_num/frac_den   (e.g. 1/4 -> 0.25)
    real_inches  = feet * 12 + inches
    ratio        = real_inches / paper_inches
    Returns ``None`` when the equation is degenerate (zero paper or real span).
    """
    paper_inches = float(left_whole)
    if frac_num is not None and frac_den:
        paper_inches += frac_num / frac_den
    real_inches = feet * _INCHES_PER_FOOT + inches
    if paper_inches <= 0 or real_inches <= 0:
        return None
    return real_inches / paper_inches


def tidy_evidence(raw: str) -> str:
    """Display form of a printed note: symbol-font "=" ("!" or U+FFFD) and split feet marks repaired."""
    out = re.sub(r"\s*[!\ufffd]\s*", " = ", raw.strip())
    out = re.sub(r"(['\u2032])\s*-\s*", r"\1-", out)
    return re.sub(r"\s{2,}", " ", out)


def _scan_imperial(text: str, page: int) -> list[ScaleCandidate]:
    """Find imperial scale equations (``1/4" = 1'-0"``, ``1" = 20'``)."""
    out: list[ScaleCandidate] = []
    for m in _IMPERIAL_RE.finditer(text):
        # The right side must carry at least feet OR inches - a match with
        # neither rf nor ri is just ``X" = `` noise, so skip it.
        rf = m.group("rf")
        ri = m.group("ri")
        if rf is None and ri is None:
            continue
        lw, ln, ld = _parse_left_inches(m.group("lmeas"))
        # A left side that parsed to nothing numeric (or a fraction missing its
        # denominator) is not a real measure; require at least one component.
        if lw == 0 and ln is None:
            continue
        if ln is not None and ld is None:
            continue  # "1/" with no denominator
        feet = float(rf) if rf else 0.0
        inches = float(ri) if ri else 0.0

        ratio_f = _imperial_ratio(lw, ln, ld, feet, inches)
        if ratio_f is None:
            continue
        ratio = round(ratio_f)
        if not _ratio_is_plausible(ratio):
            continue

        # Build a faithful label of what was on the sheet for the badge.
        if ln is not None and ld:
            left_label = f"{lw} {ln}/{ld}" if lw else f"{ln}/{ld}"
        else:
            left_label = str(lw)
        right_label = ""
        if rf:
            right_label += f"{_trim(rf)}'"
        if ri:
            right_label += f'-{_trim(ri)}"' if rf else f'{_trim(ri)}"'
        out.append(
            ScaleCandidate(
                ratio=ratio,
                label=f"1:{ratio}",
                confidence=_CONF_IMPERIAL,
                page=page,
                evidence=tidy_evidence(m.group(0)),
                source="imperial",
                detail={
                    "imperial": f'{left_label}" = {right_label}',
                    **({"paper": pp} if (pp := _paper_after(text, m.end())) else {}),
                },
            )
        )
    return out


def _trim(num_text: str) -> str:
    """Render "1.0" as "1" but keep "1.5" as "1.5" for labels."""
    try:
        f = float(num_text)
    except ValueError:
        return num_text
    if f.is_integer():
        return str(int(f))
    return f"{f:g}"


def detect_scales_in_text(text: str, page: int = 1) -> list[ScaleCandidate]:
    """Detect every drawing-scale candidate in one page's extracted text.

    Returns the candidates found on ``page`` (deduplicated by ratio+source),
    unsorted. The caller (:func:`rank_candidates`) merges and ranks across all
    pages. An empty / None text yields ``[]`` cleanly.
    """
    if not text:
        return []
    candidates = _scan_ratios(text, page) + _scan_imperial(text, page)
    if not candidates and _SHIFTED_RE.search(text):
        repaired = text.translate(_UNSHIFT)
        candidates = _scan_ratios(repaired, page) + _scan_imperial(repaired, page)
    return _dedupe(candidates)


# Some CAD title-block fonts are subset with a code shift of 0x1C, so the text
# layer carries control characters for glyphs (U+000B for the foot mark, U+0018 for "4").
_SHIFTED_RE = re.compile(r"[\x01-\x08\x0b\x0c\x0e-\x1f]")
_UNSHIFT = {c: c + 0x1C for c in (*range(0x01, 0x09), 0x0B, 0x0C, *range(0x0E, 0x20))}


def _dedupe(candidates: list[ScaleCandidate]) -> list[ScaleCandidate]:
    """Collapse duplicates by (ratio, source), keeping the highest confidence.

    A title block often repeats the scale; without this a sheet reading
    "SCALE 1:100" twice would offer the same ratio twice. We keep the most
    confident instance (so a keyword-adjacent hit wins over a bare repeat).
    """
    best: dict[tuple[int, str, str], ScaleCandidate] = {}
    for c in candidates:
        key = (c.ratio, c.source, str(c.detail.get("paper", "")))
        existing = best.get(key)
        if existing is None or c.confidence > existing.confidence:
            best[key] = c
    return list(best.values())


def rank_candidates(candidates: list[ScaleCandidate]) -> list[ScaleCandidate]:
    """Order candidates best-first for the UI.

    Sort key (descending priority):
      1. confidence (keyword-adjacent and imperial equations rank highest),
      2. earliest page (the title-block scale is usually on the first sheet),
      3. ratio (stable tiebreak so the result is deterministic).
    Across pages, the same ratio+source is collapsed once more so a scale that
    repeats on every sheet is offered a single time.
    """
    deduped = _dedupe(candidates)
    deduped.sort(key=lambda c: (-c.confidence, c.page, c.ratio))
    return deduped


def detect_best_scale(
    pages: list[dict[str, object]],
) -> tuple[ScaleCandidate | None, list[ScaleCandidate]]:
    """Scan a document's per-page text for scales; return ``(best, all)``.

    ``pages`` is the ``TakeoffDocument.page_data`` shape:
    ``[{"page": 1, "text": "...", ...}, ...]``. Pages without a ``text`` key (or
    with empty text - e.g. scanned sheets that need OCR) contribute nothing. The
    return is the single best candidate (or ``None`` when the drawing carries no
    explicit scale note) plus the full ranked list for the "other matches" UI.
    """
    found: list[ScaleCandidate] = []
    for idx, page in enumerate(pages or []):
        if not isinstance(page, dict):
            continue
        text = page.get("text")
        page_no = page.get("page", idx + 1)
        try:
            page_int = int(page_no)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            page_int = idx + 1
        if isinstance(text, str) and text:
            found.extend(detect_scales_in_text(text, page_int))
    ranked = rank_candidates(found)
    best = ranked[0] if ranked else None
    return best, ranked


# ── Independent signals and the apply / ask / keep decision ─────────────────
#
# A drawing scale can be read from several independent places: the printed note,
# the title block, the dimension strings measured against the geometry, and a
# graphic scale bar. The first two are text-only (this module); the dimension and
# bar signals are measured in the browser against vector geometry and posted
# back as ``ScaleSignal`` objects, so one function decides for both. Policy
# (confirm-before-apply rule): the result is only ever a suggestion the human confirms.

SIGNAL_KINDS = ("printed_note", "title_block", "dimension", "scale_bar", "ai_vision")

# Preferred metric ratios; a measured ratio within ``_SNAP_TOL`` of one is snapped.
STANDARD_RATIOS: tuple[int, ...] = (
    1,
    2,
    5,
    10,
    20,
    25,
    50,
    75,
    100,
    125,
    150,
    200,
    250,
    300,
    400,
    500,
    750,
    1000,
    1250,
    1500,
    2000,
    2500,
    5000,
    10000,
    # imperial architectural / engineering equivalents
    12,
    16,
    24,
    32,
    48,
    64,
    96,
    128,
    192,
    240,
    360,
    480,
    600,
    720,
    960,
)
_SNAP_TOL = 0.04
# Two ratios agree when within this relative distance.
AGREE_TOL = 0.04


@dataclass
class ScaleSignal:
    """One independent reading of the sheet scale."""

    kind: str  # one of SIGNAL_KINDS
    ratio: float
    confidence: float
    page: int = 1
    evidence: str = ""
    # Optional viewport / region id when the signal belongs to one view of the sheet.
    region: str | None = None


@dataclass
class ScaleChoice:
    ratio: int
    label: str
    confidence: float
    kinds: list[str]
    evidence: list[str]
    regions: list[str]
    pages: list[int]


@dataclass
class ScaleDecision:
    """``apply`` = prefill and one-click confirm; ``ask`` = user picks / measures; ``keep`` = leave as is."""

    decision: str
    reason: str
    ratio: int | None
    label: str | None
    confidence: float
    agreeing: list[str]
    choices: list[ScaleChoice] = field(default_factory=list)
    nts: bool = False
    conflicts_with_human: bool = False


def snap_ratio(ratio: float) -> int:
    """Snap a measured ratio to the nearest preferred scale when close, else round."""
    if ratio <= 0:
        return 0
    best = min(STANDARD_RATIOS, key=lambda r: abs(r - ratio) / r)
    if abs(best - ratio) / best <= _SNAP_TOL:
        return best
    return round(ratio)


def ratios_agree(a: float, b: float, tol: float = AGREE_TOL) -> bool:
    if a <= 0 or b <= 0:
        return False
    return abs(a - b) / max(a, b) <= tol


def signals_from_candidates(candidates: list[ScaleCandidate]) -> list[ScaleSignal]:
    """Text candidates -> signals. A ``title_block`` hint marks notes found by keyword."""
    out: list[ScaleSignal] = []
    for c in candidates:
        kind = str(c.detail.get("signal_kind") or "printed_note")
        out.append(
            ScaleSignal(kind=kind, ratio=float(c.ratio), confidence=c.confidence, page=c.page, evidence=c.evidence)
        )
    return out


def decide_scale(
    signals: list[ScaleSignal],
    *,
    nts: bool = False,
    human_ratio: float | None = None,
) -> ScaleDecision:
    """Combine independent signals into apply / ask / keep.

    * ``keep``  - a human calibration exists and no strong evidence contradicts
      it, or there is nothing to suggest.
    * ``apply`` - one scale is supported well enough to prefill (still needs the
      human click). ``agreeing`` lists the independent kinds that support it.
    * ``ask``   - several views, a conflict, "not to scale", or weak evidence:
      the UI shows ``choices`` and the user picks or measures.
    """
    valid = [s for s in signals if s.ratio > 0 and s.kind in SIGNAL_KINDS and 0 <= s.confidence <= 1]
    # Cluster by agreeing ratio, strongest signal first so the cluster key is stable.
    clusters: list[list[ScaleSignal]] = []
    for sig in sorted(valid, key=lambda x: -x.confidence):
        for cl in clusters:
            if ratios_agree(cl[0].ratio, sig.ratio):
                cl.append(sig)
                break
        else:
            clusters.append([sig])

    def kinds_of(cl: list[ScaleSignal]) -> list[str]:
        return sorted({x.kind for x in cl}, key=SIGNAL_KINDS.index)

    def score(cl: list[ScaleSignal]) -> tuple[int, bool, float]:
        # A scale printed on the sheet outranks a vision reading of equal support.
        return len(kinds_of(cl)), _is_printed(cl), max(x.confidence for x in cl)

    clusters.sort(key=score, reverse=True)
    choices = [
        ScaleChoice(
            ratio=snap_ratio(cl[0].ratio),
            label=f"1:{snap_ratio(cl[0].ratio)}",
            confidence=_combined_confidence(cl),
            kinds=kinds_of(cl),
            evidence=[x.evidence for x in cl if x.evidence][:4],
            regions=sorted({x.region for x in cl if x.region}),
            pages=sorted({x.page for x in cl}),
        )
        for cl in clusters
    ]

    if human_ratio:
        match = next((c for c in choices if ratios_agree(c.ratio, human_ratio)), None)
        strong_other = [c for c in choices if c is not match and (len(c.kinds) >= 2 or c.confidence >= 0.9)]
        if match is not None or not strong_other:
            return ScaleDecision(
                "keep",
                "matches_manual" if match else "manual_no_evidence",
                snap_ratio(human_ratio),
                f"1:{snap_ratio(human_ratio)}",
                match.confidence if match else 1.0,
                match.kinds if match else [],
                choices,
                nts,
            )
        return ScaleDecision(
            "ask", "conflict_with_manual", None, None, 0.0, [], choices, nts, conflicts_with_human=True
        )

    if not choices:
        if nts:
            return ScaleDecision("ask", "not_to_scale", None, None, 0.0, [], [], True)
        return ScaleDecision("keep", "no_signals", None, None, 0.0, [], [], False)

    top = choices[0]
    others = choices[1:]
    views = {r for c in choices for r in c.regions}
    if len(views) >= 2 and len(choices) >= 2:
        return ScaleDecision("ask", "multiple_views", None, None, top.confidence, [], choices, nts)
    if nts and len(top.kinds) < 2:
        return ScaleDecision("ask", "not_to_scale", None, None, top.confidence, [], choices, True)
    if others:
        second = others[0]
        if set(top.kinds) & PRINTED_KINDS and second.kinds == [VISION_KIND]:
            # Vision disagrees with the printed note: show both, printed first, never auto-apply the AI one.
            return ScaleDecision("ask", "ai_disagrees_with_printed", None, None, top.confidence, [], choices, nts)
        if (len(top.kinds), top.confidence) == (len(second.kinds), second.confidence) or (
            len(top.kinds) == 1 and len(second.kinds) == 1 and top.confidence - second.confidence < 0.2
        ):
            return ScaleDecision("ask", "conflict", None, None, top.confidence, [], choices, nts)
        if len(top.kinds) < 2:
            return ScaleDecision("ask", "conflict", None, None, top.confidence, [], choices, nts)
        return ScaleDecision(
            "apply", "agree_over_minority", top.ratio, top.label, top.confidence, top.kinds, choices, nts
        )
    if len(top.kinds) >= 2:
        return ScaleDecision("apply", "agree", top.ratio, top.label, top.confidence, top.kinds, choices, nts)
    if top.confidence >= 0.85:
        return ScaleDecision("apply", "single_signal", top.ratio, top.label, top.confidence, top.kinds, choices, nts)
    return ScaleDecision("ask", "low_confidence", None, None, top.confidence, [], choices, nts)


PRINTED_KINDS = frozenset({"printed_note", "title_block"})
VISION_KIND = "ai_vision"


def _is_printed(cl: list[ScaleSignal]) -> bool:
    return any(x.kind in PRINTED_KINDS for x in cl)


def _combined_confidence(cl: list[ScaleSignal]) -> float:
    """Noisy-or over the strongest signal of each independent kind, capped at 0.99."""
    best_by_kind: dict[str, float] = {}
    for x in cl:
        best_by_kind[x.kind] = max(best_by_kind.get(x.kind, 0.0), x.confidence)
    miss = 1.0
    for v in best_by_kind.values():
        miss *= 1.0 - min(v, 0.97)
    return round(min(0.99, 1.0 - miss), 3)


def analyze_document(
    pages: list[dict[str, object]],
    *,
    page: int | None = None,
    human_ratio: float | None = None,
    extra_signals: list[ScaleSignal] | None = None,
) -> tuple[ScaleDecision, list[ScaleCandidate], list[ScaleSignal]]:
    """Text-layer analysis of a document (or one page) ending in a decision.

    ``extra_signals`` carries signals measured elsewhere (client-side dimension /
    scale-bar readings) so they join the same agreement logic.
    """
    selected = [
        p for i, p in enumerate(pages or []) if isinstance(p, dict) and (page is None or _page_no(p, i) == page)
    ]
    _best, ranked = detect_best_scale(selected)
    nts = any(detect_nts(str(p.get("text") or "")) for p in selected)
    signals = signals_from_candidates(ranked) + list(extra_signals or [])
    return decide_scale(signals, nts=nts, human_ratio=human_ratio), ranked, signals


def _page_no(page: dict[str, object], idx: int) -> int:
    try:
        return int(page.get("page", idx + 1))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return idx + 1
