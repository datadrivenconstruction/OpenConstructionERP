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


def missing(routes: list[dict[str, Any]], reports: list[dict[str, Any]]) -> list[str]:
    """What is not covered, or covered more than once."""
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
        if sorted(compared.get(name, [])) not in (["all"], ["first", "second"]):
            found.append(f"{name}: compared in {len(compared.get(name, []))} parts")
        elif not answered[name]:
            found.append(f"{name}: no compared success came from Rust")
        if route["method"] == "GET" and timed[name] != 1:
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
    routes, *reports = (json.loads(Path(name).read_text(encoding="utf-8")) for name in sys.argv[1:])
    found = missing(routes, reports)
    for text in found:
        print(f"FAILED  {text}")
    cases = sum(report["cases"] for report in reports)
    print(summary(reports))
    print(f"{len(routes)} routes, {cases} cases in {len(reports)} parts, {len(found)} failures")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
