# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""From a table to a schedule: header rows, column roles, kind, typed rows, cell citations.

Nothing here decides alone. Every column carries the score of the header match
and the runner-up roles; every value carries the box of the cell it came from;
a person can override the kind, a column's role and its unit, and the same
function then rebuilds the schedule from those overrides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.modules.takeoff.schedules import dims
from app.modules.takeoff.schedules.geometry import Box, Frame
from app.modules.takeoff.schedules.grid import Cell, Table
from app.modules.takeoff.schedules.lexicon import match_kind, match_roles, norm

KINDS = ("door", "window", "finish", "room", "hardware", "legend", "keynote", "generic")

_LENGTH_ROLES = {"width", "height", "thickness", "sill", "head"}
_SPECIFIC = {
    "width",
    "height",
    "thickness",
    "hardware_set",
    "fire_rating",
    "room_no",
    "floor_finish",
    "wall_finish",
    "ceiling_finish",
    "base_finish",
    "glazing",
    "sill",
    "head",
    "swing",
    "qty",
    "area",
    "item",
}
_DOOR_WORDS = re.compile(
    r"(?<!\w)(door|doors|tur|turen|porte|portes|puerta|puertas|porta|portas|deur|deuren|drzwi|дверь|двери|dvere|kapi)(?!\w)"
)
_WINDOW_WORDS = re.compile(
    r"(?<!\w)(window|windows|fenster|fenetre|fenetres|ventana|ventanas|finestra|finestre|janela|janelas|raam|ramen|okno|okna|окно|окна|okno|pencere)(?!\w)"
)


@dataclass(slots=True)
class Cite:
    page: int
    box: tuple[float, float, float, float]  # page space, points, top-left origin
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {"page": self.page, "box": [round(v, 2) for v in self.box], "text": self.text}


def _cite(page: int, cell: Cell, text: str | None = None) -> Cite:
    b = cell.box
    return Cite(page, (b.x0, b.y0, b.x1, b.y1), cell.text if text is None else text)


@dataclass(slots=True)
class Column:
    index: int
    header: str
    role: str | None
    confidence: float
    unit: str | None = None
    alternatives: list[tuple[str, float]] = field(default_factory=list)
    cite: Cite | None = None
    source: str = "header"  # "header" | "override" | "position"

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "header": self.header,
            "role": self.role,
            "confidence": round(self.confidence, 3),
            "unit": self.unit,
            "alternatives": [{"role": r, "score": round(s, 3)} for r, s in self.alternatives],
            "cite": self.cite.to_dict() if self.cite else None,
            "source": self.source,
        }


@dataclass(slots=True)
class Value:
    column: int
    role: str | None
    text: str
    cite: Cite
    parsed: dict[str, Any] | None = None
    merged_down: bool = False  # the cell spans several rows: one value shared by them

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"column": self.column, "role": self.role, "text": self.text, "cite": self.cite.to_dict()}
        if self.parsed:
            d["parsed"] = self.parsed
        if self.merged_down:
            d["merged_down"] = True
        return d


@dataclass(slots=True)
class Row:
    index: int  # row index in the table
    values: dict[int, Value]
    group: str | None = None
    group_cite: Cite | None = None

    def by_role(self, role: str) -> Value | None:
        for v in self.values.values():
            if v.role == role:
                return v
        return None

    def text(self, role: str) -> str:
        v = self.by_role(role)
        return v.text.strip() if v else ""

    def length_mm(self, role: str) -> float | None:
        v = self.by_role(role)
        if v and v.parsed and "mm" in v.parsed:
            return float(v.parsed["mm"])
        return None

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"index": self.index, "values": [v.to_dict() for v in self.values.values()]}
        if self.group:
            d["group"] = self.group
        if self.group_cite:
            d["group_cite"] = self.group_cite.to_dict()
        return d


@dataclass(slots=True)
class Schedule:
    id: str
    page: int
    kind: str
    kind_confidence: float
    title: str | None
    title_cite: Cite | None
    columns: list[Column]
    rows: list[Row]
    box: tuple[float, float, float, float]
    ruled: bool
    angle: int
    confidence: float
    header_rows: list[int]
    kind_scores: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    overridden: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "page": self.page,
            "kind": self.kind,
            "kind_confidence": round(self.kind_confidence, 3),
            "kind_scores": {
                k: round(v, 3) for k, v in sorted(self.kind_scores.items(), key=lambda kv: -kv[1]) if v > 0
            },
            "title": self.title,
            "title_cite": self.title_cite.to_dict() if self.title_cite else None,
            "columns": [c.to_dict() for c in self.columns],
            "rows": [r.to_dict() for r in self.rows],
            "box": [round(v, 2) for v in self.box],
            "ruled": self.ruled,
            "angle": self.angle,
            "confidence": round(self.confidence, 3),
            "header_rows": self.header_rows,
            "warnings": self.warnings,
            "overridden": self.overridden,
        }


