# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Sheet-set completeness: the expected sheets of a package against what the CDE holds.

Pure functions over plain values, like :mod:`rules`: the service loads the
expected list and the candidate containers, the validation rule, the release
gate and the KPI ask the same :func:`evaluate`, so a refusal, a finding and a
dashboard figure can never disagree.

The expected list is the delivery plan of a package (ISO 19650 information
delivery plan lines): one row per sheet with a code, a title, the status it
must reach and a due date. Matching, strongest first:

1. a container pinned to the sheet by hand;
2. the full container code equals the expected code;
3. the expected code equals the container's sequence part (``011`` = ``A-011``),
   among containers linked to the package, then among containers in its scope.

Each container satisfies one sheet at most. A container linked to the package
that matches no sheet is an unexpected extra. ``late`` depends on the clock and
is left out of :attr:`Verdict.signature`, so a day passing never fires an event.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from app.modules.design_management import rules as dr

#: Upper bounds for one generated range and one imported file.
MAX_RANGE = 999
MAX_IMPORT_ROWS = 2000
GATE_MODES = ("off", "warn", "block")

_SPLIT = re.compile(r"[-_.\s/]+")


def norm(code: str | None) -> str:
    """A code as compared: trimmed, upper-cased, inner blanks removed."""
    return re.sub(r"\s+", "", (code or "").strip()).upper()


def seq_key(code: str | None) -> str:
    """A sequence as compared: ``011``, ``11`` and ``0011`` are the same sheet."""
    value = norm(code)
    return str(int(value)) if value.isdigit() else value


def last_segment(code: str | None) -> str:
    parts = [p for p in _SPLIT.split((code or "").strip()) if p]
    return parts[-1] if parts else ""


@dataclass(frozen=True)
class Expected:
    """One expected sheet."""

    code: str
    id: str | None = None
    title: str = ""
    required_suitability: str | None = None
    due_date: str | None = None
    required: bool = True
    container_id: str | None = None


@dataclass(frozen=True)
class Candidate:
    """A CDE container that may hold an expected sheet."""

    container_id: str
    code: str
    sequence: str | None = None
    suitability: str | None = None
    cde_state: str = "wip"
    has_revision: bool = True
    linked: bool = False
    revision_date: str | None = None
    revision_id: str | None = None
    title: str = ""


@dataclass
class SheetResult:
    code: str
    title: str
    required: bool
    target: str
    due_date: str | None
    state: str  # ok | missing | wrong_status
    late: bool
    container_id: str | None = None
    container_code: str | None = None
    suitability: str | None = None
    revision_id: str | None = None
    id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Verdict:
    state: str  # no_plan | complete | incomplete | waived
    derived: bool = False
    expected: int = 0
    present: int = 0
    ok: int = 0
    missing: list[str] = field(default_factory=list)
    wrong_status: list[str] = field(default_factory=list)
    late: list[str] = field(default_factory=list)
    extras: list[str] = field(default_factory=list)
    sheets: list[SheetResult] = field(default_factory=list)

    @property
    def signature(self) -> str:
        """What a change event is about; ``late`` is excluded on purpose (it moves with the clock)."""
        return "|".join(
            [self.state, str(self.expected), str(self.present), ",".join(self.missing), ",".join(self.wrong_status)]
            + [",".join(self.extras)]
        )

    def summary(self) -> dict[str, Any]:
        """The cached form on the deliverable row and in events: no per-sheet detail."""
        return {
            "state": self.state,
            "derived": self.derived,
            "expected": self.expected,
            "present": self.present,
            "ok": self.ok,
            "missing": list(self.missing),
            "wrong_status": list(self.wrong_status),
            "late": list(self.late),
            "extras": list(self.extras),
            "signature": self.signature,
        }

    def as_dict(self) -> dict[str, Any]:
        return self.summary() | {"sheets": [s.as_dict() for s in self.sheets]}


def _past(due: str | None, on: str | None) -> bool:
    return bool(due and on and on > due)


