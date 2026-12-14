# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The sheet graph: what each sheet is, what its title block says, and where it points.

A sheet is classified from the words of its title, the number convention of its
sheet number, and what was found on it (a page that holds a schedule is a
schedule sheet). Title block fields come from ``documents.sheet_fields`` on the
text of the title block region, and are located on the sheet so each one can be
shown as a citation. References between sheets (detail callouts ``3/A-501``,
"SEE SHEET A-201", the stacked bubble with a detail number over a sheet number)
become links that resolve to a page of the same set.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.modules.documents.sheet_fields import detect_sheet_info
from app.modules.documents.sheet_index import normalize_sheet_number
from app.modules.takeoff.schedules.geometry import Box, Page, Word, union_all
from app.modules.takeoff.schedules.lexicon import norm

SHEET_KINDS = ("plan", "section", "elevation", "schedule", "detail", "title", "site", "ceiling", "other")

_KIND_WORDS: dict[str, list[str]] = {
    "plan": [
        "plan",
        "floor plan",
        "grundriss",
        "plan de",
        "planta",
        "pianta",
        "plano",
        "план",
        "plattegrond",
        "rzut",
        "layout",
        "nivel",
        "level",
    ],
    "section": [
        "section",
        "sections",
        "schnitt",
        "coupe",
        "seccion",
        "sezione",
        "secao",
        "разрез",
        "doorsnede",
        "przekroj",
    ],
    "elevation": [
        "elevation",
        "elevations",
        "ansicht",
        "ansichten",
        "facade",
        "fassade",
        "alzado",
        "prospetto",
        "fachada",
        "фасад",
        "gevel",
        "elewacja",
    ],
    "schedule": [
        "schedule",
        "schedules",
        "liste",
        "tableau",
        "cuadro",
        "tabella",
        "ведомость",
        "спецификация",
        "legend",
        "legende",
        "keynotes",
        "table",
        "tabelle",
        "wykaz",
        "zestawienie",
    ],
    "detail": [
        "detail",
        "details",
        "detail sheet",
        "detalle",
        "dettaglio",
        "detalhe",
        "узел",
        "узлы",
        "деталь",
        "detaille",
        "szczegol",
    ],
    "title": [
        "cover",
        "title sheet",
        "cover sheet",
        "index",
        "drawing list",
        "sheet index",
        "deckblatt",
        "titelblatt",
        "sommaire",
        "portada",
        "titolo",
        "титульный лист",
        "general notes",
        "abbreviations",
        "symbols",
    ],
    "site": [
        "site plan",
        "lageplan",
        "plan de situation",
        "plan de masse",
        "emplazamiento",
        "planimetria",
        "генплан",
        "situation",
    ],
    "ceiling": ["reflected ceiling", "rcp", "deckenspiegel", "plan de plafond", "plano de techos", "потолков"],
}

# US/UK national CAD convention: the first digit of the number says the kind of sheet
_NCS_DIGIT = {
    "0": "title",
    "1": "plan",
    "2": "elevation",
    "3": "section",
    "4": "detail",
    "5": "detail",
    "6": "schedule",
}

_SHEET_TOKEN = r"[A-Z]{1,3}[-. ]?\d{1,3}(?:\.\d{1,2})?"
_CALLOUT = re.compile(rf"(?<![\w/.])(?P<d>\d{{1,2}}[A-Z]?)\s*/\s*(?P<s>{_SHEET_TOKEN})(?![\w/])")
_CALLOUT_REV = re.compile(rf"(?<![\w/.])(?P<s>{_SHEET_TOKEN})\s*/\s*(?P<d>\d{{1,2}}[A-Z]?)(?![\w/])")
_SEE_WORDS = (
    "see sheet",
    "see dwg",
    "see drawing",
    "see detail",
    "see section",
    "see elevation",
    "see plan",
    "refer to",
    "ref to",
    "refer to sheet",
    "refer to drawing",
    "siehe blatt",
    "siehe plan",
    "siehe detail",
    "siehe",
    "voir planche",
    "voir plan",
    "voir detail",
    "voir",
    "ver plano",
    "ver lamina",
    "veanse",
    "vease",
    "ver detalle",
    "vedi tavola",
    "vedi",
    "ver desenho",
    "zie tekening",
    "zie blad",
    "patrz rysunek",
    "см лист",
    "см чертеж",
    "см",
    "viz vykres",
)
_SEE = re.compile(
    r"(?:"
    + "|".join(re.escape(norm(w)) for w in sorted(_SEE_WORDS, key=len, reverse=True))
    + r")\s+(?:sheet\s+|dwg\s+|no\s+|blatt\s+|plan\s+)?"
    rf"(?P<s>{_SHEET_TOKEN.lower()})(?![\w])"
)


@dataclass(slots=True)
class Field:
    value: str
    box: tuple[float, float, float, float] | None


