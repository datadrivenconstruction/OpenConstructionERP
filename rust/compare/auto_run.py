"""Ask every read route with generated requests.

    python rust/compare/auto_run.py --python http://127.0.0.1:8000 --log python.log --report report.json

asks Python twice, with half of all rows moved in between, and reports per route what answered with
data, what changes by itself and what failed with a 500. The database is the one `auto_data.py`
prepared. `compare.py --auto` sends the same requests of the ported routes to Python and to Rust.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import sys
import time
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

import asyncpg
import httpx

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parents[1] / "backend")]

import auto_cases  # noqa: E402
from auto_data import GENERATED, OWNER, database, fixed_world  # noqa: E402
from kit import Case, World  # noqa: E402

AT_ONCE = 6
STAMP = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d(:\d\d(\.\d+)?)?(Z|[+-]\d\d:?\d\d)?")
ANY_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class Sender:
    def __init__(self, base: Any, world: World, client: httpx.AsyncClient) -> None:
        self.base, self.world, self.client = base, world, client
        self.gate = asyncio.Semaphore(AT_ONCE)

    def headers(self, request: auto_cases.Request) -> dict[str, str]:
        case = Case(request.name, request.path, who=request.who, headers=dict(request.headers))
        return self.base.request_headers(case, self.world)

    async def __call__(
        self, request: auto_cases.Request, client: httpx.AsyncClient | None = None
    ) -> httpx.Response | None:
        """The answer, or None when there is none within half a minute."""
        async with self.gate:
            try:
                return await asyncio.wait_for(
                    (client or self.client).get(request.path, headers=self.headers(request)), 30
                )
            except (TimeoutError, httpx.HTTPError):
                return None


async def world_of(url: str) -> World:
    db = await asyncpg.connect(url)
    world = fixed_world(World(db, 0))
    owner = await db.fetchval("SELECT id::text FROM oe_users_user WHERE email = $1", OWNER)
    if owner is None:
        raise SystemExit("the demo is not seeded: run auto_data.py on a database with the demo")
    world.people["owner"] = owner
    return world


async def prepare(
    world: World, send: Sender, wanted: list[auto_cases.Route], every: list[auto_cases.Route], limit: int
) -> tuple[dict[str, auto_cases.Found], dict[str, list[auto_cases.Request]]]:
    """Find ids, lists before what hangs below them, then write the requests of the wanted routes."""
    ids = auto_cases.Ids(world.db)
    await ids.load()
    demo = await world.db.fetch(
        "SELECT id::text FROM oe_projects_project WHERE owner_id = $1 ORDER BY name", world.people["owner"]
    )
    ids.projects = [row["id"] for row in demo] + [world.projects["shared"], world.projects["own"]]
    modules = {route.module for route in wanted}
    near = [route for route in every if route.module in modules]
    near.sort(key=lambda route: (len(route.path_names), route.path.count("/"), route.path))
    found: dict[str, auto_cases.Found] = {}
    for turn in (0, 1):
        for route in near:
            if turn == 0 or not found[route.path].full:
                found[route.path] = await auto_cases.look(ids, route, send)
    return found, {route.path: await auto_cases.requests(ids, route, found[route.path], limit) for route in wanted}


async def shuffle(db: asyncpg.Connection) -> None:
    """Move every other row to the end of its table, so that rows of an equal sort key change places."""
    tables = await db.fetch(
        "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' AND column_name = 'id'"
    )
    for row in tables:
        name = row["table_name"]
        try:
            await db.execute(f'UPDATE "{name}" SET id = id WHERE hashtext(id::text) % 2 = 0')  # noqa: S608
        except asyncpg.PostgresError as exc:
            print(f"not shuffled: {name}: {exc}", file=sys.stderr)


def changed(first: httpx.Response, second: httpx.Response) -> str:
    """How two answers to one request differ, or nothing."""
    if first.status_code != second.status_code:
        return "status"
    if first.content == second.content:
        return ""
    try:
        one, two = first.json(), second.json()
    except ValueError:
        return "bytes of a file"
    if auto_cases.canon(one) == auto_cases.canon(two):
        return "order"

    def masked(value: Any) -> str:
        return ANY_ID.sub("(id)", STAMP.sub("(time)", json.dumps(auto_cases.canon(value), sort_keys=True)))

    return "time or new id" if masked(one) == masked(two) else "value"


def sort_sites(route: auto_cases.Route) -> list[str]:
    """Where this route sorts by a last key that is not unique, as file:line."""
    import ast

    import port

    found = []
    try:
        reached = port.reach(route.endpoint)
        for function, tree in reached.functions.items():
            scope = port.Scope(function, tree, port.owner_of(function))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "order_by":
                    alone = ast.Module([ast.Expr(node)], [])
                    if any(sign.startswith("sorts by") for sign in port.query_signs(scope, alone)):
                        file = Path(function.__code__.co_filename).as_posix()
                        found.append(f"backend/{file.partition('/backend/')[2]}:{node.lineno}")
    except Exception as exc:  # noqa: BLE001 - a hint only
        found.append(f"not read: {exc}")
    return sorted(set(found))


async def trace(send: Sender, request: auto_cases.Request, log: Path | None) -> dict[str, str]:
    """Ask once more, alone, and read what Python writes while it fails."""
    before = log.stat().st_size if log else 0
    answer = await send(request)
    if answer is None or answer.status_code != 500:
        return {"error": "a 500 that did not come again", "where": ""}
    await asyncio.sleep(0.5)
    if not log:
        return {"error": answer.text[:200], "where": ""}
    with log.open("rb") as file:
        file.seek(before)
        told = file.read().decode("utf-8", "replace")
    frames = re.findall(r'File "[^"]*?(backend[\\/]app[\\/][^"]+)", line (\d+), in (\w+)', told)
    errors = list(re.finditer(r"^(?:[\w.]+\.)?\w*(?:Error|Exception|Invalid\w*|Exit)\b.*$", told, re.MULTILINE))
    where = f"{frames[-1][0]}:{frames[-1][1]} {frames[-1][2]}" if frames else ""
    # The lines after it name the field and the value, for a validation error.
    said = told[errors[-1].start() :].split("\n")[:7] if errors else [told.strip()[-200:]]
    return {"error": " | ".join(line.strip() for line in said)[:600], "where": where}


async def without_generated(db: asyncpg.Connection) -> None:
    """Remove every generated row, to tell a fault of the demo from one that needs such a row."""
    await db.execute("SET session_replication_role = replica")
    tables = await db.fetch(
        "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' AND column_name = 'id'"
    )
    for row in tables:
        try:
            await db.execute(f'DELETE FROM "{row["table_name"]}" WHERE id::text LIKE $1', f"{GENERATED}%")  # noqa: S608
        except asyncpg.PostgresError as exc:
            print(f"rows left in {row['table_name']}: {exc}", file=sys.stderr)


def reason(route: auto_cases.Route, found: auto_cases.Found, statuses: Counter[int]) -> str:
    """Why no request of the route answered with data."""
    if statuses[0] == sum(statuses.values()):
        return "no answer within 30 seconds"
    if found.status == 200:
        return "the answer is empty: no row of the database matches, or the route is empty by design"
    if found.status == 404:
        missing = [name for name, value in found.values.items() if value == auto_cases.UNKNOWN]
        return f"404: no row found for {', '.join(missing)}" if missing else f"404: {found.detail[:120]}"
    return f"{found.status}: {found.detail[:120]}" if found.status else "no answer within 30 seconds"


async def sweep(args: argparse.Namespace, base: Any) -> int:
    logging.getLogger("httpx").setLevel(logging.WARNING)
    started = time.monotonic()
    world = await world_of(database())
    every = auto_cases.routes()
    wanted = [r for r in every if not args.modules or r.module in args.modules.split(",")]
    async with httpx.AsyncClient(base_url=args.python, timeout=30) as client:
        send = Sender(base, world, client)
        found, made = await prepare(world, send, wanted, every, args.per_route)
        print(
            f"{len(wanted)} routes, {sum(map(len, made.values()))} requests, ids found in {time.monotonic() - started:.0f} s"
        )
        flat = [(path, request) for path, listed in made.items() for request in listed]
        first = await asyncio.gather(*(send(request) for _, request in flat))
        print(f"first pass after {time.monotonic() - started:.0f} s")
        await shuffle(world.db)
        second = await asyncio.gather(*(send(request) for _, request in flat))
        print(f"second pass after {time.monotonic() - started:.0f} s")

        per: dict[str, dict[str, Any]] = {
            r.path: {"module": r.module, "name": r.name, "path": r.path, "requests": 0, "answered_with_data": 0}
            for r in wanted
        }
        statuses: dict[str, Counter[int]] = {r.path: Counter() for r in wanted}
        moved: dict[str, dict[str, str]] = {}
        broken: dict[str, auto_cases.Request] = {}
        for (path, request), one, two in zip(flat, first, second, strict=True):
            row = per[path]
            row["requests"] += 1
            row["answered_with_data"] += one is not None and auto_cases.meaningful(one)
            statuses[path][one.status_code if one is not None else 0] += 1
            if one is None or two is None:
                continue
            if 500 in (one.status_code, two.status_code):
                broken.setdefault(path, request)
            elif how := changed(one, two):
                moved.setdefault(path, {}).setdefault(how, request.path)
        log = Path(args.log) if args.log else None
        faults = []
        for path, request in broken.items():
            fault = await trace(send, request, log)
            fault |= {"route": path, "request": request.path, "case": request.name}
            faults.append(fault)
        await without_generated(world.db)
        for fault, request in zip(faults, broken.values(), strict=True):
            answer = await send(request)
            fault["on_demo_alone"] = answer is not None and answer.status_code == 500

    routes = []
    for route in wanted:
        row = per[route.path]
        row["statuses"] = {str(k): v for k, v in sorted(statuses[route.path].items())}
        if not row["answered_with_data"]:
            row["reason"] = reason(route, found[route.path], statuses[route.path])
        if how := moved.get(route.path):
            row["changes_by_itself"] = how
            if "order" in how or "value" in how:
                row["unstable_sort_at"] = sort_sites(route)
        routes.append(row)
    with_data = sum(1 for row in routes if row["answered_with_data"])
    totals = {
        "routes": len(routes),
        "with_data": with_data,
        "without_data": len(routes) - with_data,
        "requests": len(flat),
        "answered_with_data": sum(row["answered_with_data"] for row in routes),
        "change_by_themselves": dict(Counter(how for row in moved.values() for how in row)),
        "routes_with_500": len(faults),
        "seconds": round(time.monotonic() - started),
    }
    Path(args.report).write_text(
        json.dumps({"totals": totals, "faults": faults, "routes": routes}, indent=1, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(totals))
    for fault in faults:
        print(f"500  {fault['route']}  {fault['where']}  {fault['error'][:150]}")
    return 0


async def against(args: argparse.Namespace, base: ModuleType) -> int:
    """`compare.py --auto`: the generated requests of the ported routes, sent to Python and to Rust."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    world = await world_of(database())
    ported = [route for route in base.every_route(args.server) if route["method"] == "GET"]
    every = auto_cases.routes()
    wanted = [r for r in every if any(r.matches(route["path"]) for route in ported)]
    off = [route for route in ported if route["state"] == "off"]
    # The writes as well: the start waits until every route oe-server owns is answered by it.
    on = ",".join(f"{r['module']}.{r['name']}" for r in base.every_route(args.server) if r["state"] == "off")
    if lost := [route["path"] for route in ported if not any(r.matches(route["path"]) for r in every)]:
        print(f"not among the Python routes, so without generated requests: {lost}")
    process, address = await base.start(args.server, args.python, on)
    different: dict[str, list[str]] = {}
    unstable: dict[str, str] = {}
    cases = as_rust = with_data = 0
    covered: set[str] = set()
    try:
        async with (
            httpx.AsyncClient(base_url=args.python, timeout=60) as python,
            httpx.AsyncClient(base_url=address, timeout=60) as rust,
        ):
            send = Sender(base, world, python)
            _, made = await prepare(world, send, wanted, every, args.per_route)
            for path, listed in made.items():
                for request in listed:
                    one = await send(request)
                    two = await send(request, rust)
                    if one is None or two is None:
                        continue
                    cases += 1
                    by_rust = two.headers.get(base.MARK) == "rust"
                    as_rust += by_rust
                    if by_rust and auto_cases.meaningful(two):
                        with_data += 1
                        covered.add(path)
                    case = Case(request.name, request.path, who=request.who, headers=dict(request.headers))
                    found = base.differences(case, one, two)
                    if not found:
                        continue
                    again = await send(request)
                    if again is not None and base.differences(case, one, again):
                        unstable.setdefault(path, f"{request.name}: {changed(one, again)}: {request.path}")
                        continue
                    who = request.who or "no sign-in"
                    text = f"{request.path}  [{request.name}, {who}]" + "".join(f"\n      {t}" for _, t in found)
                    if one.content != two.content:
                        pairs = enumerate(zip(one.content, two.content, strict=False))
                        at = next((i for i, (a, b) in pairs if a != b), min(len(one.content), len(two.content)))
                        near = slice(max(0, at - 80), at + 80)
                        text += f"\n      first difference at byte {at}: python {one.content[near]!r}"
                        text += f"\n      {'':{len(str(at))}}                          rust {two.content[near]!r}"
                    different.setdefault(path, []).append(text)
    finally:
        process.kill()
        await world.db.close()
    off_paths = {r.path for r in wanted if any(r.matches(route["path"]) for route in off)}
    failing = different.keys() - off_paths
    for path, texts in different.items():
        print(f"{'DIFFERENT' if path in failing else 'DIFFERENT, route is off'}  {path}: {len(texts)} requests")
        for text in texts[:3]:
            print(f"    {text}")
    for path, text in unstable.items():
        print(f"UNSTABLE, Python differs from itself  {path}  {text}")
    none = sorted(set(made) - covered)
    for path in none:
        print(f"no generated success with data came from Rust  {path}")
    totals = {
        "ported_routes": len(wanted),
        "requests": cases,
        "answered_by_rust": as_rust,
        "with_data": with_data,
        "routes_without_data": len(none),
        "routes_different": len(failing),
        "off_routes_different": len(different) - len(failing),
        "routes_unstable": len(unstable),
    }
    print(json.dumps(totals))
    if args.report:
        report = {"totals": totals, "different": different, "unstable": unstable, "without_data": none}
        Path(args.report).write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return 1 if failing or not as_rust else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--python", default="http://127.0.0.1:8000", help="address of the running Python server")
    parser.add_argument("--report", required=True, help="write the result as JSON to this file")
    parser.add_argument("--log", help="the output of the Python server, to say where a 500 comes from")
    parser.add_argument("--modules", help="only these modules, comma separated")
    parser.add_argument("--per-route", type=int, default=auto_cases.PER_ROUTE, help="most requests of one route")
    args = parser.parse_args()
    import compare

    return asyncio.run(sweep(args, compare))


if __name__ == "__main__":
    sys.exit(main())
