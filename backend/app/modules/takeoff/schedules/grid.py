# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Table finder: ruled grids with merged cells, and tables laid out by alignment.

Both work in the reading frame of the text (see ``geometry.Frame``), so a table
turned 90 degrees on the sheet is read the same way as an upright one and every
cell box is mapped back to page space at the end.

Ruled tables are built from the stroke geometry: coordinates of the rules give
the unit grid, an edge between two unit cells that no rule covers means the two
cells are one merged cell. Tables without rules (common in CAD exports) are
built from the words: lines by baseline, columns from the empty vertical gaps
shared by the body rows, a phrase that straddles two columns is a merged cell.
Row separators alone (no column rules) are used for the rows and the words for
the columns.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from statistics import median

from app.modules.takeoff.schedules.geometry import Box, Frame, Page, Segment, Word, union_all
from app.modules.takeoff.schedules.lexicon import match_kind

# Hard limits so one pathological sheet cannot stall a worker. A sheet that hits
# one is reported as not read, never as having no table.
MAX_SEGMENTS = 60_000
MAX_CELLS = 20_000  # unit cells of one ruled grid
MAX_CROSSING_CHECKS = 3_000_000
MAX_WORDS = 120_000
MAX_TABLES = 60

_EDGE_COVER = 0.7  # share of a unit-cell edge a rule must cover to count as present
_COORD_TOL = 1.6  # points: rule coordinates closer than this are the same line
_JOIN_TOL = 2.5  # points: rules closer than this touch


@dataclass(slots=True)
class Cell:
    r: int
    c: int
    rs: int
    cs: int
    text: str
    box: Box  # tight box of the words, or the rectangle when the cell is empty (page space)
    rect: Box  # cell rectangle (page space)
    words: int = 0


@dataclass(slots=True)
class Table:
    page: int
    angle: int
    ruled: bool
    n_rows: int
    n_cols: int
    cells: list[Cell]
    box: Box
    caption: str | None = None
    caption_box: Box | None = None
    _grid: list[list[Cell | None]] | None = field(default=None, repr=False)

    def grid(self) -> list[list[Cell | None]]:
        """Matrix of cells; a merged cell appears at every position it covers."""
        if self._grid is None:
            g: list[list[Cell | None]] = [[None] * self.n_cols for _ in range(self.n_rows)]
            for cell in self.cells:
                for r in range(cell.r, cell.r + cell.rs):
                    for c in range(cell.c, cell.c + cell.cs):
                        g[r][c] = cell
            self._grid = g
        return self._grid

    def row_texts(self, r: int) -> list[str]:
        return [(c.text if c is not None else "") for c in self.grid()[r]]


# ── Words in the reading frame ──────────────────────────────────────────────


@dataclass(slots=True)
class _W:
    text: str
    box: Box  # reading frame
    page_box: Box
    size: float


def _reading_words(words: list[Word], frame: Frame) -> list[_W]:
    out = []
    for w in words:
        rb = frame.box(w.box)
        size = w.size if w.size > 0 else min(rb.h, rb.w if rb.w > 0 else rb.h)
        out.append(_W(w.text, rb, w.box, max(size, 1.0)))
    return out


def _lines_of(words: list[_W]) -> list[list[_W]]:
    """Group words into text lines by vertical centre."""
    if not words:
        return []
    ws = sorted(words, key=lambda w: (w.box.cy, w.box.x0))
    lines: list[list[_W]] = []
    cur: list[_W] = []
    cur_cy = 0.0
    cur_h = 0.0
    for w in ws:
        h = max(w.box.h, 1.0)
        if cur and abs(w.box.cy - cur_cy) <= 0.45 * max(h, cur_h):
            cur.append(w)
            cur_cy = sum(x.box.cy for x in cur) / len(cur)
            cur_h = max(cur_h, h)
        else:
            if cur:
                lines.append(sorted(cur, key=lambda x: x.box.x0))
            cur = [w]
            cur_cy = w.box.cy
            cur_h = h
    if cur:
        lines.append(sorted(cur, key=lambda x: x.box.x0))
    return lines


def _cell_text(words: list[_W]) -> str:
    return "\n".join(" ".join(w.text for w in line) for line in _lines_of(words))


def _tight(words: list[_W], frame: Frame, fallback: Box) -> Box:
    u = union_all(w.page_box for w in words)
    return u if u is not None else frame.inverse_box(fallback)


# ── Ruled tables ────────────────────────────────────────────────────────────


def _merge_coords(values: list[float], tol: float = _COORD_TOL) -> list[float]:
    out: list[list[float]] = []
    for v in sorted(values):
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(g) / len(g) for g in out]


