"""Event triggers for custom agents: matching, debounce, rate limit, isolation.

Pure in-memory checks; the database path (permission scoping, run records) is
covered in ``tests/modules/ai_agents/test_agent_triggers.py``.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.core.events import Event
from app.modules.ai_agents import events as agent_events
from app.modules.ai_agents.events import (
    EVENT_TO_TRIGGER,
    MAX_FIRST_VALUE_CHARS,
    MAX_SAMPLE_IDS,
    MAX_TRACKED_AGENTS,
    AgentRateLimiter,
    SubscribedTriggers,
    TriggerDispatcher,
)
from app.modules.ai_agents.triggers import list_event_triggers, normalise_triggers

PROJECT = str(uuid.uuid4())
BOQ_A = str(uuid.uuid4())
BOQ_B = str(uuid.uuid4())


# ── Matching ──────────────────────────────────────────────────────────────────


def test_catalogue_lists_exactly_the_wired_triggers() -> None:
    listed = {t["name"] for t in list_event_triggers()}
    assert listed == set(EVENT_TO_TRIGGER.values())
    assert listed == {"rfi_created", "document_uploaded", "boq_position_changed"}
    assert all(t["available"] for t in list_event_triggers())


def test_unwired_trigger_cannot_be_stored() -> None:
    assert normalise_triggers(["schedule_variance_recorded", "boq_position_changed"]) == ["boq_position_changed"]


def test_position_events_map_to_one_trigger() -> None:
    for name in ("boq.position.created", "boq.position.updated", "boq.position.deleted", "boq.positions.bulk_created"):
        assert EVENT_TO_TRIGGER[name] == "boq_position_changed"


def test_unknown_or_unscoped_events_are_ignored() -> None:
    d = TriggerDispatcher(subscribers=SubscribedTriggers())
    assert d.enqueue("boq.markup.created", {"boq_id": BOQ_A}) is False
    # No project and no BOQ: access cannot be checked, so nothing is queued.
    assert d.enqueue("rfi.created", {"rfi_id": "x"}) is False
    assert d.pending == {}


# ── Debounce ──────────────────────────────────────────────────────────────────


def test_five_hundred_position_edits_collapse_into_one_batch() -> None:
    d = TriggerDispatcher(subscribers=SubscribedTriggers())
    for _ in range(500):
        assert d.enqueue("boq.position.updated", {"boq_id": BOQ_A, "position_id": str(uuid.uuid4())})
    assert len(d.pending) == 1
    batch = next(iter(d.pending.values()))
    assert batch.count == 500
    assert len(batch.ids) == MAX_SAMPLE_IDS
    batch.project_id = uuid.UUID(PROJECT)
    prompt = batch.build_input()
    assert prompt.startswith("500 'boq_position_changed' events")
    assert f"(first {MAX_SAMPLE_IDS})" in prompt
    assert "Suggest only" in prompt


def test_bulk_event_counts_every_position() -> None:
    d = TriggerDispatcher(subscribers=SubscribedTriggers())
    ids = [str(uuid.uuid4()) for _ in range(3)]
    d.enqueue("boq.positions.bulk_created", {"boq_id": BOQ_A, "count": 3, "position_ids": ids})
    batch = next(iter(d.pending.values()))
    assert batch.count == 3
    assert batch.ids == ids


def test_a_batch_keeps_no_copy_of_a_bulk_payload() -> None:
    d = TriggerDispatcher(subscribers=SubscribedTriggers())
    ids = [str(uuid.uuid4()) for _ in range(5000)]
    d.enqueue(
        "boq.positions.bulk_created",
        {"boq_id": BOQ_A, "position_ids": ids, "rows": [{"x": 1}] * 5000, "note": "n" * 100_000},
    )
    batch = next(iter(d.pending.values()))
    assert batch.count == 5000
    assert len(batch.ids) == MAX_SAMPLE_IDS
    assert "position_ids" not in batch.first and "rows" not in batch.first
    assert len(batch.first["note"]) == MAX_FIRST_VALUE_CHARS
    assert batch.first["event"] == "boq.positions.bulk_created"


def test_batches_are_kept_per_scope_and_trigger() -> None:
    d = TriggerDispatcher(subscribers=SubscribedTriggers())
    d.enqueue("boq.position.updated", {"boq_id": BOQ_A, "position_id": "1"})
    d.enqueue("boq.position.created", {"boq_id": BOQ_B, "position_id": "2"})
    d.enqueue("rfi.created", {"project_id": PROJECT, "rfi_id": "r1", "rfi_number": "RFI-001"})
    d.enqueue("document.uploaded", {"project_id": PROJECT, "document_id": "d1", "name": "a.pdf"})
    assert len(d.pending) == 4


def test_single_event_keeps_its_specific_prompt() -> None:
    d = TriggerDispatcher(subscribers=SubscribedTriggers())
    d.enqueue("rfi.created", {"project_id": PROJECT, "rfi_id": "r1", "rfi_number": "RFI-007"})
    prompt = next(iter(d.pending.values())).build_input()
    assert "RFI-007" in prompt
    assert PROJECT in prompt


async def test_debounce_timer_flushes_once() -> None:
    fired: list[int] = []

    class _Probe(TriggerDispatcher):
        async def _fire_batch(self, batch):  # type: ignore[no-untyped-def]
            fired.append(batch.count)
            return 1

    d = _Probe(subscribers=SubscribedTriggers(), debounce_seconds=0.02)
    for i in range(50):
        d.enqueue("boq.position.updated", {"boq_id": BOQ_A, "position_id": str(i)})
    await asyncio.sleep(0.15)
    assert fired == [50]
    assert d.pending == {}


# ── Rate limit ────────────────────────────────────────────────────────────────


def test_rate_limiter_caps_per_agent_and_recovers() -> None:
    now = [0.0]
    lim = AgentRateLimiter(max_runs=3, window_seconds=100.0, clock=lambda: now[0])
    agent, other = uuid.uuid4(), uuid.uuid4()
    assert [lim.try_acquire(agent) for _ in range(4)] == [True, True, True, False]
    assert lim.try_acquire(other) is True
    # The refusal is recorded once per window, not on every refused batch.
    assert lim.should_record_refusal(agent) is True
    assert lim.should_record_refusal(agent) is False
    now[0] = 101.0
    assert lim.try_acquire(agent) is True
    assert lim.should_record_refusal(agent) is True


def test_rate_limiter_forgets_agents_whose_window_expired() -> None:
    now = [0.0]
    lim = AgentRateLimiter(max_runs=3, window_seconds=100.0, clock=lambda: now[0])
    for _ in range(MAX_TRACKED_AGENTS + 50):
        agent = uuid.uuid4()
        lim.try_acquire(agent)
        lim.should_record_refusal(agent)
    live = uuid.uuid4()
    now[0] = 150.0
    lim.try_acquire(live)
    lim.should_record_refusal(live)
    now[0] = 200.0
    assert lim.try_acquire(live) is True
    assert set(lim._fired) == {live}
    assert lim.should_record_refusal(live) is False
    assert len(lim._noted) <= MAX_TRACKED_AGENTS


# ── Isolation from the publisher ──────────────────────────────────────────────


async def test_handler_never_raises_into_the_bus(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Broken(TriggerDispatcher):
        def enqueue(self, event_name, data):  # type: ignore[no-untyped-def]
            raise RuntimeError("boom")

    monkeypatch.setattr(agent_events, "dispatcher", _Broken(subscribers=SubscribedTriggers()))
    await agent_events._on_trigger_event(Event(name="rfi.created", data={"project_id": PROJECT}))


async def test_a_failing_batch_is_contained() -> None:
    def _no_db():  # type: ignore[no-untyped-def]
        raise RuntimeError("database unavailable")

    d = TriggerDispatcher(subscribers=SubscribedTriggers(), session_factory=_no_db)
    d.enqueue("rfi.created", {"project_id": PROJECT, "rfi_id": "r1"})
    assert await d.flush_all() == 0
    assert d.pending == {}


async def test_handler_returns_without_waiting_for_the_run() -> None:
    d = TriggerDispatcher(subscribers=SubscribedTriggers(), debounce_seconds=60)
    original = agent_events.dispatcher
    agent_events.dispatcher = d
    try:
        await asyncio.wait_for(
            agent_events._on_trigger_event(Event(name="document.uploaded", data={"project_id": PROJECT})),
            timeout=0.5,
        )
        assert len(d.pending) == 1
    finally:
        d.cancel_pending()
        agent_events.dispatcher = original


# ── Subscriber cache: no database work for triggers nobody subscribes to ─────


async def test_events_without_subscribers_never_open_a_session() -> None:
    def _no_session():  # type: ignore[no-untyped-def]
        raise AssertionError("a session was opened for a trigger nobody subscribes to")

    subs = SubscribedTriggers()
    subs.set({"rfi_created"})
    d = TriggerDispatcher(subscribers=subs, session_factory=_no_session)
    assert d.enqueue("boq.position.updated", {"boq_id": BOQ_A, "position_id": "1"}) is False
    assert d.pending == {}
    # A batch queued while the set was unknown is dropped at flush once it is known.
    subs.invalidate()
    assert d.enqueue("document.uploaded", {"project_id": PROJECT, "document_id": "d1"}) is True
    subs.set(set())
    assert await d.flush_all() == 0


def test_subscriber_cache_expires_and_invalidates() -> None:
    now = [0.0]
    subs = SubscribedTriggers(ttl_seconds=10.0, clock=lambda: now[0])
    assert subs.known_absent("rfi_created") is False  # unknown: never drop
    subs.set(set())
    assert subs.known_absent("rfi_created") is True
    now[0] = 11.0
    assert subs.known_absent("rfi_created") is False  # stale: reload at next flush
    subs.set(set())
    subs.invalidate()
    assert subs.known_absent("rfi_created") is False
