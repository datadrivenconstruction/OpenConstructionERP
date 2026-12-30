"""Collector settings around a server start (app.core.gc_tuning)."""

from __future__ import annotations

import gc
import inspect
import weakref
from collections.abc import Iterator

import pytest

from app.core.gc_tuning import SERVING_THRESHOLDS, collector_for_server_boot


class _Node:
    def __init__(self) -> None:
        self.me = self


@pytest.fixture(autouse=True)
def _restore_collector() -> Iterator[None]:
    before = gc.get_threshold()
    yield
    gc.set_threshold(*before)
    gc.unfreeze()


def test_no_full_collection_while_starting_and_young_ones_go_on() -> None:
    generations: list[int] = []

    def seen(phase: str, info: dict[str, int]) -> None:
        if phase == "start":
            generations.append(info["generation"])

    with collector_for_server_boot():
        gc.callbacks.append(seen)
        try:
            kept = [[i] for i in range(400_000)]
        finally:
            gc.callbacks.remove(seen)
    assert len(kept) == 400_000
    assert 0 in generations
    assert 1 in generations
    assert 2 not in generations


def test_the_started_heap_is_frozen_and_serving_thresholds_apply() -> None:
    with collector_for_server_boot():
        kept = [[i] for i in range(1000)]
    assert gc.get_threshold() == SERVING_THRESHOLDS
    assert gc.get_freeze_count() > len(kept)


def test_garbage_left_by_the_start_is_freed_not_frozen() -> None:
    with collector_for_server_boot():
        node = _Node()
        ref = weakref.ref(node)
        del node
    assert ref() is None


def test_cycles_made_after_the_start_are_still_collected() -> None:
    with collector_for_server_boot():
        pass
    node = _Node()
    ref = weakref.ref(node)
    del node
    gc.collect()
    assert ref() is None


def test_a_failed_start_puts_the_thresholds_back_and_freezes_nothing() -> None:
    before, frozen = gc.get_threshold(), gc.get_freeze_count()
    with pytest.raises(RuntimeError), collector_for_server_boot():
        raise RuntimeError("no database")
    assert gc.get_threshold() == before
    assert gc.get_freeze_count() == frozen


def test_only_the_start_behind_an_open_port_uses_it() -> None:
    # Inline starts are test suites and tools that build many applications in
    # one process; freezing there would keep every one of them alive.
    from app import main

    source = inspect.getsource(main.create_app)
    background = source.index("async def _boot_behind_open_port")
    inline = source.index("async def _boot_inline")
    assert source.count("collector_for_server_boot():") == 1
    assert background < source.index("collector_for_server_boot():") < inline
