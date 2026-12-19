# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure resolution logic: which targets address an element, what an article's specification says, where it conflicts.

No ORM and no database. An element is a plain mapping that carries whichever identities its project has:
``element_key`` (a project made in the design tools), ``ifc_class`` and ``ifc_guid`` (an imported model).
A selector of one kind never matches an element that lacks that identity, so a project without IFC data
is not matched by IFC selectors and the reverse.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.modules.requirements.evaluator import OPERATORS, VALUE_OPTIONAL, evaluate

SELECTOR_KINDS: tuple[str, ...] = ("element_key", "ifc_class", "ifc_guid", "any")
SOURCE_FIELDS: tuple[str, ...] = (
    "entity",
    "attribute",
    "constraint_type",
    "constraint_value",
    "unit",
    "category",
    "priority",
    "verification_method",
    "originator",
    "rationale",
    "source_ref",
)


def selector_matches(kind: str, ref: str, element: Mapping[str, Any]) -> bool:
    """Whether one selector addresses ``element``. ``element_key`` accepts ``*`` wildcards, ``ifc_class`` ignores case."""
    if kind == "any":
        return True
    if kind == "element_key":
        key = str(element.get("element_key") or "")
        return bool(key) and bool(ref) and (key == ref or ("*" in ref and fnmatch.fnmatchcase(key, ref)))
    if kind == "ifc_class":
        cls = str(element.get("ifc_class") or "")
        return bool(cls) and bool(ref) and cls.casefold() == ref.casefold()
    if kind == "ifc_guid":
        guid = str(element.get("ifc_guid") or "")
        return bool(guid) and bool(ref) and guid == ref
    return False


def selector_valid(kind: str, ref: str) -> bool:
    """A known kind, and a reference for every kind except ``any``."""
    return kind in SELECTOR_KINDS and (kind == "any" or bool(str(ref).strip()))


def targets_for_element(targets: Iterable[Mapping[str, Any]], element: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The confirmed targets whose selector addresses ``element``."""
    return [
        t
        for t in targets
        if t.get("confirmed") and selector_matches(str(t["selector_kind"]), str(t["selector_ref"]), element)
    ]


def spec_line(requirement: Mapping[str, Any], target: Mapping[str, Any]) -> dict[str, Any]:
    """One line of an article's specification: the requirement as it stands, with the selector it applies to."""
    return {
        "requirement_id": str(requirement["id"]),
        "entity": requirement["entity"],
        "attribute": requirement["attribute"],
        "constraint_type": requirement["constraint_type"],
        "constraint_value": requirement["constraint_value"],
        "unit": requirement["unit"],
        "category": requirement["category"],
        "priority": requirement["priority"],
        "verification_method": requirement["verification_method"],
        "source_ref": requirement["source_ref"],
        "selector_kind": target["selector_kind"],
        "selector_ref": target["selector_ref"],
    }


def spec_lines(
    requirements: Mapping[Any, Mapping[str, Any]], targets: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """The specification lines of the confirmed targets whose requirement still exists, in a stable order."""
    lines = [
        spec_line(requirements[t["requirement_id"]], t)
        for t in targets
        if t.get("confirmed") and t["requirement_id"] in requirements
    ]
    return sorted(
        lines, key=lambda x: (x["entity"], x["attribute"], x["requirement_id"], x["selector_kind"], x["selector_ref"])
    )


def spec_hash(attributes: Mapping[str, Any], lines: list[dict[str, Any]]) -> str:
    """SHA-256 of the article's attributes and lines: what a release fixes and drift is measured against."""
    body = json.dumps({"attributes": attributes, "lines": lines}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode()).hexdigest()


@dataclass(frozen=True)
class Conflict:
    """Two requirement lines on one attribute that no value can satisfy together."""

    entity: str
    attribute: str
    first: str
    second: str


def _number(value: Any) -> float | None:
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _contradict(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    ta, tb = str(a["constraint_type"]), str(b["constraint_type"])
    if ta == "equals" and tb in OPERATORS and tb not in VALUE_OPTIONAL | {"regex"}:
        return not evaluate(tb, str(b["constraint_value"]), a["constraint_value"]).passed
    if tb == "equals" and ta in OPERATORS and ta not in VALUE_OPTIONAL | {"regex"}:
        return not evaluate(ta, str(a["constraint_value"]), b["constraint_value"]).passed
    if {ta, tb} == {"min", "max"}:
        low, high = (a, b) if ta == "min" else (b, a)
        lo, hi = _number(low["constraint_value"]), _number(high["constraint_value"])
        return lo is not None and hi is not None and lo > hi
    return False


def conflicts(lines: Iterable[Mapping[str, Any]]) -> list[Conflict]:
    """Pairs of lines on the same entity and attribute whose constraints exclude each other."""
    groups: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for line in lines:
        groups.setdefault((str(line["entity"]).casefold(), str(line["attribute"]).casefold()), []).append(line)
    found: list[Conflict] = []
    for (entity, attribute), group in sorted(groups.items()):
        for i, a in enumerate(group):
            for b in group[i + 1 :]:
                if a["requirement_id"] != b["requirement_id"] and _contradict(a, b):
                    found.append(Conflict(entity, attribute, str(a["requirement_id"]), str(b["requirement_id"])))
    return found


ROW_PROBLEMS: tuple[str, ...] = (
    "entity_missing",
    "attribute_missing",
    "operator_unknown",
    "value_missing",
    "too_long",
)


def _raw_draft(columns: Mapping[str, str], defaults: Mapping[str, Any], row: Mapping[str, Any]) -> dict[str, str]:
    draft: dict[str, str] = {}
    for field in SOURCE_FIELDS:
        raw = row.get(columns.get(field, field))
        value = str(raw).strip() if raw is not None else ""
        draft[field] = value or str(defaults.get(field, "") or "")
    draft["constraint_type"] = draft["constraint_type"] or "equals"
    return draft


def draft_problems(draft: Mapping[str, str]) -> list[str]:
    """Why a draft cannot become a requirement, as codes of :data:`ROW_PROBLEMS`; empty when it can."""
    out: list[str] = []
    if not draft["entity"]:
        out.append("entity_missing")
    if not draft["attribute"]:
        out.append("attribute_missing")
    if draft["constraint_type"] not in OPERATORS:
        out.append("operator_unknown")
    elif draft["constraint_type"] not in VALUE_OPTIONAL and not draft["constraint_value"]:
        out.append("value_missing")
    if len(draft["constraint_value"]) > 500 or max(len(draft["entity"]), len(draft["attribute"])) > 255:
        out.append("too_long")
    return out


def row_problems(columns: Mapping[str, str], defaults: Mapping[str, Any], row: Mapping[str, Any]) -> list[str]:
    """The problems of one source row read through ``columns`` and ``defaults``."""
    return draft_problems(_raw_draft(columns, defaults, row))


def draft_from_row(
    columns: Mapping[str, str], defaults: Mapping[str, Any], row: Mapping[str, Any]
) -> dict[str, str] | None:
    """One requirement draft from a parsed source row, or ``None`` when :func:`draft_problems` finds any.

    ``columns`` maps a requirement field to the source column that carries it; ``defaults`` fills a field the
    row does not give. A row that names no ``constraint_type`` is read as ``equals``.
    """
    draft = _raw_draft(columns, defaults, row)
    return None if draft_problems(draft) else draft


def draft_key(draft: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    """What makes two requirement drafts the same requirement: used to skip rows that already exist."""
    return tuple(  # type: ignore[return-value]
        str(draft[f]).strip().casefold() for f in ("entity", "attribute", "constraint_type", "constraint_value", "unit")
    )
