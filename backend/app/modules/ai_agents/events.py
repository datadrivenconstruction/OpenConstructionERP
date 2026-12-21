# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Event-triggered custom-agent runs.

When a platform event the bus already publishes fires (an RFI is created, a
document is uploaded, a BOQ position changes), every custom agent subscribed to
the matching trigger is run with the event's context, on behalf of the agent's
creator. The run lands in the same run list as manual runs, tagged
``trigger_source="event:<trigger>"``.

Guarantees:

* **Suggestions only.** A triggered run is an ordinary agent run: it produces a
  reviewable answer or proposal and writes nothing to the project.
* **Never blocks or breaks the publisher.** The bus handler only appends the
  event to an in-memory batch and returns; it cannot raise. The run happens
  later in a separate task with its own session.
* **Debounced.** Events for the same trigger and scope (project, or BOQ for
  position events) that arrive within :data:`DEBOUNCE_SECONDS` collapse into
  one batch, so 500 positions edited at once start one run per agent, not 500.
* **Rate-limited.** Each agent fires at most :data:`MAX_RUNS_PER_AGENT_PER_HOUR`
  times per rolling hour; the first refused batch in a window is recorded as a
  ``skipped`` run with reason ``rate_limited`` so the owner can see it.
* **Scoped.** An agent fires only when its creator is active, holds
  ``ai_agents.run`` and may access the event's project (admin, owner or team
  member: the same rule as :func:`app.dependencies.verify_project_access`).
* **No database work without a subscriber.** The set of trigger slugs any
  agent subscribes to is cached in memory (:class:`SubscribedTriggers`), so an
  event nobody listens to is dropped at intake and a batch for it never opens a
  session. Saving triggers invalidates the cache; a TTL covers other workers.
* **One run at a time.** Batches execute sequentially behind one lock, which
  bounds LLM calls and memory on the single-process deploy.

No new dependency and no new service: an asyncio timer per pending batch.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.core.events import Event, event_bus

logger = logging.getLogger(__name__)

# Event-bus event name -> agent trigger slug. Only events with a live publisher
# are listed; the trigger catalogue offers exactly the slugs that appear here.
EVENT_TO_TRIGGER: dict[str, str] = {
    "rfi.created": "rfi_created",
    "document.uploaded": "document_uploaded",
    "boq.position.created": "boq_position_changed",
    "boq.position.updated": "boq_position_changed",
    "boq.position.deleted": "boq_position_changed",
    "boq.positions.bulk_created": "boq_position_changed",
}

# Back-compat alias for callers that imported the private name.
_EVENT_TO_TRIGGER = EVENT_TO_TRIGGER

DEBOUNCE_SECONDS = 30.0
MAX_RUNS_PER_AGENT_PER_HOUR = 12
RATE_WINDOW_SECONDS = 3600.0
# Distinct pending batches held in memory; beyond this new scopes are dropped
# (with a warning) until the next flush. Bounds RAM under a pathological storm.
MAX_PENDING_BATCHES = 500
# Record ids quoted in the prompt of a collapsed batch.
MAX_SAMPLE_IDS = 20
# Payload values kept from a batch's first event: only scalars feed the prompt.
MAX_FIRST_VALUE_CHARS = 500
# Agents whose rate-limit history is kept before expired entries are swept.
MAX_TRACKED_AGENTS = 1000

# Seconds a cached subscriber set stays valid; bounds staleness across workers.
SUBSCRIBERS_TTL_SECONDS = 300.0

_ID_KEYS: dict[str, str] = {
    "rfi_created": "rfi_id",
    "document_uploaded": "document_id",
    "boq_position_changed": "position_id",
}

_SINGLE_PROMPTS: dict[str, str] = {
    "rfi_created": (
        "A new RFI (number {rfi_number}) was just created on project {project_id}. "
        "RFI id: {rfi_id}. Do your task for this RFI and report the result."
    ),
    "document_uploaded": (
        "A new document '{name}' (category {category}) was just uploaded to "
        "project {project_id}. Document id: {document_id}. Do your task for this "
        "document and report the result."
    ),
    "boq_position_changed": (
        "A BOQ position changed ({event}) in BOQ {boq_id} on project {project_id}. "
        "Position id: {position_id}. Do your task for this change and report the result."
    ),
}

_BATCH_PROMPT = (
    "{count} '{trigger}' events happened on project {project_id}{boq_part} within a short window. "
    "Affected record ids{more}: {ids}. Do your task for these changes and report the result."
)

_SUGGESTION_SUFFIX = " Suggest only: nothing you propose is applied without a person confirming it."

_DEFAULT_TRIGGER_PROMPT = "A '{trigger}' event just fired. Run your task and report the result."


class _DefaultDict(dict):
    """``str.format_map`` helper: missing keys render empty instead of raising."""

    def __missing__(self, key: str) -> str:
        return ""