def _interval_idx(bounds: list[float], v: float) -> int:
    """Index of the interval of ``bounds`` that holds ``v``, clamped to the first and last."""
    return min(max(bisect_right(bounds, v) - 1, 0), len(bounds) - 2)


class _DSU:
    def __init__(self, n: int) -> None:
        self.p = list(range(n))

    def find(self, a: int) -> int:
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def _axis_segments(segs: list[Segment], page_w: float, page_h: float, frame: Frame) -> tuple[list, list]:
    """Horizontal ``(v, a, b)`` and vertical ``(u, a, b)`` rules in the reading frame, sheet frame dropped."""
    hs: list[tuple[float, float, float]] = []
    vs: list[tuple[float, float, float]] = []
    pw, ph = (page_w, page_h) if frame.angle in (0, 180) else (page_h, page_w)
    for s in segs:
        t = frame.segment(s)
        du, dv = abs(t.x1 - t.x0), abs(t.y1 - t.y0)
        if du >= 1.0 and dv <= 0.8:
            a, b = sorted((t.x0, t.x1))
            hs.append(((t.y0 + t.y1) / 2, a, b))
        elif dv >= 1.0 and du <= 0.8:
            a, b = sorted((t.y0, t.y1))
            vs.append(((t.x0 + t.x1) / 2, a, b))
    # The drawing frame is a rectangle of rules along the sheet edge; it would join everything.
    min_side = min(pw, ph)
    hs = [h for h in hs if not (h[2] - h[1] > 0.8 * min_side and (h[0] < 0.08 * ph or h[0] > 0.92 * ph))]
    vs = [v for v in vs if not (v[2] - v[1] > 0.8 * min_side and (v[0] < 0.08 * pw or v[0] > 0.92 * pw))]
    return hs, vs


