# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Document naming masks: the scheme a project's file names follow, its presets and the name check.

A mask is the shared core naming scheme (:mod:`app.core.naming_scheme`, the same
field model design management numbers drawings with) plus what a file name needs on
top: a default per field for suggested names, the file kinds it governs and whether
status or revision codes are refused inside the name (ISO 19650 keeps them as
metadata). Presets per standard and country live in
``core/country_data/document_naming.json``; a project copies one and may edit it.

Pure: no database. Storage and resolution are in :mod:`app.modules.cde.naming_service`.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core import naming_scheme as ns
from app.core.naming_scheme import NumberingField

PRESETS_PATH = Path(__file__).resolve().parents[2] / "core" / "country_data" / "document_naming.json"

NAMING_MODES: tuple[str, ...] = ("off", "warn", "block")
FILE_KINDS: tuple[str, ...] = ("document", "sheet", "photo", "container")
#: Field codes a mask may use; volume/system is ``functional``, level/location ``spatial``,
#: type ``form`` and role ``discipline``, as in the container columns.
MASK_FIELD_CODE = (
    r"^(project|originator|functional|spatial|form|discipline|number|phase|suffix|sheet_size|custom_[a-z0-9_]+)$"
)
DEFAULT_PRESET = "iso19650"


class MaskField(NumberingField):
    """One field of a file-name mask."""

    code: str = Field(pattern=MASK_FIELD_CODE, max_length=40)
    # The value a suggested name takes when the typed name has nothing for this field.
    default: str | None = Field(default=None, max_length=40)


