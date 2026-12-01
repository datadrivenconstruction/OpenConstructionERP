# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Field-by-field name schemes: the pure engine behind drawing numbers and document file names.

A scheme is an ordered list of fields joined by a separator. Each field has a
pattern, a length range, an optional code list and an optional joiner (the
text written before it). Design management numbers drawings with it; the CDE
checks uploaded file names against it. Neither owns it, so it lives in core.

Nothing here touches the database or a module: the caller passes the scheme
and, for rule 10 (status or revision codes are metadata, not part of a name),
the status codes that count as metadata.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

#: Field codes a drawing-number scheme may use. ``custom_*`` adds company fields.
FIELD_CODE = r"^(project|originator|functional|spatial|form|discipline|number|phase|sheet_size|custom_[a-z0-9_]+)$"

#: Revision codes as CDE writes them (``P01``, ``C02``, ``P.01.01``, ``C.02``).
REVISION_CODE = re.compile(r"^[PC](\d{2}|\.\d{1,3}(\.\d{1,3})?)$")

#: The last dot-separated part of a file name counts as its extension when it looks like one.
_EXTENSION = re.compile(r"\.([A-Za-z0-9]{1,8})$")


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class CodeListEntry(_Frozen):
    code: str = Field(min_length=1, max_length=20)
    label_key: str = ""
    labels: dict[str, str] | None = None


class NumberingField(_Frozen):
    """One field of a name."""

    code: str = Field(pattern=FIELD_CODE, max_length=40)
    label_key: str = ""
    labels: dict[str, str] | None = None
    required: bool = True
    pattern: str | None = None
    length_min: int | None = Field(default=None, ge=1, le=40)
    length_max: int | None = Field(default=None, ge=1, le=40)
    code_list: list[CodeListEntry] | Literal["free"] = "free"
    # Zero padding of the sequence; only the ``number`` field.
    pad: int | None = Field(default=None, ge=1, le=10)
    source_field: str = "input"
    # Text written BEFORE this field; ``None`` = the scheme separator, ``""`` = none
    # (``A-101``: sheet type and sequence follow each other directly).
    joiner: str | None = None

    def codes(self) -> set[str] | None:
        return None if self.code_list == "free" else {c.code for c in self.code_list}


class SchemeLike(Protocol):
    """What the engine reads from a scheme; drawing numberings and file-name masks both fit."""

    fields: Sequence[NumberingField]
    separator: str
    case: str
    max_length: int
    allowed_chars: str

    def field(self, code: str) -> NumberingField | None: ...


@dataclass(frozen=True)
class FieldIssue:
    """One reason a name does not match its scheme."""

    code: str
    field: str | None = None
    value: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "field": self.field, "value": self.value}


@dataclass
class Validation:
    valid: bool
    issues: list[FieldIssue] = field(default_factory=list)
    parts: dict[str, str] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"valid": self.valid, "issues": [i.as_dict() for i in self.issues], "parts": self.parts}


def joiner(scheme: SchemeLike, f: NumberingField, index: int) -> str:
    """The text written before field ``f`` at position ``index``."""
    if index == 0:
        return ""
    return scheme.separator if f.joiner is None else f.joiner


def normalise(scheme: SchemeLike, value: str) -> str:
    """Apply the scheme's case to a field value or a whole name."""
    value = (value or "").strip()
    if scheme.case == "upper":
        return value.upper()
    if scheme.case == "lower":
        return value.lower()
    return value


def _lenient_part(scheme: SchemeLike, f: NumberingField, nxt: NumberingField | None) -> str:
    """A permissive group for one field, used to find which field is wrong."""
    glued = nxt is not None and nxt.joiner == ""
    if glued and f.length_min and f.length_max:
        return f".{{{f.length_min},{f.length_max}}}"
    if glued and f.code == "number":
        return r"\d+"
    if glued and f.code_list != "free":
        # A coded field glued to the next one without a fixed width (``КЖ1``): its codes, longest first.
        return "(?:" + "|".join(re.escape(c) for c in sorted(f.codes() or (), key=len, reverse=True)) + ")"
    if f.length_min and f.length_max and f.joiner == "":
        return f".{{{f.length_min},{f.length_max}}}"
    # A field followed by one with its own joiner (``_`` before a suffix) stops at that joiner too.
    stop = scheme.separator + (nxt.joiner if nxt is not None and nxt.joiner else "")
    return f"[^{re.escape(stop)}]+"


