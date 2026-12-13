"""Classify a change set for CI: which lanes it needs and which operating systems.

Prints ``key=value`` lines for $GITHUB_OUTPUT.

``light`` is true only when every changed path is in LIGHT_PREFIXES or
LIGHT_FILES. Those paths are read by no test, build or guard in the tree; the
unit test tests/unit/test_ci_changes_classifier.py fails if a test starts
referring to one, so the list cannot go stale silently. Anything else, and
every event that has no usable diff, counts as a full run. Paths such as docs/
and *.md are deliberately not light: backend tests read them.

``os_matrix`` is ubuntu only on pull requests; merge queue, main, nightly,
manual and release calls get all three.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

LIGHT_PREFIXES = (
    "marketing-site/",
    ".github/ISSUE_TEMPLATE/",
)
LIGHT_FILES = frozenset(
    {
        ".github/FUNDING.yml",
        ".github/PULL_REQUEST_TEMPLATE.md",
        ".github/CODEOWNERS",
    }
)
ALL_OS = ["ubuntu-latest", "windows-latest", "macos-latest"]
ZERO_SHA = "0" * 40


def is_light(path: str) -> bool:
    return path in LIGHT_FILES or path.startswith(LIGHT_PREFIXES)


def classify(paths: list[str] | None) -> bool:
    """True when the change is light. ``None`` (no diff available) is never light."""
    return bool(paths) and all(is_light(p) for p in paths)


def changed_paths(base: str, head: str) -> list[str] | None:
    if not base or not head or base == ZERO_SHA:
        return None
    result = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", f"{base}...{head}"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        # Unreachable base (shallow clone, force push): run everything.
        return None
    return [line for line in result.stdout.splitlines() if line]


def pick_range(event: str, env: dict[str, str]) -> tuple[str, str]:
    if event == "pull_request":
        return env.get("PR_BASE", ""), env.get("PR_HEAD", "")
    if event == "merge_group":
        return env.get("MQ_BASE", ""), env.get("MQ_HEAD", "")
    if event == "push":
        return env.get("PUSH_BEFORE", ""), env.get("HEAD_SHA", "")
    return "", ""


def full_os(event: str, requested: str) -> bool:
    if event == "pull_request":
        return False
    if event in ("workflow_dispatch", "workflow_call"):
        return requested.lower() == "true"
    return True


def main() -> int:
    env = dict(os.environ)
    event = env.get("EVENT_NAME", "")
    base, head = pick_range(event, env)
    light = classify(changed_paths(base, head))
    want_os = full_os(event, env.get("FULL_OS", ""))
    lines = {
        "light": str(light).lower(),
        "full_os": str(want_os).lower(),
        "os_matrix": json.dumps(ALL_OS if want_os else ALL_OS[:1]),
    }
    out = env.get("GITHUB_OUTPUT")
    text = "".join(f"{k}={v}\n" for k, v in lines.items())
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(text)
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
