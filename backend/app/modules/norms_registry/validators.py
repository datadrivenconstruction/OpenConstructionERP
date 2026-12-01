# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Pure checks on a project's norm references. The core rules ``norms_registry.*`` wrap these.

Payload (built by :meth:`NormsRegistryService.validation_payload`)::

    {
      "project": {"name": str, "active": bool},
      "selected_documents": [{"code", "edition", "status", "successor"}],
      "links": [{"citation", "status", "successor", "target_kind", "verification"}],
      "documents": [{"code", "edition", "effective_from", "effective_to"}]
    }
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Finding:
    """One failed check; ``params`` fill the translated message."""

    element_ref: str
    params: dict[str, str] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)


def _label(doc: dict[str, Any]) -> str:
    code, edition = str(doc.get("code") or ""), str(doc.get("edition") or "")
    return f"{code}:{edition}" if edition and edition not in code else code


def _active(payload: dict[str, Any]) -> bool:
    return bool((payload.get("project") or {}).get("active", True))


def check_superseded_selected(payload: dict[str, Any]) -> list[Finding]:
    """An active project should not declare a superseded or withdrawn norm applicable."""
    if not _active(payload):
        return []
    return [
        Finding(
            _label(doc),
            {"document": _label(doc), "status": str(doc.get("status")), "successor": str(doc.get("successor") or "-")},
        )
        for doc in payload.get("selected_documents") or []
        if doc.get("status") in ("superseded", "withdrawn")
    ]


def check_superseded_reference(payload: dict[str, Any]) -> list[Finding]:
    """A record of an active project cites a clause of a superseded or withdrawn norm."""
    if not _active(payload):
        return []
    return [
        Finding(
            str(link.get("citation") or ""),
            {
                "citation": str(link.get("citation") or ""),
                "status": str(link.get("status")),
                "record": str(link.get("target_kind") or ""),
                "successor": str(link.get("successor") or "-"),
            },
            {"target_kind": link.get("target_kind"), "target_id": str(link.get("target_id") or "")},
        )
        for link in payload.get("links") or []
        if link.get("status") in ("superseded", "withdrawn")
    ]


def check_unverified_reference(payload: dict[str, Any]) -> list[Finding]:
    """A cited clause comes from seed data not yet checked against the published text."""
    return [
        Finding(str(link.get("citation") or ""), {"citation": str(link.get("citation") or "")})
        for link in payload.get("links") or []
        if link.get("verification") == "to_verify"
    ]


def check_effective_dates(payload: dict[str, Any]) -> list[Finding]:
    """A document cannot stop applying before it starts."""
    findings = []
    for doc in payload.get("documents") or []:
        start, end = doc.get("effective_from"), doc.get("effective_to")
        if start and end and str(end) < str(start):
            findings.append(Finding(_label(doc), {"document": _label(doc), "start": str(start), "end": str(end)}))
    return findings


__all__ = [
    "Finding",
    "check_effective_dates",
    "check_superseded_reference",
    "check_superseded_selected",
    "check_unverified_reference",
]