def _build(scheme: SchemeLike) -> re.Pattern[str]:
    chunks = []
    fields = list(scheme.fields)
    for i, f in enumerate(fields):
        nxt = fields[i + 1] if i + 1 < len(fields) else None
        body = f"(?P<{f.code}>{_lenient_part(scheme, f, nxt)})"
        piece = re.escape(joiner(scheme, f, i)) + body
        chunks.append(piece if f.required else f"(?:{piece})?")
    flags = re.IGNORECASE if scheme.case == "any" else 0
    return re.compile("".join(chunks), flags)


def field_issue(scheme: SchemeLike, f: NumberingField, value: str) -> FieldIssue | None:
    """Why one field value is wrong, or ``None``."""
    if f.length_min and len(value) < f.length_min:
        return FieldIssue("numbering_field_invalid", f.code, value)
    if f.length_max and len(value) > f.length_max:
        return FieldIssue("numbering_field_invalid", f.code, value)
    if f.pattern and not re.fullmatch(f.pattern, value):
        return FieldIssue("numbering_field_invalid", f.code, value)
    codes = f.codes()
    if codes is not None and value not in codes:
        return FieldIssue("numbering_code_not_in_list", f.code, value)
    if f.code == "number":
        if not value.isdigit():
            return FieldIssue("numbering_field_invalid", f.code, value)
        if f.pad and len(value) < f.pad:
            return FieldIssue("numbering_field_invalid", f.code, value)
    return None


def _is_metadata(value: str, metadata_codes: Collection[str]) -> bool:
    return value.upper() in metadata_codes or bool(REVISION_CODE.fullmatch(value.upper()))


def lenient_parts(scheme: SchemeLike, value: str) -> dict[str, str] | None:
    """The field values a name splits into by structure alone, before any field is checked."""
    match = _build(scheme).fullmatch(value or "")
    if match is None:
        return None
    return {k: v for k, v in match.groupdict().items() if v is not None}


def validate(scheme: SchemeLike, code: str, *, metadata_codes: Collection[str] | None = None) -> Validation:
    """Check a name against the scheme; every issue names its field where one is known.

    With ``metadata_codes`` given, a free field holding one of them or a revision
    code is refused (rule 10: status and revision are metadata, not part of the name).
    """
    issues: list[FieldIssue] = []
    value = code or ""
    if not value.strip():
        return Validation(False, [FieldIssue("numbering_empty")])
    if len(value) > scheme.max_length:
        issues.append(FieldIssue("numbering_too_long", None, value))
    check_chars = value.upper() if scheme.case == "any" else value
    if not re.fullmatch(scheme.allowed_chars, check_chars):
        if scheme.case == "upper" and re.fullmatch(scheme.allowed_chars, value.upper()):
            issues.append(FieldIssue("numbering_case_invalid", None, value))
        else:
            issues.append(FieldIssue("numbering_chars_invalid", None, value))
    parts = lenient_parts(scheme, value)
    if parts is None:
        issues.append(FieldIssue("numbering_structure_invalid", None, value))
        if metadata_codes is not None:
            for seg in value.split(scheme.separator):
                if _is_metadata(seg, metadata_codes):
                    issues.append(FieldIssue("numbering_metadata_in_number", None, seg))
        return Validation(False, issues)
    for f in scheme.fields:
        v = parts.get(f.code)
        if v is None:
            if f.required:
                issues.append(FieldIssue("numbering_field_missing", f.code))
            continue
        problem = field_issue(scheme, f, v.upper() if scheme.case == "any" else v)
        if problem is not None:
            issues.append(problem)
        if (
            metadata_codes is not None
            and f.code_list == "free"
            and f.code != "number"
            and _is_metadata(v, metadata_codes)
        ):
            issues.append(FieldIssue("numbering_metadata_in_number", f.code, v))
    return Validation(not issues, issues, parts if not issues else None)


def compose_parts(scheme: SchemeLike, values: dict[str, str]) -> str:
    """Join field values in scheme order; an empty optional field is left out with its joiner."""
    out = []
    for i, f in enumerate(scheme.fields):
        raw = values.get(f.code, "") or ""
        if not raw and not f.required:
            continue
        out.append(joiner(scheme, f, i) + raw)
    return "".join(out)


# ── file names ───────────────────────────────────────────────────────────


