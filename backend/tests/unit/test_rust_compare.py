"""The comparison of the two servers takes out what is new in every request, and nothing else."""

import asyncio
import contextlib
import json
import os
import re
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

os.environ.setdefault("JWT_SECRET", "x" * 40)
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "rust" / "compare"))

import choose
import compare
import complete
import kit
import standin
import workers
import writes

PACKAGE, NOTE = "oe_tendering_package", "oe_tendering_clarification"
OLD = "6a2c0000-0000-4000-8000-000000000800"
ONE, TWO = "3560515a-dae2-4f92-b486-06a288f84ace", "55254fcd-08b8-4726-83b6-ae5ab0fb6937"


def row(*values: str | None) -> str:
    """A row in the text form of PostgreSQL."""
    quoted = ["" if v is None else '"' + v.replace("\\", "\\\\").replace('"', '""') + '"' for v in values]
    return f"({','.join(quoted)})"


@pytest.fixture
def watch() -> writes.Watch:
    watch = writes.Watch(None)
    for name, columns in ((PACKAGE, ["id", "metadata", "updated_at"]), (NOTE, ["id", "addendum_id", "updated_at"])):
        watch.tables[name] = writes.Table(columns, columns, {"id": "uuid"})
    return watch


def package(*ids: str, title: str = "a") -> str:
    return row("p", json.dumps({"addenda": [{"id": id, "title": title} for id in ids]}), None)


def promoted(new: str, link: str | None = None, title: str = "a") -> list[writes.Change]:
    """An addendum inside the package, and the question that points to it."""
    return [
        writes.Change(PACKAGE, "UPDATE", package(OLD), package(OLD, new, title=title)),
        writes.Change(NOTE, "UPDATE", row("q", None, None), row("q", link or new, None)),
    ]


def told(watch: writes.Watch, changes: list[writes.Change]) -> tuple[dict[str, int], str]:
    plain = watch.without_new(changes, datetime.now(UTC))
    return watch.told(changes, plain), plain(json.dumps({"id": changes[1].new}))


def test_a_delivery_and_its_result_are_one_row_where_only_the_end_counts() -> None:
    named = {"INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1, "UPDATE oe_crm_lead": 1}
    assert writes.as_counted(named, False) == named
    assert writes.as_counted(named, True) == {"INSERT oe_integrations_delivery": 1, "UPDATE oe_crm_lead": 1}


@pytest.mark.parametrize("named", [True, False])
def test_a_body_that_names_rows_of_a_project_goes_with_its_own_record(named: bool) -> None:
    """A copy of the record would not have them, so both servers would refuse the good case."""
    world = SimpleNamespace(people={}, projects={"own": "p"}, objects={"plan_id_own": "a"})
    if named:
        world.objects["line_id_own"] = "b"
    path = "/plans/{plan_id}/lines"
    route = {"method": "POST", "path": path, "project": "member", "record": True, "example": {"of": "{line_id}"}}
    held = standin.StandIns(world, (), {}).held(route, kit.project_path(route), "own")
    assert held == ("/plans/{plan_id_own}/lines" if named else None)


@pytest.mark.parametrize("heard", [True, False])
def test_an_event_is_heard_under_its_own_id(watch: writes.Watch, heard: bool) -> None:
    """The record it tells of may be an event as well, and its id stands first."""
    for name, columns in ((writes.OUTBOX, ["id", "event_name", "object_key"]), (writes.DELIVERY, ["payload"])):
        watch.tables[name] = writes.Table(columns, columns, {})
    payload = json.dumps({"data": {"event_id": OLD}, "event": "clock", "event_id": ONE if heard else TWO})
    changes = [
        writes.Change(writes.OUTBOX, "INSERT", None, row(ONE, "clock", "clock:1")),
        writes.Change(writes.DELIVERY, "INSERT", None, row(payload)),
    ]
    assert watch.not_heard(changes) == ([] if heard else [f"the events ['{ONE}'] of clock:1 were heard as []"])


def test_an_id_made_inside_a_json_list_is_new_wherever_it_stands(watch: writes.Watch) -> None:
    assert told(watch, promoted(ONE)) == told(watch, promoted(TWO))


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(promoted(TWO, title="b"), id="another title"),
        pytest.param(promoted(TWO, link=ONE), id="a link to something else"),
        pytest.param(promoted(OLD), id="an id that was there before"),
        pytest.param(promoted("no id"), id="no id"),
        pytest.param(promoted(TWO)[:1] * 2, id="no link"),
    ],
)
def test_another_entry_or_link_is_still_a_difference(watch: writes.Watch, other: list[writes.Change]) -> None:
    assert told(watch, promoted(ONE)) != told(watch, other)


