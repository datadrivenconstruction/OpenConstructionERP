# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""The outbox hands a stored event to the bus once, in order, and shows what it could not deliver."""

from __future__ import annotations

import asyncio
import json

import pytest
import pytest_asyncio
from sqlalchemy import event as sa_event
from sqlalchemy import insert, select, text
from sqlalchemy.exc import DBAPIError

from app.core import event_outbox
from app.core.audit_log import AuditContext, get_audit_context, set_audit_context
from app.core.event_outbox import OutboxConsumer, OutboxEvent, backlog
from app.core.events import Event, EventBus
from app.core.i18n import get_locale
from tests._pg import isolated_engine

NAME = "compare.thing.changed"


@pytest_asyncio.fixture
async def engine():
    async with isolated_engine() as engine:
        yield engine


@pytest.fixture(autouse=True)
def _retry_at_once(monkeypatch):
    monkeypatch.setattr(event_outbox, "BACKOFF_SECONDS", (0, 0))


async def put(engine, number: int, *, about: str = "thing:1", **values) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            insert(OutboxEvent).values(
                event_name=NAME, payload=json.dumps({"number": number}), object_key=about, source_module="m", **values
            )
        )


async def rows(engine):
    async with engine.connect() as conn:
        return (await conn.execute(select(OutboxEvent.__table__).order_by(OutboxEvent.seq))).all()


def consumer(engine, *handlers) -> tuple[OutboxConsumer, EventBus]:
    bus = EventBus()
    for handler in handlers:
        bus.subscribe(NAME, handler)
    outbox = OutboxConsumer(bus, engine)
    outbox.open = True
    return outbox, bus


def recorder(name: str, seen: list, fail=lambda number: False):
    async def handler(event: Event) -> None:
        seen.append((name, event.data["number"]))
        if fail(event.data["number"]):
            raise RuntimeError(name)

    handler.__qualname__ = name
    return handler


async def test_subscribers_see_what_a_python_publish_gives_them(engine):
    seen = []

    async def handler(event: Event) -> None:
        seen.append((event, get_audit_context(), get_locale()))

    payload = '{"zz": 1.0, "a": {"b": null, "a": "Tür"}}'
    context = json.dumps({"ip_address": "192.0.2.1", "user_agent": "ua", "request_id": "r-1", "locale": "de"})
    async with engine.begin() as conn:
        await conn.execute(
            insert(OutboxEvent).values(
                event_name=NAME, payload=payload, object_key="t:1", source_module="m", context=context
            )
        )
    stored = (await rows(engine))[0]
    outbox, _ = consumer(engine, handler)
    # The context of whoever wakes the consumer does not reach the subscribers.
    set_audit_context(AuditContext(actor_id="someone else", ip_address="198.51.100.7"))
    outbox.wake()
    await outbox._task

    [(event, audit, locale)] = seen
    assert json.dumps(event.data, ensure_ascii=False) == payload
    assert (event.name, event.source_module, event.id) == (NAME, "m", str(stored.id))
    assert event.timestamp == stored.created_at
    assert audit == AuditContext(ip_address="192.0.2.1", user_agent="ua", request_id="r-1")
    assert locale == "de"
    assert await rows(engine) == []


async def test_order_holds_per_object_and_other_objects_do_not_wait(engine):
    seen = []
    for number, about in ((1, "a"), (2, "a"), (3, "b"), (4, "a")):
        await put(engine, number, about=about)
    release = asyncio.Event()

    async def handler(event: Event) -> None:
        if event.data["number"] == 1:
            await release.wait()
        seen.append(event.data["number"])
        if event.data["number"] == 3:
            release.set()

    outbox, _ = consumer(engine, handler)
    await asyncio.wait_for(outbox.run(), 20)
    assert seen == [3, 1, 2, 4]


