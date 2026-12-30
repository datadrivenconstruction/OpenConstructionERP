# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Events written by the Rust front server, delivered on the event bus (``oe_core_event_outbox``).

The event bus lives in this process, so a write answered by the front server stores its events in
the transaction of the change. The consumer here publishes them. Python code keeps using the bus.

* Order: rows of one ``object_key`` are delivered one after the other, in ``seq`` order.
* Once: the row names the subscriber that is about to run. A subscriber that was interrupted by a
  crash may or may not have had its effect, so it is never repeated; the row is set aside instead.
* Retry: a subscriber that raised runs again after :data:`BACKOFF_SECONDS`, the others do not.
* Cost: one query at start. After that the consumer runs only when the front server wakes it.

A row is deleted once every subscriber is through. :func:`backlog` counts the rows that are not.
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextvars import Context
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Identity, Index, Integer, String, Text, func, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.orm import Mapped, mapped_column

from app.core.audit_log import AuditContext, set_audit_context
from app.core.events import Event, EventBus, EventResult, _log_failures, event_bus
from app.core.i18n import set_locale
from app.database import Base

logger = logging.getLogger(__name__)

#: Pause before each retry. After the last one the row is set aside.
BACKOFF_SECONDS: tuple[int, ...] = (2, 10, 60, 300)
#: How many objects are served side by side.
PARALLEL = 4
OVERDUE_MINUTES = 10
#: Look again after this when another process delivers: a row may arrive after its last look.
LOCKED_SECONDS = 1.0
#: The value of the ``X-OE-Front`` header that wakes the consumer.
WAKE = "outbox"
_LOCK_KEY = 0x6F655F6F757462  # "oe_outb"


