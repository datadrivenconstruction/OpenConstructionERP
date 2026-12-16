"""Read a CSV / XLSX quantity report and turn its rows into takeoff quantities.

Pure module: bytes in, plain dataclasses out, no database. The router layer
runs it in a worker thread (:func:`asyncio.to_thread`) because a large workbook
is CPU work.

Flow: :func:`read_tables` -> :func:`detect_header_row` -> :func:`suggest_columns`
-> the user confirms or edits a :class:`ImportMapping` -> :func:`parse_rows`.
Preview and commit both call :func:`parse_rows` on the same bytes, so what the
user approved is exactly what is written.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
import zipfile
from collections import Counter
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from functools import lru_cache
from typing import Any

from app.modules.takeoff.qty_parse import (
    DecimalStyle,
    Dimension,
    QtyParseError,
    fmt_decimal,
    infer_decimal_style,
    lookup_unit,
    parse_number,
    parse_quantity,
    split_header_unit,
)

MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 400 * 1024 * 1024
MAX_ROWS = 100_000
MAX_COLS = 120
MAX_CELL_CHARS = 2000
HEADER_SCAN_ROWS = 40

Cell = str | int | float | Decimal | None


class ImportFileError(ValueError):
    """The file cannot be read as a table. ``code`` is machine readable."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


# ── Reading ──────────────────────────────────────────────────────────────


@dataclass
class SheetTable:
    name: str
    rows: list[list[Cell]]
    #: unit spelled in the spreadsheet number format of a column (``0.00 "m²"``), by column index
    format_units: dict[int, str] = field(default_factory=dict)
    hidden: bool = False

    @property
    def width(self) -> int:
        return max((len(r) for r in self.rows), default=0)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sniff_format(filename: str, data: bytes) -> str:
    """``csv`` or ``xlsx``, decided by content first and the extension second."""
    if data[:4] == b"PK\x03\x04":
        return "xlsx"
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        raise ImportFileError("legacy_xls")
    name = filename.lower()
    if name.endswith((".xlsx", ".xlsm")):
        raise ImportFileError("bad_xlsx")
    if name.endswith((".csv", ".tsv", ".txt")):
        return "csv"
    raise ImportFileError("unsupported_format")


def read_tables(filename: str, data: bytes) -> list[SheetTable]:
    """Parse the upload into one or more sheets (a CSV has exactly one)."""
    if not data:
        raise ImportFileError("empty_file")
    if len(data) > MAX_FILE_BYTES:
        raise ImportFileError("file_too_large")
    fmt = sniff_format(filename, data)
    tables = _read_xlsx(data) if fmt == "xlsx" else [_read_csv(filename, data)]
    tables = [t for t in tables if t.rows]
    if not tables:
        raise ImportFileError("empty_file")
    return tables


def _decode_csv(data: bytes) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    # Legacy single-byte exports: Cyrillic if it reads as Cyrillic, else Western.
    as_cyr = data.decode("cp1251", errors="replace")
    letters = [c for c in as_cyr if c.isalpha()]
    if letters and sum("Ѐ" <= c <= "ӿ" for c in letters) / len(letters) > 0.3:
        return as_cyr
    return data.decode("cp1252", errors="replace")


def _sniff_delimiter(sample: str) -> str:
    lines = [ln for ln in sample.splitlines()[:30] if ln.strip()]
    best, best_score = ",", -1.0
    for delim in (",", ";", "\t", "|"):
        counts = [ln.count(delim) for ln in lines]
        if not counts or max(counts) == 0:
            continue
        mode, freq = Counter(counts).most_common(1)[0]
        score = mode * (freq / len(counts))
        if mode > 0 and score > best_score:
            best, best_score = delim, score
    return best


def _read_csv(filename: str, data: bytes) -> SheetTable:
    text = _decode_csv(data)
    delim = _sniff_delimiter(text[:20000])
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim)
    rows: list[list[Cell]] = []
    try:
        for raw in reader:
            if len(rows) >= MAX_ROWS:
                raise ImportFileError("too_many_rows")
            rows.append([_cell(v) for v in raw[:MAX_COLS]])
    except csv.Error as exc:
        raise ImportFileError("bad_csv", str(exc)) from exc
    _trim(rows)
    return SheetTable(name=re.sub(r"\.[A-Za-z0-9]+$", "", filename) or "CSV", rows=rows)