async def test_a_failure_holds_back_the_object_until_its_retry(engine):
    seen = []
    failures = iter([True, False, False])
    await put(engine, 1)
    await put(engine, 2)
    outbox, _ = consumer(engine, recorder("steady", seen), recorder("shaky", seen, lambda _: next(failures)))
    await outbox.run()
    # Only the subscriber that failed runs again, and the second event waits for it.
    assert seen == [("steady", 1), ("shaky", 1), ("shaky", 1), ("steady", 2), ("shaky", 2)]
    assert await rows(engine) == []


async def test_a_row_that_keeps_failing_is_set_aside_and_counted(engine):
    seen = []
    await put(engine, 1)
    await put(engine, 2)
    outbox, _ = consumer(engine, recorder("broken", seen, lambda number: number == 1))
    await outbox.run()
    assert seen == [("broken", 1)] * 3 + [("broken", 2)]
    [stuck] = await rows(engine)
    assert stuck.stuck_at is not None
    assert "RuntimeError: broken" in stuck.last_error
    assert await backlog(engine) == {"stuck": 1, "overdue": 0}


async def test_an_unreadable_row_does_not_stop_the_others(engine):
    seen = []
    await put(engine, 1, context="[]")
    await put(engine, 2, about="thing:2")
    outbox, _ = consumer(engine, recorder("h", seen))
    await outbox.run()
    assert seen == [("h", 2)]
    assert await backlog(engine) == {"stuck": 1, "overdue": 0}


@pytest.mark.parametrize("payload", ["null", "{}"])
async def test_an_event_without_data_reaches_a_subscriber_as_an_empty_dict(engine, payload):
    seen = []

    async def handler(event: Event) -> None:
        seen.append(event.data)

    await put(engine, 1)
    async with engine.begin() as conn:
        await conn.execute(text(f"UPDATE {OutboxEvent.__tablename__} SET payload = :payload"), {"payload": payload})
    outbox, _ = consumer(engine, handler)
    await outbox.run()
    assert seen == [{}]
    assert await rows(engine) == []


async def test_a_payload_that_is_no_object_is_set_aside(engine):
    seen = []
    await put(engine, 1)
    async with engine.begin() as conn:
        await conn.execute(text(f"UPDATE {OutboxEvent.__tablename__} SET payload = '[1]'"))
    outbox, _ = consumer(engine, recorder("h", seen))
    await outbox.run()
    assert seen == []
    [stuck] = await rows(engine)
    assert "not an object" in stuck.last_error


async def test_after_a_crash_no_subscriber_runs_a_second_time(engine):
    seen = []
    reached = asyncio.Event()

    async def interrupted(event: Event) -> None:
        seen.append(("second", event.data["number"]))
        reached.set()
        await asyncio.Event().wait()

    interrupted.__qualname__ = "second"
    await put(engine, 1)
    await put(engine, 2)
    outbox, _ = consumer(engine, recorder("first", seen), interrupted, recorder("third", seen))
    crashed = asyncio.create_task(outbox.run())
    await asyncio.wait_for(reached.wait(), 20)
    crashed.cancel()
    with pytest.raises(asyncio.CancelledError):
        await crashed

    again, _ = consumer(engine, recorder("first", seen), recorder("second", seen), recorder("third", seen))
    await again.run()
    # Nobody knows whether "second" had its effect, so it is not repeated, and the row says so.
    assert seen == [("first", 1), ("second", 1), ("third", 1), ("first", 2), ("second", 2), ("third", 2)]
    [stuck] = await rows(engine)
    assert stuck.interrupted.endswith("second")
    assert await backlog(engine) == {"stuck": 1, "overdue": 0}


async def test_two_consumers_deliver_once(engine):
    seen = []
    for number in range(12):
        await put(engine, number, about=f"thing:{number % 5}")
    first, _ = consumer(engine, recorder("h", seen))
    second, _ = consumer(engine, recorder("h", seen))
    await asyncio.gather(first.run(), second.run())
    first.stop()
    second.stop()
    assert sorted(seen) == [("h", number) for number in range(12)]