def test_ids_in_other_lists_and_tables_stay(watch: writes.Watch) -> None:
    changes = [writes.Change(PACKAGE, "UPDATE", row("p", "{}", None), row("p", json.dumps({"x": [{"id": ONE}]}), None))]
    assert ONE in watch.without_new(changes, datetime.now(UTC))(ONE)


def test_a_row_written_just_before_the_request_keeps_its_time(watch: writes.Watch) -> None:
    since = datetime.now(UTC)
    plain = watch.without_new([], since)
    before = (since - timedelta(milliseconds=300)).replace(microsecond=160206).isoformat()
    before = before if datetime.fromisoformat(before) < since else (since - timedelta(seconds=1)).isoformat()
    assert plain(before) == before
    assert plain(datetime.now(UTC).isoformat()) == "(nowT)+00:00"
    assert plain((since - timedelta(seconds=1)).replace(microsecond=0).isoformat()) == "(nowT)+00:00"


def test_a_time_counted_from_now_needs_its_distance(watch: writes.Watch) -> None:
    day, since = timedelta(days=1), datetime.now(UTC)
    plain = watch.without_new([], since, later=day)
    at = [(since + day - timedelta(seconds=s)).replace(microsecond=0).isoformat() for s in (0, 5, 3600)]
    assert plain(at[0]) == "(now + 1 day, 0:00:00T)+00:00"
    assert plain(at[1]) == at[1]
    assert plain(at[2]) == at[2]
    assert watch.without_new([], since)(at[0]) == at[0]


ROUTE = {
    "method": "DELETE",
    "path": "/seals/{seal_id}",
    "body": False,
    "example": None,
    "anonymous": False,
    "permission": None,
    "project": None,
    "reader": None,
    "upload": False,
}


def answer(status: int, by: str = "rust") -> httpx.Response:
    return httpx.Response(status, headers={compare.MARK: by}, json={})


def test_a_route_that_always_refuses_is_compared_by_that_refusal() -> None:
    route = {**ROUTE, "always": 409}
    cases = {case.name: case for case in compare.general_cases(route, "/seals/x", set())}
    page = cases["a page of an allowed origin"]
    assert page.expect == 409
    assert cases["no token"].expect == 401
    assert compare.expectations(page, answer(409)) == []
    assert compare.expectations(page, answer(204))
    assert compare.expectations(page, answer(409, "python"))
    assert page in compare.good_cases(route, cases.values())
    assert page not in compare.good_cases(ROUTE, cases.values())


def test_only_the_declared_refusal_counts_as_compared() -> None:
    run = compare.Run(SimpleNamespace(db=None), None, None, [{**ROUTE, "always": 409, "state": "on"}])
    assert run.always(kit.Case("x", "/seals/x", method="DELETE")) == 409
    assert run.always(kit.Case("x", "/seals/x", method="PATCH")) is None
    assert run.always(kit.Case("x", "/other/x", method="DELETE")) is None


def test_python_says_whether_a_body_is_needed() -> None:
    route = {**ROUTE, "method": "POST", "path": "/x", "body": True, "example": {"a": 1}}
    cases = {case.name: case for case in compare.general_cases(route, "/x", set())}
    for name in kit.NO_BODY:
        assert compare.expectations(cases[name], answer(200, "python")) == []
        assert compare.expectations(cases[name], answer(200, "rust"))
        assert compare.differences(cases[name], answer(200), answer(422))
    assert cases["a body that is no JSON"].expect == 422
    assert cases["no body, no token"].expect == 401


def test_the_owner_of_the_project_in_the_path_is_a_reader() -> None:
    assert kit.OWNERS == {
        "shared": "ben", "own": "lead", "mine": "ann", "foreign": "ben", "company": "ben", "archived": "lead"
    }  # fmt: skip
    reader = kit.Reader(("superuser",), by="rust", owner=True)
    asked = [("lead", "own"), ("lead", "company"), ("manager", "shared"), ("admin", "foreign"), ("superuser", "shared")]
    cases = [kit.Case("x", f"/p/{{{project}}}/entity", who=who) for who, project in asked]
    assert [case.expect for case in kit.for_readers(cases, reader)] == [200, 403, 403, 200, 200]
    assert not kit.Reader(()).allows("lead", "/p/{own}")


