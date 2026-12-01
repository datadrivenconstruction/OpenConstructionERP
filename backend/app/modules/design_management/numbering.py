# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Drawing numbers from a scheme: compose, parse, validate. Pure, no database.

The service fills the field values (from the project, the design role, the WBS
node or what the user typed), asks :func:`scope_key` for the counter to
allocate from under a row lock, and :func:`compose` joins the result. Every
number, generated or typed, goes through :func:`validate`, which names the
failing field (rule 6) and refuses status or revision segments (rule 10).
:func:`parse` turns a valid number back into its parts (rule 7).
"""

from __future__ import annotations

from app.core import naming_scheme as ns
from app.core.naming_scheme import FieldIssue, Validation
from app.modules.design_management.catalogue import CONTAINER_PART, DrawingNumbering


def _status_codes() -> set[str]:
    from app.modules.cde.suitability import SUITABILITY_CODES

    return {c for entries in SUITABILITY_CODES.values() for c, _ in entries}


def normalise(scheme: DrawingNumbering, value: str) -> str:
    """Apply the scheme's case to a field value or a whole number."""
    return ns.normalise(scheme, value)


def scope_key(scheme: DrawingNumbering, values: dict[str, str]) -> str:
    """The counter key: scheme id plus the values of the scope fields, in scheme order."""
    parts = [f"{code}={normalise(scheme, values.get(code, ''))}" for code in scheme.scope_fields()]
    return f"{scheme.id}|" + "|".join(parts)


def format_number(scheme: DrawingNumbering, value: int) -> str:
    number = scheme.field("number")
    pad = number.pad if number and number.pad else 1
    return str(value).zfill(pad)


def compose(scheme: DrawingNumbering, values: dict[str, str], number: int | str) -> str:
    """Join field values in scheme order; an empty optional field is left out with its joiner."""
    filled = {f.code: normalise(scheme, values.get(f.code, "")) for f in scheme.fields if f.code != "number"}
    filled["number"] = format_number(scheme, int(number))
    return ns.compose_parts(scheme, filled)


def missing_values(scheme: DrawingNumbering, values: dict[str, str]) -> list[str]:
    """Required fields (except the number) that have no value yet."""
    return [
        f.code for f in scheme.fields if f.code != "number" and f.required and not (values.get(f.code) or "").strip()
    ]


def parse(scheme: DrawingNumbering, code: str) -> dict[str, str] | None:
    """The parts of a VALID number, or ``None``."""
    result = validate(scheme, code)
    return result.parts if result.valid else None


def validate(scheme: DrawingNumbering, code: str) -> Validation:
    """Check a number against the scheme; every issue names its field where one is known.

    Rule 10: a free field holding a status or revision code is metadata in the number.
    """
    return ns.validate(scheme, code, metadata_codes=_status_codes())


def container_parts(scheme: DrawingNumbering, parts: dict[str, str]) -> tuple[dict[str, str | None], dict[str, str]]:
    """Split parsed parts into CDE container columns and the extra parts kept in metadata."""
    columns: dict[str, str | None] = {col: parts.get(code) for code, col in CONTAINER_PART.items()}
    extra = {k: v for k, v in parts.items() if k not in CONTAINER_PART}
    return columns, extra


def parts_mismatch(scheme: DrawingNumbering, code: str, stored: dict[str, str | None]) -> list[str]:
    """Rule 7: container columns that disagree with what the code parses into."""
    parts = parse(scheme, code)
    if parts is None:
        return ["number"]
    columns, _extra = container_parts(scheme, parts)
    out = []
    for code_field, col in CONTAINER_PART.items():
        if scheme.field(code_field) is None:
            continue
        want = columns.get(col)
        have = stored.get(col)
        if (want or None) != (have or None):
            out.append(code_field)
    return out


def sequence_of(scheme: DrawingNumbering, code: str) -> int | None:
    """The sequence value of a valid number (rule 8: a typed number moves the counter past it)."""
    parts = parse(scheme, code)
    if parts is None or not parts.get("number", "").isdigit():
        return None
    return int(parts["number"])


def scope_values(parts: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in parts.items() if k != "number"}


__all__ = [
    "FieldIssue",
    "Validation",
    "compose",
    "container_parts",
    "format_number",
    "missing_values",
    "normalise",
    "parse",
    "parts_mismatch",
    "scope_key",
    "scope_values",
    "sequence_of",
    "validate",
]