async def test_a_consumer_that_found_the_lock_taken_looks_again(engine, monkeypatch):
    monkeypatch.setattr(event_outbox, "LOCKED_SECONDS", 0.05)
    seen = []
    delivered = asyncio.Event()

    async def handler(event: Event) -> None:
        seen.append(event.data["number"])
        delivered.set()

    await put(engine, 1)
    outbox, _ = consumer(engine, handler)
    async with engine.connect() as other:
        await other.execute(text("SELECT pg_advisory_lock(:key)"), {"key": event_outbox._LOCK_KEY})
        await outbox.run()
        assert seen == []
        assert outbox._timer is not None
        await other.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": event_outbox._LOCK_KEY})
    # Nobody wakes it a second time.
    await asyncio.wait_for(delivered.wait(), 20)
    await outbox._task
    outbox.stop()
    assert seen == [1]
    assert await rows(engine) == []


async def test_a_consumer_that_lost_its_lock_stops_before_the_next_subscriber(engine):
    seen = []

    async def cut_off(event: Event) -> None:
        seen.append(("first", event.data["number"]))
        async with engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_locks "
                    "WHERE locktype = 'advisory' AND granted AND pid <> pg_backend_pid() "
                    "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                )
            )

    cut_off.__qualname__ = "first"
    await put(engine, 1)
    outbox, _ = consumer(engine, cut_off, recorder("second", seen))
    with pytest.raises(DBAPIError):
        await outbox.run()
    assert seen == [("first", 1)]
    again, _ = consumer(engine, recorder("first", seen), recorder("second", seen))
    await again.run()
    assert seen == [("first", 1), ("second", 1)]


async def test_a_stop_lets_the_running_subscriber_finish(engine):
    seen = []
    outbox: OutboxConsumer

    async def stopping(event: Event) -> None:
        outbox.stop()
        seen.append(("first", event.data["number"]))

    stopping.__qualname__ = "first"
    await put(engine, 1)
    outbox, _ = consumer(engine, stopping, recorder("second", seen))
    await outbox.run()
    outbox.wake()
    assert outbox._task is None
    again, _ = consumer(engine, recorder("first", seen), recorder("second", seen))
    await again.run()
    assert seen == [("first", 1), ("second", 1)]
    assert await rows(engine) == []


async def test_an_empty_outbox_costs_one_query_and_leaves_nothing_running(engine):
    statements = []

    @sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _count(_conn, _cursor, statement, *_rest) -> None:
        statements.append(statement)

    outbox, _ = consumer(engine)
    outbox.wake()
    await outbox._task
    assert len([s for s in statements if OutboxEvent.__tablename__ in s]) == 1
    assert not any("advisory" in s for s in statements)
    assert outbox._timer is None


async def test_nothing_is_delivered_before_the_subscribers_are_registered(engine):
    await put(engine, 1)
    outbox, _ = consumer(engine)
    outbox.open = False
    outbox.wake()
    assert outbox._task is None
    assert len(await rows(engine)) == 1


async def test_a_wake_up_during_the_last_look_is_not_lost(engine):
    seen = []
    outbox, _ = consumer(engine, recorder("h", seen))
    drain = outbox._drain

    async def late() -> float | None:
        found = await drain()
        if not seen:
            await put(engine, 1)
            outbox.wake()
        return found

    outbox._drain = late
    outbox.wake()
    await asyncio.wait_for(outbox._task, 20)
    assert seen == [("h", 1)]


async def test_two_subscribers_of_one_name_are_told_apart(engine):
    seen = []
    await put(engine, 1)
    outbox, _ = consumer(engine, recorder("same", seen), recorder("same", seen))
    await outbox.run()
    assert seen == [("same", 1), ("same", 1)]


async def test_an_old_row_shows_as_overdue(engine):
    await put(engine, 1)
    async with engine.begin() as conn:
        await conn.execute(text(f"UPDATE {OutboxEvent.__tablename__} SET created_at = now() - interval '1 hour'"))
    assert await backlog(engine) == {"stuck": 0, "overdue": 1}
