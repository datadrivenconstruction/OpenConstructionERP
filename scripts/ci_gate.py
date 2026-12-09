"""Single required check for the CI workflow: green only when nothing that had to run failed.

Reads the ``needs`` context as JSON in $NEEDS. A job may be skipped only for a
reason the changes job recorded: the change is light (no lane needed), or the
event does not ask for Windows and macOS. A skipped job in any other case, and
any failure or cancellation, fails the gate, so a lane that silently stopped
running cannot read as green.

Every job not named below is a heavy lane and may be skipped on a light change.
"""

from __future__ import annotations

import json
import os
import sys

# Never skipped: the classifier and the cheap whole-tree guards.
ALWAYS = {"changes", "version-sync", "brand-check", "zero-width-guard"}
# Skippable when light, or when the event does not ask for Windows and macOS.
FULL_OS_ONLY = {"backend-cross-os"}


def evaluate(needs: dict[str, dict[str, str]], light: bool, full_os: bool) -> list[str]:
    problems: list[str] = []
    for name, info in sorted(needs.items()):
        result = info.get("result", "")
        if result == "success":
            continue
        if result == "skipped":
            if name not in ALWAYS and name not in FULL_OS_ONLY and light:
                continue
            if name in FULL_OS_ONLY and (light or not full_os):
                continue
        problems.append(f"{name}: {result}")
    return problems


def main() -> int:
    needs = json.loads(os.environ["NEEDS"])
    light = os.environ.get("LIGHT", "") == "true"
    full_os = os.environ.get("FULL_OS", "") == "true"
    problems = evaluate(needs, light, full_os)
    if problems:
        print("CI gate failed:\n  " + "\n  ".join(problems))
        return 1
    print(f"CI gate passed (light={light}, full_os={full_os}, jobs={len(needs)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