def _components(hs: list, vs: list) -> list[tuple[list, list]] | None:
    """Connected groups of rules. Two rules are connected when they touch or cross.

    ``None`` when the linework is so tangled that pairing it would take too long.
    """
    checks = 0
    n_h = len(hs)
    dsu = _DSU(n_h + len(vs))
    # horizontal x vertical crossings via a coarse bucket grid
    bucket = 60.0
    grid: dict[tuple[int, int], list[int]] = {}
    for i, (u, a, b) in enumerate(vs):
        for gy in range(int((a - _JOIN_TOL) // bucket), int((b + _JOIN_TOL) // bucket) + 1):
            grid.setdefault((int(u // bucket), gy), []).append(i)
    for j, (v, a, b) in enumerate(hs):
        seen: set[int] = set()
        for gx in range(int((a - _JOIN_TOL) // bucket) - 1, int((b + _JOIN_TOL) // bucket) + 2):
            for i in (
                grid.get((gx, int(v // bucket)), [])
                + grid.get((gx, int(v // bucket) - 1), [])
                + grid.get((gx, int(v // bucket) + 1), [])
            ):
                if i in seen:
                    continue
                seen.add(i)
                checks += 1
                if checks > MAX_CROSSING_CHECKS:
                    return None
                u, va, vb = vs[i]
                if a - _JOIN_TOL <= u <= b + _JOIN_TOL and va - _JOIN_TOL <= v <= vb + _JOIN_TOL:
                    dsu.union(j, n_h + i)
    # collinear continuations
    for lst, off in ((hs, 0), (vs, n_h)):
        order = sorted(range(len(lst)), key=lambda k: (round(lst[k][0] / _COORD_TOL), lst[k][1]))
        for p, q in zip(order, order[1:], strict=False):
            if abs(lst[p][0] - lst[q][0]) <= _COORD_TOL and lst[q][1] - lst[p][2] <= _JOIN_TOL:
                dsu.union(off + p, off + q)
    groups: dict[int, tuple[list, list]] = {}
    for j, h in enumerate(hs):
        groups.setdefault(dsu.find(j), ([], []))[0].append(h)
    for i, v in enumerate(vs):
        groups.setdefault(dsu.find(n_h + i), ([], []))[1].append(v)
    return list(groups.values())


def _covered(rules: list[tuple[float, float, float]], coord: float, a: float, b: float) -> float:
    """Length of [a, b] covered by rules at ``coord``. ``rules`` must be sorted."""
    lo = bisect_left(rules, (coord - _COORD_TOL,))
    hi = bisect_left(rules, (coord + _COORD_TOL + 1e-6,))
    spans = sorted((max(a, ra), min(b, rb)) for _, ra, rb in rules[lo:hi] if rb > a and ra < b)
    total = 0.0
    end = a
    for s, e in spans:
        if e <= end:
            continue
        total += e - max(s, end)
        end = e
    return total


def _ruled_table(page: Page, frame: Frame, hs: list, vs: list, words: list[_W]) -> Table | None:
    ys = _merge_coords([h[0] for h in hs])
    xs = _merge_coords([v[0] for v in vs])
    if len(ys) < 3 or len(xs) < 3:
        return None
    n_r, n_c = len(ys) - 1, len(xs) - 1
    if n_r * n_c > MAX_CELLS:
        page.unread = "heavy"
        return None
    hs, vs = sorted(hs), sorted(vs)
    dsu = _DSU(n_r * n_c)
    idx = lambda i, j: i * n_c + j  # noqa: E731
    # an absent inner edge joins the two unit cells on either side of it
    for i in range(n_r):
        for j in range(n_c - 1):
            span = ys[i + 1] - ys[i]
            if _covered(vs, xs[j + 1], ys[i], ys[i + 1]) < _EDGE_COVER * span:
                dsu.union(idx(i, j), idx(i, j + 1))
    for i in range(n_r - 1):
        for j in range(n_c):
            span = xs[j + 1] - xs[j]
            if _covered(hs, ys[i + 1], xs[j], xs[j + 1]) < _EDGE_COVER * span:
                dsu.union(idx(i, j), idx(i + 1, j))
    comps: dict[int, list[tuple[int, int]]] = {}
    for i in range(n_r):
        for j in range(n_c):
            comps.setdefault(dsu.find(idx(i, j)), []).append((i, j))
    owner: dict[tuple[int, int], int] = {}
    rects: list[tuple[int, int, int, int]] = []  # r, c, rs, cs
    for members in comps.values():
        r0 = min(m[0] for m in members)
        r1 = max(m[0] for m in members)
        c0 = min(m[1] for m in members)
        c1 = max(m[1] for m in members)
        if (r1 - r0 + 1) * (c1 - c0 + 1) == len(members):
            rects.append((r0, c0, r1 - r0 + 1, c1 - c0 + 1))
        else:  # not a rectangle: a stray gap in a rule, keep unit cells
            rects.extend((i, j, 1, 1) for i, j in members)
    for k, (r, c, rs, cs) in enumerate(rects):
        for i in range(r, r + rs):
            for j in range(c, c + cs):
                owner[(i, j)] = k
    buckets: list[list[_W]] = [[] for _ in rects]
    inside = 0
    for w in words:
        cx, cy = w.box.cx, w.box.cy
        if not (xs[0] - 1 <= cx <= xs[-1] + 1 and ys[0] - 1 <= cy <= ys[-1] + 1):
            continue
        i = _interval_idx(ys, cy)
        j = _interval_idx(xs, cx)
        buckets[owner[(i, j)]].append(w)
        inside += 1
    if inside < 3:
        return None
    cells = []
    for k, (r, c, rs, cs) in enumerate(rects):
        rect = Box(xs[c], ys[r], xs[c + cs], ys[r + rs])
        cells.append(
            Cell(
                r,
                c,
                rs,
                cs,
                _cell_text(buckets[k]),
                _tight(buckets[k], frame, rect),
                frame.inverse_box(rect),
                len(buckets[k]),
            )
        )
    filled = sum(1 for cell in cells if cell.words)
    if filled < max(2, 0.2 * len(cells)):
        return None
    box = frame.inverse_box(Box(xs[0], ys[0], xs[-1], ys[-1]))
    return Table(page.number, frame.angle, True, n_r, n_c, cells, box)


# ── Tables laid out by alignment ────────────────────────────────────────────


@dataclass(slots=True)
class _Phrase:
    text: str
    box: Box
    words: list[_W]


def _phrases(line: list[_W], gap: float) -> list[_Phrase]:
    out: list[list[_W]] = []
    for w in line:
        if out and w.box.x0 - out[-1][-1].box.x1 <= gap:
            out[-1].append(w)
        else:
            out.append([w])
    res = []
    for grp in out:
        b = union_all(w.box for w in grp)
        assert b is not None
        res.append(_Phrase(" ".join(w.text for w in grp), b, grp))
    return res


def _proximity_clusters(lines: list[list[_Phrase]], sz: float) -> list[list[int]]:
    """Groups of lines that sit together: the loose text of a plan falls apart, a table stays whole."""
    dsu = _DSU(len(lines))
    spans = [union_all(p.box for p in ln) for ln in lines]
    for i in range(len(lines)):
        for j in range(i + 1, min(i + 6, len(lines))):
            a, b = spans[i], spans[j]
            assert a is not None and b is not None
            vgap = b.y0 - a.y1
            if vgap > 2.4 * sz:
                break
            # horizontal reach: the same band of x, or touching within a few characters
            if a.overlap_x(b) > 0 or abs(a.x0 - b.x0) <= 8 * sz:
                dsu.union(i, j)
    groups: dict[int, list[int]] = {}
    for i in range(len(lines)):
        groups.setdefault(dsu.find(i), []).append(i)
    return [sorted(g) for g in groups.values()]


def _column_runs(rows: list[list[_Phrase]], kmax: int, sz: float) -> list[tuple[float, float]]:
    min_k = max(2, int(0.6 * kmax + 0.5))
    ivals = sorted((p.box.x0, p.box.x1) for r in rows if len(r) >= min_k for p in r)
    runs: list[list[float]] = []
    for a, b in ivals:
        if runs and a <= runs[-1][1] + 0.25 * sz:
            runs[-1][1] = max(runs[-1][1], b)
        else:
            runs.append([a, b])
    # phrases that fall in no run open a column of their own (a column empty in the full rows)
    for r in rows:
        for p in r:
            if not any(p.box.x0 < b and a < p.box.x1 for a, b in runs):
                runs.append([p.box.x0, p.box.x1])
    runs.sort()
    merged: list[list[float]] = []
    for a, b in runs:
        if merged and a <= merged[-1][1] + 0.25 * sz:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def _span_of(p: _Phrase, runs: list[tuple[float, float]]) -> tuple[int, int]:
    """Columns [c0, c1] a phrase covers. A spill into a neighbour under a third of its width is ignored."""
    ov = [(min(p.box.x1, b) - max(p.box.x0, a)) for a, b in runs]
    best = max(range(len(runs)), key=lambda k: ov[k])
    cols = [k for k, (a, b) in enumerate(runs) if ov[k] > 0 and (ov[k] >= 0.5 * (b - a) or ov[k] >= 0.34 * p.box.w)]
    if not cols:
        cols = [best]
    # a spanning phrase must cover whole columns, not skip one
    return min(cols), max(cols)


def _text_table(
    page: Page, frame: Frame, words: list[_W], row_bands: list[tuple[float, float]] | None = None
) -> list[Table]:
    if len(words) < 6:
        return []
    sz = median(w.size for w in words)
    gap = 0.85 * sz
    lines = _lines_of(words)
    phr = [_phrases(ln, gap) for ln in lines]
    tables: list[Table] = []
    for grp in _proximity_clusters(phr, sz):
        rows_p = [phr[i] for i in grp]
        # trim to a run of rows with real structure
        ks = [len(r) for r in rows_p]
        if len(rows_p) < 3 or max(ks) < 2:
            continue
        kmax = max(ks)
        # the dominant column count, so an outlier word on a line does not inflate it
        kfreq = sorted(ks, reverse=True)
        kmax = kfreq[min(1, len(kfreq) - 1)] if kfreq[0] > kfreq[1] + 1 and len(kfreq) > 2 else kfreq[0]
        if kmax < 2:
            continue
        runs = _column_runs(rows_p, kmax, sz)
        if len(runs) < 2:
            continue
        # a keyed list of two columns must really be keyed: first phrase left-aligned on every row
        if len(runs) == 2:
            firsts = [r[0].box.x0 for r in rows_p if len(r) >= 2]
            if len(firsts) < 3 or max(firsts) - min(firsts) > 0.6 * sz:
                continue
        structured = sum(1 for r in rows_p if len(r) >= 2)
        if structured < max(3, 0.5 * len(rows_p)):
            continue
        t = _build_text_table(page, frame, rows_p, runs, sz)
        if t is not None:
            tables.append(t)
    return tables


def _build_text_table(
    page: Page, frame: Frame, rows_p: list[list[_Phrase]], runs: list[tuple[float, float]], sz: float
) -> Table | None:
    n_c = len(runs)
    # a leading caption line has one phrase and nothing aligned under it: keep it out of the grid
    caption = None
    caption_box = None
    body = rows_p
    if len(body[0]) == 1 and len(body) > 3 and (len(body[1]) >= 2 or match_kind(body[0][0].text) is not None):
        cap = body[0][0]
        caption, caption_box = cap.text, frame.inverse_box(cap.box)
        body = body[1:]
    n_r = len(body)
    cells: list[Cell] = []
    for r, row in enumerate(body):
        y0 = min(p.box.y0 for p in row)
        y1 = max(p.box.y1 for p in row)
        for p in row:
            c0, c1 = _span_of(p, runs)
            rect = Box(runs[c0][0], y0, runs[c1][1], y1)
            cells.append(
                Cell(r, c0, 1, c1 - c0 + 1, p.text, frame.inverse_box(p.box), frame.inverse_box(rect), len(p.words))
            )
    # resolve collisions (two phrases mapped to one cell): join them
    seen: dict[tuple[int, int], Cell] = {}
    uniq: list[Cell] = []
    for cell in sorted(cells, key=lambda c: (c.r, c.c)):
        key = (cell.r, cell.c)
        if key in seen:
            prev = seen[key]
            prev.text = f"{prev.text} {cell.text}"
            prev.box = prev.box.union(cell.box)
            prev.words += cell.words
            continue
        seen[key] = cell
        uniq.append(cell)
    box = union_all(c.rect for c in uniq)
    if box is None:
        return None
    # pad with empty cells so the grid is complete
    covered = {
        (r, c) for cell in uniq for r in range(cell.r, cell.r + cell.rs) for c in range(cell.c, cell.c + cell.cs)
    }
    for r in range(n_r):
        row = body[r]
        y0 = min(p.box.y0 for p in row)
        y1 = max(p.box.y1 for p in row)
        for c in range(n_c):
            if (r, c) not in covered:
                rect = frame.inverse_box(Box(runs[c][0], y0, runs[c][1], y1))
                uniq.append(Cell(r, c, 1, 1, "", rect, rect, 0))
    if caption_box is not None:
        box = box.union(caption_box)
    return Table(page.number, frame.angle, False, n_r, n_c, uniq, box, caption, caption_box)


def _caption_for(table: Table, words: list[Word], frame: Frame) -> None:
    """Title text a few lines above a ruled table, aligned with it."""
    if table.caption or not table.ruled:
        return
    tb = frame.box(table.box)
    cands = []
    for w in words:
        b = frame.box(w.box)
        if b.y1 <= tb.y0 + 1 and tb.y0 - b.y1 <= 2.2 * max(w.size, b.h) and b.cx >= tb.x0 - 2 and b.cx <= tb.x1 + 2:
            cands.append((w, b))
    if not cands:
        return
    nearest_y = max(b.y1 for _, b in cands)
    line = sorted((x for x in cands if abs(x[1].y1 - nearest_y) <= 0.6 * max(x[1].h, 1.0)), key=lambda x: x[1].x0)
    table.caption = " ".join(w.text for w, _ in line)
    table.caption_box = union_all(w.box for w, _ in line)


# ── Entry point ─────────────────────────────────────────────────────────────


def _overlaps_any(box: Box, boxes: list[Box]) -> bool:
    return any(box.intersects(b) and box.overlap_x(b) * box.overlap_y(b) > 0.5 * box.w * box.h for b in boxes)


def find_tables(page: Page) -> list[Table]:
    """Every table on the sheet, ruled first, then those found by alignment."""
    if page.dense:
        page.unread = "heavy"
    if len(page.words) > MAX_WORDS:
        page.unread = "heavy"
        return []
    by_angle: dict[int, list[Word]] = {}
    for w in page.words:
        by_angle.setdefault(w.angle, []).append(w)
    out: list[Table] = []
    for angle, words in by_angle.items():
        if len(words) < 6:
            continue
        frame = Frame(angle)
        rw = _reading_words(words, frame)
        used: list[Box] = []
        ruled: list[Table] = []
        hs: list = []
        vs: list = []
        if not page.dense and page.segments:
            hs, vs = _axis_segments(page.segments, page.width, page.height, frame)
            components = _components(hs, vs) if len(hs) + len(vs) <= MAX_SEGMENTS else None
            if components is None:
                page.unread = "heavy"
                hs, vs, components = [], [], []
            for comp_h, comp_v in components:
                t = _ruled_table(page, frame, comp_h, comp_v, rw)
                if t is not None:
                    _caption_for(t, words, frame)
                    ruled.append(t)
                    used.append(t.box)
        out.extend(ruled)
        # words not owned by a ruled table feed the alignment finder
        rest = [w for w in rw if not any(b.contains_point(w.page_box.cx, w.page_box.cy) for b in used)]
        for t in _text_table(page, frame, rest):
            if not _overlaps_any(t.box, used):
                out.append(t)
        if len(out) >= MAX_TABLES:
            break
    out.sort(key=lambda t: (t.box.y0, t.box.x0))
    return out[:MAX_TABLES]
