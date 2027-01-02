"""Which modules a change can reach, for the quick comparison of a branch.

    python rust/compare/choose.py <commit the branch started from> <head of the base>
    python rust/compare/choose.py --base < lines of "commit date, commit, branch"

Prints `only=` (modules whose cases run), `time=` (those that changed themselves, whose routes are
timed) and `python=` (whether Python code changed), in the form GitHub Actions reads.
A file that is by now the same as in the base is not a change of this branch.
Cargo.lock does not count: every new module changes it, and the full comparison covers the rest.

With `--base` it prints the commit and the name of the base branch that was committed to last.
"""

from __future__ import annotations

import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sync_modules import SHARED, WORKFLOW, reads  # noqa: E402

#: Stand for all modules when shared code changes: long answers, writes with events, the project
#: checks, and amounts.
REPRESENTATIVE = ["allowances", "boq", "notifications", "projects"]
#: Under rust/, beside the modules, what shapes the answers or the comparison.
COMMON = ("rust/crates/", "rust/compare/", "rust/Cargo.toml", "rust/rust-toolchain.toml", "rust/.cargo/")
WRITTEN = re.compile(r"(?s)      # Written by rust/sync_modules\.py\.\n.*?      # End of the written part\.\n")


def covers(pattern: str, path: str) -> bool:
    folder = pattern.removesuffix("/**")
    return path == pattern or (folder != pattern and path.startswith(folder + "/"))


def choose(changed: list[str], modules: list[str], workflow_changed: bool) -> tuple[list[str], list[str]]:
    """The modules to compare, and those of them to time as well."""
    own: set[str] = set()
    reached: set[str] = set()
    shared = workflow_changed
    for path in changed:
        if mine := re.match(r"rust/(?:modules|compare/cases|compare/generated)/(\w+)", path):
            own.add(mine[1])
        elif path.startswith(COMMON) or any(covers(pattern, path) for pattern in SHARED):
            shared = True
        else:
            for name in modules:
                patterns = [f"backend/app/modules/{name}/**", *reads(name)]
                if any(covers(pattern, path) for pattern in patterns):
                    reached.add(name)
    # A module that is gone has nothing to compare.
    own &= set(modules)
    if shared or not own | reached:
        reached |= set(REPRESENTATIVE) & set(modules)
    return sorted(own | reached), sorted(own)


def newest(lines: list[str]) -> str:
    """The commit and name of the base with the latest commit: names do not sort by age."""
    bases = [line.split() for line in lines if line.strip()]
    return " ".join(max(bases, key=lambda base: datetime.fromisoformat(base[0]))[1:]) if bases else ""


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True, encoding="utf-8").stdout


def main() -> int:
    if sys.argv[1:] == ["--base"]:
        print(newest(sys.stdin.read().splitlines()))
        return 0
    bases = sys.argv[1:]
    path = WORKFLOW.relative_to(ROOT.parent).as_posix()
    differ = [set(git("diff", "--name-only", "--no-renames", base, "HEAD").splitlines()) for base in bases]
    changed = sorted(set.intersection(*differ))
    now, *before = (WRITTEN.sub("", git("show", f"{commit}:{path}")) for commit in ("HEAD", *bases))
    modules = sorted(file.parent.name for file in (ROOT / "modules").glob("*/Cargo.toml"))
    only, timed = choose([name for name in changed if name != path], modules, now not in before)
    python = any(name.startswith("backend/") or name == "rust/port.py" for name in changed)
    print(f"only={','.join(only)}\ntime={','.join(timed)}\npython={'true' if python else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
