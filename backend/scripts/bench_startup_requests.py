# DDC-CWICR-OE: DataDrivenConstruction · OpenConstructionERP
# Copyright (c) 2026 Artem Boiko / DataDrivenConstruction
"""Time the requests the frontend sends when the application opens.

Talks to a running server over plain HTTP, so any implementation of the same API can
be measured by changing ``--base-url``. Two phases: every request at once, as the
browser sends them, and one at a time, which leaves out the queueing.

    python scripts/bench_startup_requests.py --base-url http://127.0.0.1:8000 \
        --email admin@example.com --password-env BENCH_PASSWORD --rounds 30

SQL statements are counted only with ``--pg-dsn`` (a superuser on a private test
database) and ``--pg-log`` (its server log): ``log_statement`` is switched on for a
separate untimed pass and reset afterwards.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import gzip
import json
import os
import re
import ssl
import statistics
import time
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlsplit

ROUTES = (
    "/api/v1/market/",
    "/api/v1/partner-pack/current",
    "/api/v1/partner-pack/installed",
    "/api/v1/processes/",
    "/api/v1/notifications/unread-count/",
    "/api/v1/users/me/",
    "/api/v1/users/me/onboarding/",
    "/api/v1/users/me/sidebar-preferences/",
    "/api/v1/users/me/info-blocks/",
    "/api/v1/users/me/view-mode/",
    "/api/v1/users/me/preferences/",
    "/api/v1/modules/",
    "/api/v1/solution-packages/",
    "/api/v1/menu-studio/company/",
    "/api/v1/menu-studio/pack/",
    "/api/v1/module-packages/ui-entries",
    "/api/system/status",
    "/api/system/version-check",
)
BADGES = "/api/v1/sidebar/badges/?project_id={project}"
_STATEMENT = re.compile(r"(?:statement|execute [^:]*): *(.*)", re.IGNORECASE)
_NOT_A_QUERY = ("BEGIN", "COMMIT", "ROLLBACK", "SET ", "RESET", "SHOW", "DISCARD", "ALTER SYSTEM")


class Reply(NamedTuple):
    status: int
    headers: list[tuple[str, str]]
    body: bytes
    ms: float


class Connection:
    """One keep-alive HTTP/1.1 connection; kept small so client time stays out of the numbers."""

    def __init__(self, base_url: str) -> None:
        url = urlsplit(base_url)
        self.host = url.hostname or "127.0.0.1"
        self.tls = url.scheme == "https"
        self.port = url.port or (443 if self.tls else 80)
        self._streams: tuple[asyncio.StreamReader, asyncio.StreamWriter] | None = None

    async def request(self, method: str, path: str, headers: dict[str, str], body: bytes = b"") -> Reply:
        if self._streams is None:
            context = ssl.create_default_context() if self.tls else None
            self._streams = await asyncio.open_connection(self.host, self.port, ssl=context, limit=1 << 20)
        reader, writer = self._streams
        lines = [f"{method} {path} HTTP/1.1", f"Host: {self.host}:{self.port}", f"Content-Length: {len(body)}"]
        lines += [f"{k}: {v}" for k, v in headers.items()]
        started = time.perf_counter()
        writer.write("\r\n".join(lines).encode("latin-1") + b"\r\n\r\n" + body)
        await writer.drain()
        head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
        received = [(k.strip().lower(), v.strip()) for k, _, v in (line.partition(":") for line in head[1:] if line)]
        lookup = dict(received)
        if "chunked" in lookup.get("transfer-encoding", ""):
            data = b""
            while size := int((await reader.readline()).split(b";")[0], 16):
                data += await reader.readexactly(size)
                await reader.readline()
            await reader.readline()
        else:
            data = await reader.readexactly(int(lookup.get("content-length", "0")))
        ms = (time.perf_counter() - started) * 1000
        if lookup.get("connection", "").lower() == "close":
            await self.close()
        return Reply(int(head[0].split()[1]), received, data, ms)

    async def close(self) -> None:
        if self._streams is not None:
            self._streams[1].close()
            with contextlib.suppress(OSError, ssl.SSLError):
                await self._streams[1].wait_closed()
            self._streams = None


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(share * (len(ordered) - 1)))]


def summary(values: list[float]) -> dict[str, float]:
    return {"median": round(statistics.median(values), 1), "p90": round(percentile(values, 0.9), 1)}


def cpu_seconds(pid: int) -> float:
    """CPU time of the server, the figure a busy machine distorts least."""
    if not pid:
        return 0.0
    import psutil

    spent = psutil.Process(pid).cpu_times()
    return spent.user + spent.system


async def sign_in(args: argparse.Namespace) -> str:
    if args.token_env:
        return os.environ[args.token_env]
    conn = Connection(args.base_url)
    credentials = {"email": args.email, "password": os.environ.get(args.password_env, "")}
    reply = await conn.request(
        "POST", "/api/v1/users/auth/login/", {"Content-Type": "application/json"}, json.dumps(credentials).encode()
    )
    await conn.close()
    if reply.status != 200:
        raise SystemExit(f"Sign-in failed: {reply.status} {reply.body[:200]!r}")
    return json.loads(reply.body)["access_token"]


async def first_project(conn: Connection, headers: dict[str, str]) -> str | None:
    reply = await conn.request("GET", "/api/v1/projects/?limit=1", {**headers, "Accept-Encoding": "identity"})
    if reply.status != 200:
        return None
    found = json.loads(reply.body)
    items = found if isinstance(found, list) else found.get("items", [])
    return items[0]["id"] if items else None


async def count_statements(
    args: argparse.Namespace, conn: Connection, routes: list[str], headers: dict[str, str]
) -> dict[str, int]:
    """Statements per route, read from the database log so it works for any server."""
    import asyncpg

    pg = await asyncpg.connect(args.pg_dsn)
    log = Path(args.pg_log)
    counts: dict[str, int] = {}
    try:
        await pg.execute("ALTER SYSTEM SET log_statement = 'all'")
        await pg.execute("SELECT pg_reload_conf()")
        await asyncio.sleep(1.5)
        for route in routes:
            seen = []
            for _ in range(3):
                offset = log.stat().st_size
                await conn.request("GET", route, headers)
                await asyncio.sleep(0.3)
                with log.open("rb") as handle:
                    handle.seek(offset)
                    text = handle.read().decode("utf-8", "replace")
                found = [m.group(1).strip().upper() for m in map(_STATEMENT.search, text.splitlines()) if m]
                seen.append(sum(not s.startswith(_NOT_A_QUERY) for s in found))
            counts[route] = int(statistics.median(seen))
    finally:
        await pg.execute("ALTER SYSTEM RESET log_statement")
        await pg.execute("SELECT pg_reload_conf()")
        await pg.close()
    return counts


def save_reply(folder: Path, route: str, reply: Reply) -> None:
    """Keep status, headers and the decoded body, one file per route, for a before/after diff."""
    body = gzip.decompress(reply.body) if dict(reply.headers).get("content-encoding") == "gzip" else reply.body
    name = re.sub(r"[^a-z0-9]+", "_", route.split("?")[0].lower()).strip("_")
    head = "\n".join([str(reply.status), *(f"{k}: {v}" for k, v in reply.headers)])
    (folder / f"{name}.txt").write_bytes(head.encode("latin-1") + b"\n\n" + body)


async def measure(args: argparse.Namespace) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {await sign_in(args)}",
        "Accept-Encoding": "gzip",
        "Accept-Language": "en",
        "Accept": "application/json",
    }
    probe = Connection(args.base_url)
    routes = list(ROUTES)
    project = args.project or await first_project(probe, headers)
    if project:
        routes.append(BADGES.format(project=project))
    if args.dump:
        args.dump.mkdir(parents=True, exist_ok=True)

    cold = {route: await probe.request("GET", route, headers) for route in routes}
    for _ in range(args.warmup):
        for route in routes:
            await probe.request("GET", route, headers)

    # HTTP/2 through the proxy puts no six-connection cap on the browser, so one connection each.
    pool = [Connection(args.base_url) for _ in range(min(args.connections or len(routes), len(routes)))]
    parallel: dict[str, list[float]] = {route: [] for route in routes}
    walls: list[float] = []
    failures = 0

    async def drain(conn: Connection, queue: list[str], began: float) -> None:
        nonlocal failures
        while queue:
            route = queue.pop(0)
            reply = await conn.request("GET", route, headers)
            parallel[route].append((time.perf_counter() - began) * 1000)
            failures += reply.status != 200

    cpu_before = cpu_seconds(args.server_pid)
    for _ in range(args.rounds):
        queue = list(routes)
        began = time.perf_counter()
        await asyncio.gather(*(drain(conn, queue, began) for conn in pool))
        walls.append((time.perf_counter() - began) * 1000)
        await asyncio.sleep(args.pause)
    cpu_ms = round((cpu_seconds(args.server_pid) - cpu_before) * 1000 / args.rounds, 1) if args.server_pid else None

    single: dict[str, list[float]] = {route: [] for route in routes}
    for _ in range(args.rounds):
        for route in routes:
            reply = await probe.request("GET", route, headers)
            single[route].append(reply.ms)
            failures += reply.status != 200
    if args.dump:
        for route in routes:
            save_reply(args.dump, route, await probe.request("GET", route, headers))

    sql: dict[str, int] = {}
    if args.pg_dsn and args.pg_log:
        sql = await count_statements(args, probe, routes, headers)
    for conn in [probe, *pool]:
        await conn.close()
    return {
        "label": args.label,
        "rounds": args.rounds,
        "connections": len(pool),
        "failures": failures,
        "wall": summary(walls),
        "server_cpu_ms": cpu_ms,
        "routes": {
            route: {
                "status": cold[route].status,
                "cold_ms": round(cold[route].ms, 1),
                "parallel": summary(parallel[route]),
                "single": summary(single[route]),
                "sql": sql.get(route),
            }
            for route in routes
        },
    }


def show(result: dict[str, Any]) -> None:
    print(
        f"{result['label']}: {result['rounds']} rounds, {result['connections']} connections, "
        f"{result['failures']} failed replies"
    )
    print(f"{'route':<42}{'st':>4}{'par med':>9}{'par p90':>9}{'one med':>9}{'one p90':>9}{'sql':>5}{'cold':>9}")
    for route, row in result["routes"].items():
        print(
            f"{route.split('?')[0]:<42}{row['status']:>4}{row['parallel']['median']:>9}{row['parallel']['p90']:>9}"
            f"{row['single']['median']:>9}{row['single']['p90']:>9}"
            f"{'-' if row['sql'] is None else row['sql']:>5}{row['cold_ms']:>9}"
        )
    print(f"All requests done: median {result['wall']['median']} ms, p90 {result['wall']['p90']} ms")
    if result["server_cpu_ms"] is not None:
        print(f"Server CPU per round: {result['server_cpu_ms']} ms")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--email", default="")
    parser.add_argument("--password-env", default="BENCH_PASSWORD", help="environment variable with the password")
    parser.add_argument("--token-env", default="", help="environment variable with a ready access token")
    parser.add_argument("--rounds", type=int, default=30)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--connections", type=int, default=0, help="0 = one per request")
    parser.add_argument("--pause", type=float, default=0.1, help="seconds between parallel rounds")
    parser.add_argument("--project", default="", help="project id for the sidebar badges; default: the first one")
    parser.add_argument("--server-pid", type=int, default=0, help="also report CPU time of this local process")
    parser.add_argument("--pg-dsn", default="", help="superuser DSN of a private test database")
    parser.add_argument("--pg-log", default="", help="log file of that database server")
    parser.add_argument("--dump", type=Path, help="folder for one reply per route")
    parser.add_argument("--json", type=Path, help="append the result as one JSON line")
    parser.add_argument("--label", default="run")
    args = parser.parse_args()
    result = asyncio.run(measure(args))
    show(result)
    if args.json:
        with args.json.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
