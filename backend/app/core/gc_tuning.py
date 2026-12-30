"""Garbage collector settings for a server process.

A started process holds more than three million long-lived objects (routes,
schemas, mappers). Each full collection walks all of them, stops every request
for over a second and finds next to nothing to free.
"""

from __future__ import annotations

import gc
from collections.abc import Iterator
from contextlib import contextmanager

#: Collector thresholds once the server answers requests. The first is raised
#: from 700 because one ordinary list request already allocates more than that.
SERVING_THRESHOLDS: tuple[int, int, int] = (10_000, 10, 10)

#: Third threshold while starting: high enough that no full collection runs.
_NO_FULL_COLLECTION = 1_000_000


@contextmanager
def collector_for_server_boot() -> Iterator[None]:
    """Hold back full collections while starting, then set the started heap aside.

    Young objects are collected as usual throughout. When the block finishes,
    one full collection clears what startup left behind, and only the survivors
    are frozen. A failed start gets the previous thresholds back and freezes
    nothing. Meant for a process that starts one application and serves it.
    """
    before = gc.get_threshold()
    gc.set_threshold(SERVING_THRESHOLDS[0], SERVING_THRESHOLDS[1], _NO_FULL_COLLECTION)
    try:
        yield
    except BaseException:
        gc.set_threshold(*before)
        raise
    gc.collect()
    gc.freeze()
    gc.set_threshold(*SERVING_THRESHOLDS)
