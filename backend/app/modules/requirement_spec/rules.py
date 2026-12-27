# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Findings about an article's specification, as pure functions of plain data.

The service refuses a release on an ``error`` finding; the validation rules (``validators.py``) report the
same findings through the validation engine, so a check has one implementation.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.modules.requirement_spec import resolver

ERROR = "error"
WARNING = "warning"


@dataclass(frozen=True)
class Finding:
    """One thing wrong with a specification: a stable ``code``, how bad, and the record it is about."""

    code: str
    severity: str
    ref: str


def article_findings(
    *,
    article_code: str,
    lines: list[dict[str, Any]],
    targets: Iterable[Mapping[str, Any]],
    requirements: Mapping[Any, Mapping[str, Any]],
) -> list[Finding]:
    """Everything the validation rules say about one article.

    ``targets`` are all targets of the article, confirmed or not.
    """
    out: list[Finding] = []
    targets = list(targets)
    if not lines:
        out.append(Finding("article_without_requirements", ERROR, article_code))
    for t in targets:
        ref = f"{article_code}:{t['requirement_id']}"
        if not resolver.selector_valid(str(t["selector_kind"]), str(t["selector_ref"])):
            out.append(Finding("target_selector_invalid", ERROR, ref))
        if t["requirement_id"] not in requirements:
            out.append(Finding("target_requirement_missing", ERROR, ref))
        elif not t.get("confirmed"):
            out.append(Finding("target_unconfirmed", WARNING, ref))
    for c in resolver.conflicts(lines):
        out.append(Finding("constraint_conflict", ERROR, f"{c.entity}.{c.attribute}"))
    for line in lines:
        ref = f"{article_code}:{line['requirement_id']}"
        if line["priority"] == "must" and not line["verification_method"]:
            out.append(Finding("requirement_unverifiable", WARNING, ref))
        if not line["source_ref"]:
            out.append(Finding("requirement_without_origin", WARNING, ref))
    return out


def position_findings(*, article_code: str, lines: Iterable[Mapping[str, Any]], linked: Iterable[str]) -> list[Finding]:
    """Requirements no BOQ item prices, once the article is linked to the BOQ at all.

    ``linked`` are the ids of the requirements with a confirmed item. An article nobody linked to a bill is
    not measured by this rule: most specifications are written before there is one.
    """
    ids = list(dict.fromkeys(str(line["requirement_id"]) for line in lines))
    have = {str(i) for i in linked}
    if not have.intersection(ids):
        return []
    return [Finding("requirement_without_position", WARNING, f"{article_code}:{i}") for i in ids if i not in have]


def release_findings(*, article_code: str, current_hash: str, released_hash: str | None) -> list[Finding]:
    """A release the specification has moved away from."""
    if released_hash is not None and released_hash != current_hash:
        return [Finding("release_stale", WARNING, article_code)]
    return []


def source_findings(states: Iterable[Mapping[str, Any]]) -> list[Finding]:
    """Sources whose extraction cannot be relied on: changed since read, failed, or never reviewed."""
    out: list[Finding] = []
    for s in states:
        if s["status"] == "stale":
            out.append(Finding("source_stale", WARNING, str(s["source_ref"])))
        elif s["status"] == "failed":
            out.append(Finding("source_failed", ERROR, str(s["source_ref"])))
        elif s["status"] == "extracted":
            out.append(Finding("source_unreviewed", WARNING, str(s["source_ref"])))
    return out


def errors(findings: Iterable[Finding]) -> list[Finding]:
    """The findings that refuse a release."""
    return [f for f in findings if f.severity == ERROR]
