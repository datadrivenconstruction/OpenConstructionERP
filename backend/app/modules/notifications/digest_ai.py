# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Optional AI paragraph on top of a digest.

The model only suggests: the deterministic list stays the digest and the
paragraph is labelled as an AI suggestion where it is shown. It is skipped,
and the digest goes out deterministic, when

* no AI provider is configured for the person,
* a project in the digest has its agent kill switch (``ProjectAgentGuard``)
  on; that project's items are left out of the model's input, and
* the model fails, or writes a number that is not in the facts it was given.

The token cap is the smallest ``max_tokens_per_run`` among the digest's
projects (agent ``digest_summary``, default of the agent catalogue).
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.digest_content import DigestItem, group_items

logger = logging.getLogger(__name__)

AGENT_NAME = "digest_summary"
_MAX_INPUT_CHARS = 6000
# Whole numbers only: digit runs inside ids (uuid hex) must not vouch for an invented figure.
_NUMBER = re.compile(r"(?<![\w.-])\d+(?:[.,]\d+)?(?![\w-])")


@dataclass
class AISummary:
    """A model-written paragraph and how well it is grounded in the facts."""

    text: str
    tokens: int
    grounding: float  # share of the paragraph's numbers found in the facts; 1.0 = all


def _facts(items: list[DigestItem], today_iso: str) -> str:
    rows = []
    for pid, name, groups in group_items(items):
        for cat, group in groups:
            rows.append(
                {
                    "project": name or pid,
                    "category": cat,
                    "count": len(group),
                    "items": [
                        {"ref": i.ref, "title": i.title, "due": i.due.isoformat() if i.due else None}
                        for i in group[:10]
                    ],
                }
            )
    return json.dumps({"today": today_iso, "groups": rows}, ensure_ascii=False)[:_MAX_INPUT_CHARS]


def grounding_score(text: str, facts: str) -> float:
    """Share of the numbers in ``text`` that also occur in ``facts`` (1.0 when it has none)."""
    nums = _NUMBER.findall(text)
    if not nums:
        return 1.0
    known = set(_NUMBER.findall(facts))
    return sum(1 for n in nums if n in known) / len(nums)


async def allowed_items(session: AsyncSession, items: list[DigestItem]) -> tuple[list[DigestItem], int]:
    """Drop items of halted projects; return the rest and the token cap to use."""
    from app.modules.ai_agents.catalogue import DEFAULT_MAX_TOKENS_PER_RUN
    from app.modules.ai_agents.models import ProjectAgentGuard, ProjectAgentSetting

    ids: list[uuid.UUID] = []
    for pid in {i.project_id for i in items if i.project_id}:
        try:
            ids.append(uuid.UUID(str(pid)))
        except ValueError:
            continue
    halted: set[str] = set()
    cap = DEFAULT_MAX_TOKENS_PER_RUN
    if ids:
        guards = (
            (
                await session.execute(
                    select(ProjectAgentGuard.project_id).where(
                        ProjectAgentGuard.project_id.in_(ids), ProjectAgentGuard.halted.is_(True)
                    )
                )
            )
            .scalars()
            .all()
        )
        halted = {str(g) for g in guards}
        caps = (
            (
                await session.execute(
                    select(ProjectAgentSetting.max_tokens_per_run).where(
                        ProjectAgentSetting.project_id.in_(ids), ProjectAgentSetting.agent_name == AGENT_NAME
                    )
                )
            )
            .scalars()
            .all()
        )
        if caps:
            cap = min(cap, *caps)
    return [i for i in items if not i.project_id or i.project_id not in halted], cap


async def summarise(
    session: AsyncSession,
    user_id: uuid.UUID,
    items: list[DigestItem],
    *,
    locale: str | None,
    today_iso: str,
    llm: Any | None = None,
) -> AISummary | None:
    """A grounded AI paragraph for ``items``, or ``None`` to fall back to the plain digest."""
    if not items:
        return None
    try:
        usable, cap = await allowed_items(session, items)
        if not usable:
            return None
        bridge = llm
        if bridge is None:
            from app.modules.ai_agents.service import _resolve_production_llm

            bridge = await _resolve_production_llm(session, user_id)
        if bridge is None:
            return None
        from app.modules.ai_agents.base import Agent, AgentRunner

        facts = _facts(usable, today_iso)
        agent = Agent(
            name=AGENT_NAME,
            system_prompt=(
                "Write a short summary, at most 4 sentences, of what needs the reader's attention in this "
                f"construction project digest. Write in the language with code '{locale or 'en'}'. Use only the "
                "facts in the JSON, never add a number, name or date that is not in it, and say what is most "
                "urgent first."
            ),
            max_iterations=1,
            allowed_tools=[],
            max_total_tokens=cap,
        )
        result = await AgentRunner(bridge).run(agent, facts)
        if result.status != "completed" or not (result.final_output or "").strip():
            return None
        text = result.final_output.strip()
        score = grounding_score(text, facts)
        if score < 1.0:
            logger.info("digest AI summary dropped: grounding %.2f", score)
            return None
        return AISummary(text=text, tokens=int(result.total_tokens or 0), grounding=score)
    except Exception:
        logger.warning("digest AI summary failed, sending the plain digest", exc_info=True)
        return None