# ── Helpers ─────────────────────────────────────────────────────────────────


def _unique(cells: list[Cell | None]) -> list[Cell]:
    seen: set[int] = set()
    out: list[Cell] = []
    for c in cells:
        if c is not None and id(c) not in seen:
            seen.add(id(c))
            out.append(c)
    return out


def _clean(t: str) -> str:
    return re.sub(r"\s+", " ", t.replace("\n", " ")).strip()


def _row_matches(row: list[Cell | None]) -> tuple[int, float]:
    """Distinct roles a row's cells name, and their mean score."""
    roles: dict[str, float] = {}
    for c in _unique(row):
        if not c.text.strip() or len(c.text) > 60:
            continue
        m = match_roles(_clean(c.text))
        if m and m[0][1] >= 0.6:
            roles[m[0][0]] = max(roles.get(m[0][0], 0), m[0][1])
    return len(roles), (sum(roles.values()) / len(roles) if roles else 0.0)


def _looks_numeric_row(row: list[Cell | None]) -> bool:
    cells = [c for c in _unique(row) if c.text.strip()]
    if not cells:
        return False
    num = sum(1 for c in cells if re.fullmatch(r"[\d.,'\"/\- x×]+", c.text.strip()))
    return num >= max(2, 0.5 * len(cells))


