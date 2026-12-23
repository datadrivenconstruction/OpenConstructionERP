"""pytest plugin for the sharded nightly (``ci-full.yml``): ``-p tests.nightly_split``.

pytest-split stores durations only when a session ends, so a shard cancelled at
the job limit recorded nothing and was split just as badly the next night.
"""

from __future__ import annotations

import json
import os
from typing import Any


try:
    from pytest import hookimpl

    _first = hookimpl(tryfirst=True)
except ImportError:  # the merge step runs on a bare runner

    def _first(function: Any) -> Any:
        return function


#: Seconds assumed for a test with no recording, so that the database-backed
#: trees are not packed into one shard at the price of an average unit test.
_HEAVY_TREES = ("tests/integration/", "tests/modules/")
_HEAVY_SECONDS = 4.0
_LIGHT_SECONDS = 0.1


@_first
def pytest_collection_modifyitems(config: Any, items: list[Any]) -> None:
    """Give every unrecorded test a weight before pytest-split divides the tree."""
    split = config.pluginmanager.get_plugin("pytestsplitplugin")
    if split is None:
        return
    for item in items:
        heavy = item.nodeid.startswith(_HEAVY_TREES)
        split.cached_durations.setdefault(item.nodeid, _HEAVY_SECONDS if heavy else _LIGHT_SECONDS)


def pytest_runtest_logreport(report: Any) -> None:
    """Append each phase's time as it happens, so a killed run keeps what it measured."""
    path = os.environ.get("OE_DURATIONS_LOG")
    if path:
        with open(path, "a", encoding="utf-8") as log:
            log.write(json.dumps([report.nodeid, round(report.duration, 3)]) + "\n")


def merge(previous: str, logs: list[str], target: str) -> int:
    """Write ``previous`` overlaid with the times in ``logs``; return the entry count."""
    merged: dict[str, float] = {}
    if os.path.exists(previous):
        with open(previous, encoding="utf-8") as handle:
            merged = json.load(handle)
    fresh: dict[str, float] = {}
    for name in logs:
        with open(name, encoding="utf-8") as handle:
            for line in handle:
                try:
                    nodeid, seconds = json.loads(line)
                except ValueError:
                    continue  # the line a killed run was writing
                fresh[nodeid] = fresh.get(nodeid, 0.0) + seconds
    merged.update(fresh)
    with open(target, "w", encoding="utf-8") as handle:
        json.dump(merged, handle, sort_keys=True)
    return len(merged)


if __name__ == "__main__":
    import glob
    import sys

    print(f"{merge(sys.argv[1], glob.glob(sys.argv[2]), sys.argv[1])} test durations")