@dataclass(slots=True)
class SheetNode:
    page: int
    width: float
    height: float
    kind: str
    kind_confidence: float
    kind_scores: dict[str, float]
    number: Field | None
    title: Field | None
    revision: Field | None
    scale: Field | None
    date: Field | None
    schedule_ids: list[str] = field(default_factory=list)
    source: str = "text"
    words: int = 0

    def to_dict(self) -> dict[str, Any]:
        def f(x: Field | None) -> dict[str, Any] | None:
            return None if x is None else {"value": x.value, "box": [round(v, 2) for v in x.box] if x.box else None}

        return {
            "page": self.page,
            "width": self.width,
            "height": self.height,
            "kind": self.kind,
            "kind_confidence": round(self.kind_confidence, 3),
            "kind_scores": {k: round(v, 3) for k, v in self.kind_scores.items() if v > 0},
            "number": f(self.number),
            "title": f(self.title),
            "revision": f(self.revision),
            "scale": f(self.scale),
            "date": f(self.date),
            "schedule_ids": self.schedule_ids,
            "source": self.source,
            "words": self.words,
        }


@dataclass(slots=True)
class Link:
    page: int
    box: tuple[float, float, float, float]
    text: str
    kind: str  # "callout" | "see"
    target_sheet: str  # as written
    detail: str | None = None
    target_page: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "box": [round(v, 2) for v in self.box],
            "text": self.text,
            "kind": self.kind,
            "target_sheet": self.target_sheet,
            "detail": self.detail,
            "target_page": self.target_page,
        }


# ── Lines of text with a map back to word boxes ─────────────────────────────


def _reading_lines(words: list[Word]) -> list[list[Word]]:
    """Upright words grouped into lines, top to bottom. Rotated words are left to rotated callers."""
    ws = sorted((w for w in words if w.angle == 0), key=lambda w: (w.box.cy, w.box.x0))
    lines: list[list[Word]] = []
    for w in ws:
        h = max(w.box.h, 1.0)
        if lines and abs(w.box.cy - lines[-1][0].box.cy) <= 0.5 * h:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [sorted(ln, key=lambda w: w.box.x0) for ln in lines]


def _span_box(line: list[Word], starts: list[int], s: int, e: int) -> Box:
    hit = [w for w, st in zip(line, starts, strict=True) if st < e and st + len(w.text) > s]
    return union_all(w.box for w in hit) or line[0].box


def _line_text(line: list[Word]) -> tuple[str, list[int]]:
    parts: list[str] = []
    starts: list[int] = []
    pos = 0
    for w in line:
        starts.append(pos)
        parts.append(w.text)
        pos += len(w.text) + 1
    return " ".join(parts), starts


# ── Title block ─────────────────────────────────────────────────────────────


def title_block_region(page: Page) -> Box:
    """Where a title block usually sits: the right strip and the bottom strip meet in its corner."""
    return Box(page.width * 0.62, page.height * 0.55, page.width, page.height)


def _text_of(words: list[Word]) -> str:
    return "\n".join(" ".join(w.text for w in ln) for ln in _reading_lines(words))


def _locate(words: list[Word], value: str | None) -> tuple[float, float, float, float] | None:
    """Box of the words that spell ``value`` (as a run on one line), or None."""
    if not value:
        return None
    want = norm(value).split()
    if not want:
        return None
    best: Box | None = None
    for ln in _reading_lines(words):
        toks = [norm(w.text) for w in ln]
        for i in range(len(ln)):
            acc: list[str] = []
            for j in range(i, len(ln)):
                acc.extend(toks[j].split())
                if acc == want:
                    b = union_all(w.box for w in ln[i : j + 1])
                    if b is not None and (
                        best is None or b.y0 > best.y0
                    ):  # the lowest hit: a title block, not body text
                        best = b
                    break
                if len(acc) >= len(want) or acc != want[: len(acc)]:
                    break
    return None if best is None else (best.x0, best.y0, best.x1, best.y1)


def read_title_block(page: Page, filename: str | None = None) -> dict[str, Field | None]:
    region = title_block_region(page)
    tb_words = [w for w in page.words if region.contains_point(w.box.cx, w.box.cy)]
    info = detect_sheet_info(_text_of(page.words), title_block_text=_text_of(tb_words), filename=filename)
    out: dict[str, Field | None] = {}
    for key in ("sheet_number", "sheet_title", "revision", "scale", "revision_date"):
        v = info.get(key)
        if not v:
            out[key] = None
            continue
        box = _locate(tb_words, v) or _locate(page.words, v)
        out[key] = Field(v, box)
    return out


# ── Sheet classification ────────────────────────────────────────────────────