def _build_input(trigger: str, data: dict[str, Any]) -> str:
    """Render the prompt for a single event."""
    template = _SINGLE_PROMPTS.get(trigger, _DEFAULT_TRIGGER_PROMPT)
    safe: dict[str, str] = {"trigger": trigger}
    safe.update({k: ("" if v is None else str(v)) for k, v in data.items()})
    try:
        return template.format_map(_DefaultDict(safe)) + _SUGGESTION_SUFFIX
    except Exception:  # noqa: BLE001 - a bad payload never breaks dispatch
        return _DEFAULT_TRIGGER_PROMPT.format(trigger=trigger) + _SUGGESTION_SUFFIX


def _coerce_uuid(raw: object) -> uuid.UUID | None:
    """Best-effort UUID coercion (``None`` for empty or malformed input)."""
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw))
    except (ValueError, TypeError):
        return None


# Kept for callers of the previous helper name.
_coerce_project_id = _coerce_uuid


def _event_ids(trigger: str, data: dict[str, Any]) -> list[str]:
    """Record ids an event refers to (a bulk event can carry many)."""
    many = data.get("position_ids")
    if isinstance(many, list):
        return [str(x) for x in many]
    one = data.get(_ID_KEYS.get(trigger, ""))
    return [str(one)] if one else []


@dataclass
class TriggerBatch:
    """Events for one trigger and one scope collected during a debounce window."""

    trigger: str
    project_id: uuid.UUID | None
    boq_id: uuid.UUID | None
    count: int = 0
    first: dict[str, Any] = field(default_factory=dict)
    ids: list[str] = field(default_factory=list)

    def add(self, event_name: str, data: dict[str, Any]) -> None:
        ids = _event_ids(self.trigger, data)
        if self.count == 0:
            # A bulk payload can carry thousands of ids; the batch keeps a bounded sample instead.
            self.first = {
                k: v[:MAX_FIRST_VALUE_CHARS] if isinstance(v, str) else v
                for k, v in data.items()
                if not isinstance(v, (list, tuple, set, frozenset, dict, bytes))
            }
            self.first["event"] = event_name
        self.count += max(1, len(ids))
        for rid in ids:
            if len(self.ids) >= MAX_SAMPLE_IDS:
                break
            if rid not in self.ids:
                self.ids.append(rid)

    def build_input(self) -> str:
        """Prompt for the batch: the single-event text, or a collapsed summary."""
        if self.count <= 1:
            return _build_input(self.trigger, {**self.first, "project_id": self.project_id})
        more = f" (first {len(self.ids)})" if self.count > len(self.ids) else ""
        boq_part = f", BOQ {self.boq_id}" if self.boq_id else ""
        return (
            _BATCH_PROMPT.format(
                count=self.count,
                trigger=self.trigger,
                project_id=self.project_id,
                boq_part=boq_part,
                more=more,
                ids=", ".join(self.ids) or "-",
            )
            + _SUGGESTION_SUFFIX
        )


