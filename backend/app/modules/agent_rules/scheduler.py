# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Fire enabled schedule-triggered rules whose next run time has come (one pass per tick)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy import select

logger = logging.getLogger(__name__)

MAX_RULES_PER_TICK = 100


async def fire_due_rules(now: datetime | None = None) -> int:
    from app.database import async_session_factory
    from app.modules.agent_rules.models import AgentRule
    from app.modules.agent_rules.service import fire_rules

    now = now or datetime.now(UTC)
    async with async_session_factory() as session:
        rules = list(
            (
                await session.execute(
                    select(AgentRule)
                    .where(
                        AgentRule.enabled.is_(True),
                        AgentRule.trigger_type == "schedule",
                        AgentRule.next_run_at.is_not(None),
                        AgentRule.next_run_at <= now,
                    )
                    .order_by(AgentRule.next_run_at)
                    .limit(MAX_RULES_PER_TICK)
                )
            )
            .scalars()
            .all()
        )
        if not rules:
            return 0
        fired = await fire_rules(session, rules, trigger="schedule", now=now)
        await session.commit()
    if fired:
        logger.info("agent_rules scheduler fired %d rule(s)", fired)
    return fired