def _cell(value: object) -> Cell:
    if value is None:
        return None
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int | float | Decimal):
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()  # type: ignore[no-any-return]
    text = str(value).replace("\x00", "").strip()
    if len(text) > MAX_CELL_CHARS:
        text = text[:MAX_CELL_CHARS]
    return text or None


def _trim(rows: list[list[Cell]]) -> None:
    for row in rows:
        while row and row[-1] is None:
            row.pop()
    while rows and not rows[-1]:
        rows.pop()


_FORMAT_SCAN_ROWS = 200
_FMT_LITERAL = re.compile(r'"([^"]+)"|\\(.)')


def _format_unit(number_format: str | None) -> str | None:
    if not number_format or number_format == "General":
        return None
    for m in _FMT_LITERAL.finditer(number_format):
        lit = (m.group(1) or m.group(2) or "").strip()
        if lit and lookup_unit(lit) is not None:
            return lit
    return None


def _read_xlsx_fast(data: bytes) -> list[SheetTable] | None:
    """Streaming reader; ``None`` when the workbook needs the full reader instead."""
    from app.modules.takeoff import xlsx_fast  # noqa: PLC0415

    if not xlsx_fast.available():
        return None

    def too_many() -> Exception:
        return ImportFileError("too_many_rows")

    try:
        sheets = xlsx_fast.read_workbook(
            data,
            max_cols=MAX_COLS,
            max_rows=MAX_ROWS,
            format_scan_rows=_FORMAT_SCAN_ROWS,
            clean=_cell,
            unit_of_format=_format_unit,
            too_many_rows=too_many,
        )
    except xlsx_fast.FastXlsxUnsupported:
        return None
    tables = []
    for sh in sheets:
        rows = sh["rows"]
        _trim(rows)
        tables.append(
            SheetTable(
                name=sh["name"],
                rows=rows,
                format_units={c: max(v, key=v.get) for c, v in sh["votes"].items()},
                hidden=sh["hidden"],
            )
        )
    return tables


def _read_xlsx(data: bytes) -> list[SheetTable]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            total = sum(i.file_size for i in zf.infolist())
            if total > MAX_UNCOMPRESSED_BYTES:
                raise ImportFileError("file_too_large")
    except zipfile.BadZipFile as exc:
        raise ImportFileError("bad_xlsx") from exc
    fast = _read_xlsx_fast(data)
    if fast is not None:
        return fast
    try:
        from openpyxl import load_workbook  # noqa: PLC0415 - heavy import, only on this path

        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except ImportFileError:
        raise
    except Exception as exc:  # openpyxl raises a wide family on malformed files
        raise ImportFileError("bad_xlsx", str(exc)) from exc
    tables: list[SheetTable] = []
    try:
        for ws in wb.worksheets:
            rows: list[list[Cell]] = []
            fmt_votes: dict[int, Counter[str]] = {}
            # Padding every row to MAX_COLS made a 50k-row sheet build 6M empty cells.
            width = min(ws.max_column or MAX_COLS, MAX_COLS)
            # Cell objects (needed for number formats) cost ~10x a plain value in read-only
            # mode, and the unit vote only looks at the first rows, so the rest streams as values.
            for r_idx, row in enumerate(ws.iter_rows(max_col=width, max_row=_FORMAT_SCAN_ROWS)):
                if r_idx >= MAX_ROWS:
                    raise ImportFileError("too_many_rows")
                out: list[Cell] = []
                for c_idx, cell in enumerate(row):
                    value = _cell(getattr(cell, "value", None))
                    out.append(value)
                    if isinstance(value, int | float | Decimal):
                        unit = _format_unit(getattr(cell, "number_format", None))
                        if unit:
                            fmt_votes.setdefault(c_idx, Counter())[unit] += 1
                rows.append(out)
            if len(rows) >= _FORMAT_SCAN_ROWS:
                for r_idx, raw in enumerate(
                    ws.iter_rows(min_row=_FORMAT_SCAN_ROWS + 1, max_col=width, values_only=True),
                    start=_FORMAT_SCAN_ROWS,
                ):
                    if r_idx >= MAX_ROWS:
                        raise ImportFileError("too_many_rows")
                    rows.append([_cell(v) for v in raw])
            _trim(rows)
            hidden = getattr(ws, "sheet_state", "visible") != "visible"
            tables.append(
                SheetTable(
                    name=ws.title,
                    rows=rows,
                    format_units={c: v.most_common(1)[0][0] for c, v in fmt_votes.items()},
                    hidden=hidden,
                )
            )
    finally:
        wb.close()
    return tables


# ── Column detection ─────────────────────────────────────────────────────