def evaluate(
    expected: Sequence[Expected],
    candidates: Sequence[Candidate],
    *,
    default_target: str | None,
    today: date,
    planned_count: int = 0,
    waived: bool = False,
) -> Verdict:
    """The verdict of one package. Without expected rows ``planned_count`` gives a count-only verdict."""
    if waived:
        return Verdict("waived")
    target_default = default_target or dr.DEFAULT_TARGET
    live = [c for c in candidates if c.cde_state != "archived"]
    if not expected:
        return _count_only(live, planned_count, target_default)
    by_id = {c.container_id: c for c in live}
    used: set[str] = set()
    chosen: dict[int, Candidate] = {}

    def best(pool: Iterable[Candidate]) -> Candidate | None:
        free = [c for c in pool if c.container_id not in used]
        if not free:
            return None
        return max(free, key=lambda c: (c.has_revision, dr.rank(c.suitability), c.linked))

    passes = (
        lambda e: [by_id[e.container_id]] if e.container_id and e.container_id in by_id else [],
        lambda e: [c for c in live if norm(c.code) == norm(e.code)],
        lambda e: [c for c in live if c.linked and _seq_match(c, e.code)],
        lambda e: [c for c in live if _seq_match(c, e.code)],
    )
    for pick in passes:
        for i, e in enumerate(expected):
            if i in chosen:
                continue
            hit = best(pick(e))
            if hit is not None:
                chosen[i] = hit
                used.add(hit.container_id)

    today_s = today.isoformat()
    verdict = Verdict("incomplete")
    for i, e in enumerate(expected):
        c = chosen.get(i)
        target = e.required_suitability or target_default
        if c is None or not c.has_revision:
            state = "missing"
        elif dr.rank(c.suitability) < dr.rank(target):
            state = "wrong_status"
        else:
            state = "ok"
        late = _past(e.due_date, today_s) if state != "ok" else _past(e.due_date, c.revision_date if c else None)
        verdict.sheets.append(
            SheetResult(
                code=e.code,
                title=e.title or (c.title if c else ""),
                required=e.required,
                target=target,
                due_date=e.due_date,
                state=state,
                late=late,
                container_id=c.container_id if c else None,
                container_code=c.code if c else None,
                suitability=c.suitability if c else None,
                revision_id=c.revision_id if c else None,
                id=e.id,
            )
        )
    required = [s for s in verdict.sheets if s.required]
    verdict.expected = len(required)
    verdict.present = sum(1 for s in required if s.state != "missing")
    verdict.ok = sum(1 for s in required if s.state == "ok")
    verdict.missing = [s.code for s in required if s.state == "missing"]
    verdict.wrong_status = [s.code for s in required if s.state == "wrong_status"]
    verdict.late = [s.code for s in verdict.sheets if s.late]
    verdict.extras = sorted(c.code for c in live if c.linked and c.container_id not in used and c.has_revision)
    verdict.state = "complete" if verdict.ok == verdict.expected else "incomplete"
    return verdict


def _seq_match(c: Candidate, code: str) -> bool:
    want = seq_key(code)
    if not want:
        return False
    return seq_key(c.sequence) == want or seq_key(last_segment(c.code)) == want


def _count_only(live: Sequence[Candidate], planned: int, target: str) -> Verdict:
    """No list: the planned count stands in for it; there are no codes to name."""
    if planned <= 0:
        return Verdict("no_plan")
    linked = [c for c in live if c.linked and c.has_revision]
    ok = sum(1 for c in linked if dr.rank(c.suitability) >= dr.rank(target))
    present = min(len(linked), planned)
    return Verdict(
        "complete" if ok >= planned else "incomplete",
        derived=True,
        expected=planned,
        present=present,
        ok=min(ok, planned),
    )


def headline(summary: dict[str, Any]) -> str:
    """English one-liner for logs and audit metadata (screens build theirs from the numbers)."""
    text = f"{summary.get('present', 0)} of {summary.get('expected', 0)}"
    missing = summary.get("missing") or []
    return text + (f", missing {', '.join(missing)}" if missing else "")


# ── generating and importing an expected list ───────────────────────────


def code_range(start: int, end: int, *, pad: int = 3, prefix: str = "", suffix: str = "") -> list[str]:
    """``001``..``012`` (or ``A-101``..``A-110`` with a prefix); refuses a reversed or oversized range."""
    if start < 0 or end < start:
        raise ValueError("range_invalid")
    if end - start + 1 > MAX_RANGE:
        raise ValueError("range_too_large")
    width = max(pad, 0)
    return [f"{prefix}{n:0{width}d}{suffix}" for n in range(start, end + 1)]


