# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Checks a module runs before revisions are formally issued (a transmittal, a release).

The issuing module cannot import every module that has an opinion about what it
sends, so the opinions register here, like the CDE container-code checkers. A
checker gets the session, the project, the revision ids and a context dict (who
issues, the record's metadata) and returns findings: ``error`` refuses the
issue, ``warning`` goes back with the response. A checker that raises is logged
and skipped: a bug in one module must not stop every transmittal.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class IssueFinding:
    """One objection to an issue: ``code`` is a stable message key suffix."""

    code: str
    severity: Literal["error", "warning"]
    detail: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "severity": self.severity, "params": dict(self.detail)}


IssueChecker = Callable[[Any, uuid.UUID, list[uuid.UUID], dict[str, Any]], Awaitable[Sequence[IssueFinding] | None]]

_CHECKERS: dict[str, IssueChecker] = {}


def register_issue_checker(name: str, checker: IssueChecker) -> None:
    """Register (or replace, by name) a checker."""
    _CHECKERS[name] = checker


def unregister_issue_checker(name: str) -> None:
    _CHECKERS.pop(name, None)


async def run_issue_checkers(
    session: Any,
    *,
    project_id: uuid.UUID,
    revision_ids: Sequence[uuid.UUID],
    context: dict[str, Any] | None = None,
) -> list[IssueFinding]:
    """Every registered checker's findings, in registration order."""
    out: list[IssueFinding] = []
    ids = list(revision_ids)
    for name, checker in list(_CHECKERS.items()):
        try:
            found = await checker(session, project_id, ids, dict(context or {}))
        except Exception:
            logger.warning("issue check %s failed; skipped", name, exc_info=True)
            continue
        out.extend(found or [])
    return out


def errors_of(findings: Sequence[IssueFinding]) -> list[IssueFinding]:
    return [f for f in findings if f.severity == "error"]


__all__ = [
    "IssueChecker",
    "IssueFinding",
    "errors_of",
    "register_issue_checker",
    "run_issue_checkers",
    "unregister_issue_checker",
]