ROLES = (
    "quantity",
    "length",
    "area",
    "volume",
    "count",
    "perimeter",
    "depth",
    "unit",
    "type",
    "condition",
    "label",
    "page",
    "document",
    "floor",
    "room",
    "deduction",
    "ignore",
)

# header words per role (folded, whole-token or phrase match). Several languages,
# no product or vendor names.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "quantity": (
        "quantity",
        "qty",
        "value",
        "measurement",
        "measured",
        "result",
        "amount",
        "quantities",
        "количество",
        "кол-во",
        "кол во",
        "объем работ",
        "menge",
        "cantidad",
        "quantite",
        "quantità",
        "quantita",
    ),
    "length": (
        "length",
        "len",
        "distance",
        "lineal",
        "linear",
        "run",
        "длина",
        "länge",
        "lange",
        "laenge",
        "longitud",
        "longueur",
        "lunghezza",
    ),
    "area": ("area", "surface", "площадь", "fläche", "flache", "flaeche", "área", "superficie", "superficie", "aire"),
    "volume": ("volume", "vol", "объем", "объём", "volumen", "volumen", "cubage"),
    "count": (
        "count",
        "number",
        "pieces",
        "pcs",
        "штуки",
        "шт",
        "anzahl",
        "stück",
        "stuck",
        "stueck",
        "cantidad de",
        "nombre",
        "numero",
    ),
    "perimeter": ("perimeter", "circumference", "периметр", "umfang", "perímetro", "perimetro", "périmètre"),
    "depth": (
        "depth",
        "thickness",
        "глубина",
        "толщина",
        "tiefe",
        "dicke",
        "profundidad",
        "espesor",
        "épaisseur",
        "profondeur",
    ),
    "unit": (
        "unit",
        "units",
        "uom",
        "unit of measure",
        "measure unit",
        "ед",
        "ед изм",
        "единица",
        "единицы",
        "einheit",
        "unidad",
        "unité",
        "unite",
        "unità",
    ),
    "condition": (
        "condition",
        "class",
        "category",
        "layer",
        "subject",
        "group",
        "trade",
        "tag",
        "item",
        "assembly",
        "раздел",
        "категория",
        "группа",
        "слой",
        "gruppe",
        "kategorie",
        "gewerk",
        "categoría",
        "categoria",
        "catégorie",
        "grupo",
    ),
    "label": (
        "description",
        "label",
        "comment",
        "comments",
        "text",
        "note",
        "notes",
        "annotation",
        "content",
        "name",
        "title",
        "описание",
        "комментарий",
        "примечание",
        "наименование",
        "bezeichnung",
        "beschreibung",
        "kommentar",
        "bemerkung",
        "descripción",
        "descripcion",
        "comentario",
        "désignation",
        "designation",
    ),
    "type": ("type", "measurement type", "markup type", "shape", "tool", "geometry", "kind", "тип", "typ", "tipo"),
    "page": (
        "page",
        "pg",
        "page number",
        "page no",
        "sheet",
        "sheet no",
        "sheet number",
        "sheet #",
        "лист",
        "страница",
        "seite",
        "blatt",
        "página",
        "pagina",
        "plan",
    ),
    "document": (
        "file",
        "filename",
        "file name",
        "document",
        "drawing",
        "drawing name",
        "plan name",
        "документ",
        "файл",
        "чертеж",
        "чертёж",
        "datei",
        "dokument",
        "zeichnung",
        "archivo",
        "plano",
    ),
    "floor": (
        "floor",
        "level",
        "storey",
        "story",
        "этаж",
        "уровень",
        "geschoss",
        "ebene",
        "etage",
        "planta",
        "nivel",
        "niveau",
        "étage",
    ),
    "room": (
        "room",
        "space",
        "zone",
        "помещение",
        "комната",
        "raum",
        "habitación",
        "habitacion",
        "pièce",
        "piece",
        "stanza",
    ),
    "deduction": (
        "deduction",
        "deduct",
        "void",
        "opening",
        "cutout",
        "cut out",
        "subtract",
        "вычет",
        "abzug",
        "deducción",
        "deduccion",
        "déduction",
    ),
}

_TYPE_WORDS: dict[Dimension, tuple[str, ...]] = {
    "area": (
        "polygon",
        "area",
        "rectangle",
        "rect",
        "closed",
        "space",
        "room",
        "surface",
        "region",
        "площадь",
        "fläche",
    ),
    "length": (
        "line",
        "polyline",
        "length",
        "distance",
        "linear",
        "segment",
        "path",
        "run",
        "wall",
        "длина",
        "länge",
        "linie",
    ),
    "count": ("count", "point", "symbol", "marker", "each", "stamp", "pin", "number", "шт", "anzahl", "stück"),
    "volume": ("volume", "cubic", "prism", "3d", "объем", "объём"),
}

