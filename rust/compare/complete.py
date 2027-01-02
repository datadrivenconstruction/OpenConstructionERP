"""Whether the parts of a full comparison cover every route exactly once.

python rust/compare/complete.py routes.json part-1.json part-2.json ... timing.json

routes.json is the output of `oe-server routes --json`, the others are reports of compare.py.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any


def missing(routes: list[dict[str, Any]], reports: list[dict[str, Any]], timed_too: bool = True) -> list[str]:
    """What is not covered, or covered more than once. `timed_too`: every report of the timing is there."""
    known = {f"{route['method']} {route['path']}": route for route in routes}
    compared: dict[str, list[str]] = {}
    for report in reports:
        for name in report["compared"]:
            piece = report.get("pieces", {}).get(known.get(name, {}).get("module"), "all")
            compared.setdefault(name, []).append(piece)
    answered = Counter(dict.fromkeys(known, 0))
    for report in reports:
        answered.update(report["compared"])
    timed = Counter(name for report in reports for name in report["timed"])
    found = [] if known else ["the server owns no route"]
    for name, route in known.items():
        pieces = sorted(compared.get(name, []), key=lambda piece: (len(piece), piece))
        quick = [f"{number}/{len(pieces)}" for number in range(1, len(pieces) + 1)]
        if not pieces or pieces not in (["all"], ["first", "second"], quick):
            found.append(f"{name}: compared in {len(compared.get(name, []))} parts")
        elif not answered[name]:
            found.append(f"{name}: no compared success came from Rust")
        if timed_too and route["method"] == "GET" and timed[name] != 1:
            found.append(f"{name}: timed in {timed[name]} parts")
    found += [f"{name}: compared, but not a route of this server" for name in compared if name not in known]
    return found + [text for report in reports for text in report["different"]]


def summary(reports: list[dict[str, Any]]) -> str:
    """How far the comparison is, in one line."""
    modules: dict[str, Counter[str]] = {}
    for report in reports:
        for name, row in report["by_module"].items():
            # Not all pieces of a module may have been done.
            modules.setdefault(name, Counter()).update(row)
    compared = sum(row["compared"] for row in modules.values())
    different = sum(row["different"] + row["off"] for row in modules.values())
    equal = sum(not row["different"] and not row["off"] for row in modules.values())
    return (
        f"{len(modules)} modules done, {equal} of them fully equal; {compared} cases compared,"
        f" {compared - different} equal, {different} different"
    )


def main() -> int:
    # A timing that was skipped or cut off leaves no report. The cases that were compared count all the same.
    absent = [name for name in sys.argv[2:] if not Path(name).exists()]
    there = [name for name in sys.argv[1:] if name not in absent]
    routes, *reports = (json.loads(Path(name).read_text(encoding="utf-8")) for name in there)
    found = [f"{name}: no such report" for name in absent] + missing(routes, reports, not absent)
    heavy = [
        f"{name}: {text}" for name, report in zip(there[1:], reports, strict=True) for text in report.get("heavy", [])
    ]
    for text in found:
        print(f"FAILED  {text}")
    for text in heavy:
        print(f"MEMORY  {text}")
    cases = sum(report["cases"] for report in reports)
    print(summary(reports))
    print(
        f"{len(routes)} routes, {cases} cases in {len(reports)} parts, {len(found)} failures, {len(heavy)} over the memory limit"
    )
    return 1 if found or heavy else 0


if __name__ == "__main__":
    sys.exit(main())
