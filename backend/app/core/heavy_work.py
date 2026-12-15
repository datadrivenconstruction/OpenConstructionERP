# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""One heavy data load at a time in this process.

A cost-database import peaks at about +1.2 GB and the core has to run on a
3 GB server, so two of them, or one beside the first-run demo seed, must not
overlap. Every bulk loader takes :func:`heavy_slot` around its heavy part; a
second caller waits its turn instead of doubling the peak.

Heavy loads also yield to people. While an interactive request that parses or
uploads a file is in flight (see :func:`interactive_request`), a load waits
before it starts and :func:`yield_to_interactive` lets a long loop pause, so a
drawing upload on a small hosted server is not starved by a pack import.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import time
from collections.abc import AsyncIterator, Iterator

logger = logging.getLogger(__name__)

_lock: asyncio.Lock | None = None
_lock_loop: asyncio.AbstractEventLoop | None = None
_holder: str | None = None

#: Longest a heavy load defers to interactive work, so it can never starve.
MAX_YIELD_SECONDS = 300.0
#: How often a waiting load re-checks, and how long after the last interactive
#: request ended it keeps waiting (an upload is usually followed by a parse call).
POLL_SECONDS = 0.5
QUIET_SECONDS = 2.0

_interactive: set[int] = set()
_last_interactive_end = 0.0
_next_id = 0
_own_request: contextvars.ContextVar[int | None] = contextvars.ContextVar("heavy_work_own_request", default=None)


@contextlib.contextmanager
def interactive_request() -> Iterator[None]:
    """Mark the enclosed work as an interactive upload or parse in flight.

    Work started from inside (including tasks it spawns) is never made to wait
    for its own request.
    """
    global _next_id, _last_interactive_end
    _next_id += 1
    rid = _next_id
    _interactive.add(rid)
    token = _own_request.set(rid)
    try:
        yield
    finally:
        _own_request.reset(token)
        _interactive.discard(rid)
        _last_interactive_end = time.monotonic()


def interactive_active() -> bool:
    """True while someone else's interactive request runs or only just ended."""
    own = _own_request.get()
    if any(rid != own for rid in _interactive):
        return True
    return bool(_last_interactive_end) and time.monotonic() - _last_interactive_end < QUIET_SECONDS


async def yield_to_interactive(name: str = "heavy load") -> bool:
    """Wait, up to ``MAX_YIELD_SECONDS``, until no interactive request is active.

    Returns:
        True when it had to wait.
    """
    if not interactive_active():
        return False
    logger.info("%s pauses for an interactive request", name)
    deadline = time.monotonic() + MAX_YIELD_SECONDS
    while interactive_active() and time.monotonic() < deadline:
        await asyncio.sleep(POLL_SECONDS)
    return True


def _get_lock() -> asyncio.Lock:
    # One lock per event loop: tests start a fresh loop per test, and an
    # asyncio.Lock is bound to the loop it was first awaited on.
    global _lock, _lock_loop
    loop = asyncio.get_running_loop()
    if _lock is None or _lock_loop is not loop:
        _lock = asyncio.Lock()
        _lock_loop = loop
    return _lock


def current_holder() -> str | None:
    """Name of the load holding the slot, or None when it is free."""
    return _holder


@contextlib.asynccontextmanager
async def heavy_slot(name: str) -> AsyncIterator[None]:
    """Hold the process-wide heavy-load slot for the body of the ``async with``.

    Args:
        name: What is loading, for the log line a waiting caller writes.
    """
    global _holder
    lock = _get_lock()
    if lock.locked():
        logger.info("%s waits for %s to finish (one heavy load at a time)", name, _holder or "another load")
    async with lock:
        _holder = name
        try:
            await yield_to_interactive(name)
            yield
        finally:
            _holder = None


__all__ = ["current_holder", "heavy_slot", "interactive_active", "interactive_request", "yield_to_interactive"]
