"""Streaming XLSX value reader for large quantity reports.

openpyxl builds a descriptor object per cell and per shared string, which makes a
50k-row sheet take tens of seconds. A takeoff import only needs cell values, the
sheet names and visibility, and the number format of the first rows (for unit
hints), so this reads the OOXML parts directly with lxml's C parser.

It is deliberately strict about what it understands: anything unexpected raises
:class:`FastXlsxUnsupported` and the caller falls back to openpyxl, so a file is
never read worse than before, only faster when it is an ordinary workbook.
External entities and network access are disabled in the parser.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

try:
    from lxml import etree
except ImportError:  # pragma: no cover - lxml is a declared dependency
    etree = None  # type: ignore[assignment]

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
_C, _ROW, _V, _IS, _T, _SI, _SHEET = (f"{{{NS}}}{n}" for n in ("c", "row", "v", "is", "t", "si", "sheet"))

_BUILTIN_DATE_IDS = frozenset([*range(14, 23), *range(27, 37), *range(45, 48), *range(50, 59)])
_DATE_TOKEN = re.compile(r"(?<![\\_])[ymdhs]", re.IGNORECASE)
_QUOTED_OR_BRACKET = re.compile(r'"[^"]*"|\[[^\]]*\]|\\.')


class FastXlsxUnsupported(Exception):
    """The workbook uses something this reader does not model; use the full reader."""


def available() -> bool:
    return etree is not None


def _parser() -> Any:
    return etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, remove_blank_text=False)


def _iterparse(zf: zipfile.ZipFile, name: str, tag: str | None = None) -> Any:
    try:
        raw = zf.open(name)
    except KeyError as exc:
        raise FastXlsxUnsupported(name) from exc
    return etree.iterparse(raw, events=("end",), tag=tag, resolve_entities=False, no_network=True, huge_tree=False)


def _is_date_format(code: str | None, num_fmt_id: int) -> bool:
    if num_fmt_id in _BUILTIN_DATE_IDS:
        return True
    if not code or code == "General":
        return False
    return bool(_DATE_TOKEN.search(_QUOTED_OR_BRACKET.sub("", code)))


def _letters_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


# every column name up to ZZ; wider references (never imported anyway) fall through to the slow path
_COLS = {
    **{chr(65 + i): i for i in range(26)},
    **{chr(65 + i) + chr(65 + j): 26 * (i + 1) + j for i in range(26) for j in range(26)},
}
_DIGITS = "0123456789"


def _shared_strings(zf: zipfile.ZipFile, clean: Callable[[object], Any]) -> list[Any]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    out: list[Any] = []
    for _ev, si in _iterparse(zf, "xl/sharedStrings.xml", _SI):
        # phonetic runs (rPh) are not part of the displayed text
        parts = [t.text or "" for t in si.iter(_T) if t.getparent().tag != f"{{{NS}}}rPh"]
        out.append(clean("".join(parts)))  # cleaned once per distinct string, not once per cell
        si.clear()
    return out


def _styles(zf: zipfile.ZipFile) -> tuple[list[str | None], list[bool]]:
    """Per cell-format index: the number format code and whether it is a date format."""
    if "xl/styles.xml" not in zf.namelist():
        return [], []
    custom: dict[int, str] = {}
    xfs: list[int] = []
    in_cell_xfs = False
    for ev, el in etree.iterparse(
        zf.open("xl/styles.xml"), events=("start", "end"), resolve_entities=False, no_network=True, huge_tree=False
    ):
        tag = el.tag
        if ev == "start" and tag == f"{{{NS}}}cellXfs":
            in_cell_xfs = True
        elif ev == "end":
            if tag == f"{{{NS}}}numFmt":
                custom[int(el.get("numFmtId", "0"))] = el.get("formatCode", "")
            elif tag == f"{{{NS}}}cellXfs":
                in_cell_xfs = False
            elif in_cell_xfs and tag == f"{{{NS}}}xf":
                xfs.append(int(el.get("numFmtId", "0")))
    codes = [custom.get(i) for i in xfs]
    return codes, [_is_date_format(c, i) for c, i in zip(codes, xfs, strict=True)]


def _sheets(zf: zipfile.ZipFile) -> tuple[list[tuple[str, str, bool]], bool]:
    root = etree.fromstring(zf.read("xl/workbook.xml"), _parser())
    if root.tag != f"{{{NS}}}workbook":
        raise FastXlsxUnsupported("strict or unknown workbook namespace")
    date1904 = False
    props = root.find(f"{{{NS}}}workbookPr")
    if props is not None and props.get("date1904") in ("1", "true"):
        date1904 = True
    rels = etree.fromstring(zf.read("xl/_rels/workbook.xml.rels"), _parser())
    targets = {r.get("Id"): r.get("Target") for r in rels.iter(f"{{{NS_PKG_REL}}}Relationship")}
    out: list[tuple[str, str, bool]] = []
    for sh in root.iter(_SHEET):
        target = targets.get(sh.get(f"{{{NS_R}}}id"))
        if not target:
            raise FastXlsxUnsupported("sheet without a part")
        path = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
        out.append((sh.get("name", ""), path, sh.get("state", "visible") != "visible"))
    return out, date1904


def _serial_to_iso(value: float, date1904: bool) -> str:
    epoch = datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 30)
    try:
        dt = epoch + timedelta(days=value)
    except OverflowError as exc:
        raise FastXlsxUnsupported("date out of range") from exc
    if 0 <= value < 1:
        return dt.time().isoformat()
    return dt.isoformat()


def read_workbook(
    data: bytes,
    *,
    max_cols: int,
    max_rows: int,
    format_scan_rows: int,
    clean: Callable[[object], Any],
    unit_of_format: Callable[[str | None], str | None],
    too_many_rows: Callable[[], Exception],
) -> list[dict[str, Any]]:
    """Return ``[{name, rows, format_votes, hidden}]`` for every sheet, or raise FastXlsxUnsupported."""
    if etree is None:
        raise FastXlsxUnsupported("lxml missing")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return _read(zf, max_cols, max_rows, format_scan_rows, clean, unit_of_format, too_many_rows)
    except FastXlsxUnsupported:
        raise
    except (etree.XMLSyntaxError, KeyError, ValueError, zipfile.BadZipFile, IndexError) as exc:
        if hasattr(exc, "code"):  # the caller's own refusal (row cap), not a parse problem
            raise
        raise FastXlsxUnsupported(str(exc)) from exc


def _read(zf, max_cols, max_rows, format_scan_rows, clean, unit_of_format, too_many_rows):  # noqa: ANN001, ANN202
    sheets, date1904 = _sheets(zf)
    strings = _shared_strings(zf, clean)
    codes, is_date = _styles(zf)
    result: list[dict[str, Any]] = []
    for name, path, hidden in sheets:
        rows: list[list[Any]] = []
        votes: dict[int, dict[str, int]] = {}
        for _ev, row in _iterparse(zf, path, _ROW):
            r_no = int(row.get("r") or len(rows) + 1)
            if r_no > max_rows:
                raise too_many_rows()
            while len(rows) < r_no - 1:
                rows.append([])
            out: list[Any] = []
            col = 0
            for c in row:
                if c.tag != _C:
                    continue
                ref = c.get("r")
                if ref:
                    letters = ref.rstrip(_DIGITS)
                    idx = _COLS.get(letters)
                    if idx is None:
                        idx = _letters_index(letters)
                    if idx >= max_cols:
                        continue
                    if idx > col:
                        out.extend([None] * (idx - col))
                    col = idx
                elif col >= max_cols:
                    continue
                t = c.get("t")
                text = c.findtext(_V)
                value: Any = None
                if t == "s":
                    value = strings[int(text)] if text is not None else None
                elif t == "inlineStr":
                    is_el = c.find(_IS)
                    value = clean("".join(x.text or "" for x in is_el.iter(_T))) if is_el is not None else None
                elif t == "b":
                    value = "TRUE" if text in ("1", "true") else "FALSE"
                elif t in ("str", "e", "d"):
                    value = clean(text) if text is not None else None
                elif text is not None and text != "":
                    s = c.get("s")
                    s_idx = int(s) if s else 0
                    if "." in text or "E" in text or "e" in text:
                        num: float | int = float(text)
                    else:
                        num = int(text)
                    if s_idx < len(is_date) and is_date[s_idx]:
                        value = _serial_to_iso(float(num), date1904)
                    else:
                        value = num
                        if r_no <= format_scan_rows and s_idx < len(codes):
                            unit = unit_of_format(codes[s_idx])
                            if unit:
                                votes.setdefault(col, {}).setdefault(unit, 0)
                                votes[col][unit] += 1
                out.append(value)
                col += 1
            rows.append(out)
            row.clear()
        result.append({"name": name, "rows": rows, "votes": votes, "hidden": hidden})
    return result