class AgentRateLimiter:
    """Rolling-window cap on triggered runs per agent (in memory, per process)."""

    def __init__(
        self,
        max_runs: int = MAX_RUNS_PER_AGENT_PER_HOUR,
        window_seconds: float = RATE_WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_runs = max_runs
        self.window = window_seconds
        self.clock = clock
        self._fired: dict[uuid.UUID, deque[float]] = {}
        self._noted: dict[uuid.UUID, float] = {}

    def _prune(self, agent_id: uuid.UUID, now: float) -> deque[float]:
        hits = self._fired.setdefault(agent_id, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        return hits

    def _sweep(self, now: float) -> None:
        """Forget agents whose window has fully expired, so a long-lived process stays bounded."""
        if len(self._fired) > MAX_TRACKED_AGENTS:
            for key in [k for k, hits in self._fired.items() if not hits or now - hits[-1] >= self.window]:
                del self._fired[key]
        if len(self._noted) > MAX_TRACKED_AGENTS:
            for key in [k for k, last in self._noted.items() if now - last >= self.window]:
                del self._noted[key]

    def try_acquire(self, agent_id: uuid.UUID) -> bool:
        """Take a slot for ``agent_id``; ``False`` when the window is full."""
        now = self.clock()
        self._sweep(now)
        hits = self._prune(agent_id, now)
        if len(hits) >= self.max_runs:
            return False
        hits.append(now)
        return True

    def should_record_refusal(self, agent_id: uuid.UUID) -> bool:
        """``True`` once per window, so a refusal is visible without flooding the run list."""
        now = self.clock()
        last = self._noted.get(agent_id)
        if last is not None and now - last < self.window:
            return False
        self._noted[agent_id] = now
        return True


class SubscribedTriggers:
    """In-memory set of trigger slugs at least one custom agent subscribes to.

    ``None`` means unknown: the next flush loads it with one query. While the
    set is known and fresh, events for an absent trigger cost no database work.
    """

    def __init__(self, ttl_seconds: float = SUBSCRIBERS_TTL_SECONDS, clock: Callable[[], float] = time.monotonic):
        self.ttl = ttl_seconds
        self.clock = clock
        self.names: frozenset[str] | None = None
        self._loaded_at = 0.0

    def is_fresh(self) -> bool:
        return self.names is not None and self.clock() - self._loaded_at < self.ttl

    def known_absent(self, trigger: str) -> bool:
        """``True`` only when the set is fresh and nobody subscribes to ``trigger``."""
        return self.is_fresh() and trigger not in (self.names or frozenset())

    def set(self, names: set[str] | frozenset[str]) -> None:
        self.names = frozenset(names)
        self._loaded_at = self.clock()

    def invalidate(self) -> None:
        self.names = None

    async def load(self, session: Any) -> frozenset[str]:
        """Return the fresh set, reading it from the database when stale."""
        if not self.is_fresh():
            from sqlalchemy import select

            from app.modules.ai_agents.models import CustomAgent

            stmt = select(CustomAgent.automation).where(CustomAgent.automation["triggers"].is_not(None))
            found: set[str] = set()
            for auto in (await session.execute(stmt)).scalars().all():
                triggers = auto.get("triggers") if isinstance(auto, dict) else None
                if isinstance(triggers, list):
                    found.update(str(t) for t in triggers)
            self.set(found)
        return self.names or frozenset()


subscribed_triggers = SubscribedTriggers()


class TriggerDispatcher:
    """Collects trigger events into debounced batches and runs subscribed agents."""

    def __init__(
        self,
        *,
        debounce_seconds: float = DEBOUNCE_SECONDS,
        limiter: AgentRateLimiter | None = None,
        session_factory: Callable[[], Any] | None = None,
        subscribers: SubscribedTriggers | None = None,
    ) -> None:
        self.debounce_seconds = debounce_seconds
        self.limiter = limiter or AgentRateLimiter()
        self.session_factory = session_factory
        self.subscribers = subscribers or subscribed_triggers
        self._pending: dict[tuple[str, str], TriggerBatch] = {}
        self._timers: dict[tuple[str, str], asyncio.TimerHandle] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._run_lock: asyncio.Lock | None = None

    # ── Intake (called from the bus handler; must be cheap and never raise) ──

    @property
    def pending(self) -> dict[tuple[str, str], TriggerBatch]:
        return self._pending

    def enqueue(self, event_name: str, data: dict[str, Any]) -> bool:
        """Add one event to its batch. Returns ``False`` when it was ignored."""
        trigger = EVENT_TO_TRIGGER.get(event_name)
        if trigger is None or self.subscribers.known_absent(trigger):
            return False
        project_id = _coerce_uuid(data.get("project_id"))
        boq_id = _coerce_uuid(data.get("boq_id"))
        # Without a project (or a BOQ to resolve one from) access cannot be
        # checked, and firing anyway would leak the payload to a foreign owner.
        if project_id is None and boq_id is None:
            return False
        scope = f"boq:{boq_id}" if trigger == "boq_position_changed" and boq_id else f"project:{project_id}"
        key = (trigger, scope)
        batch = self._pending.get(key)
        if batch is None:
            if len(self._pending) >= MAX_PENDING_BATCHES:
                logger.warning("ai_agents trigger queue full; dropping %s for %s", event_name, scope)
                return False
            batch = TriggerBatch(trigger=trigger, project_id=project_id, boq_id=boq_id)
            self._pending[key] = batch
            self._arm_timer(key)
        batch.add(event_name, data)
        return True

    def _arm_timer(self, key: tuple[str, str]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # no loop (sync caller): flushed by the next flush_all()
        self._timers[key] = loop.call_later(self.debounce_seconds, self._spawn_flush, key)

    def _spawn_flush(self, key: tuple[str, str]) -> None:
        self._timers.pop(key, None)
        task = asyncio.get_running_loop().create_task(self._flush_key(key), name=f"ai_agents.trigger:{key[0]}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ── Flush ──

    async def flush_all(self) -> int:
        """Run every pending batch now (tests and shutdown). Returns runs started."""
        total = 0
        for key in list(self._pending):
            timer = self._timers.pop(key, None)
            if timer is not None:
                timer.cancel()
            total += await self._flush_key(key)
        return total

    def cancel_pending(self) -> None:
        """Drop pending batches and timers without running them."""
        for timer in self._timers.values():
            timer.cancel()
        self._timers.clear()
        self._pending.clear()

    async def _flush_key(self, key: tuple[str, str]) -> int:
        batch = self._pending.pop(key, None)
        if batch is None or self.subscribers.known_absent(batch.trigger):
            return 0
        if self._run_lock is None:
            self._run_lock = asyncio.Lock()
        try:
            async with self._run_lock:
                return await self._fire_batch(batch)
        except Exception:  # noqa: BLE001 - a failed batch never reaches the publisher
            logger.exception("ai_agents trigger batch %s failed", key)
            return 0

    def _open_session(self) -> Any:
        if self.session_factory is not None:
            return self.session_factory()
        from app.database import async_session_factory

        return async_session_factory()

    async def _fire_batch(self, batch: TriggerBatch) -> int:
        from app.core import cost_scope
        from app.modules.ai_agents.service import AgentService

        started = 0
        async with self._open_session() as session:
            if batch.trigger not in await self.subscribers.load(session):
                return 0
            project_id = batch.project_id
            if project_id is None and batch.boq_id is not None:
                project_id = await _project_of_boq(session, batch.boq_id)
                batch.project_id = project_id
            if project_id is None:
                return 0
            from app.modules.ai_agents.catalogue_service import project_agents_halted

            if await project_agents_halted(session, project_id):
                logger.info("ai_agents trigger %s dropped: agents are stopped on project %s", batch.trigger, project_id)
                return 0
            service = AgentService(session)
            agents = await service.custom_repo.list_subscribed_to_trigger(batch.trigger)
            # Plain values first: start_run expires the identity map.
            targets = [(a.id, a.user_id, a.agent_name) for a in agents]
            if not targets:
                return 0
            user_input = batch.build_input()
            allowed: dict[uuid.UUID, bool] = {}
            for agent_id, owner_id, agent_name in targets:
                if owner_id not in allowed:
                    allowed[owner_id] = await owner_may_run_in_project(session, owner_id, project_id)
                if not allowed[owner_id]:
                    continue
                source = f"event:{batch.trigger}"
                if not self.limiter.try_acquire(agent_id):
                    if self.limiter.should_record_refusal(agent_id):
                        await service.record_skipped_run(
                            user_id=owner_id,
                            agent_name=agent_name,
                            user_input=user_input,
                            project_id=project_id,
                            trigger_source=source,
                            reason="rate_limited",
                        )
                        await session.commit()
                    continue
                try:
                    with cost_scope.caller_scope(owner_id):
                        await service.start_run(
                            user_id=owner_id,
                            agent_name=agent_name,
                            user_input=user_input,
                            project_id=project_id,
                            trigger_source=source,
                        )
                    await session.commit()
                    started += 1
                except Exception:  # noqa: BLE001 - one bad agent never stalls the others
                    logger.exception("Triggered run for agent %s (%s) failed", agent_name, batch.trigger)
                    with contextlib.suppress(Exception):
                        await session.rollback()
        if started:
            logger.info("ai_agents trigger %s started %d run(s) on project %s", batch.trigger, started, project_id)
        return started


async def _project_of_boq(session: Any, boq_id: uuid.UUID) -> uuid.UUID | None:
    from sqlalchemy import select

    from app.modules.boq.models import BOQ

    return (await session.execute(select(BOQ.project_id).where(BOQ.id == boq_id))).scalar_one_or_none()


async def owner_may_run_in_project(session: Any, user_id: uuid.UUID, project_id: uuid.UUID) -> bool:
    """Whether ``user_id`` may run an agent against ``project_id`` right now.

    Active user, role grants ``ai_agents.run``, and project access by the same
    rule the API applies to every project request (admin, owner, team member).
    """
    from fastapi import HTTPException

    from app.core.permissions import permission_registry
    from app.dependencies import verify_project_access
    from app.modules.users.repository import UserRepository

    try:
        user = await UserRepository(session).get_by_id(user_id)
    except Exception:  # noqa: BLE001
        return False
    if user is None or not getattr(user, "is_active", False):
        return False
    if not permission_registry.role_has_permission(getattr(user, "role", ""), "ai_agents.run"):
        return False
    try:
        await verify_project_access(project_id, str(user_id), session)
    except HTTPException:
        return False
    return True


dispatcher = TriggerDispatcher()


async def _on_trigger_event(event: Event) -> None:
    """Bus handler: queue the event and return at once. Never raises."""
    try:
        dispatcher.enqueue(event.name, dict(event.data or {}))
    except Exception:  # noqa: BLE001 - bus handlers must never raise out
        logger.exception("ai_agents could not queue %s", event.name)


_on_trigger_event.__qualname__ = "ai_agents.on_trigger_event"


def register_event_handlers() -> None:
    """Subscribe the trigger handler to every mapped event (idempotent)."""
    for event_name in EVENT_TO_TRIGGER:
        event_bus.subscribe_once(event_name, _on_trigger_event)


register_event_handlers()