_TOTAL_ROW = re.compile(
    r"^(grand\s+|sub\s*-?\s*)?(total|totals|sum|subtotal)s?\b|^(итого|всего|сумма|summe|gesamt|gesamtsumme|zwischensumme|total general|totale|importe total)\b",
    re.IGNORECASE,
)


_FOLD_SEP = re.compile(r"[\s_\-./:#]+")


@lru_cache(maxsize=16384)
def _fold(text: str) -> str:
    out = unicodedata.normalize("NFKC", text).lower().strip()
    out = _FOLD_SEP.sub(" ", out)
    return out.strip()


def _header_text(cell: Cell) -> str:
    if cell is None or isinstance(cell, int | float | Decimal):
        return ""
    return str(cell).strip()


def _header_roles(header: str) -> dict[str, float]:
    """Score every role against one header cell (0..1)."""
    folded = _fold(re.sub(r"[\(\[].*?[\)\]]", " ", header))
    if not folded:
        return {}
    tokens = set(folded.split())
    scores: dict[str, float] = {}
    for role, words in _SYNONYMS.items():
        best = 0.0
        for w in words:
            fw = _fold(w)
            if folded == fw:
                best = max(best, 1.0)
            elif " " in fw and fw in folded:
                best = max(best, 0.85)
            elif fw in tokens:
                best = max(best, 0.8 if len(tokens) == 1 else 0.7)
            elif len(fw) >= 5 and fw in folded:
                best = max(best, 0.5)
        if best:
            scores[role] = best
    return scores


def detect_header_row(rows: list[list[Cell]]) -> int:
    """1-based index of the header row. Skips title / metadata preambles."""
    best_idx, best_score = 0, -1.0
    for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        texts = [_header_text(c) for c in row]
        filled = [t for t in texts if t]
        if len(filled) < 2:
            continue
        score = 0.0
        for t in filled:
            roles = _header_roles(t)
            if roles:
                score += max(roles.values())
        # a header is text: penalise rows that are mostly numbers
        numeric = sum(isinstance(c, int | float | Decimal) for c in row)
        score -= numeric * 0.5
        # reward data below
        if i + 1 < len(rows) and any(isinstance(c, int | float | Decimal) or _looks_numeric(c) for c in rows[i + 1]):
            score += 0.25
        if score > best_score:
            best_idx, best_score = i, score
    if best_score <= 0:
        # no recognisable header words: the first row with at least two text cells
        for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
            if sum(1 for c in row if _header_text(c)) >= 2:
                return i + 1
        return 1
    return best_idx + 1


def _looks_numeric(cell: Cell) -> bool:
    if isinstance(cell, int | float | Decimal):
        return True
    if not isinstance(cell, str):
        return False
    try:
        parse_quantity(cell, style="dot")
        return True
    except QtyParseError:
        try:
            parse_quantity(cell, style="comma")
            return True
        except QtyParseError:
            return False


@dataclass
class ColumnSuggestion:
    index: int
    header: str
    role: str
    confidence: float
    samples: list[str]
    unit_hint: str | None = None  # from the header or the spreadsheet number format
    numeric_ratio: float = 0.0


def _column_cells(rows: list[list[Cell]], header_row: int, col: int, limit: int = 400) -> list[Cell]:
    out: list[Cell] = []
    for row in rows[header_row : header_row + limit]:
        out.append(row[col] if col < len(row) else None)
    return out


def _sample(cells: list[Cell], n: int = 5) -> list[str]:
    out: list[str] = []
    for c in cells:
        if c is None or c == "":
            continue
        out.append(str(c)[:60])
        if len(out) >= n:
            break
    return out


