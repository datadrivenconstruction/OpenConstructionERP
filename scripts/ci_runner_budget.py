"""Keep GitHub Actions within a fixed number of runners per event.

GitHub has no repository setting for this, so every job takes a numbered slot: a
job-level concurrency group that lets one job run at a time and queues the rest.
Jobs of all workflows started by the same kind of event share the slots, so CAP
slots mean at most CAP runners for it. On a tag the last slot is kept for the jobs
that publish the release; everything else shares the others. The comparison of the Rust
server has slots of its own, see OWN_POOLS.

To change the budget, edit CAP and run ``python scripts/ci_runner_budget.py``;
it rewrites the slots and the max-parallel values in .github/workflows. With
``--check`` it only reports files that are out of date.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

CAP = 5

# One pool per event. A plain "erp" here makes all events share the CAP slots:
# a pull request then waits for a nightly run to give its slots back, and the
# slot kept for the release on a tag is no longer free of other events.
ON_TAG = "github.ref_type == 'tag'"
POOL = f"erp-${{{{ {ON_TAG} && 'tag' || github.event_name }}}}"

# Jobs with a pool of their own, on top of CAP and for all events together. Many branches push
# at once, so the runs take the slots in turn, by run number. The numbers of a job say how far
# from the slot of the run its legs are, so that the jobs of one run do not wait for each other.
OWN_POOL = "erp-rust"
OWN_SLOTS = 5
# Runs of these branches take slots of their own, so that two base branches compare beside each other.
SECOND_BASE = "wip/rust-base-13b-"
# This job always takes them, so that a full comparison does not make it wait.
ALWAYS_SECOND = {"rust:quick"}
# Many branches are checked at once, so there are more of them than a full comparison needs.
QUICK_SLOTS = 10
OWN_POOLS: dict[str, tuple[int, ...]] = {
    "rust:quick": (0,),
    "rust:build": (0,),
    "rust:python-tests": (1,),
    "rust:cases": (1, 2, 3, 4, 0),
    "rust:timing": (0, 4, 3, 2, 1),
    "rust:complete": (4,),
}

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"

# Slots per job, as positions on a five slot scale; matrix legs cycle through them.
# Chosen by simulating measured job times, so that long jobs do not share a slot
# while another stands idle. A job not listed here is spread evenly.
SLOTS: dict[str, tuple[int, ...]] = {
    "ci:changes": (3,),
    "ci:durations": (4,),
    "ci:version-sync": (2,),
    "ci:brand-check": (0,),
    "ci:backend": (3, 4, 0, 1),
    "ci:backend-gate": (1,),
    "ci:backend-modules": (0, 1),
    "ci:backend-modules-gate": (3,),
    "ci:tenant-isolation": (1, 2, 3, 4, 0),
    "ci:tenant-isolation-gate": (3,),
    "ci:zero-width-guard": (3,),
    "ci:frontend": (2, 3, 4, 0),
    "ci:frontend-tests": (0, 1, 2, 3, 4),
    "ci:backend-cross-os": (2, 3, 4, 0, 1),
    "ci:ci-ok": (3,),
    "ci-postgres:changes": (1,),
    "ci-postgres:durations": (1,),
    "ci-postgres:backend-postgres-shard": (1, 2, 3, 4, 0),
    "ci-postgres:backend-postgres": (0,),
    "ci-postgres:access-control": (2,),
    "ci-postgres:upgrade-from-previous-release": (4,),
    "ci-postgres:pack-installs": (3, 4, 0, 1),
    "ci-postgres:cost-bases": (2, 3, 4, 0, 1),
    "ci-postgres:pack-wheel": (4,),
    "ci-postgres:api-smoke": (4,),
    "ci-postgres:elf-qa-api": (4,),
    "ci-postgres:postgres-ok": (0,),
    "repo-hygiene:structural": (0,),
    "repo-hygiene:i18n": (1,),
    "repo-hygiene:commit-history": (4,),
    "secret-scan:secret-scan": (0,),
    "authors-guard:authors-guard": (1,),
    "dependency-review:dependency-review": (3,),
    "codeql:analyze": (2, 3, 4),
    "ci-full:durations-restore": (4,),
    "ci-full:backend-full": (0, 1, 2),
    "ci-full:backend-full-gate": (2,),
    "ci-full:backend-full-cross-os": (3, 4, 4, 3, 3, 4),
    "ci-full:durations": (1,),
    "e2e-cross-os:e2e": (4, 0, 1, 2, 3),
    "architecture-manifest:strict": (2,),
    "eval-match:eval-nightly-llm": (1,),
    "traffic-archive:archive": (4,),
    "vuln-scan:osv": (2,),
    "converter-pins:converter-pins": (2,),
    "release-gate:build": (0,),
    "release-gate:fresh-install": (2,),
    "release-gate:upgrade-embedded": (2, 3),
    "release-gate:upgrade-postgres": (0,),
    "release-gate:release-gate-ok": (4,),
    "desktop-release:build-sidecar": (2, 3, 4, 0),
    "desktop-release:sidecar-legs": (1,),
    "desktop-release:build-tauri": (0, 1, 2),
    "desktop-release:build-linux-rpm": (0,),
    "desktop-release:sign-windows": (2,),
    "desktop-release:request-signing": (2,),
    "desktop-release:report": (0,),
    "pypi-publish:publish": (4,),
    "release:docker": (3,),
    "release:release": (4,),
}

# The installers attach their files to the release page, so on a tag these jobs
# must not queue behind a build. They hold the last slot and nobody else does.
RELEASE_JOBS = frozenset({"converter-pins:converter-pins", "release:docker", "release:release", "pypi-publish:publish"})

# The other jobs on a tag, as positions on a four slot scale, chosen the same way.
TAG_SLOTS: dict[str, tuple[int, ...]] = {
    "ci-postgres:access-control": (2,),
    "ci-postgres:api-smoke": (1,),
    "ci-postgres:backend-postgres-shard": (0, 1, 3, 2, 3),
    "ci-postgres:changes": (3,),
    "ci-postgres:cost-bases": (2, 0, 1),
    "ci-postgres:durations": (1,),
    "ci-postgres:elf-qa-api": (1,),
    "ci-postgres:pack-installs": (3, 3, 1, 3, 0, 0),
    "ci-postgres:pack-wheel": (1,),
    "ci-postgres:upgrade-from-previous-release": (1,),
    "ci:backend": (0, 2, 1, 2, 3, 3),
    "ci:backend-cross-os": (3, 0, 3, 2, 2, 3),
    "ci:backend-modules": (3, 0, 3, 1),
    "ci:brand-check": (0,),
    "ci:changes": (0,),
    "ci:durations": (2,),
    "ci:frontend": (2, 0, 2),
    "ci:frontend-tests": (0, 0, 2, 1, 1, 3),
    "ci:tenant-isolation": (2, 0, 0, 0),
    "ci:version-sync": (3,),
    "ci:zero-width-guard": (1,),
    "codeql:analyze": (3, 3),
    "desktop-release:build-linux-rpm": (0,),
    "desktop-release:build-sidecar": (0, 2, 3, 1),
    "desktop-release:build-tauri": (2, 1, 0, 2),
    "desktop-release:sidecar-legs": (1,),
    "release-gate:build": (0,),
    "release-gate:fresh-install": (3, 3, 0, 2, 0, 0),
    "release-gate:release-gate-ok": (0,),
    "release-gate:upgrade-embedded": (0, 2, 2),
    "release-gate:upgrade-postgres": (2,),
    "terraform-stackit:terraform": (3,),
}

# Matrices that come from an expression have no fixed length in the file.
DYNAMIC_LEGS = 12

_JOB = re.compile(r"(?m)^  ([A-Za-z_][\w-]*):[ \t]*$")
_BLOCK = re.compile(r"(?m)^    concurrency:\n(?:      .*\n)+")


def matrix_legs(job: dict) -> int:
    """Number of legs a job fans out to, 1 without a matrix."""
    matrix = (job.get("strategy") or {}).get("matrix")
    if not matrix:
        return 1
    if isinstance(matrix, str) or any(isinstance(v, str) for v in matrix.values()):
        return DYNAMIC_LEGS
    legs = 1
    axes = [v for k, v in matrix.items() if k not in ("include", "exclude")]
    for axis in axes:
        legs *= len(axis)
    # An include entry can extend a leg or add one; counting it as added is safe.
    return (legs if axes else 0) + len(matrix.get("include") or [])


def spread(pattern: tuple[int, ...], scale: int, legs: int, slots: int) -> list[int]:
    """Slot number, from 1 to slots, of every leg, for positions on the given scale."""
    out = []
    for i in range(legs):
        # Each position covers its share of the slots, so a larger cap leaves none unused.
        position = pattern[i % len(pattern)]
        first = position * slots // scale
        width = max(1, (position + 1) * slots // scale - first)
        out.append(first + (i // len(pattern)) % width + 1)
    return out


def slots_for(key: str, legs: int, fallback: int, cap: int) -> list[int]:
    """Slots of one job on every event except a tag."""
    return spread(SLOTS.get(key) or tuple((fallback + i) % 5 for i in range(5)), 5, legs, cap)


def tag_slots_for(key: str, legs: int, fallback: int, cap: int) -> list[int]:
    """Slots of one job on a tag. A cap of one leaves no slot to set apart."""
    if key in RELEASE_JOBS or cap == 1:
        return [cap] * legs
    return spread(TAG_SLOTS.get(key) or tuple((fallback + i) % 4 for i in range(4)), 4, legs, cap - 1)


def _pick(slots: list[int]) -> str:
    return f"fromJSON('{json.dumps(slots)}')[strategy.job-index]" if len(slots) > 1 else str(slots[0])


def own_group(key: str, slots: int | None = None) -> str:
    """The concurrency group of a job in OWN_POOLS. Expressions cannot divide, but the last digit is enough."""
    if slots is None:
        slots = QUICK_SLOTS if key in ALWAYS_SECOND else OWN_SLOTS
    if 10 % slots:
        raise ValueError("the last digit spreads evenly over 1, 2, 5 or 10 slots only")
    options = []
    for turn in range(slots):
        digits = " || ".join(f"endsWith(github.run_number, '{digit}')" for digit in range(turn, 10, slots))
        options.append(f"({digits}) && {_pick([(turn + offset) % slots + 1 for offset in OWN_POOLS[key]])}")
    second = "second-"
    if key not in ALWAYS_SECOND:
        second = f"${{{{ startsWith(github.ref_name, '{SECOND_BASE}') && 'second-' || '' }}}}"
    return f"{OWN_POOL}-{second}${{{{ {' || '.join(options)} }}}}"


def render(name: str, text: str, cap: int = CAP) -> str:
    """The workflow text with every job in a slot and every matrix capped."""
    jobs = yaml.safe_load(text)["jobs"]
    head, body = re.split(r"(?m)^(?=jobs:[ \t]*$)", text, maxsplit=1)
    starts = [m for m in _JOB.finditer(body) if m[1] in jobs]
    out = [head, body[: starts[0].start()]]
    fallback = 0
    for i, match in enumerate(starts):
        block = body[match.start() : starts[i + 1].start() if i + 1 < len(starts) else len(body)]
        job = jobs[match[1]]
        # A caller must not hold a slot: the jobs it calls take their own.
        if "uses" not in job:
            legs = matrix_legs(job)
            key = f"{name.removesuffix('.yml')}:{match[1]}"
            tag, other = (_pick(find(key, legs, fallback, cap)) for find in (tag_slots_for, slots_for))
            fallback += legs
            if tag != other:
                slot = f"${{{{ {ON_TAG} && {tag} || {other} }}}}"
            else:
                slot = tag if legs == 1 else f"${{{{ {tag} }}}}"
            group = own_group(key) if key in OWN_POOLS else f"{POOL}-{slot}"
            lines = f"    concurrency:\n      group: {group}\n      queue: max\n"
            block = _BLOCK.sub("", block)
            block = re.sub(r"(?m)^(?=    runs-on:)", lambda _, new=lines: new, block, count=1)
            block = re.sub(r"(?m)^(      max-parallel:) \d+$", rf"\1 {cap}", block)
        out.append(block)
    return "".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="report files that are out of date, write nothing")
    args = parser.parse_args()
    stale = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        new = render(path.name, text)
        if new != text:
            stale.append(path.name)
            if not args.check:
                path.write_text(new, encoding="utf-8", newline="\n")
    if stale:
        print(("Out of date: " if args.check else "Rewritten: ") + ", ".join(stale))
    return 1 if stale and args.check else 0


if __name__ == "__main__":
    sys.exit(main())
