# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""FIEBDC-3 / BC3 BOQ importer (Spain + Hispanophone LATAM).

FIEBDC (Formato de Intercambio Estándar para Bases de Datos de
Construcción) version 3 - the de-facto BOQ exchange format used across
Spain, Mexico, Argentina, Chile, Peru, Colombia and most of LATAM.
Mandated by AENOR for Spanish public tenders. Specification:
http://www.fiebdc.es/

Records are pipe-delimited (``|``), one logical record per ``~``-prefixed
header. The records the importer cares about:

* ``~V`` - Property record (file metadata, exporter version, currency).
* ``~K`` - Coefficient record (global tax / overhead factors). Captured
  in metadata, not applied to unit rates.
* ``~C`` - Concept record. The core BOQ position. Field indices matter
  here and are worth stating rather than drawing, because a file whose
  fields land one place over parses without an error and imports a date
  as a unit rate. Counting from zero after the ``~C`` header:
  ``0`` CODE, ``1`` UNIT, ``2`` SUMMARY, ``3`` PRICE, ``6`` TYPE, with
  the date subfields in between. ``TYPE`` is ``0`` for partidas (work
  items), ``1`` for capítulos (chapter / section), ``3`` for the obra
  root and other aggregates. A file that carries no type that far along
  falls back to the shape of the code, since a capítulo code
  conventionally ends in ``#``. Our own exporter writes this same
  layout, so an exported budget re-imports.
* ``~D`` - Decomposition record. Parent → children, each child a
  ``code\\factor\\yield`` triplet. The parent set tells a concept that other
  concepts decompose into from a partida. The components of a partida
  (labour, machinery, materials, auxiliary items) become the position's
  ``metadata["resources"]``, quantity ``factor x yield``, priced from the
  child's own ``~C``; a concept that only ever appears as such a component
  is a resource and is not imported as a bill line.
* ``~T`` - Extended text record (long description for a concept).
* ``~M`` - Measurement record.
  ``~M|PARENT\\CHILD|POSITION|TOTAL|{TYPE\\COMMENT\\UNITS\\LENGTH\\WIDTH\\HEIGHT\\}|LABEL|``.
  TOTAL is the item quantity; the lines become the position's measurement
  sheet (``metadata["measurement"]``). Subtotal lines (type 1 and 2) are
  not additive and are left out of the sheet.

Encoding: the fifth field of ``~V`` (JUEGO_CARACTERES) names the character
set, ``850`` or ``437`` for the MS-DOS code pages, ``ANSI`` for Windows-1252,
``UTF-8`` in the newer revisions, and empty for the default 850. See
:func:`_decode_bc3` for how the declaration and the bytes are weighed.

