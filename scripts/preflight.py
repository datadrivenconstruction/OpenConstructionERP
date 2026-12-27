"""Run the Repo hygiene guards locally, in parallel, before pushing.

Usage: python scripts/preflight.py [--only REGEX] [--jobs N] [--timeout S] [--list]
Reads every step of .github/workflows/repo-hygiene.yml that calls a script under scripts/,
runs it through bash with BASE_SHA set to the merge base with origin/main, and prints one
line per guard plus the tail of each failure. Install and toolchain steps are skipped.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "repo-hygiene.yml"
SKIP = re.compile(
    r"pip install|npm (ci|install)|uv pip|country_coverage|python -m pytest|apt-get|GITHUB_OUTPUT|GITHUB_ENV"
)


def collect() -> list[tuple[str, str]]:
    steps: list[tuple[str, str]] = []
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    name, folder, i = "", "", 0
    while i < len(lines):
        line = lines[i]
        if m := re.match(r"\s+- name: (.+)", line):
            name, folder = m.group(1).strip(), ""
        elif m := re.match(r"\s+working-directory: (\S+)", line):
            folder = m.group(1)
            if steps and steps[-1][0] == name:  # the key may follow `run`
                steps[-1] = (name, f"cd {folder}\n{steps[-1][1]}")
        elif m := re.match(r"(\s+)run: (.*)$", line):
            indent, body = len(m.group(1)), m.group(2).strip()
            if body in ("|", ">"):
                block = []
                while i + 1 < len(lines) and (
                    not lines[i + 1].strip() or len(lines[i + 1]) - len(lines[i + 1].lstrip()) > indent
                ):
                    i += 1
                    block.append(lines[i].strip())
                body = "\n".join(b for b in block if b and not b.startswith("#"))
            if "scripts/" in body and not SKIP.search(body):
                steps.append((name, f"cd {folder}\n{body}" if folder else body))
        i += 1
    return steps


_FETCH = re.compile(r"git fetch\b.*?(?= \|\| true\b|$)", re.M)


def local_only(body: str) -> str:
    """Replace CI's `git fetch` lines with a no-op: a depth-limited fetch would make this clone shallow.

    The base commit is already local because BASE_SHA is the merge base with origin/main.
    """
    return _FETCH.sub(":", body)


def base_sha() -> str:
    out = subprocess.run(["git", "merge-base", "HEAD", "origin/main"], cwd=ROOT, capture_output=True, text=True)
    return out.stdout.strip() or "origin/main"


def wmi_bypass_dir() -> str | None:
    # Local Windows boxes can hang on platform.uname() through WMI; prefill its cache.
    if os.name != "nt":
        return None
    d = Path(tempfile.gettempdir()) / "oe_preflight_site"
    d.mkdir(exist_ok=True)
    (d / "sitecustomize.py").write_text(
        "import platform\nplatform._uname_cache = platform.uname_result("
        f"'Windows', {platform.node()!r}, '11', '10.0.26200', 'AMD64')\n",
        encoding="utf-8",
    )
    return str(d)


def run(step: tuple[str, str], env: dict[str, str], bash: str, timeout: int) -> tuple[str, str, int, float, str]:
    name, body = step
    start = time.monotonic()
    try:
        proc = subprocess.run(
            [bash, "-c", "set -e\n" + local_only(body)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
        code, out = proc.returncode, proc.stdout + proc.stderr
    except subprocess.TimeoutExpired:
        code, out = 124, f"timeout after {timeout}s"
    return name, body, code, time.monotonic() - start, out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="regex on guard name or command")
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    steps = collect()
    if args.only:
        pat = re.compile(args.only, re.IGNORECASE)
        steps = [s for s in steps if pat.search(s[0]) or pat.search(s[1])]
    if args.list:
        for name, _ in steps:
            print(name)
        return 0
    bash = shutil.which("bash") or "bash"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "BASE_SHA": base_sha()}
    env["PYTHON"] = sys.executable
    env.setdefault("RUNNER_TEMP", tempfile.gettempdir())
    if site := wmi_bypass_dir():
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [site, env.get("PYTHONPATH")]))
    failed = 0
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for name, body, code, secs, out in pool.map(lambda s: run(s, env, bash, args.timeout), steps):
            print(f"{'ok  ' if code == 0 else 'FAIL'} {secs:6.1f}s  {name}", flush=True)
            if code:
                failed += 1
                for t in out.strip().splitlines()[-12:]:
                    print("      " + t)
    print(f"{len(steps) - failed}/{len(steps)} guards passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
