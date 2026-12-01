# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Project skills hook: the rules of a project, readable by people and by every AI surface.

Two registries, neither of which imports a module:

* **Rule providers.** A module that owns a live rule (a naming scheme, a
  required sheet set, a norms registry) registers ONE provider under a name
  with :func:`register_skill_provider`. A provider is an async callable
  ``fn(session, project_id, op, args) -> dict | None``; it answers the
  operations it knows and returns ``None`` for the rest. A module that is not
  installed simply never registers, and every caller sees "not configured".

  Operations (``op``) and the shape a provider returns:

  ``rules``               ``{"rules": [{"key", "title", "text", "kind"?, "source"?}]}``
  ``check_name``          args ``{"name", "folder_id"?, "kind"?}`` ->
                          ``{"ok": bool, "violations": [{"field", "value", "code"}], "suggestion"?: str}``
  ``check_completeness``  args ``{"package_id"?, "container_ids"?, "sheet_numbers"?}`` ->
                          ``{"complete": bool, "missing": [str], "extra"?: [str], "expected"?: int}``
  ``find_norm``           args ``{"query", "limit"?}`` ->
                          ``{"norms": [{"code", "title", "clause"?, "edition"?, "status"?}]}``

* **Skills source.** The project skills module registers itself as the one
  source that renders the stored skills into an agent's system prompt under a
  token budget, and lists them as passages for the document assistant. With no
  source registered both calls return empty values.

A provider that raises is logged and skipped: one broken module must not take
the agent run down with it.
"""

from __future__ import annotations

import logging
import math
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

logger = logging.getLogger(__name__)

OP_RULES = "rules"
OP_CHECK_NAME = "check_name"
OP_CHECK_COMPLETENESS = "check_completeness"
OP_FIND_NORM = "find_norm"
OPS = (OP_RULES, OP_CHECK_NAME, OP_CHECK_COMPLETENESS, OP_FIND_NORM)

SkillProvider = Callable[[Any, uuid.UUID, str, dict[str, Any]], Awaitable[dict[str, Any] | None]]

_PROVIDERS: dict[str, SkillProvider] = {}


def register_skill_provider(name: str, fn: SkillProvider) -> None:
    """Register (or replace, by name) a rule provider."""
    if not name:
        msg = "A skill provider needs a name"
        raise ValueError(msg)
    _PROVIDERS[name] = fn


def unregister_skill_provider(name: str) -> None:
    _PROVIDERS.pop(name, None)


def skill_provider_names() -> list[str]:
    return sorted(_PROVIDERS)


async def call_skill_providers(
    session: Any, project_id: uuid.UUID, op: str, args: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """Ask every provider; return the non-empty answers, each tagged with ``provider``."""
    out: list[dict[str, Any]] = []
    for name, fn in list(_PROVIDERS.items()):
        try:
            answer = await fn(session, project_id, op, dict(args or {}))
        except Exception:  # noqa: BLE001 - a broken provider is skipped, never fatal
            logger.warning("Skill provider %s failed on %s", name, op, exc_info=True)
            continue
        if answer:
            out.append({**answer, "provider": name})
    return out


class SkillsSource(Protocol):
    """What the project skills module offers to agents and the document assistant."""

    async def context(self, session: Any, project_id: uuid.UUID, *, query: str, budget_tokens: int) -> str: ...

    async def entries(self, session: Any, project_id: uuid.UUID) -> list[dict[str, Any]]: ...


_SOURCE: dict[str, SkillsSource] = {}


def register_skills_source(source: SkillsSource | None) -> None:
    """Install (or with ``None`` remove) the one skills source."""
    if source is None:
        _SOURCE.pop("source", None)
    else:
        _SOURCE["source"] = source


async def build_skills_context(
    session: Any, project_id: uuid.UUID | str | None, *, query: str = "", budget_tokens: int = 1_500
) -> str:
    """The project's rules as a system-prompt block, or ``""`` when none apply or nothing is installed."""
    source = _SOURCE.get("source")
    if source is None or not project_id or budget_tokens <= 0:
        return ""
    try:
        pid = project_id if isinstance(project_id, uuid.UUID) else uuid.UUID(str(project_id))
        return await source.context(session, pid, query=query, budget_tokens=budget_tokens)
    except Exception:  # noqa: BLE001 - rules are context, never a reason to fail a run
        logger.warning("Project skills context unavailable for %s", project_id, exc_info=True)
        return ""


async def skill_entries(session: Any, project_id: uuid.UUID) -> list[dict[str, Any]]:
    """Every active skill of the project as ``{"id", "key", "title", "text", "kind", "version"}``."""
    source = _SOURCE.get("source")
    if source is None:
        return []
    try:
        return await source.entries(session, project_id)
    except Exception:  # noqa: BLE001
        logger.warning("Project skills unavailable for %s", project_id, exc_info=True)
        return []


MAX_CONTEXT_TOKENS = 1_500


def skills_budget(max_total_tokens: int | None) -> int:
    """Tokens the rules may take in one run: a fifth of the run's token cap, never more than 1 500."""
    cap = int(max_total_tokens or 0)
    return MAX_CONTEXT_TOKENS if cap <= 0 else min(MAX_CONTEXT_TOKENS, cap // 5)


def estimate_tokens(text: str) -> int:
    """A deliberately high token estimate: Latin text ~4 chars a token, other scripts ~2."""
    if not text:
        return 0
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    return math.ceil(ascii_chars / 4 + (len(text) - ascii_chars) / 2)


__all__ = [
    "OPS",
    "OP_CHECK_COMPLETENESS",
    "OP_CHECK_NAME",
    "OP_FIND_NORM",
    "OP_RULES",
    "SkillProvider",
    "SkillsSource",
    "build_skills_context",
    "call_skill_providers",
    "estimate_tokens",
    "register_skill_provider",
    "register_skills_source",
    "skill_entries",
    "skill_provider_names",
    "skills_budget",
    "unregister_skill_provider",
]