Line continuation: a logical record may wrap across multiple physical
lines. The convention is "anything not starting with ``~`` is a
continuation of the previous record". We rejoin before parsing.
"""

from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, ClassVar

from app.modules.boq.importers._base import (
    ImportedBOQ,
    ImportedPosition,
    ImporterParseError,
)
from app.modules.boq.importers._encoding import decode_text_bytes, safe_float, wide_bom_codec

logger = logging.getLogger(__name__)

_PCT = "%"


# FIEBDC-3 record header prefixes (always at column 0).
_HDR_VERSION = "~V"
_HDR_COEFFICIENTS = "~K"
_HDR_CONCEPT = "~C"
_HDR_DECOMPOSITION = "~D"
_HDR_TEXT = "~T"
_HDR_MEASUREMENT = "~M"
# Records that point at files (graphics ``~G``, documents ``~F``). The bill
# keeps no attachment from a BC3, so each is reported as skipped.
_ATTACHMENT_HEADERS: frozenset[str] = frozenset({"~G", "~F"})
_HDR_DATA_CONFIG = "~DC"

# Concept type → semantic role.
#  0  - partida (work item / position)
#  1  - capítulo (section / chapter)
#  3  - agrupador (aggregator - generally treated as a section)
_CONCEPT_TYPE_PARTIDA = "0"
_CONCEPT_TYPE_CAPITULO = "1"


# JUEGO_CARACTERES spellings → (canonical token, Python codec).
_CHARSET_TOKENS: dict[str, tuple[str, str]] = {
    "850": ("850", "cp850"),
    "CP850": ("850", "cp850"),
    "437": ("437", "cp437"),
    "CP437": ("437", "cp437"),
    "ANSI": ("ANSI", "cp1252"),
    "1252": ("ANSI", "cp1252"),
    "CP1252": ("ANSI", "cp1252"),
    "WINDOWS-1252": ("ANSI", "cp1252"),
    "WIN1252": ("ANSI", "cp1252"),
    "UTF-8": ("UTF-8", "utf-8"),
    "UTF8": ("UTF-8", "utf-8"),
    "ISO-8859-1": ("ISO-8859-1", "latin-1"),
    "8859-1": ("ISO-8859-1", "latin-1"),
}
_CODEC_BY_TOKEN: dict[str, str] = dict(_CHARSET_TOKENS.values())

# The JUEGO_CARACTERES field is the fifth after ``~V``. Our own exporter and
# some others put it one or two fields later, so those are read when the
# fifth holds no charset.
_CHARSET_FIELD = 4
_CHARSET_FIELD_FALLBACKS = (5, 6, 7)

# The letters a Spanish budget is written in, which tell code page 850 from
# Windows-1252 when the header names neither: each decodes the other's
# accented vowels into box drawings and currency signs.
_SPANISH_LETTERS = frozenset("áéíóúñüÁÉÍÓÚÑÜ¿¡ºª")


def declared_bc3_charset(content: bytes) -> str | None:
    """The charset the file's ``~V`` record declares, as a canonical token.

    Returns ``"850"``, ``"437"``, ``"ANSI"``, ``"UTF-8"`` or ``"ISO-8859-1"``,
    ``""`` when there is a ``~V`` record that names none (the field is empty
    or holds something else), and ``None`` when there is no ``~V`` record.
    The record is ASCII up to its free-text fields, so the bytes are read as
    Latin-1, which cannot fail.
    """
    head = content[:8192]
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:]
    text = head.decode("latin-1")
    for line in text.splitlines():
        stripped = line.lstrip()
        if not stripped.startswith(_HDR_VERSION):
            continue
        fields = [field.strip().upper() for field in stripped.split("|")[1:]]
        for index in (_CHARSET_FIELD, *_CHARSET_FIELD_FALLBACKS):
            if index < len(fields) and fields[index] in _CHARSET_TOKENS:
                return _CHARSET_TOKENS[fields[index]][0]
        return ""
    return None


def _spanish_score(text: str) -> int:
    return sum(1 for char in text if char in _SPANISH_LETTERS)


def _decode_bc3(content: bytes) -> tuple[str, str, str | None]:
    """Decode a BC3 upload. Returns ``(text, codec used, declared charset)``.

    In order:

    * A byte-order mark names the encoding outright.
    * Bytes that are valid UTF-8 and not plain ASCII are UTF-8 whatever the
      header says: text in a single-byte code page with accented letters is
      almost never valid UTF-8, and a converted file often keeps its old
      header.
    * A declared charset decodes the file.
    * With none declared, code page 850 (the standard's default) and
      Windows-1252 (what most Windows programs write without saying so) are
      both tried, and the one that reads more Spanish letters wins, ties to
      Windows-1252. Code page 437 is never guessed.
    * The shared probe of :func:`decode_text_bytes` is the last resort.
    """
    declared = declared_bc3_charset(content)
    if content.startswith(b"\xef\xbb\xbf") or wide_bom_codec(content) is not None:
        text, used = decode_text_bytes(content)
        return text, used, declared
    if not content.isascii():
        try:
            return content.decode("utf-8"), "utf-8", declared
        except UnicodeDecodeError:
            pass
    codec = _CODEC_BY_TOKEN.get(declared or "")
    if codec is not None:
        try:
            return content.decode(codec), codec, declared
        except UnicodeDecodeError:
            pass
    else:
        candidates: list[tuple[int, int, str, str]] = []
        for rank, guess in enumerate(("cp1252", "cp850")):
            try:
                decoded = content.decode(guess)
            except UnicodeDecodeError:
                continue
            candidates.append((_spanish_score(decoded), -rank, decoded, guess))
        if candidates:
            _, _, text, used = max(candidates)
            return text, used, declared
    text, used = decode_text_bytes(content)
    return text, used, declared


def _split_logical_records(text: str) -> list[str]:
    """Split a BC3 text buffer into logical (``~``-headed) records.

    BC3 records may span multiple physical lines. The de-facto rule:
    a line that does not start with ``~`` is a continuation of the
    previous record. We join continuations with a single space so the
    pipe-split below still works.
    """
    records: list[str] = []
    current: list[str] = []
    for raw_line in text.splitlines():
        # Strip trailing CR (Windows line endings) and surrounding whitespace.
        line = raw_line.rstrip("\r").rstrip()
        if not line:
            continue
        if line.startswith("~"):
            if current:
                records.append(" ".join(current))
            current = [line]
        else:
            # Continuation line.
            if current:
                current.append(line)
            else:
                # Stray line before any header - ignore.
                continue
    if current:
        records.append(" ".join(current))
    return records


def _split_fields(record: str) -> list[str]:
    """Split one logical record into pipe-separated fields.

    Trailing trailing ``|`` is conventional in BC3 (every field is
    terminated, not separated). We tolerate either style by stripping
    trailing empty fields.
    """
    # Drop the header token (``~V``, ``~C`` etc.).
    if record.startswith("~"):
        # Header is the leading run of ASCII letters after ``~``.
        idx = 1
        while idx < len(record) and record[idx].isalpha():
            idx += 1
        body = record[idx:]
        # If a ``|`` immediately follows the header we drop it.
        if body.startswith("|"):
            body = body[1:]
    else:
        body = record
    fields = body.split("|")
    # Strip trailing empty fields (trailing ``|`` style).
    while fields and fields[-1].strip() == "":
        fields.pop()
    return [f.strip() for f in fields]


def _record_header(record: str) -> str:
    """Return the ``~X`` header token of a record."""
    if not record.startswith("~"):
        return ""
    idx = 1
    while idx < len(record) and record[idx].isalpha():
        idx += 1
    return record[:idx]


def _normalise_unit(unit: str) -> str:
    """Map common Spanish BC3 unit abbreviations to internal tokens.

    BC3 uses Spanish unit codes by convention: ``m``, ``m2``, ``m3``,
    ``ml`` (metro lineal → ``m``), ``kg``, ``t`` (tonelada),
    ``ud``/``u`` (unidad → ``pcs``), ``pa`` (partida alzada → ``lsum``).
    """
    key = unit.strip().lower()
    if not key:
        return ""
    mapping = {
        "ml": "m",
        "ud": "pcs",
        "uds": "pcs",
        "u": "pcs",
        "pa": "lsum",
        "ha": "ha",
        "h": "hour",
        "hr": "hour",
        "kg": "kg",
        "t": "t",
        "l": "l",
    }
    return mapping.get(key, key)


def _looks_like_section_code(code: str) -> bool:
    """BC3 capítulo codes typically end with ``#`` or are short alphanumeric
    (e.g. ``01#``, ``01.02#``). Used as a fallback when ``~C`` records do
    not carry an explicit type field.
    """
    return code.endswith("#") or code.endswith(".")


_RESOURCE_TYPE_BY_BC3 = {"1": "labor", "2": "equipment", "3": "material"}


def _is_partida_concept(code: str, concepts: dict[str, dict[str, Any]]) -> bool:
    concept = concepts.get(code)
    if concept is None:
        return False
    ctype = concept.get("type", "")
    return ctype in ("", _CONCEPT_TYPE_PARTIDA) and not _looks_like_section_code(code)


def _resource_only_codes(
    concepts: dict[str, dict[str, Any]],
    components: dict[str, list[tuple[str, float, float]]],
) -> set[str]:
    """Concepts that only ever appear as a component of a partida (labour, plant, materials)."""
    as_component: set[str] = set()
    elsewhere: set[str] = set()
    for parent, children in components.items():
        target = as_component if _is_partida_concept(parent, concepts) else elsewhere
        target.update(code for code, _f, _y in children)
    return {c for c in as_component - elsewhere if c in concepts and not _looks_like_section_code(c)}


def _component_resources(
    children: list[tuple[str, float, float]], concepts: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Components of a partida. A ``%`` child is a percentage of the components before it."""
    resources: list[dict[str, Any]] = []
    base = 0.0
    for code, factor, yld in children:
        child = concepts.get(code, {})
        quantity = round(factor * yld, 6)
        is_pct = code.startswith(_PCT)
        rate = round(base / 100, 6) if is_pct else safe_float(child.get("price"), default=0.0)
        total = round(quantity * rate, 6)
        if not is_pct:
            base += total
        resources.append(
            {
                "name": (child.get("summary") or code).strip() or code,
                "code": code,
                "type": "other" if is_pct else _RESOURCE_TYPE_BY_BC3.get(child.get("res_type", ""), "other"),
                "unit": _PCT if is_pct else (child.get("unit") or "").strip(),
                "quantity": quantity,
                "unit_rate": rate,
                "total": total,
            }
        )
    return resources


_FORMULA_VARS = {"a": "N", "b": "L", "c": "B", "d": "H"}


def _measurement_lines(blob: str) -> list[dict[str, Any]]:
    """Sheet lines from the ``TYPE\\COMMENT\\UNITS\\LENGTH\\WIDTH\\HEIGHT`` groups of a ``~M`` record.

    Type 1 and 2 are subtotals: without dimensions they repeat earlier lines and
    are left out, with dimensions (Presto writes some that way) they are lines.
    Type 3 holds an expression in the comment. A line with a comment only is a
    heading: kept for the text, counted for nothing. Dimensions with an empty
    units field (not 0, not 1) are a reference line: kept, flagged
    ``reference`` and counted for nothing.
    """
    parts = blob.split("\\")
    lines: list[dict[str, Any]] = []
    for i in range(0, len(parts), 6):
        group = parts[i : i + 6] + [""] * (6 - len(parts[i : i + 6]))
        ltype, comment = group[0].strip(), group[1].strip()
        dims = {}
        for name, raw in zip(("N", "L", "B", "H"), group[2:6], strict=True):
            if raw.strip():
                dims[name] = safe_float(raw, default=0.0)
        if ltype in ("1", "2") and not dims:
            continue
        if not dims and not comment:
            continue
        product = 1.0
        for v in dims.values():
            product *= v
        # Dimensions with an empty units field are informational: kept, never counted.
        reference = bool(dims) and "N" not in dims
        negative = bool(dims) and product < 0
        variables = {k: _num(abs(v)) for k, v in dims.items() if k != "N"}
        line = {
            "description": comment,
            "sign": "-" if negative else "+",
            "ref": "",
            "factor": _num(abs(dims["N"])) if "N" in dims else "0",
            "variables": variables,
            "formula": " * ".join(variables) or "1",
            "has_dimensions": bool(dims),
        }
        if reference:
            line["reference"] = True
        elif ltype == "3" and comment and dims:
            _apply_expression(line, comment, dims)
        lines.append(line)
    return lines


def _apply_expression(line: dict[str, Any], expr: str, dims: dict[str, float]) -> None:
    """A type 3 line: ``expr`` over a, b, c, d (units, length, width, height).

    An expression naming none of them (``1.1``) is a coefficient on the usual
    product, which is how Presto totals it. Anything that does not parse stays
    a plain dimension line.
    """
    from app.modules.measurement.formula import MeasurementError, list_variables, safe_eval

    try:
        names = {n.lower() for n in list_variables(expr)}
        if names - set(_FORMULA_VARS):
            return
        values = {k: _num(abs(dims[v])) for k, v in _FORMULA_VARS.items() if v in dims}
        if names:
            safe_eval(expr, values)
            line.update(
                description="",
                factor="1",
                variables=values,
                formula=expr,
                sign="-" if line["sign"] == "-" else "+",
            )
        else:
            safe_eval(expr)
            line["formula"] = f"{line['formula']} * ({expr})"
    except (MeasurementError, ArithmeticError, ValueError):
        return


def _num(value: float) -> str:
    return format(value, "f").rstrip("0").rstrip(".") if "." in format(value, "f") else format(value, "f")


def _line_value(line: dict[str, Any], decimals: int | None = None) -> float:
    """What a sheet line adds to the total, rounded to the file's decimals when it names them."""
    from app.modules.measurement.formula import MeasurementError, safe_eval

    if not line.get("has_dimensions"):
        return 0.0
    try:
        value = Decimal(str(line["factor"])) * safe_eval(line["formula"], line["variables"])
    except (MeasurementError, ArithmeticError, ValueError):
        return 0.0
    if line["sign"] == "-":
        value = -value
    if decimals is not None:
        value = value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    return float(value)


def _sheet_total(lines: list[dict[str, Any]], decimals: int | None) -> float:
    return round(sum(_line_value(ln, decimals) for ln in lines), 6)


def _measure_decimals(k_fields: list[str]) -> int | None:
    """Decimals of a measurement line, the DD of ``~K|DN\\DD\\DS\\DR\\DI\\DP\\DC\\DM\\CURRENCY``."""
    if not k_fields:
        return None
    parts = k_fields[0].split("\\")
    if len(parts) > 1 and parts[1].strip().isdigit() and int(parts[1]) <= 6:
        return int(parts[1])
    return None


def _k_currency(k_fields: list[str]) -> str:
    parts = k_fields[0].split("\\") if k_fields else []
    code = parts[8].strip().upper() if len(parts) > 8 else ""
    return code if len(code) == 3 and code.isalpha() else ""


class BC3Importer:
    """FIEBDC-3 (BC3) native importer."""

    format_id: ClassVar[str] = "bc3"
    extensions: ClassVar[tuple[str, ...]] = (".bc3",)
    display_name: ClassVar[str] = "FIEBDC-3 (BC3)"
    rule_packs: ClassVar[tuple[str, ...]] = ("bc3", "masterformat", "boq_quality")

    @classmethod
    def detect(cls, head_bytes: bytes, filename: str) -> bool:
        """Detect by ``.bc3`` extension or a ``~V`` header in the first KB.

        FIEBDC-3 files always start with the ``~V`` Version/Property
        record - that's the cheapest content sniff. We sample 2 KB to
        survive UTF-8 BOMs / leading whitespace.
        """
        if not head_bytes:
            return False
        name = filename.lower()
        if any(name.endswith(ext) for ext in cls.extensions):
            return True
        # Content sniff for .txt uploads carrying a BC3 payload.
        try:
            head_text, _ = decode_text_bytes(head_bytes[:2048])
        except UnicodeDecodeError:
            return False
        # The very first record in a valid BC3 file is ``~V``. Some
        # exporters precede it with a UTF-8 BOM (handled by
        # ``decode_text_bytes("utf-8-sig")``).
        stripped = head_text.lstrip()
        return stripped.startswith("~V") or "\n~V" in head_text[:2048]

    @classmethod
    async def parse(cls, content: bytes, *, locale: str = "en") -> ImportedBOQ:
        """Parse a BC3 buffer into :class:`ImportedBOQ`."""
        if not content:
            raise ImporterParseError("BC3 upload is empty", code="bc3_empty_file")

        try:
            text, encoding_used, declared_charset = _decode_bc3(content)
        except UnicodeDecodeError as exc:
            raise ImporterParseError(
                f"BC3 file uses an unsupported encoding: {exc}", code="bc3_encoding_unknown"
            ) from exc

        records = _split_logical_records(text)
        if not records:
            raise ImporterParseError("BC3 file contains no recognisable records", code="bc3_no_records")

        # First pass: collect concept records into a map keyed by code so
        # ~T (extended text) and ~M (measurements) records can backfill
        # description + quantity later.
        concepts: dict[str, dict[str, Any]] = {}
        extended_texts: dict[str, str] = {}
        # parent → list[(child_code, qty)] from ~D records, so we can
        # determine which concepts are leaf partidas (vs capítulos that
        # decompose into other concepts) and pull a measurement quantity.
        decompositions: dict[str, list[tuple[str, float]]] = {}
        components: dict[str, list[tuple[str, float, float]]] = {}
        # ~M by (parent, child): the same partida measured under two chapters keeps both.
        measurements: dict[tuple[str, str], dict[str, Any]] = {}
        k_fields: list[str] = []
        currency = ""
        currency_raw = ""
        # Record headers this reader does not turn into anything, with counts.
        unread_headers: dict[str, int] = {}

        for rec in records:
            hdr = _record_header(rec)
            fields = _split_fields(rec)

            if hdr == _HDR_VERSION:
                # ``~V|PROPERTY|VERSION_FMT|VERSION_PROG|FECHA|COMENT|TIPO|CHARSET|``
                # Modern exporters stash the project currency in a sub-field;
                # we sniff the trailing fields for a 3-letter ISO code.
                for f in fields:
                    f_up = f.strip().upper()
                    if len(f_up) == 3 and f_up.isalpha() and f.strip().isupper() and not currency_raw:
                        currency_raw = f_up
                    if (
                        len(f_up) == 3
                        and f_up.isalpha()
                        and f_up
                        in (
                            "EUR",
                            "USD",
                            "MXN",
                            "ARS",
                            "CLP",
                            "PEN",
                            "COP",
                            "BRL",
                        )
                    ):
                        currency = f_up
                        break

            elif hdr == _HDR_COEFFICIENTS:
                k_fields = fields
                unread_headers[hdr] = unread_headers.get(hdr, 0) + 1

            elif hdr == _HDR_CONCEPT:
                # ``~C|CODE|UNIT|SUMMARY|PRICE|DATE|DATE|TYPE|`` - see the module
                # docstring for why the indices are spelled out. PRICE is 3 and
                # TYPE is 6; a file that puts either one field over still parses,
                # and the damage is silent.
                if not fields:
                    continue
                code = fields[0]
                if not code:
                    continue
                unit = fields[1] if len(fields) > 1 else ""
                summary = fields[2] if len(fields) > 2 else ""
                price = fields[3] if len(fields) > 3 else ""
                # date is fields[4] - we don't use it.
                # TYPE is field 5 in the standard (0 unclassified, 1 labour, 2 plant,
                # 3 material) and field 6 in our own exporter's layout.
                concept_type = fields[6] if len(fields) > 6 else ""
                res_type = (fields[5] if len(fields) > 5 else "") or concept_type
                concepts[code] = {
                    "code": code,
                    "unit": unit,
                    "summary": summary,
                    "price": price,
                    "type": concept_type,
                    "res_type": res_type,
                }

            elif hdr == _HDR_TEXT:
                # ``~T|CODE|EXTENDED_TEXT|``
                if len(fields) >= 2:
                    extended_texts[fields[0]] = fields[1]

            elif hdr == _HDR_DECOMPOSITION:
                # ``~D|PARENT|CHILD\FACTOR\QTY\...|``
                # Children are slash-separated triplets in one field.
                if len(fields) < 2:
                    continue
                parent = fields[0]
                # The legacy format puts every child triplet in one
                # pipe-delimited subfield separated by ``\``.
                children_blob = "|".join(fields[1:])
                parts = children_blob.split("\\")
                # Iterate triplets: code, factor, yield. Empty factor / yield
                # mean 1 in FIEBDC, so empty positions are kept to stay aligned.
                triplets = [parts[i : i + 3] for i in range(0, len(parts), 3)]
                decompositions.setdefault(parent, [])
                for trip in triplets:
                    child_code = trip[0].strip()
                    if not child_code:
                        continue
                    factor = safe_float(trip[1], default=1.0) if len(trip) > 1 and trip[1].strip() else 1.0
                    yld = safe_float(trip[2], default=1.0) if len(trip) > 2 and trip[2].strip() else 1.0
                    decompositions[parent].append((child_code, yld))
                    components.setdefault(parent, []).append((child_code, factor, yld))

            elif hdr == _HDR_MEASUREMENT:
                # ``~M|PARENT\CHILD|POSITIONS|TOTAL_QTY|COMMENT|``
                # ``PARENT\CHILD`` lives in the first field, backslash-split.
                # ``POSITIONS`` (count of measurement entries) is field[1],
                # ``TOTAL_QTY`` is field[2]. We prefer field[2] when present
                # to avoid misreading the POSITIONS counter as the qty.
                if not fields:
                    continue
                parent_child = fields[0].split("\\")
                if len(parent_child) < 2:
                    continue
                child = parent_child[1].strip()
                if not child:
                    continue
                # FIEBDC-3 spec: TOTAL_QTY is field[2]. Some exporters
                # (especially partial / pre-computed measurements) skip
                # the POSITIONS counter and ship only the qty; we then
                # fall back to the first positive numeric field.
                qty = 0.0
                if len(fields) >= 3:
                    parsed = safe_float(fields[2], default=float("nan"))
                    if parsed == parsed and parsed > 0:
                        qty = parsed
                if qty == 0.0:
                    for f in fields[1:]:
                        parsed = safe_float(f, default=float("nan"))
                        if parsed == parsed and parsed > 0:
                            qty = parsed
                            break
                measurements[(parent_child[0].strip(), child)] = {
                    "qty": qty,
                    "blob": fields[3] if len(fields) > 3 else "",
                }
            elif hdr:
                unread_headers[hdr] = unread_headers.get(hdr, 0) + 1

        if not currency and not currency_raw:
            currency = _k_currency(k_fields)
        decimals = _measure_decimals(k_fields)
        result = ImportedBOQ(source_format="bc3", currency=currency)
        decomp_parents = set(decompositions.keys())
        resource_codes = _resource_only_codes(concepts, components)

        def resolve(code: str) -> str:
            # A ~D child names a chapter without its ``#`` ("03" for "03#").
            for candidate in (code, code + "#", code + "##"):
                if candidate in concepts:
                    return candidate
            return code

        def is_root(code: str) -> bool:
            return code.endswith("##") or concepts.get(code, {}).get("type") == "3"

        def is_section(code: str) -> bool:
            ctype = concepts.get(code, {}).get("type", "")
            return ctype == _CONCEPT_TYPE_CAPITULO or (not ctype and _looks_like_section_code(code))

        def section_row(code: str, parent_ordinal: str | None) -> ImportedPosition | None:
            concept = concepts[code]
            description = concept.get("summary", "") or extended_texts.get(code, "")
            if not description:
                result.skipped += 1
                return None
            metadata: dict[str, Any] = {"bc3_code": code, "bc3_type": "capitulo", "bc3_currency": currency}
            if parent_ordinal is not None:
                metadata["import_parent_section"] = parent_ordinal
            ext = extended_texts.get(code)
            if ext and ext != description:
                metadata["bc3_extended_text"] = ext
            return ImportedPosition(
                description=description,
                ordinal=code,
                unit="section",
                quantity=0.0,
                unit_rate=0.0,
                classification={"bc3": code},
                source="bc3_import",
                metadata=metadata,
                is_section=True,
            )

        def note_sheet_mismatch(ref: str, file_total: float, lines: list[dict[str, Any]]) -> None:
            """The file's ~M total stays the quantity; a sheet that sums differently is flagged."""
            total = _sheet_total(lines, decimals)
            tolerance = 0.51 * 10 ** -(decimals if decimals is not None else 2)
            if abs(total - file_total) > tolerance:
                result.fidelity.append(
                    {
                        "severity": "warning",
                        "kind": "parser_warning",
                        "field": "measurement",
                        "position_ref": ref,
                        "original": _num(file_total),
                        "written": _num(total),
                    }
                )

        def item_row(
            code: str, quantity: float | None, measured: dict[str, Any] | None, section: str | None
        ) -> ImportedPosition | None:
            concept = concepts[code]
            description = (concept.get("summary", "") or extended_texts.get(code, "") or "").strip()
            if not description:
                result.skipped += 1
                return None
            unit_raw = concept.get("unit", "") or ""
            unit = _normalise_unit(unit_raw) or "pcs"
            unit_rate = safe_float(concept.get("price"), default=0.0)
            lines = _measurement_lines(measured["blob"]) if measured else []
            qty = measured["qty"] if measured and measured["qty"] > 0 else (quantity or 0.0)
            if qty == 0.0 and lines:
                qty = max(_sheet_total(lines, decimals), 0.0)
            if not (0 <= qty <= 1e9):
                result.errors.append({"ordinal": code, "error": f"Quantity out of range: {qty}"})
                return None
            if not (0 <= unit_rate <= 1e8):
                result.errors.append({"ordinal": code, "error": f"Unit rate out of range: {unit_rate}"})
                return None
            metadata: dict[str, Any] = {
                "bc3_code": code,
                "bc3_unit_original": unit_raw,
                "bc3_currency": currency,
                "bc3_encoding": encoding_used,
            }
            if section is not None:
                metadata["import_section"] = section
            ext_text = extended_texts.get(code)
            if ext_text and ext_text != description:
                metadata["bc3_extended_text"] = ext_text
            resources = _component_resources(components.get(code, []), concepts)
            for child_code, res_m in measured_children.get(code, []):
                res_lines = _measurement_lines(res_m["blob"])
                target = next((r for r in resources if r["code"] == child_code), None)
                if target is None:
                    continue
                target["measurement"] = {
                    "quantity": res_m["qty"],
                    "lines": [{k: v for k, v in ln.items() if k != "has_dimensions"} for ln in res_lines],
                    "source": "bc3",
                }
                attached_components.add((code, child_code))
                if res_lines:
                    note_sheet_mismatch(f"{code}\\{child_code}", res_m["qty"], res_lines)
            if resources:
                metadata["resources"] = resources
            if lines:
                sheet = [{k: v for k, v in ln.items() if k != "has_dimensions"} for ln in lines]
                metadata["measurement"] = {"unit": unit, "lines": sheet, "source": "bc3"}
                if decimals is not None:
                    metadata["measurement"]["row_decimals"] = decimals
                note_sheet_mismatch(code, qty, lines)
            return ImportedPosition(
                description=description,
                ordinal=code,
                unit=unit,
                quantity=qty,
                unit_rate=unit_rate,
                classification={"bc3": code},
                source="bc3_import",
                metadata=metadata,
            )

        measured_pair = {(resolve(p), resolve(c)): m for (p, c), m in measurements.items()}
        measured_children: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for (mp, mc), m in measured_pair.items():
            if mp in concepts and not is_section(mp) and not is_root(mp):
                measured_children.setdefault(mp, []).append((mc, m))
        attached_components: set[tuple[str, str]] = set()
        by_parent: dict[str, list[tuple[str, float, float]]] = {}
        for parent_code, kids in components.items():
            by_parent.setdefault(resolve(parent_code), []).extend(kids)
        child_codes = {resolve(c) for kids in by_parent.values() for c, _f, _y in kids}
        roots = [c for c in concepts if is_root(c) and c not in child_codes]
        if not roots:
            roots = [c for c in concepts if is_section(c) and c not in child_codes and c in by_parent]

        walked: set[str] = set()
        pct_lines = 0
        unresolved: list[str] = []

        def walk(code: str, section: str, path: tuple[str, ...]) -> None:
            nonlocal pct_lines
            for raw, factor, yld in by_parent.get(code, []):
                child = resolve(raw)
                if child.startswith(_PCT):
                    pct_lines += 1
                    continue
                if child not in concepts:
                    unresolved.append(child)
                    continue
                if is_section(child) and not is_root(child):
                    if child in path:
                        continue
                    row = section_row(child, section)
                    if row is not None:
                        result.positions.append(row)
                    walked.add(child)
                    walk(child, child if row is not None else section, (*path, child))
                    continue
                row = item_row(child, round(factor * yld, 6), measured_pair.get((code, child)), section)
                if row is not None:
                    result.positions.append(row)
                walked.add(child)

        for root in roots:
            concept = concepts[root]
            if not result.metadata.get("bc3_root_code"):
                result.metadata["bc3_root_code"] = root
                result.metadata["bc3_root_name"] = concept.get("summary", "")
            walked.add(root)
            walk(root, "", (root,))

        if walked - set(roots):
            result.document_order = True
        else:
            # No bill tree in the file (a bare list of concepts): one row per concept.
            for code, concept in concepts.items():
                if code in resource_codes or is_root(code):
                    continue
                if is_section(code):
                    row = section_row(code, None)
                    if row is not None:
                        result.positions.append(row)
                    continue
                if code in decomp_parents and concept.get("type", "") not in ("", _CONCEPT_TYPE_PARTIDA):
                    result.skipped += 1
                    continue
                row = item_row(code, None, next((m for (_p, c), m in measured_pair.items() if c == code), None), None)
                if row is not None:
                    result.positions.append(row)

        if pct_lines:
            result.fidelity.append(
                {
                    "severity": "info",
                    "kind": "skipped_row",
                    "field": "percentage",
                    "original": f"{pct_lines} percentage lines (Medios auxiliares, CI, GG+BI) on chapters",
                    "written": None,
                    "count": pct_lines,
                }
            )
        for code in unresolved:
            result.fidelity.append(
                {
                    "severity": "warning",
                    "kind": "skipped_row",
                    "field": "row",
                    "position_ref": code,
                    "original": code,
                    "written": None,
                }
            )
        nested = sum(
            1
            for (p, c) in measured_pair
            if p in concepts and not is_section(p) and not is_root(p) and (p, c) not in attached_components
        )
        if nested:
            result.fidelity.append(
                {
                    "severity": "info",
                    "kind": "unsupported_element",
                    "field": "measurement",
                    "original": "~M",
                    "count": nested,
                    "params": {"tag": "~M of a component"},
                }
            )

        cls._note_losses(result, concepts, decompositions, unread_headers, currency, currency_raw)
        result.metadata |= {
            "bc3_encoding": encoding_used,
            "bc3_declared_charset": declared_charset,
            "bc3_concepts": len(concepts),
            "bc3_extended_texts": len(extended_texts),
            "bc3_decompositions": len(decompositions),
        }
        return result

    @staticmethod
    def _note_losses(
        result: ImportedBOQ,
        concepts: dict[str, dict[str, Any]],
        decompositions: dict[str, list[tuple[str, float]]],
        unread_headers: dict[str, int],
        currency: str,
        currency_raw: str,
    ) -> None:
        """Record on ``result.fidelity`` what the file holds and the bill will not."""

        for hdr, count in sorted(unread_headers.items()):
            if hdr in _ATTACHMENT_HEADERS:
                kind, severity = "attachment_skipped", "warning"
            elif hdr == _HDR_COEFFICIENTS:
                kind, severity = "markup_not_representable", "info"
            else:
                kind, severity = "unsupported_element", "info"
            result.fidelity.append(
                {
                    "severity": severity,
                    "kind": kind,
                    "field": hdr,
                    "original": hdr,
                    "count": count,
                    "params": {"tag": hdr},
                }
            )
        if currency_raw and not currency:
            result.fidelity.append(
                {
                    "severity": "warning",
                    "kind": "dropped_attribute",
                    "field": "currency",
                    "original": currency_raw,
                    "written": None,
                }
            )