_HEADERS = {
    "code": ("code", "number", "sheet", "sheet_number", "no", "nr", "document", "document_number"),
    "title": ("title", "name", "description", "sheet_title"),
    "required_suitability": ("required_suitability", "suitability", "status", "required_status", "stage"),
    "due_date": ("due_date", "due", "date", "planned", "planned_date", "deadline"),
    "required": ("required", "mandatory"),
    "note": ("note", "notes", "remark", "comment"),
}
_FALSE = {"0", "no", "n", "false", "optional", "-"}
_SUITABILITY = re.compile(r"^(S0|S1|S2|S3|S4|S6|S7|A1|A2|A3|A4|A5)$")


@dataclass
class ImportResult:
    rows: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)


def _cell_date(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError("date_invalid")


def _header_map(header: Sequence[Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for idx, raw in enumerate(header):
        name = re.sub(r"[\s-]+", "_", str(raw or "").strip().lower())
        for key, names in _HEADERS.items():
            if name in names and key not in out:
                out[key] = idx
    return out


def rows_from_table(table: Iterable[Sequence[Any]]) -> ImportResult:
    """Read expected sheets from rows whose first row is a header naming at least the code column."""
    result = ImportResult()
    it = iter(table)
    header = next(it, None)
    cols = _header_map(header or [])
    if "code" not in cols:
        result.errors.append({"row": 1, "code": "import_no_code_column"})
        return result
    seen: set[str] = set()
    for line, raw in enumerate(it, start=2):
        if line - 1 > MAX_IMPORT_ROWS:
            result.errors.append({"row": line, "code": "import_too_many_rows"})
            break

        def cell(key: str, raw: Sequence[Any] = raw) -> Any:
            i = cols.get(key)
            return raw[i] if i is not None and i < len(raw) else None

        code_raw = cell("code")
        if isinstance(code_raw, float) and code_raw.is_integer():
            code_raw = int(code_raw)
        code = str(code_raw if code_raw is not None else "").strip()
        if not code:
            if any(v not in (None, "") for v in raw):
                result.errors.append({"row": line, "code": "import_code_invalid"})
            continue
        if len(code) > 255:
            result.errors.append({"row": line, "code": "import_code_invalid", "value": code[:40]})
            continue
        if seq_key(code) in seen:
            result.errors.append({"row": line, "code": "import_code_duplicate", "value": code})
            continue
        suit = str(cell("required_suitability") or "").strip().upper() or None
        if suit and not _SUITABILITY.match(suit):
            result.errors.append({"row": line, "code": "import_suitability_invalid", "value": suit})
            continue
        try:
            due = _cell_date(cell("due_date"))
        except ValueError:
            result.errors.append({"row": line, "code": "import_date_invalid", "value": str(cell("due_date"))})
            continue
        req = cell("required")
        seen.add(seq_key(code))
        result.rows.append(
            {
                "code": code,
                "title": str(cell("title") or "").strip()[:500],
                "required_suitability": suit,
                "due_date": due,
                "required": str(req).strip().lower() not in _FALSE if req not in (None, "") else True,
                "note": str(cell("note") or "").strip(),
            }
        )
    return result


def read_upload(filename: str, content: bytes) -> ImportResult:
    """CSV (comma or semicolon, UTF-8 with or without BOM) or XLSX, first sheet."""
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        try:
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception:
            return ImportResult(errors=[{"row": 0, "code": "import_unreadable"}])
        try:
            ws = wb.worksheets[0]
            return rows_from_table(ws.iter_rows(values_only=True, max_row=MAX_IMPORT_ROWS + 2))
        finally:
            wb.close()
    if name.endswith((".csv", ".txt")):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1252", errors="replace")
        first = text.split("\n", 1)[0]
        delimiter = ";" if first.count(";") > first.count(",") else ","
        return rows_from_table(csv.reader(io.StringIO(text), delimiter=delimiter))
    return ImportResult(errors=[{"row": 0, "code": "import_unreadable"}])


def missing_rows(verdict: dict[str, Any]) -> list[list[Any]]:
    """Rows of the missing-sheet export: every sheet that is not delivered as required."""
    out = []
    for s in verdict.get("sheets") or []:
        if s["state"] != "ok" or s["late"]:
            out.append(
                [
                    s["code"],
                    s["title"],
                    s["state"],
                    s["target"],
                    s.get("suitability") or "",
                    s.get("due_date") or "",
                    "yes" if s["late"] else "",
                ]
            )
    return out
