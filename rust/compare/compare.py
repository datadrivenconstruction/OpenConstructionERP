"""Send the same requests to the Python server and to oe-server and report every difference.

Both read one PostgreSQL database, which this script empties and seeds, so its name has to
contain "compare". Python must be running already; oe-server is started here.

    python rust/compare/compare.py --python http://127.0.0.1:8000 --server rust/target/debug/oe-server

It fails when a route that oe-server owns is forwarded instead of answered, or is never compared.
Routes that are switched off by default are compared too. Their differences are listed on their own
and do not fail the run, since Python answers those routes.

A quick run names its modules (`--only`) and does not prove enough to join a branch. A full run can
be shared out: `--part 1/3` compares a third of the modules, `--no-cases` only times, and
complete.py checks that nothing was left out. Together they time the routes of a part only.

DATABASE_URL and JWT_SECRET (and JWT_PREVIOUS_SECRETS, at least one) must be those of the
running Python server. Exit code 1 means an unexplained difference.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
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
import traceback
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable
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
    ADMINS,
    ESSENTIAL,
    NO_BODY,
    PEOPLE,
    SUCCESS,
    Case,
    Reader,
    World,
    allowed,
    for_readers,
    for_route,
    project_cases,
    project_path,
    role_cases,
    standard_cases,
    write_cases,
)
from shared import Shared  # noqa: E402
from standin import StandIns  # noqa: E402
from writes import QUIET, SOON, TOOLS, WEBHOOK, Watch, as_counted, as_named, left, not_delivered  # noqa: E402

from app.core.jwt_keys import key_id_for_secret  # noqa: E402
from app.core.permission_export import export_path  # noqa: E402
from app.core.registry_export import write as write_registries  # noqa: E402

MARK = "x-oe-served-by"
REASON = "x-oe-forwarded-because"
NOT_KNOWN = "Python is not known to serve this route"
#: Headers with a new value in every answer: compared by shape, not by value.
SHAPES = {
    "date": re.compile(r"[A-Z][a-z]{2}, \d\d [A-Z][a-z]{2} \d{4} \d\d:\d\d:\d\d GMT"),
    "x-response-time": re.compile(r"\d+\.\d{3}s"),
}
GENERATED_ID = re.compile(r"\b[0-9a-f]{16}\b")
#: How Python writes the moment of an answer. It leaves out a fraction of zero.
MOMENT = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{6})?(?:\+00:00|Z)"
DEFAULT_HEADERS = {"Accept": "application/json", "Accept-Encoding": "identity", "User-Agent": "compare"}

# In MB, for a server that shares a machine of 3 GB with Python and PostgreSQL.
MEMORY_LIMIT = {"now_mb": 64, "highest_mb": 256}
# A case that lifts the highest memory of the server by more than this many MB is named.
PEAK_STEP = 4
#: How many places of one body are printed.
MOST = 20
#: Seconds between the last read and the look at the memory at rest, the same in every run. The server
#: gives memory back within two turns of five seconds.
REST = 12
#: A short read of the database, timed while the large ones run.
SHORT = "/api/v1/notifications/unread-count/"
VERSION = "/api/version"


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


class Raw(str):
    """A number as it is written, so that 1.0 and 1.00 are two values."""

    __slots__ = ()


def body_differences(python: bytes, rust: bytes) -> list[str]:
    """Where two bodies differ: the JSON path and both values, or the first place in the text."""
    try:
        theirs, ours = (json.loads(body, parse_float=Raw, parse_int=Raw) for body in (python, rust))
    except ValueError:
        theirs, ours = python, rust
    found: list[str] = []

    def short(value: Any) -> str:
        if isinstance(value, bytes):
            return repr(value[:200])
        text = str(value) if isinstance(value, Raw) else json.dumps(value, ensure_ascii=False)
        return text if len(text) <= 160 else f"{text[:160]}... ({len(text)} characters)"

    def walk(path: str, left: Any, right: Any) -> None:
        if isinstance(left, dict) and isinstance(right, dict):
            for name in [*left, *(name for name in right if name not in left)]:
                if name not in right:
                    found.append(f"{path}.{name}: python {short(left[name])}, rust has no such field")
                elif name not in left:
                    found.append(f"{path}.{name}: python has no such field, rust {short(right[name])}")
                else:
                    walk(f"{path}.{name}", left[name], right[name])
            if list(left) != list(right) and set(left) == set(right):
                found.append(f"{path}: other order of fields: python {list(left)}, rust {list(right)}")
        elif isinstance(left, list) and isinstance(right, list):
            if len(left) != len(right):
                found.append(f"{path}: python {len(left)} entries, rust {len(right)}")
            for at, (one, other) in enumerate(zip(left, right, strict=False)):
                walk(f"{path}[{at}]", one, other)
        elif type(left) is not type(right) or left != right:
            found.append(f"{path}: python {short(left)}, rust {short(right)}")

    walk("$", theirs, ours)
    if not found:
        at = next((i for i, pair in enumerate(zip(python, rust, strict=False)) if pair[0] != pair[1]), 0)
        at = max(0, at - 40)
        found = [f"same JSON, other text: python {python[at : at + 120]!r}, rust {rust[at : at + 120]!r}"]
    more = [f"and {len(found) - MOST} more places"] if len(found) > MOST else []
    return [f"body {text}" for text in found[:MOST] + more]


def without_moment(body: bytes, field: str, *others: str) -> bytes:
    """The body with "(now)" for the moment it was written, if that is well formed and was just now.

    The other fields become their distance to it, if they were counted from it in whole seconds.
    "anchor.created_at" is the field of the object `anchor`, and every field named with it is looked for there.
    """
    if "." in field:
        place, field = field.split(".")
        inside = re.search(rf'"{place}":(\{{(?:[^{{}}]|\{{[^{{}}]*\}})*\}})'.encode(), body)
        if inside is None:
            return body
        start, end = inside.span(1)
        return body[:start] + without_moment(inside[1], field, *others) + body[end:]
    pattern = f'"{field}":"({MOMENT})"'.encode()
    found = re.findall(pattern, body)
    if len(found) != 1 or abs(datetime.now(UTC) - datetime.fromisoformat(found[0].decode())) > timedelta(minutes=1):
        return body

    def zone(text: bytes) -> bytes:
        return b"Z" if text.endswith(b"Z") else b"+00:00"

    now = datetime.fromisoformat(found[0].decode())
    body = re.sub(pattern, f'"{field}":"(now)'.encode() + zone(found[0]) + b'"', body)
    for other in others:
        for text in re.findall(f'"{other}":"({MOMENT})"'.encode(), body):
            distance = now - datetime.fromisoformat(text.decode())
            if not distance.microseconds:
                counted = f'"{other}":"(now - {distance})'.encode() + zone(text)
                body = body.replace(f'"{other}":"'.encode() + text, counted)
    return body


def same_countdown(python: bytes, rust: bytes, field: str) -> bytes:
    """The body of Rust with the whole seconds Python counted in this field, where they are one apart at most."""
    pattern = re.compile(rf'("{field}":)(\d+)'.encode())
    counted = iter([int(found[2]) for found in pattern.finditer(python)])

    def taken(found: re.Match[bytes]) -> bytes:
        theirs = next(counted, None)
        near = theirs is not None and abs(theirs - int(found[2])) <= 1
        return found[1] + str(theirs).encode() if near else found[0]

    return pattern.sub(taken, rust)


def differences(
    case: Case,
    python: httpx.Response,
    rust: httpx.Response,
    moment: str | tuple[str, ...] | None = None,
    without_new: list[Callable[[str], str]] | None = None,
    countdown: str | None = None,
) -> list[tuple[str, str]]:
    """What differs, as pairs of a field and a text.

    `moment` names the field with the time of the answer, `without_new` makes the bodies of a write comparable.
    `countdown` names a field with the whole seconds that are left.
    """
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
        # A moment without a fraction is written shorter, and the bodies are compared without their moments.
        changing = case.random or moment or without_new
        if name == "content-length" and changing and value == str(len(response.content)):
            return "(as long as the body)"
        return GENERATED_ID.sub("(id)", value) if generated and name == "x-request-id" else value

    for name in sorted({*python.headers, *rust.headers} - {MARK, REASON}):
        ours, theirs = shown(rust, name), shown(python, name)
        if ours != theirs:
            found.append((name, f"header {name}: python {theirs[:120]!r}, rust {ours[:120]!r}"))
    bodies = [response.content for response in (python, rust)]
    if countdown:
        bodies[1] = same_countdown(*bodies, countdown)
    if generated:
        bodies = [GENERATED_ID.sub("(id)", body.decode()).encode() for body in bodies]
    if moment:
        fields = (moment,) if isinstance(moment, str) else moment
        bodies = [without_moment(body, *fields) for body in bodies]
    if without_new:
        bodies = [plain(body.decode()).encode() for plain, body in zip(without_new, bodies, strict=True)]
    if case.unordered:
        bodies = [as_sets(body) for body in bodies]
    if bodies[0] != bodies[1]:
        found += [("body", text) for text in body_differences(*bodies)]
    return found


def as_sets(body: bytes) -> bytes:
    """The body with every list in one order, and with it the counts Python gathers from the rows by name."""

    def ordered(value: object) -> object:
        if isinstance(value, dict):
            return {key: ordered(item) for key, item in sorted(value.items())}
        if isinstance(value, list):
            return sorted((ordered(item) for item in value), key=lambda item: json.dumps(item, sort_keys=True))
        return value

    # The answer to HEAD has no body.
    return json.dumps(ordered(json.loads(body))).encode() if body else body


def expectations(case: Case, response: httpx.Response) -> list[str]:
    found = []
    if case.expect == SUCCESS:
        if not response.is_success:
            found.append(f"expected a success, got {response.status_code}")
    elif case.expect and response.status_code != case.expect:
        found.append(f"expected status {case.expect}, got {response.status_code}")
    if (by := response.headers.get(MARK)) != case.by:
        why = f": {response.headers[REASON]}" if REASON in response.headers else ""
        found.append(f"expected an answer by {case.by}, got it from {by}{why}")
    if case.check:
        try:
            fine, why = (response.is_success or response.status_code == case.expect) and case.check(response.json()), ""
        except Exception as exc:
            fine, why = False, f" ({type(exc).__name__}: {exc})"
        if not fine:
            found.append(f"the body is not what the case expects{why}: {response.text[:200]}")
    return found


class Run:
    pid: int | None = None
    peak = 0.0

    def __init__(
        self, world: World, python: httpx.AsyncClient, rust: httpx.AsyncClient, routes: list[dict[str, Any]]
    ) -> None:
        self.world, self.python, self.rust = world, python, rust
        self.watch = Watch(world.db)
        self.off = [route for route in routes if route["state"] == "off"]
        self.in_steps = [route for route in routes if route.get("in_steps")]
        self.late_events = [route for route in routes if route.get("late_events")]
        self.unordered = [route for route in routes if route.get("unordered")]
        self.timed = [route for route in routes if route.get("later")]
        self.refusing = [route for route in routes if route.get("always")]
        #: Failed cases of routes that are off by default.
        self.off_different: list[str] = []
        self.passed = self.failed = 0
        #: The rows of the projects after the seed of each module.
        self.projects: dict[str, list[asyncpg.Record]] = {}
        #: Per module: the ids its seed has named. Another module may use the same name.
        self.objects: dict[str, dict[str, str]] = {}
        #: Per path: the field that carries the time of the answer, and those counted from it, from
        #: COUNTDOWNS in the case files: by path, the field with the seconds that are left.
        self.countdowns: dict[str, str] = {}
        #: MOMENTS in the case files.
        self.moments: dict[str, str | tuple[str, ...]] = {}
        self.files: dict[str, Any] = {}
        self.inside: str | None = None
        #: Modules whose `leave` failed, and why.
        self.stuck: list[str] = []
        self.intended: list[str] = []
        self.different: list[str] = []
        #: Per module that is done: cases compared, different, different on routes that are off, seconds.
        self.modules: dict[str, dict[str, float]] = {}
        #: Per path: how many compared answers came from Rust, and how many of those were a success.
        self.by_rust: Counter[str] = Counter()
        self.answered: Counter[tuple[str, str]] = Counter()
        #: Per write that succeeded: how long each side took, in milliseconds.
        self.took: dict[tuple[str, str], tuple[list[float], list[float]]] = {}
        #: The first case with these differences, by path and text.
        self.seen: dict[tuple[str, ...], str] = {}

    def counts(self) -> tuple[int, int, int]:
        """Cases that passed, that differ, and that differ on a route that is off."""
        return self.passed, self.failed, len(self.off_different)

    async def enter(self, name: str) -> None:
        """The projects as the seed of this module has left them, and rows that only its cases may see.

        A case file adds those rows in `arrive` and removes them in `leave`, if it has the two.
        """
        before, self.inside = self.inside, None
        if before and (leave := getattr(self.files[before], "leave", None)):
            try:
                await leave(self.world)
            except Exception as exc:
                # What one module cannot tidy up is its own fault and keeps no other module out.
                self.stuck.append(f"{before}: leave: {type(exc).__name__}: {exc} ({place_of(exc)})")
                print(f"FAILED  {self.stuck[-1]}", flush=True)
        await put_back(self.world, self.projects[name])
        await self.watch.only_ours(WEBHOOK not in self.files[name].TABLES)
        self.world.objects |= self.objects[name]
        self.inside = name
        if arrive := getattr(self.files[name], "arrive", None):
            await arrive(self.world)

    async def case(self, group: str, case: Case) -> None:
        """Compare one case. One that cannot be run is a failure of its own and does not end the run."""
        prepared = []
        try:
            if case.before and case.borrowed:
                await self.watch.start()
                try:
                    async with self.watch.noting():
                        await case.before(self.world)
                finally:
                    prepared = await self.watch.taken()
            await self.compare(group, case)
        except Exception as exc:
            if writes(case):
                with contextlib.suppress(Exception):
                    await self.watch.finish()
            self.record(case, [f"the case could not be run: {type(exc).__name__}: {exc}"])
        if prepared:
            await self.watch.undo(prepared)
        peak = memory(self.pid).get("highest_mb", 0.0)
        if self.peak and peak > self.peak + PEAK_STEP:
            print(f"PEAK    {self.peak} -> {peak} MB: {case.method} {case.path}  [{case.name}]", flush=True)
        self.peak = max(self.peak, peak)

    def record(self, case: Case, lines: list[str]) -> None:
        if not lines:
            self.passed += 1
            return
        asked = f"{case.method} {case.path}"
        text = f"{asked}  [{case.name}]" + "".join(f"\n      {line}" for line in lines)
        off = any(matching(route, [(case.method, case.path)]) for route in self.off)
        if off:
            self.off_different.append(text)
        else:
            self.failed += 1
            self.different.append(text)
        # The standard cases of a route mostly fail together, and in the same way.
        key = (asked, *lines)
        if first := self.seen.get(key):
            text = f"{asked}  [{case.name}]  the same as in [{first}]"
        self.seen.setdefault(key, case.name)
        print(f"DIFFERENT{', route is off' if off else ''}  {text}", flush=True)

    async def opened(self, case: Case, answer: httpx.Response) -> bool:
        """Whether a route Rust had left to a busy Python is its own again, so that the case can be asked anew."""
        if case.by != "rust" or case.alone or answer.headers.get(REASON) != NOT_KNOWN:
            return False
        print(f"again, Python was late: {case.method} {case.path}  [{case.name}]", flush=True)
        path = self.world.path(case.path, case.who)
        for _ in range(60):
            await asyncio.sleep(1)
            # Nobody is signed in, so even a write changes nothing.
            if (await self.rust.request(case.method, path, headers=DEFAULT_HEADERS)).headers.get(REASON) != NOT_KNOWN:
                return True
        return False

    def always(self, case: Case) -> int | None:
        """The refusal that is the only answer of the route, if it has one."""
        return next((route["always"] for route in self.refusing if matching(route, [(case.method, case.path)])), None)

    def later(self, case: Case) -> timedelta | None:
        """How far from now the route sets a time, if its case file says so."""
        return next((route["later"] for route in self.timed if matching(route, [(case.method, case.path)])), None)

    async def compare(self, group: str, case: Case, again: bool = False) -> None:
        if case.intended and not case.check:
            raise Setup(f"{group} / {case.name}: an intended difference needs a check of the answer")
        if case.before and not case.borrowed and not again:
            await case.before(self.world)
        if any(matching(route, [(case.method, case.path)]) for route in self.unordered):
            case = replace(case, unordered=True)
        headers = request_headers(case, self.world)
        path = self.world.path(case.path, case.who)
        if case.alone:
            self.record(case, await self.only_rust(case, path, headers))
            return
        if writes(case):
            python, rust, changed, wrong = await self.write(case, path, headers)
            if not again and await self.opened(case, rust):
                await self.compare(group, case, again=True)
                return
            if rust.headers.get(MARK) == "rust" and rust.is_success and python.is_success:
                sides = self.took.setdefault((case.method, case.path.split("?")[0]), ([], []))
                for side, answer in zip(sides, (python, rust), strict=True):
                    side.append(answer.elapsed.total_seconds() * 1000)
        else:
            python = await self.python.request(case.method, path, headers=headers)
            rust = await self.rust.request(case.method, path, headers=headers)
            if not again and await self.opened(case, rust):
                await self.compare(group, case, again=True)
                return
            changed, wrong = [], []
        if MARK in python.headers:
            raise Setup("--python is the address of an oe-server, not of Python")
        if rust.headers.get(MARK) == "rust":
            path = case.path.split("?")[0]
            self.by_rust[path] += 1
            self.answered[case.method, path] += rust.is_success or self.always(case) == rust.status_code
        moment = self.moments.get(case.path.split("?")[0])
        countdown = self.countdowns.get(case.path.split("?")[0])
        found = changed if writes(case) else differences(case, python, rust, moment, countdown=countdown)
        wrong += expectations(case, rust)
        if case.intended and found:
            named = [text for name, text in found if name in case.intended.fields]
            found = [(name, text) for name, text in found if name not in case.intended.fields]
            self.intended.append(f"{case.intended.name}: {case.intended.reason}\n      " + "\n      ".join(named))
            if not named:
                wrong.append(f"the intended difference {case.intended.name} is gone")
        elif case.intended:
            wrong.append(f"the intended difference {case.intended.name} is gone")
        self.record(case, [text for _, text in found] + wrong)

    async def only_rust(self, case: Case, path: str, headers: dict[str, str]) -> list[str]:
        """What is wrong when several people change one record at once and one of them may."""
        sent = [
            json.loads(self.world.path(json.dumps(case.body).replace("{nth}", str(nth)), case.who))
            for nth in range(len(case.alone) if case.body is not None else 0)
        ]
        await self.watch.start()
        answers = await asyncio.gather(
            *(
                self.rust.request(case.method, path, headers=headers, json=body)
                for body in sent or [None] * len(case.alone)
            )
        )
        changes = self.watch.net(await self.watch.finish())
        wrong = [f"answered by {by}" for one in answers if (by := one.headers.get(MARK)) != "rust"]
        if (statuses := sorted(one.status_code for one in answers)) != sorted(case.alone):
            wrong.append(f"expected the answers {sorted(case.alone)}, got {statuses}")
        if as_named(left(changes), case.leaves) != case.leaves:
            wrong.append(f"rust left {left(changes)}, expected {case.leaves}")
        if case.body is None:
            if not wrong and case.check and not case.check([one.json() for one in answers]):
                wrong.append(f"the answers are not what the case expects: {[one.text[:200] for one in answers]}")
            return wrong
        rows = [self.watch.row(change) for change in changes if change.new]
        for body, answer in zip(sent, answers, strict=True):
            if answer.is_success:
                if isinstance(body, list) or "version" not in answer.json():
                    # New rows or no version: what is left behind tells.
                    continue
                accepted = body | {"version": answer.json()["version"]}
                held = [{name: row.get(name) for name in accepted} for row in rows]
                if held != [{name: str(value) for name, value in accepted.items()}]:
                    wrong.append(f"accepted {accepted}, but the rows hold {held}")
            elif case.check and not case.check(answer.json()):
                wrong.append(f"the refusal is not what the case expects: {answer.text[:200]}")
        return wrong

    async def write(
        self, case: Case, path: str, headers: dict[str, str]
    ) -> tuple[httpx.Response, httpx.Response, list[tuple[str, str]], list[str]]:
        """The same write on the same data. The changes of each side are undone."""
        answers, told, wrong, plain = [], [], [], []
        only_the_end = case.together > 1 or any(matching(one, [(case.method, path)]) for one in self.in_steps)
        content = None
        if case.body is not None:
            text = case.body if isinstance(case.body, str) else json.dumps(case.body, ensure_ascii=False)
            content = self.world.path(text, case.who).encode()
            headers = {"Content-Type": "application/json", **headers}
        if "Origin" in headers:
            # Rust learns from any answer of Python what a page of this origin is told.
            await self.rust.get(VERSION, headers={k: v for k, v in headers.items() if k in ("Origin", "Cookie")})
        for name, client in (("python", self.python), ("rust", self.rust)):

            def send(client: httpx.AsyncClient = client) -> Awaitable[httpx.Response]:
                return client.request(case.method, path, headers=headers, content=content)

            known = await self.watch.known()
            await self.watch.start()
            since = datetime.now(UTC)
            several = list(await asyncio.gather(*(send() for _ in range(case.together))))
            answer = several[0]
            if case.again:
                several.append(await send())
                if several[-1].status_code != case.again and not (case.again == SUCCESS and several[-1].is_success):
                    wrong.append(f"{name}: expected status {case.again} the second time, got {several[-1].status_code}")
            by_rust = all(one.headers.get(MARK) == "rust" for one in several)
            for method, following, body, status in case.then:
                sent = None if body is None else self.world.path(json.dumps(body), case.who).encode()
                several.append(
                    await client.request(method, self.world.path(following, case.who), headers=headers, content=sent)
                )
                if several[-1].status_code != status:
                    wrong.append(f"{name}: {method} {following}: expected {status}, got {several[-1].status_code}")
            done = any(one.is_success for one in several)
            # A busy Python, slow to answer, is as slow to publish what it does after the answer.
            slow = min(3.0, (datetime.now(UTC) - since).total_seconds())
            quiet = SOON if by_rust or not done else max(QUIET, slow)
            if done and (case.late or any(matching(one, [(case.method, path)]) for one in self.late_events)):
                quiet = max(3.0, quiet)
            changes = await self.watch.finish(quiet)
            if only_the_end:
                net = self.watch.net([change for change in changes if change.table not in TOOLS])
                changes = net + [change for change in changes if change.table in TOOLS]
            without_new = self.watch.without_new(changes, since, known, case.later or self.later(case))
            if case.random:
                without_new = blurred(without_new, case.random)
            if case.together > 1:
                several.sort(key=lambda one: (one.status_code, without_new(one.text)))
                if case.statuses:
                    # One that lost the race may be worded by Python. Its like from Rust tells who answers this route.
                    several.sort(key=lambda one: (one.status_code, one.headers.get(MARK) != "rust"))
                answer = several[0]
                if case.statuses and (odd := {one.status_code for one in several} - {*case.statuses}):
                    wrong.append(f"{name}: unexpected status {sorted(odd)}")
            answers.append(several)
            plain.append(without_new)
            rows = self.watch.told(changes, without_new)
            if makes_an_id(case):
                rows = Counter(GENERATED_ID.sub("(id)", row) for row in rows.elements())
            repeated = case.python_repeats and name == "python"
            told.append(Counter(set(rows)) if repeated else rows)
            # A repeat may be refused by Python after Rust has stored the event of the first.
            told_of = any(one.is_success and one.headers.get(MARK) == "rust" for one in several)
            wrong += [f"{name}: {text}" for text in not_delivered(changes, told_of)]
            wrong += [f"{name}: {text}" for text in self.watch.not_heard(changes)]
            twice = case.again == SUCCESS or 200 <= case.again < 300
            leaves = None if case.leaves is None else as_counted(case.leaves, only_the_end)
            if leaves is not None and as_named(left(changes), leaves, twice) != leaves and not repeated:
                wrong.append(f"{name} left {left(changes)}, expected {leaves}")
        # Who comes first decides, so only the rows tell.
        pairs = [] if case.statuses else list(zip(*answers, strict=True))
        found = [pair for one, other in pairs for pair in differences(case, one, other, without_new=plain)]
        only = [("changes", f"only python: {text[:600]}") for text in (told[0] - told[1]).elements()]
        only += [("changes", f"only rust:   {text[:600]}") for text in (told[1] - told[0]).elements()]
        return answers[0][0], answers[1][0], list(dict.fromkeys(found)) + only, wrong


def blurred(plain: Callable[[str], str], random: str) -> Callable[[str], str]:
    return lambda text: re.sub(random, "(random)", plain(text))


def writes(case: Case) -> bool:
    return case.method not in ("GET", "HEAD", "OPTIONS")


def matching(route: dict[str, Any], requests: Iterable[tuple[str, str]]) -> list[str]:
    """The paths among these requests that belong to the route."""
    pattern = re.sub(r"\\{\w+\\}", "[^/]+", re.escape(route["path"]))
    methods = {route["method"], "HEAD", "OPTIONS"}
    paths = [path.split("?")[0] for method, path in requests if method in methods]
    return [path for path in paths if re.fullmatch(pattern, path)]


def good_cases(route: dict[str, Any], cases: Iterable[Case], prepared: bool = False) -> list[Case]:
    """The cases of a route that have to succeed in Rust, on the rows as they were seeded.

    `prepared`: those that change the rows first.
    """
    return [
        case
        for case in cases
        if case.expect is not None
        and (case.expect in (SUCCESS, route.get("always")) or 200 <= case.expect < 300)
        and case.by == "rust"
        and bool(case.before) == prepared
        and not (case.alone or case.together > 1)
        and matching(route, [(case.method, case.path)])
    ]


def example_of(route: dict[str, Any], cases: Iterable[Case]) -> Any:
    """The body of the first of these cases that has one, in the form of `BODY`, for a route without an entry."""
    by_project = route.get("project_in_body") or route.get("record")
    for case in cases:
        if not isinstance(case.body, dict | list):
            continue
        if not by_project:
            return case.body
        text = json.dumps(case.body).replace("{shared}", "{project_id}")
        if all(name == "project_id" or name.endswith("_shared") for name in re.findall(r"{(\w+)}", text)):
            return json.loads(re.sub(r"{(\w+)_shared}", r"{\1}", text))
    return None


def as_held(case: Case, routes: list[dict[str, Any]]) -> Case:
    """An own case of a module, by what the matrix says of its route.

    A request that means to get past the permission is asked by somebody who holds it, and the refusal of a
    person without it is worded by Rust, as in `role_cases`. A case about the token or a language stays.
    """
    route = next((route for route in routes if matching(route, [(case.method, case.path)])), None)
    if route is None or not route["permission"] or case.who not in PEOPLE or case.claims or case.token or case.headers:
        return case
    if route["anonymous"] or allowed(case.who, route["permission"]):
        return case
    if case.expect == 403:
        return replace(case, by="rust")
    if case.who == "ann" and case.expect != 401 and 403 not in case.statuses:
        who = holder(route["permission"])
        return replace(case, name=f"{case.name}, as {who}", who=who)
    return case


def key_of(route: dict[str, Any]) -> str:
    return f"{route['method']} {route['path']}"


def successes(run: Run, route: dict[str, Any]) -> int:
    """How many compared answers of a route were a success of Rust."""
    return sum(count for request, count in run.answered.items() if matching(route, [request]))


def not_compared(run: Run, routes: list[dict[str, Any]]) -> list[str]:
    """Routes without a success answered by Rust: equal answers would prove nothing for them."""
    if not routes or not run.by_rust:
        return ["Rust answered nothing, so nothing was compared"]
    return [f"{key_of(route)}: no compared success came from Rust" for route in routes if not successes(run, route)]


def memory(pid: int | None) -> dict[str, float]:
    """Resident memory in MB, now and at its highest, and the three parts of now. Linux only.

    The pages of the program file (file_mb) are clean, the system can drop them. It cannot drop own_mb.
    """
    status = Path(f"/proc/{pid}/status")
    if pid is None or not status.is_file():
        return {}
    kb = dict(re.findall(r"^(VmRSS|VmHWM|RssAnon|RssFile|RssShmem):\s+(\d+) kB", status.read_text(), re.MULTILINE))
    names = {
        "now_mb": "VmRSS", "highest_mb": "VmHWM", "own_mb": "RssAnon", "file_mb": "RssFile", "shared_mb": "RssShmem"
    }  # fmt: skip
    return {name: round(int(kb[field]) / 1024, 1) for name, field in names.items()}


def grown(used: dict[str, dict[str, float]]) -> str:
    """Which part of the memory grew between the start and the end."""
    start, end = used["oe-server after start"], used["oe-server at the end"]
    names = {"own_mb": "RssAnon", "file_mb": "RssFile", "shared_mb": "RssShmem"}
    return ", ".join(f"{name} {start.get(kind, 0)} -> {end.get(kind, 0)}" for kind, name in names.items())


async def timing(
    run: Run, path: str, rounds: int, reset: list[tuple[str, str]], admin: dict[str, str], who: str = "ann"
) -> dict[str, float]:
    """Median and more, per side. `reset` empties the caches behind the route before each cold read."""
    headers = request_headers(Case("timing", path, who=who), run.world)
    row: dict[str, float] = {}
    for name, client in (("python", run.python), ("rust", run.rust)):

        async def get(client: httpx.AsyncClient = client, by: str | None = "rust" if name == "rust" else None) -> float:
            start = time.perf_counter()
            answer = await client.get(run.world.path(path), headers=headers)
            if answer.status_code != 200 or answer.headers.get(MARK) != by:
                raise Setup(f"timing {path}: {answer.status_code}, answered by {answer.headers.get(MARK)}")
            return (time.perf_counter() - start) * 1000

        for _ in range(min(10, rounds)):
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
            for _ in range(min(20, rounds)):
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


async def matrix_check(
    run: Run,
    routes: list[dict[str, Any]],
    paths: dict[str, str],
    admin: dict[str, str],
    fault: Callable[[str, str, Exception], None],
    good: set[str],
    here: set[str] | None,
) -> list[str]:
    """Edit the permission matrix through Python and see Rust follow, or step back when in doubt.

    `good` are the routes whose general cases have had a success. Every worker of a quick run picks the same route
    for a permission, and the one that has it `here` goes on. Returns the permissions this part has followed.
    """

    short = request_headers(Case("matrix", SHORT), run.world)

    def exported(permission: str) -> str:
        return json.loads(export_path().read_text(encoding="utf-8"))["permissions"][permission]

    async def edit(permission: str, role: str) -> None:
        # Python ends the connection after a fault.
        answer = await run.python.patch(
            f"/api/v1/admin/permissions/{permission}",
            json={"min_role": role},
            headers={**admin, "Connection": "close"},
        )
        # After a fault the matrix itself says below whether the edit counts.
        if answer.status_code != 500 and (answer.status_code != 200 or answer.json().get("warning")):
            raise Setup(f"matrix edit of {permission}: {answer.status_code} {answer.text[:200]}")
        # Every route is forwarded from the edit until the next look at Python, which is every two seconds.
        until = time.monotonic() + 20
        while (await run.rust.get(SHORT, headers=short)).headers.get(MARK) != "rust":
            if time.monotonic() > until:
                raise Setup(f"matrix edit of {permission}: Rust does not answer again")
            await asyncio.sleep(0.1)
        if exported(permission) != role:
            raise Setup(f"matrix edit of {permission}: {answer.status_code}, and it is not in force")

    async def follow(permission: str) -> None:
        # A route everybody with the permission may read proves the most, so it goes first, and of those one
        # whose general cases have had a success: a refusal for another reason says nothing of the permission.
        route = min(
            (r for r in routes if r["permission"] == permission),
            key=lambda r: (r["upload"], key_of(r) not in good, r["method"] != "GET", r["reader"] is not None),
        )
        if here is not None and key_of(route) not in here:
            return
        followed.append(permission)
        path = paths[key_of(route)]
        await run.enter(route["module"])
        StandIns(run.world, (), {}).placed(route)
        who = holder(permission)
        before = exported(permission)
        await edit(permission, "manager")
        try:
            for case in for_route(route, for_readers(role_cases(path, permission), route["reader"])):
                await run.case("matrix", replace(case, name=f"{case.name}, minimum raised to manager"))
            export_path().unlink()
            hidden = Case("no permission export", path, who="viewer", expect=403, by="python")
            await run.case("matrix", *for_route(route, [hidden]))
        finally:
            await edit(permission, before)
        restored = [Case("matrix restored", path, who=who, expect=200)]
        await run.case("matrix", *for_route(route, for_readers(restored, route["reader"])))

    followed: list[str] = []
    for permission in sorted({route["permission"] for route in routes if route["permission"]}):
        try:
            await follow(permission)
        except Exception as exc:
            fault("permissions", f"matrix of {permission}", exc)
    return followed


async def exchange(place: Path, number: int, parts: int, paths: dict[str, str], run: Run) -> set[str]:
    """The routes whose general cases have had a success in any worker of this quick run.

    `workers.py` leaves an empty answer for a worker that has ended without one.
    """
    answered = [list(request) for request, count in run.answered.items() if count]
    draft = place / f"{number}.draft"
    draft.write_text(json.dumps({"paths": paths, "answered": answered}), encoding="utf-8")
    draft.replace(place / f"{number}.json")
    files = [place / f"{one}.json" for one in range(1, parts + 1)]
    while not all(file.exists() for file in files):
        await asyncio.sleep(0.2)
    told = [json.loads(file.read_text(encoding="utf-8")) for file in files]
    known = {tuple(request) for one in told for request in one.get("answered", [])}
    every = {key: path for one in told for key, path in one.get("paths", {}).items()}
    return {key for key, path in every.items() if (key.split(" ")[0], path.partition("?")[0]) in known}


def holder(permission: str) -> str:
    """Who is asked what ann may not do."""
    return "manager" if allowed("manager", permission) else "admin"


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
    good = [case.path for case in good_cases(route, cases)]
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


async def stop_timed_jobs(python: httpx.AsyncClient, admin: dict[str, str]) -> None:
    """Switch off what Python does by the clock: it would write rows in the middle of a case."""

    async def ask(method: str, path: str) -> Any:
        answer = await python.request(method, f"/api/v1/processes/{path}", headers=admin)
        if answer.status_code != 200:
            raise Setup(f"{method} processes/{path}: {answer.status_code} {answer.text[:200]}")
        return answer.json()

    def timed(job: dict[str, Any]) -> bool:
        return job["category"] in ("scheduler", "sync", "maintenance") and job["start_mode"] == "boot"

    jobs = [job for job in (await ask("GET", ""))["processes"] if timed(job)]
    free = [job["id"] for job in jobs if job["stoppable"] and not (job["required"] or job["env_locked"])]
    for name in free:
        await ask("POST", f"{name}/disable")
    if "notification_worker" not in free:
        raise Setup("the notification worker of Python cannot be stopped")
    kept = sorted(job["id"] for job in jobs if job["id"] not in free and job["enabled"])
    print(f"timed jobs of Python stopped: {', '.join(sorted(free))}; left as they are: {', '.join(kept) or 'none'}")


async def start(
    server: str, python: str, on: str, changes: str, off: str = "", only: Callable[[int, str], bool] | None = None
) -> tuple[subprocess.Popen[bytes], str]:
    """Start oe-server and wait until it answers for itself, or until it forwards when switched off.

    `only` takes the number of a route and its module, and says whether this part asks it. Another part asks the others.
    `off` names modules or routes, and only the routes it names have to go to Python.
    """
    port = free_port()
    env = {**os.environ, "OE_RUST_LISTEN": f"127.0.0.1:{port}", "OE_RUST_UPSTREAM": python, "OE_RUST_MARK": "1"}
    process = subprocess.Popen([server], env={**env, "OE_RUST_ON": on, "OE_RUST_WRITES": changes, "OE_RUST_OFF": off})
    base = f"http://127.0.0.1:{port}"
    unknown = "00000000-0000-0000-0000-000000000000"
    routes = [route for at, route in enumerate(every_route(server)) if only is None or only(at, route["module"])]
    requests = [(route["method"], re.sub(r"\{\w+\}", unknown, route["path"])) for route in routes]
    # This asks without a token, so a route that also answers without sign-in stays with Python. So does an
    # upload, which is refused only once its body is read.
    switched_off = set(off.split(","))
    expected = [
        "python"
        if route["anonymous"] or route["upload"] or switched_off & {route["module"], name_of(route)}
        else "rust"
        for route in routes
    ]
    wrong: list[str] = []
    async with httpx.AsyncClient(base_url=base, timeout=60) as client:
        until = time.monotonic() + 180
        while time.monotonic() < until:
            await asyncio.sleep(1)
            if process.poll() is not None:
                raise Setup("oe-server stopped")
            # Python hashes its registries once the front server has asked for the first time.
            with contextlib.suppress(OSError):
                if not json.loads(export_path().read_text(encoding="utf-8"))["registries"]:
                    continue
            try:
                wrong = []
                for at in range(0, len(requests), 8):
                    several = await asyncio.gather(*(client.request(*request) for request in requests[at : at + 8]))
                    wrong = [
                        f"{key_of(route)}: {answer.headers.get(MARK)}, not {by}"
                        for route, answer, by in zip(routes[at:], several, expected[at:], strict=False)
                        if answer.headers.get(MARK) != by
                    ]
                    if wrong:
                        # It is not ready. Until it is, Python would answer all the others.
                        break
                else:
                    return process, base
            except httpx.TransportError:
                continue
    process.kill()
    raise Setup("oe-server did not take over its routes within three minutes" + "".join(f"\n  {one}" for one in wrong))


def name_of(route: dict[str, Any]) -> str:
    """What the switches of oe-server call it."""
    return f"{route['module']}.{route['name']}"


def switches(every: list[dict[str, Any]], here: Callable[[int, str], bool]) -> tuple[str, str, str]:
    """The reads to switch on, the writes to switch on and the routes to switch off, so that only these are open."""
    mine = {name_of(route) for at, route in enumerate(every) if here(at, route["module"])}
    named = [(name_of(route), route["method"] != "GET", route["state"] == "off") for route in every]
    return (
        ",".join(name for name, write, off in named if name in mine and off and not write),
        ",".join(name for name, write, _ in named if name in mine and write),
        ",".join(name for name, write, off in named if name not in mine and not off and not write),
    )


def visits(routes: list[dict[str, Any]], every: list[dict[str, Any]], files: dict[str, Any]) -> set[str]:
    """The other modules whose routes this run asks: in the cases of these files, and in the checks of every run."""
    asked = {(case.method, case.path) for file in files.values() for case in file.CASES}
    asked |= {(one[0], one[1]) for file in files.values() for case in file.CASES for one in case.then}
    for route in routes:
        if asked:
            own = set(matching(route, asked))
            asked = {one for one in asked if one[1].split("?")[0] not in own}
    # The matrix, the timing and the socket ask notifications.
    asked.add(("GET", SHORT))
    return {route["module"] for route in every if matching(route, asked)}


def every_route(server: str) -> list[dict[str, Any]]:
    done = subprocess.run([server, "routes", "--json"], capture_output=True, check=True, text=True)
    return json.loads(done.stdout)


#: The seconds each module took on GitHub, for an even split.
SECONDS = HERE / "seconds.json"
#: A module of more seconds is compared in two pieces, which two workers may take.
HALVED = 1500
#: What a case file may say per route.
PER_ROUTE = (
    *("ALWAYS", "BASE", "BODY", "COUNTDOWNS", "MISSING", "MOMENTS", "QUERY", "READERS", "RECORDS", "SET_LATER"),
    *("FORMS", "TIMED_AS"),
)


def case_files(modules: list[str]) -> tuple[dict[str, ModuleType], dict[str, str]]:
    """The case file of every module, and why there is none for the others."""
    files, faults = {}, {}
    for name in modules:
        try:
            file = importlib.import_module(f"cases.{name}")
            if odd := [table for table in PER_ROUTE if not isinstance(getattr(file, table, {}), dict)]:
                raise TypeError(f"{', '.join(odd)} is a name of the comparison and has to be a dict")
            if odd := [key for key, who in getattr(file, "READERS", {}).items() if not isinstance(who, Reader)]:
                raise TypeError(f"READERS of {', '.join(odd)} has to be a Reader")
            files[name] = file
        except Exception as exc:
            faults[name] = f"no usable case file rust/compare/cases/{name}.py: {type(exc).__name__}: {exc}"
    return files, faults


def share(
    files: dict[str, ModuleType], routes: list[dict[str, Any]], part: int, parts: int, cases: bool
) -> dict[str, str]:
    """The modules of one part. Every part works out the same split, by the time the modules take.

    A module that takes longer than `HALVED` is done in two pieces. Each has the cases every route gets for
    one half of the routes, and "second" those of the case file as well. Any other module is there with "all".
    """

    measured = json.loads(SECONDS.read_text(encoding="utf-8"))

    def pieces(name: str) -> dict[str, float]:
        if not cases:
            return {"all": sum(route["method"] == "GET" for route in routes if route["module"] == name)}
        # A read is compared in 0.02 s, a write in 0.4 s. Every route brings some 45 cases of its own.
        own = sum(20 if writes(case) else 1 for case in files[name].CASES)
        general = sum(45 if route["method"] == "GET" else 900 for route in routes if route["module"] == name)
        seconds = float(measured.get(name, 0.02 * (own + general)))
        if seconds <= HALVED:
            return {"all": seconds}
        half = seconds * general / (own + general) / 2
        return {"first": half, "second": seconds - half}

    work = [(seconds, name, piece) for name in files for piece, seconds in pieces(name).items()]
    loads: list[tuple[float, int, list[tuple[str, str]]]] = [(0, number, []) for number in range(1, parts + 1)]
    for seconds, name, piece in sorted(work, key=lambda one: (-one[0], one[1:])):
        load, number, names = min(loads)
        loads[number - 1] = (load + seconds, number, [*names, (name, piece)])
    mine: dict[str, str] = {}
    for name, piece in sorted(loads[part - 1][2]):
        mine[name] = "all" if name in mine else piece
    return mine


def owned(piece: str, heavy: list[bool]) -> list[bool]:
    """Which of these a worker of a quick run has in its piece, such as "1/4". The heavy ones are dealt out first."""
    number, parts = part(piece) if piece != "all" else (1, 1)
    place = {at: turn for turn, at in enumerate(sorted(range(len(heavy)), key=lambda at: not heavy[at]))}
    return [place[at] % parts == number - 1 for at in range(len(heavy))]


async def prepare_only(before: Callable[[World], Awaitable[None]] | None, world: World) -> None:
    """What a case of another piece does to the rows before it asks: a later case may rest on it."""
    if before:
        # The piece that compares the case reports a fault.
        with contextlib.suppress(Exception):
            await before(world)


def finished(run: Run, name: str, before: tuple[int, int, int], seconds: float) -> None:
    """Say how a module did as soon as it is done."""
    passed, failed, off = (now - then for now, then in zip(run.counts(), before, strict=True))
    run.modules[name] = {"compared": passed + failed + off, "different": failed, "off": off, "seconds": seconds}
    print(
        f"MODULE  {name}: {passed + failed + off} compared, {failed} different, {off} on routes that are off",
        flush=True,
    )


def write_report(path: str, run: Run, extra: list[str], routes: list[dict[str, Any]], **more: Any) -> None:
    """What is known by now, so that a run that is cut off still counts."""
    report = {
        "cases": sum(run.counts()),
        "different": run.different + extra,
        "intended": run.intended,
        "off_different": run.off_different,
        "answered_by_rust": dict(run.by_rust),
        "by_module": run.modules,
        "compared": {key_of(route): successes(run, route) for route in routes if route["module"] in run.modules},
        "timed": [],
        **more,
    }
    Path(path).write_text(json.dumps(report, indent=1), encoding="utf-8")


async def load(run: Run, path: str) -> None:
    """Three times 16 reads at once, of Rust only."""
    headers = request_headers(Case("load", path), run.world)
    for _ in range(3):
        answers = await asyncio.gather(*(run.rust.get(run.world.path(path), headers=headers) for _ in range(16)))
        if wrong := [answer for answer in answers if answer.status_code != 200 or answer.headers.get(MARK) != "rust"]:
            raise Setup(f"load {path}: {wrong[0].status_code}, answered by {wrong[0].headers.get(MARK)}")


class Count:
    """How many cases are compared, in a file beside the report, for a run that is cut off."""

    def __init__(self, report: str | Path | None) -> None:
        self.path = Path(report).with_name(Path(report).name.replace("part-", "asked-")) if report else None
        if self.path and self.path.name == Path(report or "").name:
            self.path = None
        self.cases: Counter[str] = Counter()

    def add(self, name: str) -> None:
        self.cases[name] += 1
        if self.path:
            # Replaced in one step, so that it can be read at any time.
            fresh = self.path.with_suffix(".new")
            fresh.write_text(json.dumps(self.cases), encoding="utf-8")
            fresh.replace(self.path)


class Clock:
    """Says how long each step has taken."""

    def __init__(self) -> None:
        self.last = time.monotonic()
        self.steps: dict[str, float] = {}

    def lap(self, step: str) -> None:
        now = time.monotonic()
        self.steps[step] = round(now - self.last, 1)
        self.last = now
        print(f"TIME  {self.steps[step]:7.1f} s  {step}", flush=True)


def database_url() -> str:
    url = os.environ["DATABASE_URL"].replace("+asyncpg", "")
    if "compare" not in url.rsplit("/", 1)[-1]:
        raise Setup("the database is emptied by this script, so its name must contain 'compare'")
    return url


async def compare(args: argparse.Namespace) -> int:
    clock = Clock()
    url = database_url()
    every = every_route(args.server)
    if not every:
        raise Setup("oe-server owns no route, so there is nothing to compare")
    reads_off = [route for route in every if route["state"] == "off" and route["method"] == "GET"]
    on = ",".join(name_of(route) for route in reads_off)
    changing = ",".join(name_of(route) for route in every if route["method"] != "GET")
    everything = sorted({route["module"] for route in every})
    chosen = args.only or everything
    pieces: dict[str, str] = {}
    if unknown := set(chosen) - set(everything):
        raise Setup(f"no such module: {', '.join(sorted(unknown))}")
    #: What is wrong beside the cases.
    files, faults = case_files(chosen)
    if args.part:
        if args.only:
            number, parts = args.part
            pieces = dict.fromkeys(files, "all" if parts == 1 else f"{number}/{parts}")
        else:
            pieces = share(files, every, *args.part, cases=args.cases)
        chosen = list(pieces)
        if args.cases:
            files = {name: files[name] for name in chosen}
        else:
            # All are seeded and their long answers asked for, so that every part sees the whole memory.
            args.time = chosen
        # A module without a case file belongs to no part, so the first one reports it.
        faults = faults if args.part[0] == 1 else {}
    extra = [f"{name}: {why}" for name, why in faults.items()]
    #: The memory is a result of its own, which says nothing about the cases.
    heavy: list[str] = []
    routes = [route for route in every if route["module"] in files or route["module"] in faults]
    #: The path of the standard cases and of the timing, by route.
    paths: dict[str, str] = {}
    for route in routes:
        if not (file := files.get(route["module"])):
            continue
        route["base"] = base_of(file, route)
        route["reader"] = named(file, "READERS", route) or (ADMINS if route["admin"] else None)
        # What a route cannot do without, beside the project.
        route["query"] = named(file, "QUERY", route) or ""
        route["example"] = named(file, "BODY", route)
        route["missing"] = named(file, "MISSING", route)
        # What the route answers to everybody who gets as far, such as 409 where nothing may be changed.
        route["always"] = named(file, "ALWAYS", route)
        route["later"] = named(file, "SET_LATER", route)
        # Python changes a row in several steps, so only the end counts.
        route["in_steps"] = key_of(route) in getattr(file, "IN_STEPS", ())
        # Its events come so long after the answer that the usual pause can miss them.
        route["late_events"] = key_of(route) in getattr(file, "LATE_EVENTS", ())
        # Python reads the rows in no order, as `Case.unordered` says of one case.
        route["unordered"] = key_of(route) in getattr(file, "UNORDERED", ())
        # What Python answers to a form where no field of the body is needed.
        route["form"] = named(file, "FORMS", route) or 422
        if record := named(file, "RECORDS", route):
            # The handler checks the project of the record in the path.
            route |= {"record": record, "project": "shared"}
            route["missing_by_python"] = getattr(file, "FORWARDS_MISSING", False)
        if route["body"] and route["example"] is None:
            route["example"] = example_of(route, good_cases(route, file.CASES))
        # Where every good case prepares its rows, the general cases do as the first of them does.
        ready_first: list[Case] = []
        if route["body"] and route["example"] is None:
            for case in good_cases(route, file.CASES, prepared=True):
                if (body := example_of(route, [case])) is not None:
                    route |= {"example": body, "before": case.before}
                    ready_first = [case]
                    break
        if route["method"] != "GET" and not route["body"] and not route["project"]:
            # A write without a body needs its rows as well, on the path the general cases use.
            plain, readied = (
                [case for case in good_cases(route, file.CASES, prepared=first) if route["base"] in (None, case.path)]
                for first in (False, True)
            )
            if readied and not plain:
                route["before"], ready_first = readied[0].before, readied[:1]
        if route["body"] and route["example"] is None:
            extra.append(f"{key_of(route)}: no BODY in rust/compare/cases/{route['module']}.py")
        if not (route["query"] or route["base"] or route["project"]):
            route["query"] = needed_query(route, file.CASES)
        ordered = [*ready_first, *good_cases(route, file.CASES), *file.CASES]
        if mine := matching(route, dict.fromkeys((case.method, case.path) for case in ordered)):
            paths[key_of(route)] = base_path(route, mine)
        else:
            extra.append(f"{key_of(route)}: no case in rust/compare/cases/{route['module']}.py")
    print(f"comparing {', '.join(files)}", flush=True)
    for text in extra:
        print(f"FAILED  {text}", flush=True)
    db = await asyncpg.connect(url)
    world = World(db, args.scale)
    for table in (table for file in files.values() for table in file.TABLES):
        await db.execute(f"DELETE FROM {table}")
    # An alias path is switched off under another name than the module that serves it.
    await seed_people(world, sorted({*everything, *(route["segment"] for route in every if route["segment"])}))
    await seed_projects(world)

    number, parts = args.part or (1, 1)

    visited = visits(routes, every, files) if args.only else set()

    def here(at: int, module: str) -> bool:
        return module in files or module in visited or at % parts == number - 1

    off = ""
    if args.only:
        # A route asks Python before it opens, so each worker opens its share, and together they open them all.
        on, changing, off = switches(every, here)
    process, base = await start(args.server, args.python, on, changing, off=off, only=here)
    used = {"oe-server after start": memory(process.pid), "python after start": memory(args.python_pid)}
    clock.lap("start")

    async def switched_off() -> None:
        """Every route goes to Python. Each part asks its share of them."""
        other, _ = await start(
            args.server,
            args.python,
            on,
            changing,
            off=",".join(everything),
            only=lambda at, module: at % parts == number - 1,
        )
        other.kill()
        clock.lap("switched off")

    def leads(name: str) -> bool:
        """Whether what is asked once per module is asked here."""
        return pieces.get(name, "all").partition("/")[0] in ("all", "first", "second", "1")

    def fault(name: str, step: str, exc: Exception) -> None:
        """A module that cannot go on. The others do."""
        if process.poll() is not None:
            raise Setup(f"oe-server stopped in {name}, {step}") from exc
        extra.append(f"{name}: {step}: {type(exc).__name__}: {exc} ({place_of(exc)})")
        print(f"FAILED  {extra[-1]}", flush=True)

    try:
        async with (
            httpx.AsyncClient(base_url=args.python, timeout=240) as python,
            httpx.AsyncClient(base_url=base, timeout=60) as rust,
        ):
            run = Run(world, python, rust, routes)
            run.pid = process.pid
            for file in files.values():
                run.moments |= getattr(file, "MOMENTS", {})
                run.countdowns |= getattr(file, "COUNTDOWNS", {})
            run.files = files
            # The comparison takes longer than a token lasts.
            refresher = Case("refresh", "/", who="admin", claims={"exp": int(time.time()) + 4 * 3600})
            admin = {"Authorization": f"Bearer {token_for(refresher, world)}"}

            async def refresh() -> None:
                for name, file in files.items():
                    for method, path in getattr(file, "REFRESH", []):
                        # Through Rust, which has to notice it as well.
                        answer = await rust.request(method, path, headers=admin)
                        if answer.status_code >= 400 and answer.status_code != 404:
                            extra.append(f"{name}: {method} {path}: {answer.status_code}")

            await stop_timed_jobs(python, admin)
            await refresh()
            if args.cases:
                if any(route["method"] != "GET" for route in routes):
                    await run.watch.install(world.people["admin"])
                    # What Python does once while it starts is not what it does on its own later.
                    await run.watch.settle(5, 90)
                    if not args.only:
                        # Longer than the shortest interval of the background work in Python. A quick run
                        # excuses nothing: it reports such a change as a difference.
                        await run.watch.look_around(65)
                    print(f"tables that change on their own and are not compared: {sorted(run.watch.restless)}")
                    print(f"events Python publishes on its own: {sorted(run.watch.background)}")
                    if lost := run.watch.restless & {table for file in files.values() for table in file.TABLES}:
                        raise Setup(f"these tables change on their own: {sorted(lost)}")
                    # Seldom enough to be missed by that look.
                    run.watch.restless |= {table for file in files.values() for table in getattr(file, "RESTLESS", [])}
                    clock.lap("look around")
                for name, file in files.items():
                    for case in file.EMPTY if leads(name) else []:
                        await run.case(name, case)
                clock.lap("cases without rows")
            bare = await project_rows(world)
            # A quick run leaves out the modules a seed could disturb, so all case files are read here.
            tabled = case_files(everything)[0]
            shared = Shared(db, world.projects["shared"], {name: file.TABLES for name, file in tabled.items()})
            await shared.start()
            for name, file in files.items():
                await put_back(world, bare)
                named_before = dict(world.objects)
                try:
                    await file.seed(world)
                    run.objects[name] = {key: id for key, id in world.objects.items() if named_before.get(key) != id}
                    run.projects[name] = await project_rows(world)
                    strays = await shared.added(name)
                    extra += strays
                    for text in strays:
                        print(f"FAILED  {text}", flush=True)
                except Exception as exc:
                    fault(name, "seed", exc)
                clock.lap(f"{name}: seed")
            seeded = {name: file for name, file in files.items() if name in run.projects}
            ready = [route for route in routes if route["module"] in seeded and key_of(route) in paths]
            await refresh()
            references: dict[str, dict[str, str]] = {}
            followed: list[str] = []
            #: The routes whose general cases this part has.
            asked_here: set[str] = set()
            #: The cases a run in one piece would ask, and those this part has asked.
            plan: dict[str, Counter[str]] = {}
            asked: dict[str, Counter[str]] = {name: Counter() for name in files}
            count = Count(args.report)
            for name, file in seeded.items() if args.cases else []:
                try:
                    await run.enter(name)
                except Exception as exc:
                    fault(name, "arrive", exc)
                    continue
                before = run.counts()
                permissions: set[str | None] = set()
                mine = [route for route in ready if route["module"] == name]
                piece = pieces.get(name, "all")
                # The full comparison halves a module by its routes, and "second" has the cases of the file.
                halves = {"first": mine[::2], "second": mine[1::2]}
                dealt = "all" if piece in halves else piece
                mine_now = halves.get(piece, mine)
                planned = plan.setdefault(name, Counter())
                for route, here in zip(mine_now, owned(dealt, [r["method"] != "GET" for r in mine_now]), strict=True):
                    if not here:
                        # Which cases a write gets depends on the writes before it.
                        skipped = general_cases(route, paths[key_of(route)], permissions)
                        planned.update(f"{key_of(route)}  [{case.name}]" for case in skipped)
                        continue
                    asked_here.add(key_of(route))
                    copies = StandIns(world, tuple(file.TABLES), references)
                    path = await copies.settle(route, paths[key_of(route)], good_cases(route, file.CASES))
                    # The matrix cases send the body that goes with this path.
                    paths[key_of(route)] = path
                    general = general_cases(route, path, permissions)
                    try:
                        general = await copies.cases(route, path, general)
                    except Exception as exc:
                        # Its project cases stay as they were and tell for themselves whether that is enough.
                        print(f"NOTE  {key_of(route)}: no stand-ins: {type(exc).__name__}: {exc}", flush=True)
                    for case in general:
                        label = f"{key_of(route)}  [{case.name}]"
                        planned[label] += 1
                        asked[name][label] += 1
                        await run.case(name, case)
                        count.add(name)
                    try:
                        await copies.leave()
                    except Exception as exc:
                        fault(name, f"stand-ins of {key_of(route)}", exc)
                own = file.CASES if piece != "first" else []
                for case, here in zip(own, owned(dealt, [writes(c) for c in own]), strict=True):
                    label = f"{case.method} {case.path}  [{case.name}]"
                    planned[label] += 1
                    if here:
                        asked[name][label] += 1
                        await run.case(name, as_held(case, mine))
                        count.add(name)
                    elif not case.borrowed:
                        await prepare_only(case.before, world)
                clock.lap(f"{name}: cases")
                finished(run, name, before, clock.steps[f"{name}: cases"])
                if args.report:
                    write_report(args.report, run, extra + run.stuck, ready, pieces=pieces)
                if process.poll() is not None:
                    raise Setup(f"oe-server stopped in {name}")
            if args.cases:
                try:
                    once = [route for route in ready if pieces.get(route["module"]) != "second"]
                    good = {key_of(r) for r in once if run.answered[r["method"], paths[key_of(r)].partition("?")[0]]}
                    if args.exchange:
                        here = {key: paths[key] for key in asked_here}
                        good = await exchange(args.exchange, number, parts, here, run)
                        clock.lap("wait for the answers of the other parts")
                    followed = await matrix_check(
                        run, once, paths, admin, fault, good, asked_here if args.exchange else None
                    )
                except Exception as exc:
                    fault("permissions", "matrix", exc)
                clock.lap("permission matrix")
                if run.watch.tables:
                    await run.watch.remove()
                if "notifications" in files and leads("notifications"):
                    extra += await socket_check(args.python, base, world)
                # Of a module in two pieces only complete.py can tell.
                whole = [route for route in ready if pieces.get(route["module"], "all") == "all"]
                extra += not_compared(run, whole) if whole or not run.by_rust else []
                await asyncio.sleep(REST)
                used["oe-server after the cases"] = memory(process.pid)
                clock.lap("socket and rest")
            if args.cases:
                await switched_off()
            if args.after:
                # The other parts are still comparing, which would disturb the numbers.
                while not args.after.exists():
                    await asyncio.sleep(0.5)
                clock.lap("wait for the other parts")
            times: dict[str, dict[str, float]] = {}
            short: dict[str, dict[str, float]] = {}
            timed = []
            to_time = [route for route in ready if route["method"] == "GET" and args.timing]
            for route in to_time:
                if args.time is not None and route["module"] not in args.time:
                    continue
                # Timing an answer that was not compared says nothing.
                # Of a module in pieces only all parts together can tell.
                if args.cases and not successes(run, route) and pieces.get(route["module"], "all") == "all":
                    continue
                reset = getattr(files[route["module"]], "REFRESH", [])
                # A route that asks for more than the usual person holds is timed as a manager, or as whoever the
                # case file names.
                holds = route["permission"] is None or allowed("ann", route["permission"])
                usual = "ann" if holds else "manager"
                if route["reader"] and not route["reader"].allows(usual):
                    usual = "admin"
                who = getattr(files[route["module"]], "TIMED_AS", {}).get(route["path"], usual)
                try:
                    await run.enter(route["module"])
                    times[route["path"]] = await timing(run, paths[key_of(route)], args.rounds, reset, admin, who)
                    timed.append(key_of(route))
                except Exception as exc:
                    fault(route["module"], "timing", exc)
            for name, file in seeded.items() if args.timing else []:
                try:
                    await run.enter(name)
                except Exception as exc:
                    fault(name, "arrive", exc)
                    continue
                for path in getattr(file, "LARGE", []):
                    try:
                        if args.time is not None and name not in args.time:
                            # Not timed, but its memory counts.
                            await load(run, path)
                            continue
                        times[path] = await timing(run, path, 5 if args.only else 20, [], admin)
                        short[path] = await beside(run, path)
                    except Exception as exc:
                        fault(name, "timing of long answers", exc)
            clock.lap("timing")
            for route in ready:
                row = times.get(route["path"]) if route["method"] == "GET" else None
                for kind in ("ms", "cold_ms"):
                    mine, theirs = (row.get(f"{name}_{kind}", 0) for name in ("rust", "python")) if row else (0, 0)
                    if route["state"] == "on" and mine > theirs:
                        extra.append(f"{route['path']} is on and slower than Python: {kind} {mine}, {theirs}")
            if args.timing or not args.only:
                await asyncio.sleep(REST)
            used |= {"oe-server at the end": memory(process.pid), "python at the end": memory(args.python_pid)}
            if not args.only:
                # Shows whether the look came too early. The limit holds for the look above.
                await asyncio.sleep(3 * REST)
                used["oe-server later"] = memory(process.pid)
            for kind, limit in MEMORY_LIMIT.items():
                if (mb := used["oe-server at the end"].get(kind, 0)) > limit:
                    heavy.append(f"oe-server holds too much: {kind} {mb}, the limit is {limit}; {grown(used)}")
            clock.lap("rest")
    finally:
        process.kill()

    if not args.cases:
        await switched_off()
    await db.close()

    extra += run.stuck
    for text in extra:
        print(f"FAILED  {text}")
    for text in heavy:
        print(f"MEMORY  {text}")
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
    took: dict[str, list[float]] = {}
    for route in routes:
        sides = [
            times for request, times in run.took.items() if route["method"] == request[0] and matching(route, [request])
        ]
        if sides:
            took[key_of(route)] = [round(statistics.median(t for times in sides for t in times[i]), 1) for i in (0, 1)]
            print(f"write: {key_of(route)}  python {took[key_of(route)][0]} ms, rust {took[key_of(route)][1]} ms")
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
            "by_module": run.modules,
            "modules": sorted(files),
            "pieces": pieces if args.cases else {},
            # For `workers.py`, which adds up a quick run.
            "plan": plan if args.only else {},
            "asked": asked if args.only else {},
            "followed": followed,
            "compared": {key_of(route): successes(run, route) for route in ready} if args.cases else {},
            "timed": timed,
            "seconds": clock.steps,
            "timing_ms": times,
            "timing_beside_ms": short,
            "writes_ms": took,
            "timing_conditions": conditions,
            "memory": used,
            "heavy": heavy,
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
    if args.only:
        print(f"\nQUICK: only {', '.join(chosen)}, not enough to join")
    # After the cases alone the memory is reported, and `complete.py` fails for it.
    return 1 if run.failed or extra or (heavy and args.timing) else 0


def place_of(exc: BaseException) -> str:
    """Where it went wrong in the files of the comparison, the last three steps of the way there."""
    steps = [f for f in traceback.extract_tb(exc.__traceback__) if Path(f.filename).resolve().is_relative_to(HERE)]
    return ", ".join(f"{Path(step.filename).name}:{step.lineno} {step.name}" for step in steps[-3:])


def named(file: ModuleType, table: str, route: dict[str, Any]) -> Any:
    """What a table of the case file says about a route, by "POST /path" or by the path alone."""
    rows = getattr(file, table, {})
    return rows.get(key_of(route), rows.get(route["path"]))


def base_of(file: ModuleType, route: dict[str, Any]) -> Any:
    """The path `BASE` gives. One named for the reads of a path holds for a write only if it is a path of that route."""
    base = named(file, "BASE", route)
    own = key_of(route) in getattr(file, "BASE", {}) or route["method"] == "GET"
    return base if base is None or own or matching(route, [(route["method"], base)]) else None


def general_cases(route: dict[str, Any], path: str, permissions: set[str | None]) -> list[Case]:
    """The cases every route gets. `permissions` are those of the module's writes that had them all."""
    cases, roles = standard_cases(path, route["anonymous"]), role_cases(path, route["permission"])
    if route["method"] != "GET":
        cases = [case for case in cases if not permissions or case.name in ESSENTIAL]
        asked = write_cases(path, route["body"], isinstance(route.get("example"), list))
        if route["anonymous"]:
            # Answered without sign-in too, and by Python then.
            asked = [replace(c, expect=0, by="python") if c.who is None else c for c in asked]
        cases += [replace(c, expect=route.get("form", 422)) if c.name == "a form" else c for c in asked]
        if route["permission"] in permissions:
            roles = [case for case in roles if case.who in ("viewer", "admin", "nobody")]
        permissions.add(route["permission"])
    if route["method"] != "GET" and route["permission"] and not allowed("ann", route["permission"]):
        # A right an editor does not hold: the general cases ask who holds it. Sessions stay with their owner.
        who = holder(route["permission"])
        cases = [replace(c, who=who) if c.who == "ann" and "session" not in c.name else c for c in cases]
    roles += project_cases(route) if route["project"] else []
    if route["permission"] and not route["anonymous"]:
        # A session stays with its owner, who is refused like everybody else without the permission.
        cases = [
            replace(c, expect=403)
            if c.who in PEOPLE
            and c.by == "rust"
            and c.expect == 0
            and not c.claims.get("role")
            and not allowed(c.who, route["permission"])
            else c
            for c in cases
        ]
    if path.startswith("/api/v2/"):
        # Python switches modules off for the addresses under /api/v1/ only.
        switched = {"module switched off": 0, "refresh token, module switched off": 401}
        cases = [replace(c, by="rust", expect=switched[c.name]) if c.name in switched else c for c in cases]
    reader = route["reader"]
    if reader and route["permission"] and not route["anonymous"] and not allowed("viewer", route["permission"]):
        # Without the permission nobody gets as far as the reader.
        cases = [replace(c, expect=403) if c.who == "viewer" and c.claims else c for c in cases]
    fitting = for_route(route, for_readers(cases, reader, stand_in=True) + for_readers(roles, reader))
    # Python takes these where the body is optional. It answers them in any case.
    fitting = [replace(c, expect=0) if c.name in NO_BODY and c.expect == 422 else c for c in fitting]
    # Without a form in the body Python answers an upload. The form is up to the cases of the module.
    return [replace(case, expect=0, by="python") for case in fitting] if route["upload"] else fitting


