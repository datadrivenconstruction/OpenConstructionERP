"""Run a ratchet or allowlist guard so that it fails only on violations a change adds.

Usage::

    python scripts/ci_no_new_violations.py [--base REF] -- python scripts/check_x.py [args]

Without a base (manual run, schedule) the guard runs as it is, strict. With one,
the guard runs on this checkout and, when it fails, again on REF's tree with
REF's own copy of the script. The change passes when every violation line the
guard prints now was already printed at REF; a guard that is red on main for
reasons older than the change no longer blocks it, and a violation the change
adds, or worsens (the line carries the count), still does. A guard that does not
exist at REF has no earlier violations.

A violation line is one that starts with FAIL, DRIFT, ERROR or [FAIL], plus the
indented lines under it.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADER = re.compile(r"^\s*(?:\[?(?:FAIL|ERROR|DRIFT)\]?\b)", re.IGNORECASE)


def violation_lines(output: str) -> set[str]:
    found: set[str] = set()
    inside = False
    for raw in output.splitlines():
        line = raw.rstrip()
        if HEADER.match(line):
            found.add(line.strip())
            inside = True
        elif inside and line.startswith((" ", "\t")):
            found.add(line.strip())
        else:
            inside = False
    return found


def run(command: list[str], cwd: Path) -> tuple[int, str]:
    done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return done.returncode, done.stdout + done.stderr


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="", help="git ref to compare violations against")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = [c for c in args.command if c != "--"] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("give the guard command after --")

    rc, out = run(command, ROOT)
    sys.stdout.write(out)
    if rc == 0 or not args.base or set(args.base) <= {"0"}:
        return rc

    script_rel = next((c for c in command if c.endswith(".py")), "")
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "base"
        added = subprocess.run(
            ["git", "worktree", "add", "--detach", str(tree), args.base], cwd=ROOT, capture_output=True, text=True
        )
        if added.returncode != 0:
            print(
                f"[no-new-violations] cannot read base {args.base}: {added.stderr.strip()}; keeping the strict result"
            )
            return rc
        try:
            base_lines: set[str] = set()
            if script_rel and (tree / script_rel).exists():
                _, base_out = run(command, tree)
                base_lines = violation_lines(base_out)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=ROOT, capture_output=True)

    new = sorted(violation_lines(out) - base_lines)
    print(f"\n[no-new-violations] violations now: {len(violation_lines(out))}, already at base: {len(base_lines)}")
    if new:
        print("[no-new-violations] introduced by this change:")
        for line in new[:40]:
            print(f"  {line}")
        return rc
    print("[no-new-violations] the guard is red, but this change adds nothing to it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
