#!/usr/bin/env python3
"""Run the cheap whole-tree CI guards locally, before a push.

The guard commands are read out of the workflow files, so they cannot drift from
what CI runs. Every ``run:`` step of the guard jobs is either executed here or
listed in ``CI_ONLY`` with the reason it is not (scripts/test_prepush_fast_gate.py
fails when a step is neither).

On top of the workflow guards it runs:

* the unit tests that scan the whole tree (clock at import, manifest, bare-list,
  lane coverage, ...) plus the tests of the backend modules the diff touches;
* eslint and ``vitest related`` for the frontend files the diff touches.

Usage::

    python scripts/prepush_fast_gate.py [--base REF] [--no-tests] [--list] [--jobs N]

Exit code 0 means every executed step passed; 1 lists the failures.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

# workflow file -> jobs whose every run step must be run here or listed in CI_ONLY.
GATED_JOBS: dict[str, tuple[str, ...]] = {
    "repo-hygiene.yml": ("structural", "i18n", "commit-history"),
    "ci.yml": ("version-sync", "brand-check", "zero-width-guard", "backend", "frontend"),
}

_INSTALL = "environment install: the gate uses the local venv and node_modules"
_SHARD = "full test tree is sharded across CI runners; the gate runs the whole-tree guard subset and the tests of changed modules"
_BUILD = "needs a production vite build (minutes, GBs); CI only"

# (job, step name) -> reason the step is not run by the gate.
CI_ONLY: dict[tuple[str, str], str] = {
    ("structural", "Install the ruff the backend pins"): "the gate checks the local ruff against the same pin instead",
    ("structural", "Install the backend for the country coverage instrument"): _INSTALL,
    ("i18n", "Install the compiler and the i18next the application uses"): _INSTALL,
    ("backend", "Create empty frontend dist (hatchling force-include)"): _INSTALL,
    ("backend", "Use the recorded durations when there are any"): "shard balancing only",
    ("backend", "Install dependencies"): _INSTALL,
    ("backend", "Run unit tests with pytest"): _SHARD,
    ("frontend", "Install dependencies"): _INSTALL,
    ("frontend", "Lint"): "whole-tree eslint is minutes; the gate lints the changed frontend files",
    ("frontend", "Type check"): "full-project tsc is heavy (OOM on 16 GB); CI only",
    ("frontend", "Build"): _BUILD,
    ("frontend", "Check Tailwind class conflicts in the stylesheet the build produced"): _BUILD,
    ("frontend", "Run the tests that read the build output"): _BUILD,
    (
        "frontend",
        "Verify every Playwright project still selects tests",
    ): "needs the Playwright install and browsers; CI only",
    ("frontend", "Verify every Playwright config selects committed specs"): "needs the Playwright install; CI only",
    (
        "frontend",
        "Verify every committed spec is selected by some Playwright config",
    ): "needs the Playwright install; CI only",
    ("frontend", "Prove the case coverage ratchet can fail"): "same command runs in the i18n job, which the gate runs",
    ("frontend", "Check no case answers fewer translated keys than the manifest records"): (
        "same command runs in the i18n job, which the gate runs"
    ),
    (
        "commit-history",
        "Prove the commit subject guard can fail",
    ): "shell harness that needs a scratch repository; CI only",
}

_NODE_CMD = re.compile(r"(^|[\s;&|])node\s")
# Whole-tree unit tests no workflow script duplicates (the manifest and bare-list guards run as scripts).
GUARD_TESTS = (
    "test_no_clock_read_at_import.py",
    "test_ci_lane_coverage.py",
    "test_error_i18n.py",
    "test_pre_commit_declares_what_the_lanes_run.py",
)
STEP_TIMEOUT = 900
# Measured slowest guards (each reads thousands of blobs through git); started first so the
# wall time is the longest single guard and not the longest guard plus a queue behind it.
SLOW_FIRST = (
    "check_untracked_imports",
    "check_page_envelope_consumers",
    "check_head_imports",
    "check_architecture_manifest",
    "check_no_new_bare_list_endpoints",
    "check_secret_denylist_single_source",
    "check_module_inference_declarations",
    "check_shared_test_clock",
    "country_coverage",
    "check_security_class_ratchets",
)


@dataclass
class Step:
    job: str
    name: str
    run: str
    cwd: Path
    workflow: str


@dataclass
class Result:
    name: str
    rc: int
    secs: float
    output: str = ""
    skipped: str = ""
    extra: list[str] = field(default_factory=list)


def _yaml():
    try:
        import yaml
    except ImportError:
        sys.exit(
            "prepush_fast_gate: PyYAML is missing; run it with the backend venv python (pip install -e backend[dev])."
        )
    return yaml


def load_steps(workflows: Path = WORKFLOWS) -> list[Step]:
    """Every ``run:`` step of the gated jobs, in file order."""
    yaml = _yaml()
    steps: list[Step] = []
    for wf, jobs in GATED_JOBS.items():
        doc = yaml.safe_load((workflows / wf).read_text(encoding="utf-8"))
        for job in jobs:
            spec = doc["jobs"][job]
            default_wd = spec.get("defaults", {}).get("run", {}).get("working-directory", "")
            for raw in spec.get("steps", []):
                if "run" not in raw:
                    continue
                wd = raw.get("working-directory", default_wd) or ""
                steps.append(Step(job, str(raw.get("name", raw["run"][:60])), raw["run"], ROOT / wd, wf))
    return steps


def split(steps: list[Step]) -> tuple[list[Step], list[tuple[Step, str]]]:
    """Partition into (executed by the gate, CI-only with reason)."""
    run, skipped = [], []
    for s in steps:
        reason = CI_ONLY.get((s.job, s.name))
        (skipped.append((s, reason)) if reason else run.append(s))
    return run, skipped


def _git(*args: str) -> str:
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.stdout.strip() if p.returncode == 0 else ""


def merge_base(ref: str) -> str:
    return _git("merge-base", ref, "HEAD")


def changed_files(base: str) -> list[str]:
    files = set(_git("diff", "--name-only", base).splitlines()) if base else set()
    files |= set(_git("ls-files", "-o", "--exclude-standard").splitlines())
    return sorted(f for f in files if (ROOT / f).exists())


def bash() -> str:
    for cand in (r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files (x86)\Git\bin\bash.exe"):
        if os.name == "nt" and Path(cand).exists():
            return cand
    return shutil.which("bash") or sys.exit("prepush_fast_gate: bash not found (install Git for Windows).")


def adapt(script: str) -> str:
    """The CI script, minus the network fetches of the base commit and with python3 spelled python."""
    script = re.sub(r"git fetch[^\n;|&]*", "true", script)
    # Strict mode regenerates the manifest once instead of once per side; it is a superset of the CI check.
    script = re.sub(r"(check_architecture_manifest\.py)\s+--base\s+\"\$base\"", r"\1", script)
    return re.sub(r"\bpython3\b", "python", script)


def env_for(base: str, tmp: str) -> dict[str, str]:
    env = dict(os.environ)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env.update(
        PYTHONIOENCODING="utf-8",
        PYTHONUTF8="1",
        BASE_SHA=base,
        EVENT_NAME="pull_request",
        PR_BASE=base,
        MQ_BASE=base,
        PUSH_BEFORE=base,
        RUNNER_TEMP=tmp,
    )
    return env


def _exec(name: str, argv: list[str], cwd: Path, env: dict[str, str], timeout: int = STEP_TIMEOUT) -> Result:
    t0 = time.monotonic()
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        out, _ = proc.communicate(timeout=timeout)
        return Result(name, proc.returncode, time.monotonic() - t0, out or "")
    except subprocess.TimeoutExpired:
        if os.name == "nt":  # kill the whole tree, or the grandchildren keep running and holding the pipe
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            proc.kill()
        proc.communicate()
        return Result(name, 124, time.monotonic() - t0, f"timed out after {timeout}s")


def run_step(step: Step, env: dict[str, str]) -> Result:
    label = f"{step.job}: {step.name}"
    return _exec(label, [bash(), "-e", "-o", "pipefail", "-c", adapt(step.run)], step.cwd, env)


def ruff_pin_check() -> Result:
    t0 = time.monotonic()
    try:
        import tomllib

        data = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8"))
        pin = next(s for s in data["project"]["optional-dependencies"]["dev"] if s.startswith("ruff=="))
        want = pin.split("==", 1)[1].strip()
        out = subprocess.run([sys.executable, "-m", "ruff", "--version"], capture_output=True, text=True).stdout.strip()
        ok = out.endswith(want)
        msg = "" if ok else f"local `{out}` != pinned ruff=={want}; run: pip install {pin}"
    except Exception as exc:  # noqa: BLE001 - any failure to read the pin is itself the finding
        ok, msg = False, f"cannot compare ruff with the pin: {exc}"
    return Result("ruff version equals the backend pin", 0 if ok else 1, time.monotonic() - t0, msg)


def _guard_unit_tests() -> set[str]:
    unit = ROOT / "backend" / "tests" / "unit"
    return {f"backend/tests/unit/{n}" for n in GUARD_TESTS if (unit / n).exists()}


def tests_for_changes(changed: list[str]) -> tuple[set[str], list[str]]:
    """Backend test files covering the changed modules, plus notes for the report."""
    unit = ROOT / "backend" / "tests" / "unit"
    texts: dict[Path, str] | None = None
    tests: set[str] = set()
    notes: list[str] = []
    for f in changed:
        if f.startswith("backend/tests/") and Path(f).name.startswith("test_") and f.endswith(".py"):
            tests.add(f)
            continue
        m = re.match(r"backend/app/modules/([^/]+)/", f)
        if m and (ROOT / "backend/tests/modules" / m.group(1)).is_dir():
            tests.add(f"backend/tests/modules/{m.group(1)}")
        if not (f.startswith("backend/app/") and f.endswith(".py")):
            continue
        dotted = f[len("backend/") : -3].replace("/", ".").removesuffix(".__init__")
        needle = dotted if not m else f"app.modules.{m.group(1)}"
        if texts is None:
            texts = {p: p.read_text(encoding="utf-8", errors="replace") for p in unit.glob("test_*.py")}
        hits = sorted(p for p, t in texts.items() if needle in t)
        if len(hits) > 40:
            notes.append(f"{needle}: {len(hits)} unit tests import it, running the first 40")
            hits = hits[:40]
        tests |= {f"backend/tests/unit/{p.name}" for p in hits}
    return tests, notes


def pytest_step(changed: list[str], env: dict[str, str], jobs: int) -> Result:
    changed_tests, notes = tests_for_changes(changed)
    files = sorted(_guard_unit_tests() | changed_tests)
    argv = [sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider", "--timeout=300"]
    if jobs > 1:
        argv += ["-n", str(jobs)]
    res = _exec(
        f"pytest: {len(files)} whole-tree guard and changed-module test targets",
        argv + [str(ROOT / f) for f in files],
        ROOT / "backend",
        env,
    )
    res.extra = notes
    return res


def frontend_steps(changed: list[str], env: dict[str, str]) -> list[Result]:
    src = [f[len("frontend/") :] for f in changed if f.startswith("frontend/src/") and f.endswith((".ts", ".tsx"))]
    if not src:
        return []
    fe = ROOT / "frontend"
    if not (fe / "node_modules").is_dir():
        return [
            Result(
                "frontend: eslint/vitest on changed files",
                1,
                0,
                "frontend/node_modules is missing; link or install it first",
            )
        ]
    npx = shutil.which("npx") or "npx"
    return [
        _exec("frontend: eslint on changed files", [npx, "eslint", *src], fe, env),
        _exec(
            "frontend: vitest related to changed files",
            [npx, "vitest", "related", "--run", "--reporter=dot", *src],
            fe,
            env,
        ),
    ]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="origin/main", help="ref the change is judged against (default origin/main)")
    ap.add_argument("--no-tests", action="store_true", help="skip the pytest and frontend test steps")
    ap.add_argument("--list", action="store_true", help="print what runs and what is CI-only, then exit")
    ap.add_argument("--jobs", type=int, default=max(2, min(8, os.cpu_count() or 4)))
    args = ap.parse_args()

    steps = load_steps()
    to_run, ci_only = split(steps)
    if args.list:
        for s in to_run:
            print(f"RUN      {s.job}: {s.name}")
        for s, why in ci_only:
            print(f"CI-ONLY  {s.job}: {s.name}  -- {why}")
        return 0

    t0 = time.monotonic()
    base = merge_base(args.base)
    if not base:
        print(f"note: no merge base with {args.base}; ratchet guards run strict")
    changed = changed_files(base)
    have_node = (ROOT / "frontend" / "node_modules" / "typescript").exists()
    results: list[Result] = []
    with tempfile.TemporaryDirectory() as tmp:
        env = env_for(base, tmp)
        runnable: list[Step] = []
        for s in to_run:
            if _NODE_CMD.search(s.run) and not have_node:
                results.append(Result(f"{s.job}: {s.name}", 0, 0, skipped="frontend/node_modules missing (node guard)"))
            else:
                runnable.append(s)
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            futs = [pool.submit(ruff_pin_check)]
            if not args.no_tests:
                # pytest brings its own xdist workers; start it first so it is not queued behind the guards.
                futs.insert(0, pool.submit(pytest_step, changed, env, max(1, args.jobs // 2)))
                futs.append(pool.submit(frontend_steps, changed, env))
            runnable.sort(key=lambda s: next((i for i, k in enumerate(SLOW_FIRST) if k in s.run), len(SLOW_FIRST)))
            futs += [pool.submit(run_step, s, env) for s in runnable]
            for f in as_completed(futs):
                r = f.result()
                for one in r if isinstance(r, list) else [r]:
                    results.append(one)
                    print(f"  {one.secs:6.1f}s  {'FAIL' if one.rc else 'ok  '}  {one.name}", flush=True)

    failed = [r for r in results if r.rc != 0]
    for r in results:
        if r.skipped:
            print(f"  SKIPPED  {r.name}: {r.skipped}")
        for n in r.extra:
            print(f"  note: {n}")
    for r in failed:
        tail = "\n".join(r.output.strip().splitlines()[-40:])
        print(f"\n=== FAIL: {r.name} (exit {r.rc}) ===\n{tail}")
    total = time.monotonic() - t0
    n_skip = sum(1 for r in results if r.skipped)
    print(
        f"\nprepush fast gate: {len(results) - len(failed) - n_skip} passed, {len(failed)} failed, {n_skip} skipped, "
        f"{len(ci_only)} CI-only, {total:.0f}s"
    )
    if failed:
        print("NOT READY TO PUSH: fix the failures above, then rerun scripts/prepush_fast_gate.sh")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