def _parent_cells(table: Table, header_rows: list[int], start: int) -> list[Cell]:
    """Short heading cells on the row above the header row ("SIZE" over W and H) in a table without rules."""
    r = header_rows[0] - 1
    if table.ruled or r < start:
        return []
    cells = [c for c in _unique(table.grid()[r]) if c.text.strip()]
    head = [c for c in _unique(table.grid()[header_rows[0]]) if c.text.strip()]
    if not cells or len(cells) >= max(2, len(head) // 2 + 1):
        return []
    if any(re.search(r"\d", c.text) for c in cells) or any(len(c.text) > 24 for c in cells):
        return []
    return cells


def _is_centered_heading(table: Table, cell: Cell) -> bool:
    """One short upper-case phrase sitting in the middle of the table width: a section heading, not a wrapped cell."""
    fr = Frame(table.angle)
    tb = fr.box(table.box)
    cb = fr.box(cell.box)
    text = cell.text.strip()
    return abs(cb.cx - tb.cx) <= 0.12 * tb.w and (
        text.isupper() or bool(re.match(r"^(level|floor|storey|story|zone|area|block)", text, re.I))
    )


def _find_header(table: Table, start: int) -> tuple[list[int], float]:
    grid = table.grid()
    best: tuple[int, int, float] | None = None
    for r in range(start, min(start + 4, table.n_rows)):
        n, avg = _row_matches(grid[r])
        if n >= 2 and (best is None or (n, avg) > (best[1], best[2])):
            best = (r, n, avg)
            if r == start:
                break
    if best is None:
        return [], 0.0
    r = best[0]
    rows = [r]
    if r + 1 < table.n_rows:
        nxt = grid[r + 1]
        n2, _ = _row_matches(nxt)
        merged_above = any(c.cs > 1 for c in _unique(grid[r]) if c.text.strip())
        if (
            (merged_above or n2 >= 2)
            and n2 >= 1
            and not _looks_numeric_row(nxt)
            and any(c.text.strip() for c in _unique(nxt))
        ):
            rows.append(r + 1)
    return rows, best[2]


def _u_range(table: Table, cell: Cell) -> tuple[float, float]:
    b = Frame(table.angle).box(cell.rect)
    return b.x0, b.x1


def _header_text(
    table: Table, rows: list[int], c: int, parents: list[Cell] | None = None
) -> tuple[str, Cite | None, str]:
    grid = table.grid()
    parts: list[str] = []
    seen: set[int] = set()
    cite_box: Box | None = None
    parent_rows = {p.r for p in parents or []}
    # the deepest non-empty header cell of the column is its own heading; cells above are headings over several columns
    own = None
    for r in reversed(rows):
        cand = grid[r][c]
        if r not in parent_rows and cand is not None and cand.text.strip():
            own = cand
            break
    if own is None and rows:
        own = grid[rows[-1]][c]
    for p in parents or []:
        # a heading over several columns of a table drawn without rules: it covers those its text sits over
        pb = Frame(table.angle).box(p.box)
        pad = max(14.0, 3.0 * pb.h)
        cell = own
        if cell is None:
            continue
        cu0, cu1 = _u_range(table, cell)
        if id(p) != id(cell) and min(pb.x1 + pad, cu1) - max(pb.x0 - pad, cu0) > 0:
            parts.append(_clean(p.text))
            cite_box = p.box if cite_box is None else cite_box.union(p.box)
    for r in rows:
        cell = grid[r][c]
        if cell is None or id(cell) in seen or r in parent_rows and not table.ruled:
            continue
        seen.add(id(cell))
        if cell.text.strip():
            parts.append(_clean(cell.text))
            cite_box = cell.box if cite_box is None else cite_box.union(cell.box)
    cite = Cite(table.page, (cite_box.x0, cite_box.y0, cite_box.x1, cite_box.y1), " ".join(parts)) if cite_box else None
    return " ".join(parts), cite, _clean(own.text) if own is not None else ""


def _pick_role(header: str) -> tuple[str | None, float, list[tuple[str, float]]]:
    ms = match_roles(header)
    if not ms:
        return None, 0.0, []
    ranked = sorted(ms, key=lambda kv: -(kv[1] + (0.05 if kv[0] in _SPECIFIC else 0.0)))
    return ranked[0][0], ranked[0][1], ranked[1:4]


def _parse_value(role: str | None, text: str, unit: str | None) -> dict[str, Any] | None:
    t = text.strip()
    if not t or role is None:
        return None
    if role in _LENGTH_ROLES:
        ln = dims.parse_length(t, unit)
        if ln:
            return {"mm": ln.mm, "system": ln.system, "assumed": ln.assumed}
        return None
    if role == "size":
        sz = dims.parse_size(t, unit)
        if sz:
            d: dict[str, Any] = {
                "width_mm": sz[0].mm,
                "height_mm": sz[1].mm,
                "system": sz[0].system,
                "assumed": any(s.assumed for s in sz),
            }
            if len(sz) > 2:
                d["thickness_mm"] = sz[2].mm
            return d
        return None
    if role == "qty":
        n = dims.parse_quantity(t)
        return {"n": n} if n is not None else None
    if role == "fire_rating":
        m = dims.parse_fire_minutes(t)
        return {"minutes": m} if m is not None else None
    if role == "area":
        m = re.match(r"^(\d+(?:[.,]\d+)?)\s*(m2|m²|sqm|sf|sq\.? ?ft|ft2|ft²)?$", t, re.I)
        if m:
            unit_s = (m.group(2) or "").lower()
            v = float(m.group(1).replace(",", "."))
            if unit_s.startswith(("sf", "sq", "ft")):
                return {"m2": round(v * 0.09290304, 4), "system": "imperial"}
            return {"m2": v, "system": "metric"}
        return None
    return None


def _kind_scores(
    title: str | None, columns: list[Column], rows: list[Row], header_texts: list[str]
) -> dict[str, float]:
    roles = {c.role for c in columns if c.role}
    scores = dict.fromkeys(KINDS, 0.0)
    cap = match_kind(title)
    if cap:
        scores[cap[0]] += cap[1]
    for k in ("door", "window", "finish", "room", "hardware", "legend", "keynote"):
        for h in header_texts:
            mk = match_kind(h)
            if mk and mk[0] == k:
                scores[k] += 0.25
    has_size = "size" in roles or {"width", "height"} <= roles
    htxt = " ".join(norm(h) for h in header_texts)
    door_w = bool(_DOOR_WORDS.search(htxt))
    win_w = bool(_WINDOW_WORDS.search(htxt))
    if has_size:
        base = 0.3 if "mark" in roles else 0.15
        marks = [r.text("mark").upper() for r in rows if r.text("mark")]
        d_marks = sum(1 for m in marks if m[:1] == "D")
        w_marks = sum(1 for m in marks if m[:1] == "W")
        scores["door"] += (
            base
            + (0.2 if {"hardware_set", "fire_rating", "frame", "leaf", "swing"} & roles else 0)
            + (0.15 if door_w else 0)
        )
        scores["window"] += base + (0.2 if {"glazing", "sill", "u_value"} & roles else 0) + (0.15 if win_w else 0)
        if marks:
            scores["door"] += 0.15 * d_marks / len(marks)
            scores["window"] += 0.15 * w_marks / len(marks)
    finish_cols = len({"floor_finish", "wall_finish", "ceiling_finish", "base_finish"} & roles)
    if finish_cols >= 2:
        scores["finish"] += 0.4 + 0.1 * finish_cols
    if {"room_no", "room_name"} & roles and "area" in roles and finish_cols < 2:
        scores["room"] += 0.5
    if "hardware_set" in roles and ("item" in roles or "qty" in roles) and not has_size:
        scores["hardware"] += 0.55
    if "symbol" in roles and ({"name"} & roles):
        scores["legend"] += 0.4
        if cap is None and any("keynote" in norm(h) for h in header_texts):
            scores["keynote"] += 0.4
    return scores


def _decide_kind(scores: dict[str, float], override: str | None) -> tuple[str, float]:
    if override in KINDS:
        return str(override), 1.0
    kind, s = max(scores.items(), key=lambda kv: kv[1])
    if s < 0.35:
        return "generic", min(0.3, s)
    # a close runner-up lowers the confidence
    second = sorted(scores.values(), reverse=True)[1]
    conf = min(1.0, s) * (0.75 if second > 0.8 * s else 1.0)
    return kind, conf


# ── Entry point ─────────────────────────────────────────────────────────────


def build_schedule(
    table: Table, index: int, overrides: dict[str, Any] | None = None, *, min_roles: int = 2
) -> Schedule | None:
    """Turn one table into a schedule, or None when it is not a recognisable schedule."""
    ov = overrides or {}
    sid = f"p{table.page}-t{index}"
    grid = table.grid()
    warnings: list[str] = []

    title = table.caption
    title_cite = (
        Cite(
            table.page,
            (table.caption_box.x0, table.caption_box.y0, table.caption_box.x1, table.caption_box.y1),
            table.caption,
        )
        if (table.caption_box and table.caption)
        else None
    )
    start = 0
    # a merged first row spanning the whole table is its title
    first = _unique(grid[0]) if table.n_rows else []
    if table.n_rows > 2 and len(first) == 1 and first[0].cs >= max(2, table.n_cols) and first[0].text.strip():
        title = title or _clean(first[0].text)
        title_cite = title_cite or _cite(table.page, first[0], title)
        start = 1

    if "header_rows" in ov and isinstance(ov["header_rows"], list):
        hrows = [int(r) for r in ov["header_rows"] if 0 <= int(r) < table.n_rows]
        hscore = 0.8
    else:
        hrows, hscore = _find_header(table, start)

    kind_cap = match_kind(title)
    legend_like = (kind_cap and kind_cap[0] in ("legend", "keynote")) or ov.get("kind") in ("legend", "keynote")
    if not hrows and not legend_like and "kind" not in ov:
        return None
    parents = _parent_cells(table, hrows, start) if hrows else []
    if parents:  # the parent row belongs to the header: data never starts above it, and its text is not a row
        hrows = sorted({p.r for p in parents} | set(hrows))
    columns: list[Column] = []
    unit_ov: dict[str, str] = {str(k): v for k, v in (ov.get("units") or {}).items()}
    role_ov: dict[str, str] = {str(k): v for k, v in (ov.get("columns") or {}).items()}
    header_texts: list[str] = []
    for c in range(table.n_cols):
        htext, hcite, own_text = _header_text(table, hrows, c, parents) if hrows else ("", None, "")
        header_texts.append(htext)
        role, score, alts = _pick_role(htext) if htext else (None, 0.0, [])
        if own_text and own_text != htext:  # the sub-heading ("W") says more than the heading over it ("SIZE")
            r2, s2, a2 = _pick_role(own_text)
            if r2 and s2 >= 0.6:
                role, score, alts = r2, s2, a2
        source = "header"
        if str(c) in role_ov:
            role, score, source = (role_ov[str(c)] or None), 1.0, "override"
        unit = unit_ov.get(str(c)) or dims.unit_hint(htext)
        columns.append(Column(c, htext, role, score, unit, alts, hcite, source))
    if not hrows and legend_like and table.n_cols >= 2:
        for col, role in ((columns[0], "symbol"), (columns[-1], "name")):
            if col.source != "override":
                col.role, col.confidence, col.source = role, 0.5, "position"
    n_matched = sum(1 for c in columns if c.role and c.confidence >= 0.6)
    if n_matched < min_roles and not legend_like and "kind" not in ov:
        return None

    # A schedule needs a mark column; take the first one that holds short unique ids when the header has none.
    if not any(c.role == "mark" for c in columns) and table.n_cols:
        c0 = columns[0]
        if c0.source != "override" and c0.role in (None, "name", "type", "symbol"):
            vals = [
                _clean(g[0].text)
                for g in grid[(hrows[-1] + 1 if hrows else start) :]
                if g[0] is not None and g[0].text.strip()
            ]
            if vals and len(set(vals)) == len(vals) and all(len(v) <= 8 for v in vals):
                c0.role, c0.confidence, c0.source = "mark", 0.4, "position"

    first_data = (hrows[-1] + 1) if hrows else start
    rows: list[Row] = []
    group: tuple[str, Cite] | None = None
    mark_col = next((c.index for c in columns if c.role == "mark"), None)
    header_norm = [norm(h) for h in header_texts]
    for r in range(first_data, table.n_rows):
        cells = grid[r]
        uniq = _unique(cells)
        nonempty = [c for c in uniq if c.text.strip()]
        if not nonempty:
            continue
        # a single cell across most of the row is a section heading ("LEVEL 1", "INTERIOR DOORS")
        if len(nonempty) == 1 and nonempty[0].cs >= max(2, int(0.6 * table.n_cols)) and nonempty[0].rs == 1:
            group = (_clean(nonempty[0].text), _cite(table.page, nonempty[0]))
            continue
        if (
            len(nonempty) == 1
            and table.n_cols >= 4
            and nonempty[0].cs == 1
            and not table.ruled
            and _is_centered_heading(table, nonempty[0])
        ):
            group = (_clean(nonempty[0].text), _cite(table.page, nonempty[0]))
            continue
        # a repeated header row (a table continued on the next block)
        if (
            header_norm
            and [norm(_clean(c.text)) for c in cells if c is not None][: len(header_norm)]
            == [h for h in header_norm][: len(cells)]
            and all(header_norm)
        ):
            continue
        # a wrapped line of the previous row: no mark, fewer than 60% of the columns filled
        if (
            rows
            and mark_col is not None
            and cells[mark_col] is not None
            and not cells[mark_col].text.strip()
            and len(nonempty) <= 0.6 * table.n_cols
            and all(c.rs == 1 for c in nonempty)
        ):
            prev = rows[-1]
            for cell in nonempty:
                col = cell.c
                pv = prev.values.get(col)
                if pv is None:
                    continue
                pv.text = f"{pv.text} {_clean(cell.text)}".strip()
                b = pv.cite.box
                pv.cite = Cite(
                    table.page,
                    (min(b[0], cell.box.x0), min(b[1], cell.box.y0), max(b[2], cell.box.x1), max(b[3], cell.box.y1)),
                    pv.text,
                )
                pv.parsed = _parse_value(pv.role, pv.text, columns[col].unit)
            continue
        values: dict[int, Value] = {}
        for col in columns:
            cell = cells[col.index]
            if cell is None:
                continue
            text = _clean(cell.text)
            if not text and cell.rs == 1:
                continue
            merged_down = cell.rs > 1 and cell.r != r
            if not text:
                continue
            values[col.index] = Value(
                col.index,
                col.role,
                text,
                _cite(table.page, cell, text),
                _parse_value(col.role, text, col.unit),
                merged_down,
            )
        if not values:
            continue
        rows.append(Row(r, values, group[0] if group else None, group[1] if group else None))

    if not rows:
        return None
    scores = _kind_scores(title, columns, rows, header_texts)
    kind, kconf = _decide_kind(scores, ov.get("kind"))
    matched = [c.confidence for c in columns if c.role]
    hdr_conf = (sum(matched) / len(matched)) if matched else 0.0
    unmatched_share = 1 - len(matched) / max(1, len(columns))
    conf = max(0.0, min(1.0, 0.55 * kconf + 0.45 * hdr_conf - 0.15 * unmatched_share))
    if kind == "generic":
        warnings.append("kind_unrecognised")
    if mark_col is None and kind in ("door", "window"):
        warnings.append("no_mark_column")
    if any(v.role in _LENGTH_ROLES and v.parsed and v.parsed.get("assumed") for r in rows for v in r.values.values()):
        warnings.append("assumed_unit")
    marks = [r.text("mark") for r in rows if r.text("mark")]
    if len(marks) != len(set(marks)):
        warnings.append("duplicate_marks")
    b = table.box
    return Schedule(
        sid,
        table.page,
        kind,
        kconf,
        title,
        title_cite,
        columns,
        rows,
        (b.x0, b.y0, b.x1, b.y1),
        table.ruled,
        table.angle,
        conf,
        hrows,
        scores,
        warnings,
        bool(ov),
    )