def test_a_countdown_may_be_a_second_apart() -> None:
    case = kit.Case("x", "/x")

    def found(python: str, rust: str) -> list[tuple[str, str]]:
        answers = (httpx.Response(200, content=text, headers={"content-length": "9"}) for text in (python, rust))
        return compare.differences(case, *answers, countdown="left")

    assert found('[{"left":9},{"left":5}]', '[{"left":8},{"left":5}]') == []
    assert found('[{"left":9},{"left":5}]', '[{"left":8},{"left":3}]')
    assert found('[{"left":9}]', '[{"left":9},{"left":9}]')
    assert found('{"right":9}', '{"right":8}')


def test_the_moment_of_an_object_inside_the_answer() -> None:
    now = datetime.now(UTC).replace(microsecond=5).isoformat()
    old = "2026-01-01T00:00:00+00:00"
    body = '{"layers":[{"created_at":"%s"}],"anchor":{"meta":{"a":1},"created_at":"%s","updated_at":"%s"}}'
    plain = compare.without_moment((body % (now, now, now)).encode(), "anchor.created_at", "updated_at").decode()
    assert plain.count(now) == 1
    assert plain.startswith('{"layers":[{"created_at":"' + now)
    aged = (body % (old, old, old)).encode()
    assert compare.without_moment(aged, "anchor.created_at", "updated_at") == aged


def test_a_drawn_value_may_change_the_length_of_a_body_and_nothing_else() -> None:
    def found(python: str, rust: str, random: str, length: int | None = None) -> list[tuple[str, str]]:
        case = kit.Case("x", "/x", random=random)
        sent = [httpx.Response(200, content=text) for text in (python, rust)]
        if length:
            sent[1].headers["content-length"] = str(length)
        plain = [compare.blurred(str, random or "nothing")] * 2
        return compare.differences(case, *sent, without_new=plain)

    drawn = r'(?<="ms":)[0-9.]+'
    assert found('{"ms":0.2,"a":1}', '{"ms":0.17,"a":1}', drawn) == []
    assert found('{"ms":0.2,"a":1}', '{"ms":0.17,"a":2}', drawn)
    assert found('{"ms":0.2,"a":1}', '{"ms":0.17,"a":1}', "")
    assert found('{"ms":0.2,"a":1}', '{"ms":0.17,"a":1}', drawn, length=3)


def test_only_the_columns_of_a_job_are_not_the_requests() -> None:
    watch = writes.Watch(None)
    table, columns = "oe_finance_invoice_mailbox", ["id", "enabled", "last_polled_at", "last_error", "updated_at"]
    watch.tables[table] = writes.Table(columns, columns, {"id": "uuid"})
    old = row("m", "t", "1", None, "1")
    assert watch.is_background(writes.Change(table, "UPDATE", old, row("m", "t", "2", "down", "2")))
    assert not watch.is_background(writes.Change(table, "UPDATE", old, row("m", "f", "2", None, "2")))
    assert not watch.is_background(writes.Change(table, "DELETE", old, None))


def test_a_drawn_key_is_named_only_in_the_columns_made_by_the_server() -> None:
    watch = writes.Watch(None)
    key, known = "ab" * 16, "cd" * 16
    watch.tables["oe_photos_site_walk"] = writes.Table(["id", "route_key"], [], {"id": "uuid"})
    new = [writes.Change("oe_photos_site_walk", "INSERT", None, row(str(i), k)) for i, k in ((8, key), (9, known))]
    plain = watch.without_new(new, datetime.now(UTC), frozenset({known}))
    assert key not in plain(key)
    assert plain(known) == known


@pytest.mark.parametrize(("counts", "wrong"), [((1, 2), False), ((1, 1), True)])
def test_requests_at_once_without_a_body(counts: tuple[int, ...], wrong: bool) -> None:
    class Watch:
        async def start(self) -> None: ...

        async def finish(self) -> list[writes.Change]:
            return []

        def net(self, changes: list[writes.Change]) -> list[writes.Change]:
            return changes

    left = iter(counts)

    async def request(*_: object, json: object, **__: object) -> httpx.Response:
        assert json is None
        return httpx.Response(200, json={"count": next(left)}, headers={compare.MARK: "rust"})

    run = compare.Run.__new__(compare.Run)
    run.watch, run.rust = Watch(), SimpleNamespace(request=request)
    case = kit.Case(
        "x", "/x", method="POST", alone=(200, 200), leaves={}, check=lambda all_: len({a["count"] for a in all_}) == 2
    )
    assert bool(asyncio.run(run.only_rust(case, "/x", {}))) is wrong


