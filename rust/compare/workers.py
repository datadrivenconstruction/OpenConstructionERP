"""Compares several parts at once on one machine, each with a database, a Python server and an oe-server of its own.

    python rust/compare/workers.py --server oe-server --job 1/5 --report DIR --python-pid PID
    python rust/compare/workers.py --server oe-server --only ncr,rfi --report DIR --python-pid PID

A comparison waits most of the time: after each write until nothing changes any more. Parts side by
side therefore cost little. The running Python server has created the schema; it is stopped, and its
database and home directory are copied for each worker.

With `--only` each worker has its share of the cases of every module. The first one times the routes once
the others are done. With `--built` the Python servers start while oe-server is still being built.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

import asyncpg
from complete import missing, summary

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1] / "backend"
#: The state the Python server keeps in the home directory.
STATE = ".openestimate"
#: In the directory beside the reports: says to the first worker of a quick run that it is alone now.
OTHERS_DONE = "others-done"
#: Lines of a worker that are only in its file.
QUIET = (" INFO ", "JWT decode rejected", "the same as in [")


async def copy_database(url: str, workers: int) -> list[str]:
    """One copy of the database per worker."""
    server, name = url.rsplit("/", 1)
    db = await asyncpg.connect(f"{server}/postgres")
    try:
        await db.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = $1", name)
        for number in range(1, workers + 1):
            await db.execute(f'DROP DATABASE IF EXISTS "{name}_{number}"')
            await db.execute(f'CREATE DATABASE "{name}_{number}" TEMPLATE "{name}"')
    finally:
        await db.close()
    return [f"{url}_{number}" for number in range(1, workers + 1)]


async def stop(pid: int) -> None:
    """End the server that created the schema."""
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
        for _ in range(60):
            await asyncio.sleep(0.5)
            os.kill(pid, 0)
        os.kill(pid, signal.SIGKILL)


async def healthy(process: subprocess.Popen[bytes], port: int) -> None:
    def ask() -> bool:
        with contextlib.suppress(OSError), urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5):
            return True
        return False

    for _ in range(600):
        if process.poll() is not None:
            break
        if await asyncio.to_thread(ask):
            return
        await asyncio.sleep(1)
    raise RuntimeError(f"the Python server on port {port} did not start")


async def built(code: Path) -> None:
    """Wait for the build, which leaves its exit code in this file."""
    while not (code.exists() and (said := code.read_text().strip())):
        await asyncio.sleep(0.5)
    if said != "0":
        raise RuntimeError("there is no oe-server, its build failed")


async def work(args: argparse.Namespace, number: int, url: str) -> int:
    """One part, from the start of its servers to its report."""
    job, jobs = args.job
    part, parts = (job - 1) * args.workers + number, jobs * args.workers
    place = args.report.parent / f"worker-{number}"
    shutil.rmtree(place, ignore_errors=True)
    place.mkdir(parents=True)
    if (Path.home() / STATE).is_dir():
        shutil.copytree(Path.home() / STATE, place / STATE)
    port = 8000 + number
    env = {**os.environ, "HOME": str(place), "DATABASE_URL": url, "PORT": str(port)}
    with (args.report / f"python-{part}.log").open("wb") as log:
        python = subprocess.Popen([sys.executable, "-m", "app"], cwd=BACKEND, env=env, stdout=log, stderr=log)
    try:
        await healthy(python, port)
        if args.built:
            await built(args.built)
        server = shutil.copy2(args.server, place / Path(args.server).name)
        what = ["--part", f"{part}/{parts}"]
        if args.only is not None:
            what += ["--only", args.only, "--time", args.time, "--rounds", "12"]
        alone = args.only is not None and number == 1
        if args.only is not None and args.workers > 1:
            what += ["--exchange", str(exchanged(args))]
        what += ["--after", str(args.report.parent / OTHERS_DONE)] if alone else ["--no-timing"]
        comparison = await asyncio.create_subprocess_exec(
            sys.executable, str(HERE / "compare.py"), "--python", f"http://127.0.0.1:{port}", "--server", str(server),
            "--scale", str(args.scale), *what, "--python-pid", str(python.pid),
            "--report", str(args.report / f"part-{part}.json"),
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, limit=2**24,
        )  # fmt: skip
        try:
            with (args.report / f"part-{part}.txt").open("wb", buffering=0) as file:
                async for line in comparison.stdout:
                    file.write(line)
                    text = line.decode(errors="replace").rstrip()
                    if not any(quiet in text for quiet in QUIET):
                        print(f"[{part}] {text}", flush=True)
            return await comparison.wait()
        finally:
            with contextlib.suppress(ProcessLookupError):
                comparison.kill()
    finally:
        python.kill()
        if args.only is not None and not (told := exchanged(args) / f"{number}.json").exists():
            # The others wait for it.
            told.write_text("{}", encoding="utf-8")


async def run(args: argparse.Namespace) -> int:
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    args.report.mkdir(parents=True, exist_ok=True)
    try:
        if args.python_pid:
            await stop(args.python_pid)
        urls = await copy_database(os.environ["DATABASE_URL"], args.workers)
        (args.report.parent / OTHERS_DONE).unlink(missing_ok=True)
        shutil.rmtree(exchanged(args), ignore_errors=True)
        exchanged(args).mkdir()
        first, *others = [asyncio.create_task(work(args, number, url)) for number, url in enumerate(urls, 1)]
        done = await asyncio.gather(*others, return_exceptions=True)
        (args.report.parent / OTHERS_DONE).touch()
        done = [*await asyncio.gather(first, return_exceptions=True), *done]
        for number, one in enumerate(done, 1):
            if isinstance(one, BaseException):
                print(f"FAILED  worker {number}: {type(one).__name__}: {one}", flush=True)
        failed = any(done)
        if args.only is not None:
            for text in (wrong := not_whole(args, reports_of(args))):
                print(f"FAILED  {text}", flush=True)
            failed = failed or bool(wrong)
        return int(failed)
    finally:
        print(summary(reports_of(args)), flush=True)


def reports_of(args: argparse.Namespace) -> list[dict[str, Any]]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(args.report.glob("part-*.json"))]


def not_whole(args: argparse.Namespace, reports: list[dict[str, Any]]) -> list[str]:
    """What only all workers of a quick run together can tell. Each has told its differences itself."""
    told = subprocess.run([args.server, "routes", "--json"], capture_output=True, check=True, text=True).stdout
    chosen = [name for name in args.only.split(",") if name]
    routes = [route for route in json.loads(told) if not chosen or route["module"] in chosen]
    heavy = [f"worker {number}: {text}" for number, one in enumerate(reports, 1) for text in one.get("heavy", [])]
    wrong, lines = whole(reports, {route["permission"] for route in routes if route["permission"]})
    print("\n".join(lines), flush=True)
    return missing(routes, [{**report, "different": []} for report in reports], timed_too=False) + wrong + heavy


def exchanged(args: argparse.Namespace) -> Path:
    return args.report.parent / "exchanged"


def whole(reports: list[dict[str, Any]], permissions: set[str]) -> tuple[list[str], list[str]]:
    """What is wrong, and a line per module: together the workers ask each case of a run in one piece, as often."""
    wrong, lines = [], []
    for name in sorted({name for report in reports for name in report.get("plan", {})}):
        asked: Counter[str] = Counter()
        for report in reports:
            asked.update(report.get("asked", {}).get(name, {}))
        plans = [Counter(report["plan"][name]) for report in reports if name in report.get("plan", {})]
        plan = plans[0]
        wrong += [f"{name}: the workers do not agree which cases there are"] if any(p != plan for p in plans) else []
        wrong += [f"{name}: not asked: {case}" for case in (plan - asked).elements()]
        wrong += [f"{name}: asked too often: {case}" for case in (asked - plan).elements()]
        lines.append(
            f"CASES  {name}: {asked.total()} asked, {len(asked)} distinct;"
            f" in one piece {plan.total()}, {len(plan)} distinct"
        )
    followed = Counter(permission for report in reports for permission in report.get("followed", []))
    wrong += [f"matrix of {one}: followed {followed[one]} times" for one in sorted(permissions) if followed[one] != 1]
    lines.append(f"CASES  permission matrix: {followed.total()} followed, {len(permissions)} there are")
    return wrong, lines


def share(text: str) -> tuple[int, int]:
    job, jobs = map(int, text.split("/"))
    if not 1 <= job <= jobs:
        raise argparse.ArgumentTypeError("such as 1/5")
    return job, jobs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", required=True, help="path of the oe-server binary")
    parser.add_argument("--job", type=share, default=(1, 1), help="which machine of how many, such as 1/5")
    parser.add_argument("--only", help="compare these modules, separated by commas: a quick run")
    parser.add_argument("--time", default="", help="with --only: time the routes of these modules")
    parser.add_argument("--built", type=Path, help="wait for this file, which will hold the exit code of the build")
    parser.add_argument("--workers", type=int, default=4, help="parts at once on this machine")
    parser.add_argument("--scale", type=int, default=100000, help="rows to seed where volume matters")
    parser.add_argument("--report", type=Path, required=True, help="directory for the reports and logs")
    parser.add_argument("--python-pid", type=int, help="the server that created the schema")
    args = parser.parse_args()
    args.report, args.server = args.report.resolve(), str(Path(args.server).resolve())
    try:
        return asyncio.run(run(args))
    except asyncio.CancelledError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
