"""Model-pass cache: a changed model must miss, and the LRU stays bounded."""

import numpy as np

from app.modules.schedule import logic_check_router as r
from app.modules.schedule.spatial_logic import ModelPairs


def _pairs() -> ModelPairs:
    z = np.zeros(0, dtype=np.int64)
    return ModelPairs([], z, z, np.zeros(0, dtype=np.int8), z, [])


class _Model:
    updated_at = "t0"


def test_key_changes_when_elements_are_edited_or_replaced_with_the_same_count():
    base = r.pairs_cache_key("m", 5, _Model(), "u1", "c1")
    assert base == r.pairs_cache_key("m", 5, _Model(), "u1", "c1")
    assert base != r.pairs_cache_key("m", 5, _Model(), "u2", "c1")  # bounding boxes edited
    assert base != r.pairs_cache_key("m", 5, _Model(), "u1", "c2")  # re-uploaded, same count
    assert base != r.pairs_cache_key("m", 6, _Model(), "u1", "c1")
    assert base != r.pairs_cache_key("m2", 5, _Model(), "u1", "c1")


def test_cache_evicts_the_least_recently_used_entry():
    r._PAIRS_CACHE.clear()
    keys = [("m", i, "", "", "") for i in range(r._PAIRS_CACHE_SIZE + 1)]
    for k in keys[: r._PAIRS_CACHE_SIZE]:
        r._store_pairs(k, _pairs())
    assert r._cached_pairs(keys[0]) is not None  # touch: keys[1] is now the oldest
    r._store_pairs(keys[-1], _pairs())
    assert len(r._PAIRS_CACHE) == r._PAIRS_CACHE_SIZE
    assert r._cached_pairs(keys[1]) is None and r._cached_pairs(keys[0]) is not None
    r._PAIRS_CACHE.clear()


def test_concurrent_first_requests_run_the_model_pass_once():
    import asyncio

    r._PAIRS_CACHE.clear()
    runs = []

    async def build():
        runs.append(1)
        await asyncio.sleep(0.05)
        return _pairs()

    async def go():
        return await asyncio.gather(*(r.single_flight_pairs(("sf", 1, "", "", ""), build) for _ in range(3)))

    out = asyncio.run(go())
    assert len(runs) == 1
    assert sorted(c for _, c in out) == [False, True, True]
    r._PAIRS_CACHE.clear()