@pytest.mark.parametrize("broken", [False, True])
def test_what_a_borrowed_preparation_changes_is_taken_back(broken: bool) -> None:
    """The notes ignore this script, so they have to be on while the preparation runs, and only then."""
    table = {"a", "b"}
    notes: list[str] = []
    noting = False

    class Watch:
        async def start(self) -> None:
            notes.clear()

        @contextlib.asynccontextmanager
        async def noting(self) -> AsyncIterator[None]:
            nonlocal noting
            noting = True
            try:
                yield
            finally:
                noting = False

        async def taken(self) -> list[str]:
            return list(notes)

        async def undo(self, changes: list[str]) -> None:
            table.update(changes)

    async def empty(_: object) -> None:
        for one in sorted(table):
            table.remove(one)
            if noting:
                notes.append(one)
            if broken:
                raise LookupError(one)

    async def compared(*_: object) -> None:
        assert table == set()
        assert not noting

    run = compare.Run.__new__(compare.Run)
    faults: list[list[str]] = []
    run.world, run.watch, run.compare = None, Watch(), compared
    run.record = lambda _, lines: faults.append(lines)
    asyncio.run(run.case("x", kit.Case("x", "/x", before=empty, borrowed=True)))
    assert table == {"a", "b"}
    assert not noting
    assert len(faults) == broken


def test_the_base_is_the_branch_committed_to_last_whatever_its_name() -> None:
    lines = [
        "2026-12-30T05:25:39Z aaa wip/rust-base-20261229",
        "2027-01-02T09:52:09+01:00 bbb wip/rust-base-9-current",
        "2027-01-02T09:30:00Z ccc wip/rust-base-16-20270102",
    ]
    assert choose.newest(lines) == "ccc wip/rust-base-16-20270102"
    assert choose.newest(["", lines[0]]) == "aaa wip/rust-base-20261229"
    assert choose.newest([]) == ""


def test_a_list_of_an_event_without_an_order_is_compared_by_what_is_in_it() -> None:
    other_event = json.dumps({"event": "x", "data": {"lines": ["b", "a"]}})
    assert writes.sets_in_order(other_event) == other_event
    one, other = (
        json.dumps({"data": {"affected_user_ids": ids, "kept": ["b", "a"]}}) for ids in (["b", "a"], ["a", "b"])
    )
    assert writes.sets_in_order(one) == writes.sets_in_order(other) == other


def test_what_failed_says_where() -> None:
    def broken() -> None:
        raise TypeError("x")

    try:
        broken()
    except TypeError as exc:
        # This file is no part of the comparison.
        assert compare.place_of(exc) == ""
    try:
        kit.for_project(None, "{own}")
    except TypeError as exc:
        assert re.fullmatch(r"kit.py:\d+ for_project", compare.place_of(exc))