class NamingScheme(BaseModel):
    """A document naming mask."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    fields: list[MaskField] = Field(min_length=1, max_length=15)
    separator: str = Field(default="-", min_length=1, max_length=1)
    case: Literal["upper", "lower", "any"] = "upper"
    max_length: int = Field(default=60, ge=3, le=255)
    allowed_chars: str = r"^[A-Z0-9-]+$"
    forbid_metadata: bool = True
    applies_to: list[Literal["document", "sheet", "photo", "container"]] = Field(
        default_factory=lambda: ["document", "sheet", "container"]
    )

    def field(self, code: str) -> MaskField | None:
        return next((f for f in self.fields if f.code == code), None)

    def mask_text(self) -> str:
        """The mask as people write it: ``PROJECT-ORIGINATOR-...-NUMBER[_SUFFIX]``."""
        out = []
        for i, f in enumerate(self.fields):
            piece = ns.joiner(self, f, i) + f.code.upper()
            out.append(piece if f.required else f"[{piece}]")
        return "".join(out)


def scheme_errors(scheme: NamingScheme) -> list[str]:
    """What makes a mask unusable; an empty list means it can be saved."""
    errors: list[str] = []
    codes = [f.code for f in scheme.fields]
    if len(codes) != len(set(codes)):
        errors.append("field_duplicate")
    for pattern, what in [(scheme.allowed_chars, "allowed_chars")] + [(f.pattern, f.code) for f in scheme.fields]:
        if pattern is None:
            continue
        try:
            re.compile(pattern)
        except re.error:
            errors.append(f"pattern_invalid:{what}")
    if errors:
        return errors
    if not re.fullmatch(scheme.allowed_chars, scheme.separator):
        errors.append("separator_not_allowed")
    for i, f in enumerate(scheme.fields):
        if f.length_min and f.length_max and f.length_min > f.length_max:
            errors.append(f"length_range_invalid:{f.code}")
        if f.code_list != "free" and not f.code_list:
            errors.append(f"code_list_empty:{f.code}")
        if f.code_list != "free" and len({c.code for c in f.code_list}) != len(f.code_list):
            errors.append(f"code_list_duplicate:{f.code}")
        if f.joiner and not re.fullmatch(scheme.allowed_chars, f.joiner):
            errors.append(f"joiner_not_allowed:{f.code}")
        nxt = scheme.fields[i + 1] if i + 1 < len(scheme.fields) else None
        glued = nxt is not None and nxt.joiner == ""
        if glued and f.code != "number" and f.code_list == "free" and not (f.length_min and f.length_max):
            errors.append(f"glued_field_without_length:{f.code}")
        if f.default and ns.field_issue(scheme, f, f.default) is not None:
            errors.append(f"default_invalid:{f.code}")
    return errors


# ── presets ──────────────────────────────────────────────────────────────


@lru_cache(maxsize=1)
def _preset_file() -> dict[str, Any]:
    with PRESETS_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def list_presets() -> list[dict[str, Any]]:
    """Every shipped preset, as stored (id, standard, countries, labels, source, scheme)."""
    return list(_preset_file().get("presets") or [])


def preset(preset_id: str) -> dict[str, Any] | None:
    return next((p for p in list_presets() if p.get("id") == preset_id), None)


def preset_scheme(preset_id: str) -> NamingScheme:
    """The mask of a preset; an unknown id raises ``KeyError``."""
    body = preset(preset_id)
    if body is None:
        raise KeyError(preset_id)
    return NamingScheme.model_validate(body["scheme"])


def preset_for_country(country: str | None) -> str:
    """The preset a project in ``country`` starts from; ISO 19650 generic when none names it."""
    code = (country or "").upper()
    for p in list_presets():
        if code and code in (p.get("countries") or []):
            return str(p["id"])
    return DEFAULT_PRESET


# ── the check ────────────────────────────────────────────────────────────


def _metadata_codes(scheme: NamingScheme) -> set[str] | None:
    if not scheme.forbid_metadata:
        return None
    from app.modules.cde.suitability import SUITABILITY_CODES

    return {c for entries in SUITABILITY_CODES.values() for c, _ in entries}


def _expected(f: MaskField) -> str:
    """A short hint of what a field takes, for the per-field reason."""
    codes = f.codes()
    if codes is not None:
        listed = sorted(codes)
        return ", ".join(listed[:12]) + (", ..." if len(listed) > 12 else "")
    if f.pattern:
        return f.pattern
    if f.length_min or f.length_max:
        return f"{f.length_min or 1}-{f.length_max or ''}"
    return ""


def check_name(scheme: NamingScheme, filename: str, *, has_extension: bool = True) -> dict[str, Any]:
    """Check one file name (or a container code, ``has_extension=False``) against a mask.

    Returns ``valid``, the ``base`` name and ``extension``, one entry per field in
    ``parts`` (value, ok, issue, expected) for field-by-field highlighting, the flat
    ``violations`` list and a ``suggestion`` (with the extension) when one passes.
    """
    base, ext = ns.split_extension(filename) if has_extension else ((filename or "").strip(), "")
    meta = _metadata_codes(scheme)
    result = ns.validate(scheme, base, metadata_codes=meta)
    split = ns.lenient_parts(scheme, base)
    by_field = {i.field: i for i in result.issues if i.field}
    if split is None:
        tokens = base.split(scheme.separator) if base else []
        split = {f.code: tokens[i] for i, f in enumerate(scheme.fields) if i < len(tokens)}
    parts = []
    for f in scheme.fields:
        value = split.get(f.code)
        issue = by_field.get(f.code)
        if issue is None and value is not None and not result.valid:
            # Structure failures carry no field; still say whether this field's own value is fine.
            own = ns.field_issue(scheme, f, value.upper() if scheme.case == "any" else value)
            issue = own
        if issue is None and value is None and f.required:
            issue = ns.FieldIssue("numbering_field_missing", f.code)
        parts.append(
            {
                "code": f.code,
                "value": value,
                "required": f.required,
                "ok": issue is None and (value is not None or not f.required),
                "issue": issue.code if issue else None,
                "expected": _expected(f),
            }
        )
    violations = [
        {**i.as_dict(), "expected": _expected(scheme.field(i.field)) if i.field and scheme.field(i.field) else ""}
        for i in result.issues
    ]
    suggestion = None
    if not result.valid:
        defaults = {f.code: f.default for f in scheme.fields if f.default}
        fixed = ns.suggest(scheme, base, defaults=defaults, metadata_codes=meta)
        if fixed:
            suggestion = fixed + ext.lower()
    return {
        "valid": result.valid,
        "filename": filename,
        "base": base,
        "extension": ext,
        "parts": parts,
        "violations": violations,
        "suggestion": suggestion,
        "mask": scheme.mask_text(),
    }


__all__ = [
    "DEFAULT_PRESET",
    "FILE_KINDS",
    "NAMING_MODES",
    "MaskField",
    "NamingScheme",
    "check_name",
    "list_presets",
    "preset",
    "preset_for_country",
    "preset_scheme",
    "scheme_errors",
]