def split_extension(filename: str) -> tuple[str, str]:
    """``("A-B-0001", ".pdf")`` from ``"A-B-0001.pdf"``; a name without an extension keeps all of it."""
    name = (filename or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    match = _EXTENSION.search(name)
    if match is None or match.start() == 0:
        return name, ""
    return name[: match.start()], name[match.start() :]


def _code_for(f: NumberingField, token: str) -> str | None:
    """The code-list entry a typed token most likely means: exact, by label, then the closest spelling."""
    if f.code_list == "free":
        return None
    by_upper = {c.code.upper(): c.code for c in f.code_list}
    if token.upper() in by_upper:
        return by_upper[token.upper()]
    for entry in f.code_list:
        if any(token.casefold() == str(label).casefold() for label in (entry.labels or {}).values()):
            return entry.code
    if len(token) >= 3:
        # "arch" for Architect: a typed word that starts exactly one label.
        hits = {
            e.code
            for e in f.code_list
            if any(str(label).casefold().startswith(token.casefold()) for label in (e.labels or {}).values())
        }
        if len(hits) == 1:
            return hits.pop()
    close = difflib.get_close_matches(token.upper(), list(by_upper), n=1, cutoff=0.6)
    return by_upper[close[0]] if close else None


def _fix_value(scheme: SchemeLike, f: NumberingField, token: str, default: str | None) -> str | None:
    """A value for field ``f`` built from what the user typed, or ``None`` when nothing fits."""
    value = normalise(scheme, token)
    if f.code_list != "free":
        value = _code_for(f, value) or (default or "")
    elif f.code == "number" or (f.pattern and re.fullmatch(f.pattern, "0" * (f.length_min or 1))):
        digits = "".join(ch for ch in value if ch.isdigit())
        if digits:
            width = f.pad or f.length_min or len(digits)
            value = digits.lstrip("0").zfill(width) if len(digits) > width else digits.zfill(width)
    if f.length_max and len(value) > f.length_max and f.code_list == "free":
        value = value[: f.length_max]
    if not value:
        value = default or ""
    if not value:
        return None
    if field_issue(scheme, f, value) is not None:
        if default and field_issue(scheme, f, default) is None:
            return default
        return None
    return value


def suggest(
    scheme: SchemeLike,
    base: str,
    *,
    defaults: dict[str, str] | None = None,
    metadata_codes: Collection[str] | None = None,
) -> str | None:
    """A corrected name (without extension) close to ``base`` that passes the scheme, or ``None``.

    The typed text is cut into tokens at any separator-like character and laid
    over the fields in order. Each token is case-fixed, matched to its code list
    (by code, label or closest spelling), padded when numeric; a field with no
    usable token takes its default. Extra tokens go to a trailing optional free
    field (a suffix) when the scheme has one.
    """
    defaults = defaults or {}
    tokens = [t for t in re.split(r"[\s\-_.,;:/\\|+]+", base or "") if t]
    fields = list(scheme.fields)
    if metadata_codes is not None and len(tokens) > len(fields):
        # Status and revision typed into the name are metadata; drop them rather than give up.
        tokens = [t for t in tokens if not _is_metadata(t, metadata_codes)]
    # With fewer tokens than required fields, the defaulted fields take their default
    # and leave the typed tokens to the fields that have none.
    deficit = sum(1 for f in fields if f.required) - len(tokens)
    values: dict[str, str] = {}
    queue = list(tokens)
    for idx, f in enumerate(fields):
        default = defaults.get(f.code)
        is_last = idx == len(fields) - 1
        if not f.required and not queue:
            continue
        if deficit > 0 and default and f.required:
            values[f.code] = default
            deficit -= 1
            continue
        if not queue:
            if default:
                values[f.code] = default
                continue
            return None
        token = queue.pop(0)
        if is_last and queue and f.code_list == "free" and f.code != "number":
            token = scheme.separator.join([token, *queue])
            queue = []
        fixed = _fix_value(scheme, f, token, default)
        if fixed is None:
            if f.required:
                return None
            continue
        values[f.code] = fixed
    if queue:
        return None
    candidate = compose_parts(scheme, values)
    if not validate(scheme, candidate, metadata_codes=metadata_codes).valid:
        return None
    return candidate


__all__ = [
    "FIELD_CODE",
    "REVISION_CODE",
    "CodeListEntry",
    "FieldIssue",
    "NumberingField",
    "SchemeLike",
    "Validation",
    "compose_parts",
    "field_issue",
    "joiner",
    "lenient_parts",
    "normalise",
    "split_extension",
    "suggest",
    "validate",
]