def classify_sheet(
    page: Page, tb: dict[str, Field | None], schedule_ids: list[str], schedule_area: float = 0.0
) -> tuple[str, float, dict[str, float]]:
    scores = dict.fromkeys(SHEET_KINDS, 0.0)
    title = norm(tb["sheet_title"].value) if tb.get("sheet_title") else ""
    if title:
        for kind, terms in _KIND_WORDS.items():
            for t in terms:
                if re.search(rf"(?<!\w){re.escape(norm(t))}", title):
                    scores[kind] = max(scores[kind], 0.5 + min(0.3, 0.03 * len(t)))
        # "RCP" / "site plan" outrank plain "plan"
        if scores["ceiling"] or scores["site"]:
            scores["plan"] *= 0.5
    num = tb["sheet_number"].value if tb.get("sheet_number") else ""
    m = re.match(r"^[A-Za-z]{1,3}[-. ]?(\d)\d{1,2}", num or "")
    if m and m.group(1) in _NCS_DIGIT:
        scores[_NCS_DIGIT[m.group(1)]] += 0.3
    if schedule_ids:
        scores["schedule"] += 0.4 + min(0.3, schedule_area)
    if not any(scores.values()):
        return "other", 0.0, scores
    kind, s = max(scores.items(), key=lambda kv: kv[1])
    second = sorted(scores.values(), reverse=True)[1]
    conf = min(1.0, s) * (0.8 if second > 0.75 * s else 1.0)
    if s < 0.3:
        return "other", s, scores
    return kind, conf, scores


def build_node(
    page: Page, schedule_ids: list[str], schedule_boxes: list[Box], filename: str | None = None
) -> SheetNode:
    tb = read_title_block(page, filename)
    area = sum(b.w * b.h for b in schedule_boxes) / max(1.0, page.width * page.height)
    kind, conf, scores = classify_sheet(page, tb, schedule_ids, area)
    return SheetNode(
        page.number,
        page.width,
        page.height,
        kind,
        conf,
        scores,
        tb["sheet_number"],
        tb["sheet_title"],
        tb["revision"],
        tb["scale"],
        tb["revision_date"],
        schedule_ids,
        page.source,
        len(page.words),
    )


# ── References ──────────────────────────────────────────────────────────────


def find_links(page: Page, own_number: str | None, exclude: list[Box] | None = None) -> list[Link]:
    """Callouts and "see sheet" references on one sheet. Words inside ``exclude`` (the title block) are skipped."""
    ex = exclude or []
    words = [w for w in page.words if not any(b.contains_point(w.box.cx, w.box.cy) for b in ex)]
    own = normalize_sheet_number(own_number) if own_number else ""
    links: list[Link] = []
    seen: set[tuple[str, int, int]] = set()

    def add(box: Box, text: str, kind: str, sheet: str, detail: str | None) -> None:
        if own and normalize_sheet_number(sheet) == own:
            return
        key = (sheet, round(box.x0), round(box.y0))
        if key in seen:
            return
        seen.add(key)
        links.append(Link(page.number, (box.x0, box.y0, box.x1, box.y1), text, kind, sheet.strip().upper(), detail))

    for line in _reading_lines(words):
        text, starts = _line_text(line)
        for pat in (_CALLOUT, _CALLOUT_REV):
            for m in pat.finditer(text.upper()):
                add(_span_box(line, starts, m.start(), m.end()), m.group(0), "callout", m.group("s"), m.group("d"))
        low = norm(text)
        if low != text.lower():  # folding changed offsets: search the folded text against the whole line box
            lb = union_all(w.box for w in line)
            for m in _SEE.finditer(low):
                if lb is not None:
                    add(lb, m.group(0), "see", m.group("s").upper(), None)
        else:
            for m in _SEE.finditer(low):
                add(_span_box(line, starts, m.start(), m.end()), m.group(0), "see", m.group("s").upper(), None)

    # a detail bubble drawn as a number over a sheet number, with no slash
    tokens = [w for w in words if w.angle == 0 and re.fullmatch(_SHEET_TOKEN, w.text.upper())]
    smalls = [w for w in words if w.angle == 0 and re.fullmatch(r"\d{1,2}[A-Z]?", w.text.upper())]
    for t in tokens:
        for s in smalls:
            above = t.box.y0 - s.box.y1
            if -1 <= above <= 1.2 * max(t.box.h, 4) and abs(s.box.cx - t.box.cx) <= 0.7 * max(t.box.w, 8):
                add(t.box.union(s.box), f"{s.text}/{t.text}", "callout", t.text.upper(), s.text.upper())
                break
    return links


def resolve_links(links: list[Link], nodes: list[SheetNode]) -> None:
    """Point each link at the page of the set that carries the sheet number it names."""
    by_key: dict[str, int] = {}
    for n in nodes:
        if n.number is not None:
            by_key.setdefault(normalize_sheet_number(n.number.value), n.page)
    for ln in links:
        ln.target_page = by_key.get(normalize_sheet_number(ln.target_sheet))