@pytest.mark.parametrize("heavy", [[], ["too much"]])
def test_the_cases_count_without_the_reports_of_the_timing(
    heavy: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    route = {"method": "GET", "path": "/x", "module": "x"}
    report = {
        "compared": {"GET /x": 1},
        "timed": [],
        "different": [],
        "cases": 1,
        "by_module": {"x": {"compared": 1, "different": 0, "off": 0}},
        "heavy": heavy,
    }
    for name, content in (("routes.json", [route]), ("part-1.json", report)):
        (tmp_path / name).write_text(json.dumps(content), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["complete.py", "routes.json", "part-1.json", "timing-1.json"])
    assert complete.main() == 1
    told = capsys.readouterr().out
    assert "FAILED  timing-1.json: no such report" in told
    assert f"1 failures, {len(heavy)} over the memory limit" in told


def test_the_pieces_of_a_module_have_every_case_once() -> None:
    heavy = [at % 3 == 0 for at in range(23)]
    pieces = [compare.owned(f"{number}/4", heavy) for number in range(1, 5)]
    assert all(sum(here) == 1 for here in zip(*pieces, strict=True))
    for kind in (True, False):
        sizes = [sum(here for here, is_heavy in zip(piece, heavy, strict=True) if is_heavy is kind) for piece in pieces]
        assert max(sizes) - min(sizes) <= 1
    assert all(compare.owned("all", heavy))


def test_the_workers_of_a_quick_run_open_every_route_together() -> None:
    every = [
        {"module": module, "name": f"{method}_{state}".lower(), "method": method, "state": state}
        for module in "abcde"
        for method in ("GET", "POST")
        for state in ("on", "off")
    ]
    names = {compare.name_of(route) for route in every}
    opened: set[str] = set()
    for number in range(6):
        on, writes, off = compare.switches(every, lambda at, module, number=number: module == "b" or at % 6 == number)
        named = set(on.split(",")) | set(writes.split(","))
        by_default = {compare.name_of(r) for r in every if r["method"] == "GET" and r["state"] == "on"}
        now = (named | by_default) - set(off.split(",")) - {""}
        assert {name for name in names if name.startswith("b.")} <= now
        assert now == {compare.name_of(r) for at, r in enumerate(every) if r["module"] == "b" or at % 6 == number}
        opened |= now
    assert opened == names


def test_a_quick_run_opens_what_its_checks_ask() -> None:
    every = [
        {"method": "GET", "path": compare.SHORT, "module": "notifications"},
        {"method": "GET", "path": "/api/v1/rfi/{rfi_id}", "module": "rfi"},
        {"method": "GET", "path": "/api/v1/ncr/", "module": "ncr"},
        {"method": "GET", "path": "/api/v1/risk/", "module": "risk"},
    ]
    cases = [compare.Case("own", "/api/v1/ncr/"), compare.Case("other", "/api/v1/rfi/{one}?a=1")]
    files = {"ncr": SimpleNamespace(CASES=cases)}
    assert compare.visits([every[2]], every, files) == {"notifications", "rfi"}


def test_an_empty_body_has_no_order() -> None:
    assert compare.as_sets(b"") == b""
    assert compare.as_sets(b"[2, 1]") == compare.as_sets(b"[1, 2]")


def test_the_number_of_cases_is_on_disk_after_each_case(tmp_path: Path) -> None:
    count = compare.Count(tmp_path / "part-3.json")
    for name in ("ncr", "ncr", "rfi"):
        count.add(name)
    assert json.loads((tmp_path / "asked-3.json").read_text(encoding="utf-8")) == {"ncr": 2, "rfi": 1}
    assert [path.name for path in tmp_path.iterdir()] == ["asked-3.json"]
    compare.Count(None).add("ncr")
    compare.Count(tmp_path / "report.json").add("ncr")
    assert not (tmp_path / "report.json").exists()


def test_a_route_needs_every_piece_of_its_module() -> None:
    routes = [{"method": "GET", "path": "/a", "module": "m"}]

    def found(*pieces: str, successes: int = 1) -> list[str]:
        report = {"compared": {"GET /a": successes}, "timed": [], "different": []}
        return complete.missing(routes, [report | {"pieces": {"m": piece}} for piece in pieces], timed_too=False)

    assert found("1/4", "3/4", "2/4", "4/4") == []
    assert found("all") == []
    assert found("1/4", "3/4", "4/4")
    assert found("1/2", "1/2")
    assert found()
    assert found("1/2", "2/2", successes=0)
    assert found("first", "second") == []
    assert found("first", "first")


def test_the_workers_of_a_quick_run_ask_what_one_piece_would() -> None:
    plan = {"m": {"GET /a  [x]": 2, "GET /a  [y]": 1}}

    def wrong(*asked: dict[str, int], followed: tuple[str, ...] = ("m.read",)) -> list[str]:
        reports = [{"plan": plan, "asked": {"m": one}, "followed": []} for one in asked]
        reports[0]["followed"] = list(followed)
        return workers.whole(reports, {"m.read"})[0]

    assert wrong({"GET /a  [x]": 1}, {"GET /a  [x]": 1, "GET /a  [y]": 1}) == []
    assert wrong({"GET /a  [x]": 1}, {"GET /a  [x]": 1})
    assert wrong({"GET /a  [x]": 1}, {"GET /a  [x]": 2, "GET /a  [y]": 1})
    assert wrong({"GET /a  [x]": 2, "GET /a  [y]": 1}, {}, followed=())
