"""Compares several parts at once on one machine, each with a database, a Python server and an oe-server of its own.

    python rust/compare/workers.py --server oe-server --job 1/5 --report DIR --python-pid PID

A comparison waits most of the time: after each write until nothing changes any more. Parts side by
side therefore cost little. The running Python server has created the schema; it is stopped, and its
database and home directory are copied for each worker.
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
from pathlib import Path

import asyncpg
from complete import summary

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1] / "backend"
#: The state the Python server keeps in the home directory.
STATE = ".openestimate"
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


async def work(args: argparse.Namespace, number: int, url: str) -> int:
    """One part, from the start of its servers to its report."""
    job, jobs = args.job
    part, parts = (job - 1) * args.workers + number, jobs * args.workers
    place = args.report.parent / f"worker-{number}"
    shutil.rmtree(place, ignore_errors=True)
    place.mkdir(parents=True)
    if (Path.home() / STATE).is_dir():
        shutil.copytree(Path.home() / STATE, place / STATE)
    server = shutil.copy2(args.server, place / Path(args.server).name)
    port = 8000 + number
    env = {**os.environ, "HOME": str(place), "DATABASE_URL": url, "PORT": str(port)}
    with (args.report / f"python-{part}.log").open("wb") as log:
        python = subprocess.Popen([sys.executable, "-m", "app"], cwd=BACKEND, env=env, stdout=log, stderr=log)
    try:
        await healthy(python, port)
        comparison = await asyncio.create_subprocess_exec(
            sys.executable, str(HERE / "compare.py"), "--python", f"http://127.0.0.1:{port}", "--server", str(server),
            "--scale", str(args.scale), "--part", f"{part}/{parts}", "--no-timing", "--python-pid", str(python.pid),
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


async def run(args: argparse.Namespace) -> int:
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    args.report.mkdir(parents=True, exist_ok=True)
    try:
        if args.python_pid:
            await stop(args.python_pid)
        urls = await copy_database(os.environ["DATABASE_URL"], args.workers)
        done = await asyncio.gather(
            *(work(args, number, url) for number, url in enumerate(urls, 1)), return_exceptions=True
        )
        for number, one in enumerate(done, 1):
            if isinstance(one, BaseException):
                print(f"FAILED  worker {number}: {type(one).__name__}: {one}", flush=True)
        return int(any(done))
    finally:
        reports = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(args.report.glob("part-*.json"))]
        print(summary(reports), flush=True)


def share(text: str) -> tuple[int, int]:
    job, jobs = map(int, text.split("/"))
    if not 1 <= job <= jobs:
        raise argparse.ArgumentTypeError("such as 1/5")
    return job, jobs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", required=True, help="path of the oe-server binary")
    parser.add_argument("--job", type=share, required=True, help="which machine of how many, such as 1/5")
    parser.add_argument("--workers", type=int, default=4, help="parts at once on this machine")
    parser.add_argument("--scale", type=int, default=100000, help="rows to seed where volume matters")
    parser.add_argument("--report", type=Path, required=True, help="directory for the reports and logs")
    parser.add_argument("--python-pid", type=int, help="the server that created the schema")
    args = parser.parse_args()
    args.report = args.report.resolve()
    try:
        return asyncio.run(run(args))
    except asyncio.CancelledError:
        return 1


if __name__ == "__main__":
    sys.exit(main())