def names(text: str) -> list[str]:
    return [name for name in text.split(",") if name]


def part(text: str) -> tuple[int, int]:
    number, parts = (int(value) for value in text.split("/"))
    if not 1 <= number <= parts:
        raise ValueError(text)
    return number, parts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--python", default="http://127.0.0.1:8000", help="address of the running Python server")
    parser.add_argument("--server", required=True, help="path of the oe-server binary")
    parser.add_argument("--only", type=names, help="compare these modules, separated by commas: a quick run")
    parser.add_argument("--time", type=names, help="time the routes of these modules only")
    parser.add_argument("--part", type=part, help="compare one part, such as 1/3; with --only that part of each module")
    parser.add_argument("--after", type=Path, help="wait for this file before the timing")
    parser.add_argument("--exchange", type=Path, help="where the workers of a quick run tell each other what succeeded")
    parser.add_argument("--no-cases", dest="cases", action="store_false", help="only time")
    parser.add_argument("--no-timing", dest="timing", action="store_false", help="only compare")
    parser.add_argument("--scale", type=int, default=1000, help="rows to seed where volume matters")
    parser.add_argument("--rounds", type=int, default=48, help="requests per side and route for the timing")
    parser.add_argument("--report", help="write the result as JSON to this file")
    parser.add_argument("--python-pid", type=int, help="process id of the Python server, to report its memory")
    args = parser.parse_args()
    try:
        args.server = str(Path(args.server).resolve())
        write_registries(Path(args.server).with_name("registries"))
        return asyncio.run(compare(args))
    except (Setup, KeyError) as exc:
        print(f"cannot compare: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