class OutboxEvent(Base):
    """One event waiting for delivery. The JSON columns are text: JSONB would reorder the keys."""

    __tablename__ = "oe_core_event_outbox"
    __table_args__ = (Index("ix_oe_core_event_outbox_object", "object_key", "seq"),)

    seq: Mapped[int] = mapped_column(BigInteger, Identity(), nullable=False, unique=True)
    object_key: Mapped[str] = mapped_column(String(200), nullable=False)
    event_name: Mapped[str] = mapped_column(String(200), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    source_module: Mapped[str | None] = mapped_column(String(100), nullable=True)
    #: ip_address, user_agent, request_id and locale of the request, for the subscribers.
    context: Mapped[str] = mapped_column(Text, nullable=False, default="{}", server_default="{}")
    handlers_done: Mapped[str] = mapped_column(Text, nullable=False, default="[]", server_default="[]")
    handler_running: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The subscriber a crash cut off, whose effect is unknown.
    interrupted: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    stuck_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")


_WAITING = text("SELECT EXISTS (SELECT 1 FROM oe_core_event_outbox WHERE stuck_at IS NULL)")
_READY = text(
    "SELECT o.* FROM oe_core_event_outbox o "
    "WHERE o.stuck_at IS NULL AND o.next_attempt_at <= clock_timestamp() "
    "AND NOT EXISTS (SELECT 1 FROM oe_core_event_outbox e "
    "WHERE e.object_key = o.object_key AND e.seq < o.seq AND e.stuck_at IS NULL) "
    "AND o.object_key <> ALL (CAST(:active AS text[])) ORDER BY o.seq LIMIT :room"
)
_NEXT = text(
    "SELECT CAST(EXTRACT(EPOCH FROM min(next_attempt_at) - clock_timestamp()) AS double precision) "
    "FROM oe_core_event_outbox WHERE stuck_at IS NULL"
)
_RUNNING = text(
    "UPDATE oe_core_event_outbox SET handler_running = :running, handlers_done = :done, "
    "interrupted = :interrupted, updated_at = now() WHERE id = :id"
)
_FAILED = text(
    "UPDATE oe_core_event_outbox SET handler_running = NULL, handlers_done = :done, interrupted = :interrupted, "
    "attempts = :attempts, last_error = :error, updated_at = now(), "
    "next_attempt_at = clock_timestamp() + make_interval(secs => :pause), "
    "stuck_at = CASE WHEN :stuck THEN clock_timestamp() END WHERE id = :id"
)
_DELETE = text("DELETE FROM oe_core_event_outbox WHERE id = :id")
_BACKLOG = text(
    "SELECT count(*) FILTER (WHERE stuck_at IS NOT NULL) AS stuck, "
    "count(*) FILTER (WHERE stuck_at IS NULL AND created_at < now() - make_interval(mins => :minutes)) AS overdue "
    "FROM oe_core_event_outbox"
)


async def backlog(engine: AsyncEngine) -> dict[str, int]:
    """Rows set aside after failures or a crash, and rows nobody has delivered in time."""
    async with engine.connect() as conn:
        row = (await conn.execute(_BACKLOG, {"minutes": OVERDUE_MINUTES})).one()
    return {"stuck": row.stuck, "overdue": row.overdue}


class _Stopping(Exception):
    """The application shuts down; the next subscriber is left for the next start."""


class _Connection:
    """The one connection that holds the lock. A consumer that lost it cannot record anything."""

    def __init__(self, conn: AsyncConnection) -> None:
        self._conn = conn
        self._turn = asyncio.Lock()

    async def execute(self, statement: Any, values: dict[str, Any]) -> Any:
        async with self._turn:
            return await self._conn.execute(statement, values)


class _Delivery:
    """The progress of one row, see :class:`app.core.events.DeliveryProgress`."""

    def __init__(self, outbox: OutboxConsumer, conn: _Connection, row: Any) -> None:
        self._outbox, self._conn, self._row = outbox, conn, row
        self._done: list[str] = json.loads(row.handlers_done)
        self._interrupted: str = row.interrupted
        if row.handler_running:
            self._done.append(row.handler_running)
            self._interrupted = row.handler_running

    def _state(self) -> dict[str, Any]:
        return {"id": self._row.id, "done": json.dumps(self._done), "interrupted": self._interrupted}

    def is_done(self, handler: str) -> bool:
        return handler in self._done

    async def starts(self, handler: str) -> None:
        if self._outbox.stopping:
            raise _Stopping
        await self._conn.execute(_RUNNING, {**self._state(), "running": handler})

    def finished(self, handler: str) -> None:
        self._done.append(handler)

    async def pause(self) -> None:
        await self._conn.execute(_RUNNING, {**self._state(), "running": None})

    async def close(self, result: EventResult) -> None:
        if result.success and not self._interrupted:
            await self._conn.execute(_DELETE, {"id": self._row.id})
            return
        attempts = self._row.attempts + (not result.success)
        stuck = result.success or attempts > len(BACKOFF_SECONDS)
        errors = [f"{e['handler']}: {e['type']}: {e['error']}" for e in result.errors]
        if self._interrupted:
            errors.append(f"{self._interrupted}: interrupted, not repeated")
        if stuck:
            logger.error("Event outbox: %s %s is set aside: %s", self._row.event_name, self._row.id, "; ".join(errors))
        await self._conn.execute(
            _FAILED,
            {
                **self._state(),
                "attempts": attempts,
                "error": "\n".join(errors)[:4000],
                "pause": 0 if stuck else BACKOFF_SECONDS[attempts - 1],
                "stuck": stuck,
            },
        )


class OutboxConsumer:
    """Publishes waiting rows. Of all server processes on one database, one at a time does."""

    def __init__(self, bus: EventBus, engine: AsyncEngine | None = None) -> None:
        self._bus = bus
        self._given_engine = engine
        #: Set once every subscriber is registered.
        self.open = False
        self.stopping = False
        self._again = False
        self._task: asyncio.Task[Any] | None = None
        self._timer: asyncio.TimerHandle | None = None

    def start(self) -> None:
        """The subscribers are registered: deliver what an earlier run left behind."""
        self.open, self.stopping = True, False
        self.wake()

    def stop(self) -> None:
        """Let running subscribers finish and start no other. Call it before the bus is drained."""
        self.stopping = True
        self._cancel_timer()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def wake(self) -> None:
        """There may be something to deliver."""
        if not self.open or self.stopping:
            return
        self._cancel_timer()
        if self._task is not None and not self._task.done():
            self._again = True
            return
        # An empty context: the subscribers must not see the request that happened to wake us.
        self._task = Context().run(_log_failures, self.run(), name="event outbox")

    async def run(self) -> None:
        """Deliver until nothing is due, then set a timer for the next look."""
        while True:
            self._again = False
            pause = await self._drain()
            if self.stopping:
                return
            if not self._again and pause is None:
                return
            if not self._again and pause > 0:
                self._timer = asyncio.get_running_loop().call_later(pause, self.wake)
                return

    async def _drain(self) -> float | None:
        """Deliver what is due. Returns the seconds until the next look, if one is needed."""
        engine = self._given_engine
        if engine is None:
            from app.database import engine
        if engine.dialect.name != "postgresql":
            return None
        async with engine.connect() as conn:
            await conn.execution_options(isolation_level="AUTOCOMMIT")
            if not await conn.scalar(_WAITING):
                return None
            if not await conn.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": _LOCK_KEY}):
                return LOCKED_SECONDS
            try:
                await self._deliver_ready(_Connection(conn))
                pause = await conn.scalar(_NEXT)
                await conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _LOCK_KEY})
            except BaseException:
                # Closing the connection is what gives the lock back.
                await conn.invalidate()
                raise
            return None if pause is None else max(pause, 0.0)

    async def _deliver_ready(self, conn: _Connection) -> None:
        active: dict[str, asyncio.Task[None]] = {}
        try:
            while not self.stopping:
                room = PARALLEL - len(active)
                if room:
                    ready = await conn.execute(_READY, {"active": list(active), "room": room})
                    for row in ready.all():
                        active[row.object_key] = asyncio.create_task(self._deliver(conn, row))
                if not active:
                    return
                # A slow subscriber must not keep new rows of other objects waiting.
                await asyncio.wait(
                    active.values(), timeout=None if len(active) == PARALLEL else 1, return_when=asyncio.FIRST_COMPLETED
                )
                for key in [key for key, task in active.items() if task.done()]:
                    active.pop(key).result()
            for task in active.values():
                await task
        finally:
            for task in active.values():
                task.cancel()
            await asyncio.gather(*active.values(), return_exceptions=True)

    async def _deliver(self, conn: _Connection, row: Any) -> None:
        delivery = _Delivery(self, conn, row)
        event = Event(
            name=row.event_name,
            data={},
            id=str(row.id),
            timestamp=row.created_at,
            source_module=row.source_module,
        )
        try:
            # The bus gives a subscriber an empty dict when a publisher sent nothing.
            event.data = json.loads(row.payload) or {}
            if not isinstance(event.data, dict):
                raise TypeError("the payload is not an object")
            context = json.loads(row.context)
            set_locale(context.pop("locale", None) or "en")
            set_audit_context(AuditContext(**context))
        except (ValueError, TypeError, AttributeError) as exc:
            # One unreadable row must not end the delivery of the others.
            errors = [{"handler": "outbox row", "type": type(exc).__name__, "error": str(exc)}]
            await delivery.close(EventResult(event=event, errors=errors))
            return
        try:
            result = await self._bus.deliver(event, delivery)
        except _Stopping:
            await delivery.pause()
            return
        await delivery.close(result)


consumer = OutboxConsumer(event_bus)