def suggest_columns(sheet: SheetTable, header_row: int) -> list[ColumnSuggestion]:
    """Guess a role per column from the header words and the cell contents."""
    rows = sheet.rows
    width = min(sheet.width, MAX_COLS)
    header = rows[header_row - 1] if 0 < header_row <= len(rows) else []
    candidates: list[tuple[float, int, str]] = []
    info: dict[int, ColumnSuggestion] = {}
    for col in range(width):
        head = _header_text(header[col]) if col < len(header) else ""
        cells = _column_cells(rows, header_row, col)
        filled = [c for c in cells if c is not None and c != ""]
        numeric = sum(1 for c in filled if _looks_numeric(c))
        ratio = numeric / len(filled) if filled else 0.0
        unit_hit = sum(1 for c in filled if isinstance(c, str) and lookup_unit(c) is not None)
        unit_ratio = unit_hit / len(filled) if filled else 0.0
        hint = split_header_unit(head) if head else None
        if hint is None:
            hint = sheet.format_units.get(col)
        info[col] = ColumnSuggestion(col, head, "ignore", 0.0, _sample(cells), hint, ratio)

        roles = _header_roles(head) if head else {}
        for role, score in roles.items():
            conf = score
            if role in ("quantity", "length", "area", "volume", "count", "perimeter", "depth"):
                conf *= 0.5 + 0.5 * ratio
            if role in ("quantity", "length", "area", "volume", "count", "perimeter", "depth") and ratio < 0.4:
                conf *= 0.3
            if role == "unit":
                conf = max(conf * (0.4 + 0.6 * unit_ratio), conf * 0.5)
            if role == "page" and ratio < 0.5 and filled:
                role_alt = "document"
                candidates.append((score * 0.6, col, role_alt))
                continue
            if role == "type":
                vocab = _type_ratio(filled)
                conf *= 0.4 + 0.6 * vocab
            candidates.append((conf, col, role))
        # content-only evidence for columns without a helpful header
        if not roles or max(roles.values()) < 0.6:
            if filled and unit_ratio >= 0.7:
                candidates.append((0.55 + 0.3 * unit_ratio, col, "unit"))
            if filled and _type_ratio(filled) >= 0.7:
                candidates.append((0.5, col, "type"))
            if filled and ratio >= 0.8 and not roles:
                candidates.append((0.3 + 0.2 * ratio, col, "quantity"))
            if filled and ratio < 0.2 and len(set(map(str, filled))) < max(2, len(filled) // 2):
                candidates.append((0.3, col, "condition"))

    taken_cols: set[int] = set()
    taken_roles: set[str] = set()
    for conf, col, role in sorted(candidates, key=lambda t: (-t[0], t[1])):
        if col in taken_cols or role in taken_roles or conf < 0.25:
            continue
        info[col].role = role
        info[col].confidence = round(min(conf, 1.0), 2)
        taken_cols.add(col)
        taken_roles.add(role)
    return [info[c] for c in range(width)]


def _type_ratio(cells: list[Cell]) -> float:
    if not cells:
        return 0.0
    words = {w for ws in _TYPE_WORDS.values() for w in ws}
    hit = sum(1 for c in cells if isinstance(c, str) and _fold(c) in words)
    return hit / len(cells)


# ── Mapping and row parsing ──────────────────────────────────────────────

DEFAULT_UNITS: dict[str, str] = {"length": "m", "area": "m2", "volume": "m3", "count": "pcs"}
_DIM_TYPE = {"length": "distance", "area": "area", "volume": "volume", "count": "count"}
_DIM_PRIORITY: tuple[str, ...] = ("volume", "area", "length", "count")
FILL_DOWN_ROLES = ("condition", "page", "floor", "room", "document")


@dataclass
class ImportMapping:
    """What the user confirmed in the wizard. Plain data so it round-trips as JSON."""

    sheet: str | None = None
    header_row: int = 1
    columns: dict[int, str] = field(default_factory=dict)  # column index -> role
    decimal_style: str = "auto"  # auto | dot | comma (applies to every numeric column)
    default_units: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_UNITS))
    skip_totals: bool = True
    fill_down: bool = True
    negative_as_deduction: bool = False
    default_page: int = 1

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ImportMapping:
        cols_raw = raw.get("columns") or {}
        cols: dict[int, str] = {}
        for k, v in cols_raw.items():
            try:
                idx = int(k)
            except (TypeError, ValueError):
                continue
            if v in ROLES and v != "ignore" and 0 <= idx < MAX_COLS:
                cols[idx] = v
        units = dict(DEFAULT_UNITS)
        for dim, unit in (raw.get("default_units") or {}).items():
            info = lookup_unit(unit)
            if dim in units and info is not None and info.dimension == dim:
                units[dim] = str(unit)
        style = raw.get("decimal_style", "auto")
        return cls(
            sheet=raw.get("sheet"),
            header_row=max(1, int(raw.get("header_row") or 1)),
            columns=cols,
            decimal_style=style if style in ("auto", "dot", "comma") else "auto",
            default_units=units,
            skip_totals=bool(raw.get("skip_totals", True)),
            fill_down=bool(raw.get("fill_down", True)),
            negative_as_deduction=bool(raw.get("negative_as_deduction", False)),
            default_page=max(1, int(raw.get("default_page") or 1)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "sheet": self.sheet,
            "header_row": self.header_row,
            "columns": {str(k): v for k, v in sorted(self.columns.items())},
            "decimal_style": self.decimal_style,
            "default_units": dict(self.default_units),
            "skip_totals": self.skip_totals,
            "fill_down": self.fill_down,
            "negative_as_deduction": self.negative_as_deduction,
            "default_page": self.default_page,
        }


@dataclass
class Issue:
    code: str
    detail: str = ""


@dataclass
class ImportRow:
    row_no: int  # 1-based row in the source sheet
    status: str  # ok | warning | skipped | error
    issues: list[Issue] = field(default_factory=list)
    dimension: str | None = None
    type: str | None = None  # distance | area | volume | count
    value: Decimal | None = None  # canonical metric value (count: whole number)
    unit: str | None = None  # canonical unit
    source_text: str = ""
    source_unit: str | None = None
    unit_assumed: bool = False
    condition: str = ""
    label: str = ""
    page: int | None = None
    document: str = ""
    floor: str = ""
    room: str = ""
    perimeter: Decimal | None = None
    depth: Decimal | None = None
    is_deduction: bool = False
    secondary: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["value"] = fmt_decimal(self.value) if self.value is not None else None
        d["perimeter"] = fmt_decimal(self.perimeter) if self.perimeter is not None else None
        d["depth"] = fmt_decimal(self.depth) if self.depth is not None else None
        return d


@dataclass
class ParseResult:
    rows: list[ImportRow]
    styles: dict[int, tuple[DecimalStyle, bool]]  # column -> (style, certain)
    stats: dict[str, Any]

    def digest(self, mapping: ImportMapping, file_sha: str) -> str:
        h = hashlib.sha256()
        h.update(file_sha.encode())
        h.update(repr(sorted(mapping.to_dict().items(), key=lambda kv: kv[0])).encode())
        for r in self.rows:
            if r.status in ("ok", "warning"):
                h.update(f"{r.row_no}|{r.type}|{r.value}|{r.condition}|{r.page}|{r.is_deduction}".encode())
        return h.hexdigest()[:32]


def _text(cell: Cell) -> str:
    if cell is None:
        return ""
    if isinstance(cell, float) and cell.is_integer():
        return str(int(cell))
    return str(cell).strip()


def _is_total_row(row: list[Cell], skip_cols: set[int]) -> bool:
    seen = 0
    for i, c in enumerate(row):
        if i in skip_cols or not isinstance(c, str) or not c.strip():
            continue
        if _TOTAL_ROW.match(_fold(c)):
            return True
        seen += 1
        if seen >= 3:
            break
    return False


def _type_dimension(text: str) -> Dimension | None:
    folded = _fold(text)
    if not folded:
        return None
    for dim, words in _TYPE_WORDS.items():
        if folded in words:
            return dim
    for dim, words in _TYPE_WORDS.items():
        if any(w in folded.split() for w in words):
            return dim
    return None


def _truthy(text: str) -> bool:
    return _fold(text) in {
        "1",
        "true",
        "yes",
        "y",
        "x",
        "да",
        "ja",
        "si",
        "sí",
        "oui",
        "deduct",
        "deduction",
        "void",
        "opening",
        "abzug",
    }


def parse_rows(sheet: SheetTable, mapping: ImportMapping) -> ParseResult:
    """Apply ``mapping`` to every data row. Never raises on a bad row: it is reported."""
    rows = sheet.rows
    role_cols: dict[str, int] = {}
    for col, role in mapping.columns.items():
        role_cols.setdefault(role, col)  # first column wins when a role is mapped twice
    header = rows[mapping.header_row - 1] if 0 < mapping.header_row <= len(rows) else []
    data_rows = rows[mapping.header_row :]
    mapped_cols = set(mapping.columns)

    qty_roles = [r for r in ("quantity", "volume", "area", "length", "count") if r in role_cols]
    styles: dict[int, tuple[DecimalStyle, bool]] = {}
    for role in qty_roles + ["perimeter", "depth"]:
        if role not in role_cols:
            continue
        col = role_cols[role]
        samples = [_text(r[col]) for r in data_rows if col < len(r) and isinstance(r[col], str)]
        if mapping.decimal_style in ("dot", "comma"):
            styles[col] = (mapping.decimal_style, True)  # type: ignore[assignment]
        else:
            styles[col] = infer_decimal_style(samples)
    # one convention for the whole sheet when columns disagree is a real
    # export being inconsistent; keep it per column.

    def col_unit_hint(role: str) -> str | None:
        col = role_cols.get(role)
        if col is None:
            return None
        head = _header_text(header[col]) if col < len(header) else ""
        return split_header_unit(head) or sheet.format_units.get(col)

    out: list[ImportRow] = []
    carry: dict[str, str] = {}
    carry_page: int | None = None
    for offset, row in enumerate(data_rows):
        row_no = mapping.header_row + offset + 1
        if not any(c is not None and c != "" for c in row):
            continue
        item = ImportRow(row_no=row_no, status="ok")

        def get(role: str, _row: list[Cell] = row) -> Cell:
            col = role_cols.get(role)
            return _row[col] if col is not None and col < len(_row) else None

        if mapping.skip_totals and _is_total_row(row, set()):
            item.status = "skipped"
            item.issues.append(Issue("total_row"))
            out.append(item)
            continue

        # ── categorical fields with fill-down ──
        for role in ("condition", "floor", "room", "document"):
            val = _text(get(role))
            if not val and mapping.fill_down and role in carry:
                val = carry[role]
            elif val:
                carry[role] = val
            setattr(item, role, val)
        item.label = _text(get("label"))[:500]
        page_cell = get("page")
        if page_cell is not None and page_cell != "":
            try:
                page_val = int(parse_number(_text(page_cell), "dot"))
                if page_val >= 1:
                    item.page = page_val
                    carry_page = page_val
                else:
                    item.issues.append(Issue("bad_page", _text(page_cell)))
            except QtyParseError:
                item.issues.append(Issue("bad_page", _text(page_cell)))
        elif mapping.fill_down and carry_page is not None and "page" in role_cols:
            item.page = carry_page
        if item.page is None:
            item.page = mapping.default_page

        unit_cell = _text(get("unit"))
        type_text = _text(get("type"))
        type_dim = _type_dimension(type_text) if type_text else None

        # ── find the quantity ──
        found: list[tuple[str, Any]] = []  # (role, ParsedQuantity)
        errors: list[Issue] = []
        for role in qty_roles:
            cell = get(role)
            if cell is None or cell == "":
                continue
            style = styles.get(role_cols[role], ("dot", False))[0]
            role_dim: str | None = None if role == "quantity" else role
            hint = unit_cell or col_unit_hint(role)
            default_unit = None
            if role_dim:
                default_unit = mapping.default_units.get(role_dim)
            elif type_dim:
                default_unit = mapping.default_units.get(type_dim)
            try:
                pq = parse_quantity(cell, style=style, default_unit=default_unit, unit_hint=hint)
            except QtyParseError as exc:
                errors.append(Issue(exc.code, _text(cell)))
                continue
            dim = pq.dimension
            if role_dim and dim is not None and dim != role_dim:
                errors.append(Issue("unit_dim_mismatch", f"{role}:{pq.source_unit}"))
                continue
            found.append((role, pq))

        if not found:
            if errors:
                item.status = "error"
                item.issues.extend(errors)
            else:
                item.status = "skipped"
                item.issues.append(Issue("no_quantity"))
            out.append(item)
            continue

        # primary quantity: by dimension priority, generic column first when it has a unit
        primary_role, primary = found[0]
        dims = {r: (p.dimension or (r if r != "quantity" else None)) for r, p in found}
        best = None
        for dim in _DIM_PRIORITY:
            for r, _p in found:
                if dims[r] == dim:
                    best = (r, _p)
                    break
            if best:
                break
        if best:
            primary_role, primary = best
        dim = primary.dimension or (primary_role if primary_role != "quantity" else type_dim)
        if dim is None:
            item.status = "error"
            item.issues.append(Issue("unit_missing", primary.source_text))
            out.append(item)
            continue
        if type_dim and type_dim != dim and primary_role == "quantity":
            item.status = "error"
            item.issues.append(Issue("type_unit_mismatch", f"{type_text}/{primary.source_unit}"))
            out.append(item)
            continue
        item.dimension = dim
        item.type = _DIM_TYPE[dim]
        item.source_text = primary.source_text
        item.source_unit = primary.source_unit
        item.unit_assumed = primary.unit_assumed or primary.dimension is None
        value = primary.value
        item.unit = {"length": "m", "area": "m2", "volume": "m3", "count": "pcs"}[dim]
        if primary.unit_assumed or primary.dimension is None:
            item.issues.append(Issue("unit_assumed", item.source_unit or item.unit))
        # secondary values are kept for the audit trail; a length beside an area is its perimeter
        for r, p in found:
            if (r, p) == (primary_role, primary):
                continue
            item.secondary[r] = f"{fmt_decimal(p.value)} {p.unit or ''}".strip()
            if dim == "area" and (r == "length" or p.dimension == "length") and item.perimeter is None:
                item.perimeter = p.value
        for role, target in (("perimeter", "perimeter"), ("depth", "depth")):
            cell = get(role)
            if cell is None or cell == "":
                continue
            style = styles.get(role_cols[role], ("dot", False))[0]
            try:
                pq = parse_quantity(
                    cell, style=style, default_unit=mapping.default_units.get("length"), unit_hint=col_unit_hint(role)
                )
            except QtyParseError as exc:
                item.issues.append(Issue(f"bad_{role}", exc.code))
                continue
            if pq.dimension not in (None, "length"):
                item.issues.append(Issue(f"bad_{role}", "unit_dim_mismatch"))
                continue
            setattr(item, target, pq.value)

        ded_cell = _text(get("deduction"))
        deduction = bool(ded_cell) and _truthy(ded_cell)
        if value < 0:
            if mapping.negative_as_deduction and dim == "area":
                value = -value
                deduction = True
            else:
                item.status = "error"
                item.issues.append(Issue("negative_value", primary.source_text))
                out.append(item)
                continue
        if value == 0:
            item.status = "skipped"
            item.issues.append(Issue("zero_quantity"))
            out.append(item)
            continue
        if dim == "count":
            if value != value.to_integral_value():
                item.status = "error"
                item.issues.append(Issue("count_fraction", primary.source_text))
                out.append(item)
                continue
            value = value.to_integral_value()
        if deduction and dim != "area":
            item.issues.append(Issue("deduction_ignored", dim))
            deduction = False
        item.value = value
        item.is_deduction = deduction

        if errors:  # another quantity column failed while this one parsed
            item.issues.extend(errors)
        if not item.condition:
            item.issues.append(Issue("no_condition"))
        if item.issues:
            item.status = "warning"
        out.append(item)

    return ParseResult(rows=out, styles=styles, stats=_stats(out, styles, role_cols))


def _stats(
    rows: list[ImportRow], styles: dict[int, tuple[DecimalStyle, bool]], role_cols: dict[str, int]
) -> dict[str, Any]:
    by_status = Counter(r.status for r in rows)
    totals: dict[str, Decimal] = {"length": Decimal(0), "area": Decimal(0), "volume": Decimal(0), "count": Decimal(0)}
    for r in rows:
        if r.status in ("ok", "warning") and r.value is not None and r.dimension:
            sign = -1 if r.is_deduction else 1
            totals[r.dimension] += sign * r.value
    issue_counts = Counter(i.code for r in rows for i in r.issues)
    return {
        "rows": len(rows),
        "ok": by_status.get("ok", 0),
        "warning": by_status.get("warning", 0),
        "skipped": by_status.get("skipped", 0),
        "error": by_status.get("error", 0),
        "importable": by_status.get("ok", 0) + by_status.get("warning", 0),
        "totals": {k: fmt_decimal(v) for k, v in totals.items()},
        "issues": dict(issue_counts),
        "ambiguous_columns": [c for c, (_s, certain) in styles.items() if not certain],
    }


def condition_summary(rows: list[ImportRow]) -> list[dict[str, Any]]:
    """Distinct condition names with row counts and per-dimension totals."""
    agg: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r.status not in ("ok", "warning") or r.value is None or r.dimension is None:
            continue
        name = r.condition.strip()
        slot = agg.setdefault(name, {"name": name, "rows": 0, "dimensions": Counter(), "totals": {}})
        slot["rows"] += 1
        slot["dimensions"][r.dimension] += 1
        sign = -1 if r.is_deduction else 1
        slot["totals"][r.dimension] = slot["totals"].get(r.dimension, Decimal(0)) + sign * r.value
    result = []
    for slot in sorted(agg.values(), key=lambda s: (-s["rows"], s["name"].lower())):
        result.append(
            {
                "name": slot["name"],
                "rows": slot["rows"],
                "dimension": slot["dimensions"].most_common(1)[0][0],
                "totals": {k: fmt_decimal(v) for k, v in slot["totals"].items()},
            }
        )
    return result
