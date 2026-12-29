"""Send the same requests to the Python server and to oe-server and report every difference.

Both read one PostgreSQL database, which this script empties and seeds, so its name has to
contain "compare". Python must be running already; oe-server is started here.

    python rust/compare/compare.py --python http://127.0.0.1:8000 --server rust/target/debug/oe-server

It fails when a route that oe-server owns is forwarded instead of answered, or is never compared.
Routes that are switched off by default are compared too. Their differences are listed on their own
and do not fail the run, since Python answers those routes.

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
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import replace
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

from kit import (  # noqa: E402
    PEOPLE,
    SUCCESS,
    Case,
    World,
    for_route,
    project_cases,
    project_path,
    role_cases,
    standard_cases,
)
from writes import Watch, left, not_delivered  # noqa: E402

from app.core.jwt_keys import key_id_for_secret  # noqa: E402
from app.core.permission_export import export_path  # noqa: E402

MARK = "x-oe-served-by"
#: Headers with a new value in every answer: compared by shape, not by value.
SHAPES = {
    "date": re.compile(r"[A-Z][a-z]{2}, \d\d [A-Z][a-z]{2} \d{4} \d\d:\d\d:\d\d GMT"),
    "x-response-time": re.compile(r"\d+\.\d{3}s"),
}
GENERATED_ID = re.compile(r"\b[0-9a-f]{16}\b")
DEFAULT_HEADERS = {"Accept": "application/json", "Accept-Encoding": "identity", "User-Agent": "compare"}

# In MB, for a server that shares a machine of 3 GB with Python and PostgreSQL.
MEMORY_LIMIT = {"now_mb": 64, "highest_mb": 256}
#: A short read of the database, timed while the large ones run.
SHORT = "/api/v1/notifications/unread-count/"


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


def makes_an_id(case: Case) -> bool:
    """Whether each server makes up a request id, because the one sent is not valid."""
    return not re.fullmatch(r"[\w-]{1,64}", case.headers.get("X-Request-ID", "compare"))


def differences(case: Case, python: httpx.Response, rust: httpx.Response) -> list[tuple[str, str]]:
    """What differs, as pairs of a field and a text."""
    found = []
    if python.status_code != rust.status_code:
        found.append(("status", f"status: python {python.status_code}, rust {rust.status_code}"))
    generated = makes_an_id(case)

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
            found.append((name, f"header {name}: python {theirs[:120]!r}, rust {ours[:120]!r}"))
    bodies = [response.content for response in (python, rust)]
    if generated:
        bodies = [GENERATED_ID.sub("(id)", body.decode()).encode() for body in bodies]
    if bodies[0] != bodies[1]:
        found.append(("body", f"body: python {bodies[0][:200]!r}, rust {bodies[1][:200]!r}"))
    return found


def expectations(case: Case, response: httpx.Response) -> list[str]:
    found = []
    if case.expect == SUCCESS:
        if not response.is_success:
            found.append(f"expected a success, got {response.status_code}")
    elif case.expect and response.status_code != case.expect:
        found.append(f"expected status {case.expect}, got {response.status_code}")
    if (by := response.headers.get(MARK)) != case.by:
        found.append(f"expected an answer by {case.by}, got it from {by}")
    if case.check and not (response.status_code == 200 and case.check(response.json())):
        found.append(f"the body is not what the case expects: {response.text[:200]}")
    return found


class Run:
    def __init__(
        self, world: World, python: httpx.AsyncClient, rust: httpx.AsyncClient, routes: list[dict[str, Any]]
    ) -> None:
        self.world, self.python, self.rust = world, python, rust
        self.watch = Watch(world.db)
        self.off = [route for route in routes if route["state"] == "off"]
        #: Failed cases of routes that are off by default.
        self.off_different: list[str] = []
        self.passed = self.failed = 0
        self.pid: int | None = None
        #: The rows of the projects after the seed of each module.
        self.projects: dict[str, list[asyncpg.Record]] = {}
        self.intended: list[str] = []
        self.different: list[str] = []
        #: Per path: how many compared answers came from Rust, and how many of those were a success.
        self.by_rust: Counter[str] = Counter()
        self.answered: Counter[tuple[str, str]] = Counter()

    async def case(self, group: str, case: Case) -> None:
        if case.intended and not case.check:
            raise Setup(f"{group} / {case.name}: an intended difference needs a check of the answer")
        if case.before:
            await case.before(self.world)
        headers = request_headers(case, self.world)
        path = self.world.path(case.path)
        if writes(case):
            python, rust, changed, wrong = await self.write(case, path, headers)
        else:
            python = await self.python.request(case.method, path, headers=headers)
            rust = await self.rust.request(case.method, path, headers=headers)
            changed, wrong = [], []
        if MARK in python.headers:
            raise Setup("--python is the address of an oe-server, not of Python")
        if rust.headers.get(MARK) == "rust":
            path = case.path.split("?")[0]
            self.by_rust[path] += 1
            self.answered[case.method, path] += rust.is_success
        found = differences(case, python, rust) + changed
        wrong += expectations(case, rust)
        if case.intended and found:
            named = [text for name, text in found if name in case.intended.fields]
            found = [(name, text) for name, text in found if name not in case.intended.fields]
            self.intended.append(f"{case.intended.name}: {case.intended.reason}\n      " + "\n      ".join(named))
            if not named:
                wrong.append(f"the intended difference {case.intended.name} is gone")
        elif case.intended:
            wrong.append(f"the intended difference {case.intended.name} is gone")
        if found or wrong:
            lines = [text for _, text in found] + wrong
            text = f"{case.path}  [{case.name}]" + "".join(f"\n      {line}" for line in lines)
            if any(matching(route, [(case.method, case.path)]) for route in self.off):
                self.off_different.append(text)
                print(f"DIFFERENT, route is off  {text}")
            else:
                self.failed += 1
                self.different.append(text)
                print(f"DIFFERENT  {text}")
        else:
            self.passed += 1

    async def write(
        self, case: Case, path: str, headers: dict[str, str]
    ) -> tuple[httpx.Response, httpx.Response, list[tuple[str, str]], list[str]]:
        """The same write on the same data. The changes of each side are undone."""
        answers, told, wrong = [], [], []
        for name, client in (("python", self.python), ("rust", self.rust)):
            await self.watch.start()
            since = datetime.now(UTC)
            answer = await client.request(case.method, path, headers=headers)
            changes = await self.watch.finish()
            answers.append(answer)
            rows = self.watch.told(changes, since)
            if makes_an_id(case):
                rows = Counter(GENERATED_ID.sub("(id)", row) for row in rows.elements())
            told.append(rows)
            by_rust = answer.headers.get(MARK) == "rust"
            wrong += [f"{name}: {text}" for text in not_delivered(changes, by_rust and answer.is_success)]
            if case.leaves is not None and left(changes) != case.leaves:
                wrong.append(f"{name} left {left(changes)}, expected {case.leaves}")
        only = [("changes", f"only python: {text[:600]}") for text in (told[0] - told[1]).elements()]
        only += [("changes", f"only rust:   {text[:600]}") for text in (told[1] - told[0]).elements()]
        return answers[0], answers[1], only, wrong


def writes(case: Case) -> bool:
    return case.method not in ("GET", "HEAD", "OPTIONS")


def matching(route: dict[str, Any], requests: Iterable[tuple[str, str]]) -> list[str]:
    """The paths among these requests that belong to the route."""
    pattern = re.sub(r"\\{\w+\\}", "[^/]+", re.escape(route["path"]))
    methods = {route["method"], "HEAD", "OPTIONS"}
    paths = [path.split("?")[0] for method, path in requests if method in methods]
    return [path for path in paths if re.fullmatch(pattern, path)]


def not_compared(run: Run, routes: list[dict[str, Any]]) -> list[str]:
    """Routes without a success answered by Rust: equal answers would prove nothing for them."""
    if not routes or not run.by_rust:
        return ["Rust answered nothing, so nothing was compared"]
    return [
        f"{route['method']} {route['path']}: no compared success came from Rust"
        for route in routes
        if not matching(route, [request for request, count in run.answered.items() if count])
    ]


def memory(pid: int | None) -> dict[str, float]:
    """Resident memory in MB, now and at its highest. Linux only."""
    status = Path(f"/proc/{pid}/status")
    if pid is None or not status.is_file():
        return {}
    kb = dict(re.findall(r"^(VmRSS|VmHWM):\s+(\d+) kB", status.read_text(), re.MULTILINE))
    return {"now_mb": round(int(kb["VmRSS"]) / 1024, 1), "highest_mb": round(int(kb["VmHWM"]) / 1024, 1)}


async def timing(
    run: Run, path: str, rounds: int, reset: list[tuple[str, str]], admin: dict[str, str]
) -> dict[str, float]:
    """Median and more, per side. `reset` empties the caches behind the route before each cold read."""
    headers = request_headers(Case("timing", path), run.world)
    row: dict[str, float] = {}
    for name, client in (("python", run.python), ("rust", run.rust)):

        async def get(client: httpx.AsyncClient = client, by: str | None = "rust" if name == "rust" else None) -> float:
            start = time.perf_counter()
            answer = await client.get(run.world.path(path), headers=headers)
            if answer.status_code != 200 or answer.headers.get(MARK) != by:
                raise Setup(f"timing {path}: {answer.status_code}, answered by {answer.headers.get(MARK)}")
            return (time.perf_counter() - start) * 1000

        for _ in range(10):
            await get()
        taken = sorted([await get() for _ in range(rounds)])
        row[f"{name}_ms"] = round(statistics.median(taken), 2)
        row[f"{name}_p95_ms"] = round(taken[int(len(taken) * 0.95)], 2)
        start = time.perf_counter()
        together = []
        for _ in range(max(1, rounds // 16)):
            together += await asyncio.gather(*(get() for _ in range(16)))
        row[f"{name}_per_s_16"] = round(16 * max(1, rounds // 16) / (time.perf_counter() - start))
        if name == "rust":
            row["rust_highest_mb"] = memory(run.pid).get("highest_mb", 0)
        row[f"{name}_16_ms"] = round(statistics.median(together), 2)
        row[f"{name}_16_max_ms"] = round(max(together), 2)
        if reset:
            cold = []
            for _ in range(20):
                for method, clear in reset:
                    if (cleared := await client.request(method, clear, headers=admin)).status_code not in (200, 404):
                        raise Setup(f"{method} {clear}: {cleared.status_code}")
                cold.append(await get())
            row[f"{name}_cold_ms"] = round(statistics.median(cold), 2)
    return row


async def beside(run: Run, path: str) -> dict[str, float]:
    """How long the short read takes alone, and while 16 reads of `path` are asked at once."""
    row: dict[str, float] = {}
    large, short = (request_headers(Case("timing", part), run.world) for part in (path, SHORT))
    for name, client in (("python", run.python), ("rust", run.rust)):

        async def get(client: httpx.AsyncClient = client) -> float:
            start = time.perf_counter()
            answer = await client.get(SHORT, headers=short)
            if answer.status_code != 200:
                raise Setup(f"timing {SHORT}: {answer.status_code}")
            return (time.perf_counter() - start) * 1000

        row[f"{name}_alone_ms"] = round(statistics.median([await get() for _ in range(20)]), 2)
        others = asyncio.gather(*(client.get(run.world.path(path), headers=large) for _ in range(16)))
        taken = []
        while not others.done():
            await asyncio.sleep(0.01)
            taken.append(await get())
        if any(answer.status_code != 200 for answer in await others):
            raise Setup(f"timing {path}: a read failed beside {SHORT}")
        row[f"{name}_ms"] = round(statistics.median(taken), 2)
        row[f"{name}_max_ms"] = round(max(taken), 2)
        row[f"{name}_reads"] = len(taken)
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


async def seed_projects(world: World) -> None:
    """The projects of kit.PROJECTS, their team and their companies."""
    people = world.people

    async def company(**values: Any) -> str:
        code = uuid.uuid4().hex[:12]
        return await world.add(
            "oe_legal_entities_entity", code=code, name=code, country_code="DE", functional_currency="EUR", **values
        )

    default = await world.db.fetchval("SELECT id FROM oe_legal_entities_entity WHERE is_default LIMIT 1")
    default = default or await company(is_default=True)
    other = await company()
    for entity, who in ((other, "lead"), (default, "clerk")):
        await world.add("oe_legal_entities_member", legal_entity_id=entity, user_id=people[who])
    json_columns = await world.db.fetch(
        "SELECT column_name, data_type, udt_name FROM information_schema.columns "
        "WHERE table_name = 'oe_projects_project' AND is_nullable = 'NO' AND column_default IS NULL"
    )
    fill: dict[str, Any] = {}
    for row in json_columns:
        name, kind = row["column_name"], row["data_type"]
        if name in ("id", "created_at", "updated_at"):
            continue
        fill[name] = {"json": "{}", "jsonb": "{}", "boolean": False, "integer": 0}.get(kind, "")
    for name, owner, more in (
        ("shared", "ben", {}),
        ("own", "lead", {}),
        ("mine", "ann", {}),
        ("foreign", "ben", {}),
        ("company", "ben", {"legal_entity_id": other}),
        ("archived", "lead", {"status": "archived"}),
    ):
        values = {**fill, "name": name, "status": "active", "owner_id": people[owner], "legal_entity_id": None, **more}
        await world.add("oe_projects_project", id=world.projects[name], **values)
    team = await world.add("oe_teams_team", project_id=world.projects["shared"], name="compare", metadata="{}")
    for who, user in people.items():
        if who not in ("lead", "clerk", "stranger"):
            await world.add("oe_teams_membership", team_id=team, user_id=user, role="member")


async def project_rows(world: World) -> list[asyncpg.Record]:
    return await world.db.fetch("SELECT * FROM oe_projects_project WHERE id = ANY($1)", list(world.projects.values()))


async def put_back(world: World, rows: list[asyncpg.Record]) -> None:
    """Every module shares these projects, but finds them as its own seed has left them."""
    for row in rows:
        columns = ", ".join(f'"{name}" = ${i}' for i, name in enumerate(row.keys(), 1))
        await world.db.execute(f"UPDATE oe_projects_project SET {columns} WHERE id = ${len(row) + 1}", *row, row["id"])


async def matrix_check(run: Run, routes: list[dict[str, Any]], admin: dict[str, str]) -> None:
    """Edit the permission matrix through Python and see Rust follow, or step back when in doubt."""

    async def edit(permission: str, role: str) -> str:
        answer = await run.python.patch(
            f"/api/v1/admin/permissions/{permission}", json={"min_role": role}, headers=admin
        )
        if answer.status_code != 200 or answer.json().get("warning"):
            raise Setup(f"matrix edit of {permission}: {answer.status_code} {answer.text[:200]}")
        # Rust forwards until its next look at Python, which is every two seconds.
        await asyncio.sleep(5)
        return answer.json()["previous_min_role"]

    for permission in sorted({route["permission"] for route in routes if route["permission"]}):
        route = next(route for route in routes if route["permission"] == permission)
        path = base_path(route, matching(route, run.answered))
        await put_back(run.world, run.projects[route["module"]])
        before = await edit(permission, "manager")
        try:
            for case in for_route(route, role_cases(path, permission)):
                await run.case("matrix", replace(case, name=f"{case.name}, minimum raised to manager"))
            export_path().unlink()
            hidden = Case("no permission export", path, who="viewer", expect=403, by="python")
            await run.case("matrix", *for_route(route, [hidden]))
        finally:
            await edit(permission, before)
        await run.case("matrix", *for_route(route, [Case("matrix restored", path, who="manager", expect=200)]))


def base_path(route: dict[str, Any], paths: list[str]) -> str:
    """The path the standard cases use."""
    if route["base"]:
        return route["base"]
    if route["project"]:
        return project_path(route)
    if "{" not in route["path"]:
        return route["path"] + route["query"]
    if not paths:
        raise Setup(f"no case for {route['path']}")
    return paths[0] + route["query"]


def needed_query(route: dict[str, Any], cases: list[Case]) -> str:
    """The query of the first good case, for a route that has no good case without one."""
    good = [case.path for case in cases if case.expect == 200 and matching(route, [(case.method, case.path)])]
    return "" if not good or any(not path.partition("?")[2] for path in good) else "?" + good[0].split("?", 1)[1]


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


async def start(server: str, python: str, on: str, off: str = "") -> tuple[subprocess.Popen[bytes], str]:
    """Start oe-server and wait until it answers for itself, or until it forwards when switched off."""
    port = free_port()
    env = {**os.environ, "OE_RUST_LISTEN": f"127.0.0.1:{port}", "OE_RUST_UPSTREAM": python, "OE_RUST_MARK": "1"}
    process = subprocess.Popen([server], env={**env, "OE_RUST_ON": on, "OE_RUST_OFF": off})
    base = f"http://127.0.0.1:{port}"
    unknown = "00000000-0000-0000-0000-000000000000"
    routes = every_route(server)
    requests = [(route["method"], re.sub(r"\{\w+\}", unknown, route["path"])) for route in routes]
    # This asks without a token, so a route that also answers without sign-in stays with Python.
    expected = ["python" if off or route["anonymous"] else "rust" for route in routes]
    async with httpx.AsyncClient(base_url=base, timeout=60) as client:
        for _ in range(60):
            await asyncio.sleep(1)
            if process.poll() is not None:
                raise Setup("oe-server stopped")
            try:
                answers = [(await client.request(*request)).headers.get(MARK) for request in requests]
            except httpx.TransportError:
                continue
            if answers == expected:
                return process, base
    process.kill()
    raise Setup("oe-server did not take over its routes within a minute")


def every_route(server: str) -> list[dict[str, Any]]:
    done = subprocess.run([server, "routes", "--json"], capture_output=True, check=True, text=True)
    return json.loads(done.stdout)


def case_files(modules: set[str]) -> dict[str, ModuleType]:
    found = {path.stem: importlib.import_module(f"cases.{path.stem}") for path in sorted(HERE.glob("cases/*.py"))}
    if missing := modules - set(found):
        raise Setup(f"no case file in rust/compare/cases for: {', '.join(sorted(missing))}")
    return {name: found[name] for name in sorted(modules)}


async def compare(args: argparse.Namespace) -> int:
    url = os.environ["DATABASE_URL"].replace("+asyncpg", "")
    if "compare" not in url.rsplit("/", 1)[-1]:
        raise Setup("the database is emptied by this script, so its name must contain 'compare'")
    routes = every_route(args.server)
    if not routes:
        raise Setup("oe-server owns no route, so there is nothing to compare")
    on = ",".join(f"{route['module']}.{route['name']}" for route in routes if route["state"] == "off")
    files = case_files({route["module"] for route in routes})
    for route in routes:
        file = files[route["module"]]
        route["base"] = getattr(file, "BASE", {}).get(route["path"])
        # What a route cannot do without, beside the project.
        route["query"] = getattr(file, "QUERY", {}).get(route["path"], "")
        if not (route["query"] or route["base"] or route["project"]):
            route["query"] = needed_query(route, file.CASES)
    db = await asyncpg.connect(url)
    world = World(db, args.scale)
    for table in (table for file in files.values() for table in file.TABLES):
        await db.execute(f"DELETE FROM {table}")
    # An alias path is switched off under another name than the module that serves it.
    await seed_people(world, sorted({*files, *(route["segment"] for route in routes if route["segment"])}))
    await seed_projects(world)

    if args.memory_only:
        from memory import measure

        for file in files.values():
            await file.seed(world)
        headers = request_headers(Case("memory", "/", claims={"exp": int(time.time()) + 4 * 3600}), world)
        small = [
            world.path(
                base_path(
                    route,
                    [
                        case.path
                        for case in files[route["module"]].CASES
                        if case.method == "GET" and matching(route, [("GET", case.path)])
                    ],
                )
            )
            for route in routes
            if route["method"] == "GET"
        ]
        large = [world.path(path) for file in files.values() for path in getattr(file, "LARGE", [])]
        await measure(start, args, on, small, large, headers)
        return 0

    process, base = await start(args.server, args.python, on)
    used = {"oe-server after start": memory(process.pid), "python after start": memory(args.python_pid)}
    try:
        async with (
            httpx.AsyncClient(base_url=args.python, timeout=60) as python,
            httpx.AsyncClient(base_url=base, timeout=60) as rust,
        ):
            run = Run(world, python, rust, routes)
            run.pid = process.pid
            # The comparison takes longer than a token lasts.
            refresher = Case("refresh", "/", who="admin", claims={"exp": int(time.time()) + 4 * 3600})
            admin = {"Authorization": f"Bearer {token_for(refresher, world)}"}

            async def refresh() -> None:
                for file in files.values():
                    for method, path in getattr(file, "REFRESH", []):
                        # Through Rust, which has to notice it as well.
                        answer = await rust.request(method, path, headers=admin)
                        if answer.status_code >= 400 and answer.status_code != 404:
                            raise Setup(f"{method} {path}: {answer.status_code}")

            await refresh()
            if any(route["method"] != "GET" for route in routes):
                await run.watch.install(world.people["admin"])
                # Longer than the shortest interval of the background work in Python.
                await run.watch.look_around(65)
                print(f"tables that change on their own and are not compared: {sorted(run.watch.restless)}")
                print(f"events Python publishes on its own: {sorted(run.watch.background)}")
                if lost := run.watch.restless & {table for file in files.values() for table in file.TABLES}:
                    raise Setup(f"these tables change on their own: {sorted(lost)}")
            for name, file in files.items():
                for case in file.EMPTY:
                    await run.case(name, case)
            bare = await project_rows(world)
            for name, file in files.items():
                await put_back(world, bare)
                await file.seed(world)
                run.projects[name] = await project_rows(world)
            await refresh()
            for name, file in files.items():
                await put_back(world, run.projects[name])
                paths = list(dict.fromkeys((case.method, case.path) for case in file.CASES))
                for route in (route for route in routes if route["module"] == name):
                    mine = matching(route, paths)
                    if not mine:
                        raise Setup(f"no case for {route['path']}")
                    path = base_path(route, mine)
                    cases = standard_cases(path, route["anonymous"]) + role_cases(path, route["permission"])
                    for case in for_route(route, cases + (project_cases(route) if route["project"] else [])):
                        await run.case(name, case)
                for case in file.CASES:
                    await run.case(name, case)
            await matrix_check(run, routes, admin)
            if run.watch.tables:
                await run.watch.remove()
            extra = await socket_check(args.python, base, world) + not_compared(run, routes)
            times = {}
            short = {}
            for route in (route for route in routes if not extra and route["method"] == "GET"):
                await put_back(world, run.projects[route["module"]])
                path = base_path(route, matching(route, run.answered))
                reset = getattr(files[route["module"]], "REFRESH", [])
                times[route["path"]] = await timing(run, path, args.rounds, reset, admin)
            for name, file in files.items():
                await put_back(world, run.projects[name])
                for path in getattr(file, "LARGE", []) if not extra else []:
                    times[path] = await timing(run, path, 20, [], admin)
                    short[path] = await beside(run, path)
            for route in routes:
                row = times.get(route["path"]) if route["method"] == "GET" else None
                for kind in ("ms", "cold_ms"):
                    mine, theirs = (row.get(f"{name}_{kind}", 0) for name in ("rust", "python")) if row else (0, 0)
                    if route["state"] == "on" and mine > theirs:
                        extra.append(f"{route['path']} is on and slower than Python: {kind} {mine}, {theirs}")
            # The server gives memory back within two turns of five seconds.
            await asyncio.sleep(12)
            used |= {"oe-server at the end": memory(process.pid), "python at the end": memory(args.python_pid)}
            for kind, limit in MEMORY_LIMIT.items():
                if (mb := used["oe-server at the end"].get(kind, 0)) > limit:
                    extra.append(f"oe-server holds too much memory: {kind} {mb}, the limit is {limit}")
    finally:
        process.kill()

    process, _ = await start(args.server, args.python, on, off=",".join(files))
    process.kill()
    await db.close()

    for text in extra:
        print(f"FAILED  {text}")
    total = run.passed + run.failed + len(run.off_different)
    print(f"\n{total} cases compared: {run.passed} as expected, {run.failed} different")
    print(f"{len(run.intended)} of them with an intended difference, {len(extra)} other failures")
    for text in run.intended:
        print(f"  {text}")
    print(f"{len(run.off)} routes are off by default, {len(run.off_different)} differences there")
    for route in routes:
        if route["no_project_because"]:
            print(f"no project check: {route['path']}: {route['no_project_because']}")
    good: Counter[str] = Counter()
    for (_, path), count in run.answered.items():
        good[path] += count
    for path in sorted(run.by_rust):
        print(f"answered by Rust: {path}  {run.by_rust[path]} compared answers, {good[path]} of them a success")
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
            "off_by_default": [route["path"] for route in run.off],
            "off_different": run.off_different,
            "answered_by_rust": dict(run.by_rust),
            "timing_ms": times,
            "timing_beside_ms": short,
            "timing_conditions": conditions,
            "memory": used,
            "binary_mb": size,
        }
        Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"{'milliseconds':44} {'python':>8} {'p95':>8} {'rust':>8} {'p95':>8}   per second, 16 at once")
    for path, row in times.items():
        print(
            f"{path:44} {row['python_ms']:8} {row['python_p95_ms']:8} {row['rust_ms']:8} {row['rust_p95_ms']:8}"
            f"   python {row['python_per_s_16']:.0f}, rust {row['rust_per_s_16']:.0f}, {row['rust_highest_mb']} MB"
        )
        print(
            f"{'  16 at once: median, slowest':44} {row['python_16_ms']:8} {row['python_16_max_ms']:8}"
            f" {row['rust_16_ms']:8} {row['rust_16_max_ms']:8}"
        )
        if "rust_cold_ms" in row:
            print(f"{'  with empty caches':44} {row['python_cold_ms']:8} {'':8} {row['rust_cold_ms']:8}")
    for path, row in short.items():
        told = ", ".join(
            f"{name} {row[f'{name}_alone_ms']} alone, {row[f'{name}_ms']} median and {row[f'{name}_max_ms']} slowest"
            f" of {row[f'{name}_reads']}"
            for name in ("python", "rust")
        )
        print(f"{SHORT} beside 16 reads of {path}: {told}")
    return 1 if run.failed or extra else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--python", default="http://127.0.0.1:8000", help="address of the running Python server")
    parser.add_argument("--server", required=True, help="path of the oe-server binary")
    parser.add_argument("--scale", type=int, default=1000, help="rows to seed where volume matters")
    parser.add_argument("--rounds", type=int, default=48, help="requests per side and route for the timing")
    parser.add_argument("--report", help="write the result as JSON to this file")
    parser.add_argument("--python-pid", type=int, help="process id of the Python server, to report its memory")
    parser.add_argument("--memory-only", action="store_true", help="only measure the memory of oe-server")
    args = parser.parse_args()
    args.server = str(Path(args.server).resolve())
    try:
        return asyncio.run(compare(args))
    except (Setup, KeyError) as exc:
        print(f"cannot compare: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
