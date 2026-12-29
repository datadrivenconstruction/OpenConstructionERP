"""Send the same requests to the Python server and to oe-server and report every difference.

Both read one PostgreSQL database, which this script empties and seeds, so its name has to
contain "compare". Python must be running already; oe-server is started here.

    python rust/compare/compare.py --python http://127.0.0.1:8000 --server rust/target/debug/oe-server

It fails when a route that oe-server owns is forwarded instead of answered, or is never compared.

DATABASE_URL and JWT_SECRET (and JWT_PREVIOUS_SECRETS, at least one) must be those of the
running Python server. Exit code 1 means an unexplained difference.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import platform
import re
import socket
import statistics
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import asyncpg
import httpx
import jwt

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / "backend")]

from kit import PEOPLE, Case, World, standard_cases  # noqa: E402

from app.core.jwt_keys import key_id_for_secret  # noqa: E402

MARK = "x-oe-served-by"
#: Headers with a new value in every answer: compared by shape, not by value.
SHAPES = {
    "date": re.compile(r"[A-Z][a-z]{2}, \d\d [A-Z][a-z]{2} \d{4} \d\d:\d\d:\d\d GMT"),
    "x-response-time": re.compile(r"\d+\.\d{3}s"),
}
GENERATED_ID = re.compile(r"\b[0-9a-f]{16}\b")
DEFAULT_HEADERS = {"Accept": "application/json", "Accept-Encoding": "identity", "User-Agent": "compare"}


class Setup(Exception):
    """The comparison cannot run."""


def sign(claims: dict[str, Any], secret: str, kid: str | None = None) -> str:
    return jwt.encode(claims, secret, algorithm="HS256", headers={"kid": kid or key_id_for_secret(secret)})


def token_for(case: Case, world: World) -> str | None:
    if case.who is None:
        return None
    now = int(time.time())
    claims = {"sub": world.people[case.who], "iat": now - 5, "exp": now + 900, "type": "access", **case.claims}
    claims = {name: value for name, value in claims.items() if value is not None}
    secret = os.environ["JWT_SECRET"]
    token = sign(claims, secret)
    if case.token is None:
        return token
    changed = case.token(token)
    if changed == "previous":
        return sign(claims, os.environ["JWT_PREVIOUS_SECRETS"].split(",")[0].strip())
    if changed == "unknown":
        return sign(claims, "x" * 40)
    return changed


def request_headers(case: Case, world: World) -> dict[str, str]:
    headers = {**DEFAULT_HEADERS, "X-Request-ID": "compare"}
    if token := token_for(case, world):
        headers["Authorization"] = f"Bearer {token}"
    return {**headers, **case.headers}


def differences(case: Case, python: httpx.Response, rust: httpx.Response) -> list[str]:
    found = []
    if python.status_code != rust.status_code:
        found.append(f"status: python {python.status_code}, rust {rust.status_code}")
    generated = "x-request-id" in {name.lower() for name in case.headers} and not re.fullmatch(
        r"[\w-]{1,64}", case.headers["X-Request-ID"]
    )

    def shown(response: httpx.Response, name: str) -> str:
        value = ", ".join(response.headers.get_list(name)) if name in response.headers else "(absent)"
        if name in SHAPES and SHAPES[name].fullmatch(value):
            return "(well formed)"
        if name == "content-length" and "content-encoding" in response.headers:
            return "(compressed)"
        return GENERATED_ID.sub("(id)", value) if generated and name == "x-request-id" else value

    for name in sorted({*python.headers, *rust.headers} - {MARK}):
        ours, theirs = shown(rust, name), shown(python, name)
        if ours != theirs:
            found.append(f"header {name}: python {theirs[:120]!r}, rust {ours[:120]!r}")
    bodies = [response.content for response in (python, rust)]
    if generated:
        bodies = [GENERATED_ID.sub("(id)", body.decode()).encode() for body in bodies]
    if bodies[0] != bodies[1]:
        found.append(f"body: python {bodies[0][:200]!r}, rust {bodies[1][:200]!r}")
    return found


def expectations(case: Case, response: httpx.Response) -> list[str]:
    found = []
    if case.expect and response.status_code != case.expect:
        found.append(f"expected status {case.expect}, got {response.status_code}")
    if (by := response.headers.get(MARK)) != case.by:
        found.append(f"expected an answer by {case.by}, got it from {by}")
    if case.check and not (response.status_code == 200 and case.check(response.json())):
        found.append(f"the body is not what the case expects: {response.text[:200]}")
    return found


class Run:
    def __init__(self, world: World, python: httpx.AsyncClient, rust: httpx.AsyncClient) -> None:
        self.world, self.python, self.rust = world, python, rust
        self.passed = self.failed = 0
        self.intended: list[str] = []
        self.different: list[str] = []
        #: Per path: how many compared answers came from Rust, and how many of those were a 200.
        self.by_rust: Counter[str] = Counter()
        self.reads: Counter[str] = Counter()

    async def case(self, group: str, case: Case) -> None:
        if case.method not in ("GET", "HEAD", "OPTIONS"):
            # The place for the write check, see rust/README.md.
            raise Setup(f"{group} / {case.name}: writes need two databases, which is not built yet")
        if case.before:
            await case.before(self.world)
        headers = request_headers(case, self.world)
        python = await self.python.request(case.method, case.path, headers=headers)
        rust = await self.rust.request(case.method, case.path, headers=headers)
        if MARK in python.headers:
            raise Setup("--python is the address of an oe-server, not of Python")
        if rust.headers.get(MARK) == "rust":
            path = case.path.split("?")[0]
            self.by_rust[path] += 1
            self.reads[path] += rust.status_code == 200
        found = differences(case, python, rust)
        wrong = expectations(case, rust)
        if case.intended and found:
            self.intended.append(f"{case.intended.name}: {case.intended.reason}\n      " + "\n      ".join(found))
            found = []
        elif case.intended:
            wrong.append(f"the intended difference {case.intended.name} is gone")
        if found or wrong:
            self.failed += 1
            text = f"{case.path}  [{case.name}]" + "".join(f"\n      {line}" for line in found + wrong)
            self.different.append(text)
            print(f"DIFFERENT  {text}")
        else:
            self.passed += 1


def matching(route: dict[str, Any], paths: Iterable[str]) -> list[str]:
    pattern = re.sub(r"\\{\w+\\}", "[^/]+", re.escape(route["path"]))
    return [path for path in paths if re.fullmatch(pattern, path)]


def not_compared(run: Run, routes: list[dict[str, Any]]) -> list[str]:
    """Routes without a successful read answered by Rust: equal answers would prove nothing for them."""
    if not routes or not run.by_rust:
        return ["Rust answered nothing, so nothing was compared"]
    return [
        f"{route['path']}: no compared 200 answer came from Rust"
        for route in routes
        if not sum(run.reads[path] for path in matching(route, run.reads))
    ]


def memory(pid: int | None) -> dict[str, float]:
    """Resident memory in MB, now and at its highest. Linux only."""
    status = Path(f"/proc/{pid}/status")
    if pid is None or not status.is_file():
        return {}
    kb = dict(re.findall(r"^(VmRSS|VmHWM):\s+(\d+) kB", status.read_text(), re.MULTILINE))
    return {"now_mb": round(int(kb["VmRSS"]) / 1024, 1), "highest_mb": round(int(kb["VmHWM"]) / 1024, 1)}


async def timing(run: Run, path: str, rounds: int) -> dict[str, float]:
    headers = request_headers(Case("timing", path), run.world)
    row: dict[str, float] = {}
    for name, client in (("python", run.python), ("rust", run.rust)):

        async def get(client: httpx.AsyncClient = client, by: str | None = "rust" if name == "rust" else None) -> None:
            answer = await client.get(path, headers=headers)
            if answer.status_code != 200 or answer.headers.get(MARK) != by:
                raise Setup(f"timing {path}: {answer.status_code}, answered by {answer.headers.get(MARK)}")

        for _ in range(10):
            await get()
        taken = []
        for _ in range(rounds):
            start = time.perf_counter()
            await get()
            taken.append((time.perf_counter() - start) * 1000)
        taken.sort()
        row[f"{name}_ms"] = round(statistics.median(taken), 2)
        row[f"{name}_p95_ms"] = round(taken[int(len(taken) * 0.95)], 2)
        start = time.perf_counter()
        for _ in range(max(1, rounds // 16)):
            await asyncio.gather(*(get() for _ in range(16)))
        row[f"{name}_per_s_16"] = round(16 * max(1, rounds // 16) / (time.perf_counter() - start))
    return row


async def socket_check(python: str, rust: str, world: World) -> list[str]:
    """Open the notifications WebSocket on both sides, without and with a token."""
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed, InvalidStatus

    good = token_for(Case("socket", "/"), world)
    seen: dict[str, list[str]] = {}
    for name, base in (("python", python), ("rust", rust)):
        seen[name] = []
        for query in ("", f"?token={good}"):
            url = base.replace("http://", "ws://") + "/api/v1/notifications/ws/" + query
            try:
                async with connect(url, open_timeout=30) as ws:
                    try:
                        first = await asyncio.wait_for(ws.recv(), 3)
                        seen[name].append(f"open, {str(first)[:40]}")
                    except TimeoutError:
                        await asyncio.wait_for(await ws.ping(), 10)
                        seen[name].append("open, answers a ping")
            except InvalidStatus as exc:
                seen[name].append(f"refused {exc.response.status_code}")
            except ConnectionClosed as exc:
                seen[name].append(f"closed {exc.rcvd.code if exc.rcvd else None}")
    print(f"WebSocket  python {seen['python']}, through oe-server {seen['rust']}")
    return [] if seen["python"] == seen["rust"] and any("open" in s for s in seen["rust"]) else ["WebSocket differs"]


async def seed_people(world: World, modules: list[str]) -> None:
    now = datetime.now(UTC)
    for name, about in PEOPLE.items():
        changed = about.get("password_changed_at")
        switched = {"solution_packages": {"modules": dict.fromkeys(modules, False)}} if name == "shut_out" else {}
        await world.add(
            "oe_users_user",
            id=world.people[name],
            email=f"{name}-{world.people[name]}@compare.test",
            hashed_password="x",
            full_name=name,
            role=about["role"],
            locale="en",
            is_active=about.get("is_active", True),
            password_changed_at=now - changed if changed else None,
            metadata=json.dumps(switched),
        )
    await world.db.execute("DELETE FROM oe_users_session WHERE sid IN ('live', 'signed-out')")
    for sid, revoked in (("live", None), ("signed-out", now)):
        await world.add(
            "oe_users_session",
            sid=sid,
            user_id=world.people["ann"],
            expires_at=now + timedelta(days=1),
            revoked_at=revoked,
        )


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


async def start(server: str, python: str, off: str = "") -> tuple[subprocess.Popen[bytes], str]:
    """Start oe-server and wait until it answers for itself, or until it forwards when switched off."""
    port = free_port()
    env = {**os.environ, "OE_RUST_LISTEN": f"127.0.0.1:{port}", "OE_RUST_UPSTREAM": python, "OE_RUST_MARK": "1"}
    process = subprocess.Popen([server], env={**env, "OE_RUST_OFF": off})
    base = f"http://127.0.0.1:{port}"
    paths = [route["path"] for route in owned(server)]
    async with httpx.AsyncClient(base_url=base, timeout=60) as client:
        for _ in range(60):
            await asyncio.sleep(1)
            if process.poll() is not None:
                raise Setup("oe-server stopped")
            try:
                answers = [(await client.get(path)).headers.get(MARK) for path in paths]
            except httpx.TransportError:
                continue
            if all(answer == ("python" if off else "rust") for answer in answers):
                return process, base
    process.kill()
    raise Setup("oe-server did not take over its routes within a minute")


def owned(server: str) -> list[dict[str, Any]]:
    done = subprocess.run([server, "routes", "--json"], capture_output=True, check=True, text=True)
    return [route for route in json.loads(done.stdout) if route["enabled"]]


def case_files(modules: set[str]) -> dict[str, ModuleType]:
    found = {path.stem: importlib.import_module(f"cases.{path.stem}") for path in sorted(HERE.glob("cases/*.py"))}
    if missing := modules - set(found):
        raise Setup(f"no case file in rust/compare/cases for: {', '.join(sorted(missing))}")
    return {name: found[name] for name in sorted(modules)}


async def compare(args: argparse.Namespace) -> int:
    url = os.environ["DATABASE_URL"].replace("+asyncpg", "")
    if "compare" not in url.rsplit("/", 1)[-1]:
        raise Setup("the database is emptied by this script, so its name must contain 'compare'")
    routes = owned(args.server)
    if not routes:
        raise Setup("oe-server owns no enabled route, so there is nothing to compare")
    files = case_files({route["module"] for route in routes})
    db = await asyncpg.connect(url)
    world = World(db, args.scale)
    for table in (table for file in files.values() for table in file.TABLES):
        await db.execute(f"DELETE FROM {table}")
    await seed_people(world, list(files))

    process, base = await start(args.server, args.python)
    used = {"oe-server after start": memory(process.pid), "python after start": memory(args.python_pid)}
    try:
        async with (
            httpx.AsyncClient(base_url=args.python, timeout=60) as python,
            httpx.AsyncClient(base_url=base, timeout=60) as rust,
        ):
            run = Run(world, python, rust)
            admin = {"Authorization": f"Bearer {token_for(Case('refresh', '/', who='admin'), world)}"}

            async def refresh() -> None:
                for file in files.values():
                    for method, path in getattr(file, "REFRESH", []):
                        answer = await python.request(method, path, headers=admin)
                        if answer.status_code >= 400 and answer.status_code != 404:
                            raise Setup(f"{method} {path}: {answer.status_code}")

            await refresh()
            for name, file in files.items():
                for case in file.EMPTY:
                    await run.case(name, case)
            for file in files.values():
                await file.seed(world)
            await refresh()
            for name, file in files.items():
                paths = {case.path.split("?")[0] for case in file.CASES}
                for route in (route for route in routes if route["module"] == name):
                    mine = matching(route, paths)
                    if not mine:
                        raise Setup(f"no case for {route['path']}")
                    for case in standard_cases(mine[0]):
                        await run.case(name, case)
                for case in file.CASES:
                    await run.case(name, case)
            extra = await socket_check(args.python, base, world) + not_compared(run, routes)
            times = {
                route["path"]: await timing(run, route["path"], args.rounds)
                for route in routes
                if "{" not in route["path"] and not extra
            }
            used |= {"oe-server at the end": memory(process.pid), "python at the end": memory(args.python_pid)}
    finally:
        process.kill()

    process, _ = await start(args.server, args.python, off=",".join(files))
    process.kill()
    await db.close()

    for text in extra:
        print(f"FAILED  {text}")
    total = run.passed + run.failed
    print(f"\n{total} cases compared: {run.passed} as expected, {run.failed} different")
    print(f"{len(run.intended)} of them with an intended difference, {len(extra)} other failures")
    for text in run.intended:
        print(f"  {text}")
    for path in sorted(run.by_rust):
        print(f"answered by Rust: {path}  {run.by_rust[path]} compared answers, {run.reads[path]} of them 200")
    print("all modules switched back to Python by OE_RUST_OFF: ok")
    size = round(Path(args.server).stat().st_size / 1e6, 1)
    conditions = (
        f"{platform.system()}, {os.cpu_count()} cores, {args.scale} cost rows, {args.rounds} requests per side, "
        "one at a time, Python first, client and database on the same machine"
    )
    print(f"binary {size} MB\nmemory {json.dumps(used)}\ntiming: {conditions}\n")
    if args.report:
        report = {
            "cases": total,
            "different": run.different + extra,
            "intended": run.intended,
            "answered_by_rust": dict(run.by_rust),
            "timing_ms": times,
            "timing_conditions": conditions,
            "memory": used,
            "binary_mb": size,
        }
        Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"{'milliseconds':44} {'python':>8} {'p95':>8} {'rust':>8} {'p95':>8}   per second, 16 at once")
    for path, row in times.items():
        print(
            f"{path:44} {row['python_ms']:8} {row['python_p95_ms']:8} {row['rust_ms']:8} {row['rust_p95_ms']:8}"
            f"   python {row['python_per_s_16']:.0f}, rust {row['rust_per_s_16']:.0f}"
        )
    return 1 if run.failed or extra else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--python", default="http://127.0.0.1:8000", help="address of the running Python server")
    parser.add_argument("--server", required=True, help="path of the oe-server binary")
    parser.add_argument("--scale", type=int, default=1000, help="rows to seed where volume matters")
    parser.add_argument("--rounds", type=int, default=200, help="requests per side and route for the timing")
    parser.add_argument("--report", help="write the result as JSON to this file")
    parser.add_argument("--python-pid", type=int, help="process id of the Python server, to report its memory")
    args = parser.parse_args()
    args.server = str(Path(args.server).resolve())
    try:
        return asyncio.run(compare(args))
    except (Setup, KeyError) as exc:
        print(f"cannot compare: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
