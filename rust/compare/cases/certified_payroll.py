"""Certified payroll registers: determinations with their classifications, assignments, weeks,
and the writes on the first three."""

from datetime import UTC, datetime
from typing import Any

from kit import Case, World

TABLES = [
    "oe_certpay_line",
    "oe_certpay_week",
    "oe_certpay_assignment",
    "oe_certpay_classification",
    "oe_certpay_determination",
]
ROOT = "/api/v1/certified-payroll/projects/"
WEEK = "/api/v1/certified-payroll/weeks/"
DETERMINATION = "/api/v1/certified-payroll/determinations/"
NOBODY = "00000000-0000-4000-8000-000000000000"
BASE = {
    WEEK + "{week_id}": WEEK + "{certpay_week}",
    DETERMINATION + "{determination_id}": DETERMINATION + "{certpay_determination}",
}


def at(day: int) -> datetime:
    return datetime(2026, 5, day, 8, 0, 0, 120 if day % 2 else 0, tzinfo=UTC)


async def seed(world: World) -> None:
    project = world.projects["shared"]
    classes = []
    for day, authority, identifier in ((1, "state", "CA-7"), (2, "federal", "TX-20"), (3, "federal", "TX-10")):
        determination = await world.add(
            "oe_certpay_determination",
            project_id=project,
            authority=authority,
            identifier=identifier,
            title=f"Löhne {day}",
            determination_method="published_schedule" if day == 1 else None,
            effective_date="2026-01-01" if day == 1 else None,
            currency="USD",
            locked=day == 2,
            created_at=at(day),
            metadata='{"b": 1, "a": [1.5, null]}' if day == 1 else "{}",
        )
        # The newest has a single classification: their order is nowhere said.
        world.objects["certpay_determination"] = determination
        world.objects[{1: "certpay_open", 2: "certpay_locked", 3: "certpay_bare"}[day]] = determination
        for ordinal, code in enumerate(("ELEC", "CARP")[: 3 - day]):
            classes.append(
                await world.add(
                    "oe_certpay_classification",
                    determination_id=determination,
                    code=code,
                    title=code.title(),
                    basic_hourly_rate="41.50",
                    fringe_rate="0",
                    ordinal=ordinal,
                    created_at=at(day),
                )
            )
    world.objects["certpay_line"] = classes[0]
    for day, worker in ((4, "Zoe"), (5, "Adam")):
        world.objects[f"certpay_{worker.lower()}"] = await world.add(
            "oe_certpay_assignment",
            project_id=project,
            worker_name=worker,
            worker_identifier="1234",
            classification_id=classes[0],
            valid_from="2026-02-01" if day == 4 else None,
            paid_basic_rate="42.00" if day == 4 else None,
            fringe_election="cash" if day == 4 else None,
            created_at=at(day),
        )
    for day, ending in ((6, "2026-05-02"), (7, "2026-05-09"), (8, "2026-05-02")):
        week = await world.add(
            "oe_certpay_week",
            project_id=project,
            week_ending=ending,
            payroll_number=str(day),
            covered_authorities='["federal", "state"]' if day == 6 else "[]",
            status="certified" if day == 6 else "draft",
            signed_at=at(day) if day == 6 else None,
            signed_by=world.people["ann"] if day == 6 else None,
            created_at=at(day),
            metadata="{}",
        )
        world.objects["certpay_draft" if day != 6 else "certpay_week"] = week
    for ordinal, worker in ((2, "Adam"), (1, "Zoë")):
        await world.add(
            "oe_certpay_line",
            week_id=world.objects["certpay_week"],
            worker_name=worker,
            worker_identifier="1234",
            classification_id=classes[0] if ordinal == 1 else None,
            classification_code="ELEC",
            classification_title="Electrician",
            hours_by_day='{"2026-04-30": {"st": "8", "ot": "1.5"}, "2026-04-27": {"st": "8"}}'
            if ordinal == 1
            else "{}",
            straight_hours="16.00",
            overtime_hours="1.5",
            required_basic_rate="41.50",
            required_fringe_rate="0",
            paid_basic_rate="42.00",
            paid_fringe_rate="0",
            fringe_election="cash",
            overtime_multiplier="1.5",
            overtime_base_rate="42.00",
            gross_amount="766.50",
            total_deductions="100",
            net_amount="666.50",
            deductions_detail='[{"type": "tax", "label": "Fed", "amount": "100"}]' if ordinal == 1 else "[]",
            currency="USD",
            ordinal=ordinal,
            note="",
        )


def of(tail: str) -> str:
    return ROOT + "{shared}/" + tail


# Reading payroll needs a manager.
EMPTY = [Case("no weeks yet", of("weeks/"), who="manager", check=lambda body: body == [])]
CASES = [
    Case("determinations", of("determinations/"), who="manager", check=lambda body: len(body) == 3),
    Case("determinations from the second", of("determinations/?offset=1&limit=1"), who="manager"),
    Case("assignments", of("assignments/"), who="manager", check=lambda body: len(body) == 2),
    Case("weeks", of("weeks/"), who="manager", check=lambda body: len(body) == 3),
    Case("one week of the list", of("weeks/?limit=1"), who="manager"),
    Case("too many weeks", of("weeks/?limit=501"), who="manager", expect=422, by="python"),
    Case(
        "a certified week",
        WEEK + "{certpay_week}",
        who="manager",
        check=lambda body: [line["ordinal"] for line in body["lines"]] == [1, 2],
    ),
    Case("a draft week", WEEK + "{certpay_draft}", who="manager", by="python"),
    Case("a week, stranger", WEEK + "{certpay_week}", who="stranger", expect=404),
    Case("no such week", WEEK + NOBODY, who="manager", expect=404, by="python"),
    Case(
        "a determination",
        DETERMINATION + "{certpay_determination}",
        who="manager",
        check=lambda body: len(body["classifications"]) == 0,
    ),
    Case("a determination, stranger", DETERMINATION + "{certpay_determination}", who="stranger", expect=404),
    Case("no such determination", DETERMINATION + NOBODY, who="manager", expect=404, by="python"),
]

# ── Writes ─────────────────────────────────────────────────────────────────

API = "/api/v1/certified-payroll/"
OF_PROJECT = API + "projects/{project_id}/"
ONE = DETERMINATION + "{determination_id}"
PERSON = API + "assignments/{assignment_id}"
NEW_D = of("determinations/")
NEW_A = of("assignments/")
OPEN = DETERMINATION + "{certpay_open}"
LOCKED = DETERMINATION + "{certpay_locked}"
LINES = OPEN + "/classifications/"
ZOE = API + "assignments/{certpay_zoe}"
GERMAN = {"Accept-Language": "de"}
LINE = {"code": "PLMB", "title": "Plumber"}
WORKER = {"worker_name": "Ada", "classification_id": "{certpay_line}"}

ROUTES = {
    f"POST {OF_PROJECT}determinations/": (NEW_D, {"identifier": "NY-1"}),
    f"PATCH {ONE}": (OPEN, {"title": "New"}),
    f"DELETE {ONE}": (OPEN, None),
    f"POST {ONE}/classifications/": (LINES, LINE),
    f"POST {OF_PROJECT}assignments/": (NEW_A, WORKER),
    f"PATCH {PERSON}": (ZOE, {"note": "n"}),
    f"DELETE {PERSON}": (ZOE, None),
}
BASE |= {key: path for key, (path, _) in ROUTES.items()}
BASE["DELETE " + WEEK + "{week_id}"] = WEEK + "{certpay_draft}"
BODY = {key: body for key, (_, body) in ROUTES.items() if body is not None}


def rows(verb: str, table: str, count: int = 1) -> dict[str, int]:
    return {f"{verb} oe_certpay_{table}": count}


def post(what: str, path: str, body: object, expect: int = 201, leaves: dict | None = None, **how: object) -> Case:
    how.setdefault("who", "manager")
    return Case(what, path, method="POST", body=body, expect=expect, leaves=leaves or {}, **how)


def patch(what: str, path: str, body: object, expect: int = 200, leaves: dict | None = None, **how: object) -> Case:
    how.setdefault("who", "manager")
    return Case(what, path, method="PATCH", body=body, expect=expect, leaves=leaves or {}, **how)


def drop(what: str, path: str, expect: int = 204, leaves: dict | None = None, **how: object) -> Case:
    how.setdefault("who", "manager")
    return Case(what, path, method="DELETE", expect=expect, leaves=leaves or {}, **how)


MADE = rows("INSERT", "determination")
WITH_LINES = MADE | rows("INSERT", "classification", 2)
LINED = rows("INSERT", "classification")
PLACED = rows("INSERT", "assignment")
CHANGED = rows("UPDATE", "determination")
MOVED = rows("UPDATE", "assignment")
# The open determination has two lines, and both workers stand under the first.
ALL_GONE = rows("DELETE", "determination") | rows("DELETE", "classification", 2) | rows("DELETE", "assignment", 2)
FULL = {
    "authority": "awarding_body",
    "authority_name": " Stadtwerke ",
    "jurisdiction": "DE",
    "locality": "Köln",
    "identifier": " KW-1 ",
    "title": "Tarif",
    "determination_method": "local_wage_survey",
    "decision_date": "2026-01-02",
    "effective_date": "2026-02-01",
    "expires_on": None,
    "statute_reference": "§ 1",
    "source_note": "posted",
    "currency": "EUR",
    "classifications": [
        {"code": "A", "title": "One", "basic_hourly_rate": "41.50", "fringe_rate": "", "ordinal": 5},
        {"code": "B", "title": "Two", "note": " n "},
    ],
}

CASES += [
    post(
        "determination: every field, with lines",
        NEW_D,
        FULL,
        leaves=WITH_LINES,
        check=lambda body: (body["identifier"], body["classifications"]) == ("KW-1", []),
    ),
    post("determination: defaults", NEW_D, {"identifier": "NY-1"}, leaves=MADE),
    post("determination: no identifier", NEW_D, {"title": "x"}, 422, by="python"),
    post("determination: unknown authority", NEW_D, {"identifier": "x", "authority": "city"}, 422, by="python"),
    post(
        "determination: a rate below zero",
        NEW_D,
        {"identifier": "x", "classifications": [LINE | {"fringe_rate": "-1"}]},
        422,
        by="python",
    ),
    post("determination: by an editor", NEW_D, {"identifier": "x"}, 403, who="ann"),
    post("determination: stranger", NEW_D, {"identifier": "x"}, 404, who="stranger"),
    patch(
        "determination changed",
        OPEN,
        {"title": " New ", "currency": "CAD", "determination_method": None, "identifier": "CA-8"},
        leaves=CHANGED,
        check=lambda body: (body["title"], len(body["classifications"])) == ("New", 2),
    ),
    patch("determination: nothing sent", OPEN, {}),
    patch("determination: the same values", OPEN, {"identifier": "CA-7", "determination_method": "published_schedule"}),
    patch("determination: changed twice", OPEN, {"title": "New"}, again=200, leaves=CHANGED),
    patch("determination: changed at once", OPEN, {"title": "New"}, together=3, leaves=CHANGED),
    patch("determination: locked", LOCKED, {"title": "New"}, 409),
    patch("determination: locked, German", LOCKED, {"title": "New"}, 409, headers=GERMAN),
    patch("determination: unknown", DETERMINATION + NOBODY, {"title": "New"}, 404),
    patch("determination: change by a stranger", OPEN, {"title": "New"}, 404, who="stranger"),
    patch("determination: change by an editor", OPEN, {"title": "New"}, 403, who="ann"),
    drop("determination: removed", OPEN, leaves=ALL_GONE),
    drop("determination: removed twice", OPEN, leaves=ALL_GONE, again=404),
    drop("determination: removed at once", OPEN, 0, ALL_GONE, together=4, statuses=(204, 404)),
    drop("determination: locked, not removed", LOCKED, 409),
    drop("determination: unknown, not removed", DETERMINATION + NOBODY, 404),
    drop("determination: removal by a stranger", OPEN, 404, who="stranger"),
    drop("determination: removal by an editor", OPEN, 403, who="ann"),
    post(
        "line: added",
        LINES,
        LINE | {"basic_hourly_rate": "12.30", "ordinal": 7},
        leaves=LINED,
        check=lambda body: (body["basic_hourly_rate"], body["fringe_rate"], body["ordinal"]) == ("12.30", "0", 7),
    ),
    post("line: a rate Python rewrites", LINES, LINE | {"basic_hourly_rate": "007"}, leaves=LINED, by="python"),
    post("line: no title", LINES, {"code": "X"}, 422, by="python"),
    post("line: on a locked determination", LOCKED + "/classifications/", LINE, 409),
    post("line: on no determination", DETERMINATION + NOBODY + "/classifications/", LINE, 404),
    post("line: stranger", LINES, LINE, 404, who="stranger"),
    post("line: by an editor", LINES, LINE, 403, who="ann"),
    post(
        "assignment: every field",
        NEW_A,
        WORKER
        | {
            "resource_id": NOBODY,
            "worker_identifier": " 77 ",
            "valid_from": "2026-01-01",
            "valid_to": None,
            "paid_basic_rate": "40.00",
            "paid_fringe_rate": "",
            "fringe_election": "mixed",
            "note": "n",
        },
        leaves=PLACED,
    ),
    post("assignment: defaults", NEW_A, WORKER, leaves=PLACED),
    post("assignment: twice", NEW_A, WORKER, again=201, leaves=rows("INSERT", "assignment", 2)),
    post("assignment: unknown line", NEW_A, WORKER | {"classification_id": NOBODY}, 404),
    post("assignment: no name", NEW_A, WORKER | {"worker_name": " "}, 422, by="python"),
    post("assignment: stranger", NEW_A, WORKER, 404, who="stranger"),
    post("assignment: by an editor", NEW_A, WORKER, 403, who="ann"),
    patch(
        "assignment changed",
        ZOE,
        {"worker_name": "Zoey", "valid_from": None, "paid_basic_rate": "43.5", "fringe_election": "plan"},
        leaves=MOVED,
        check=lambda body: (body["worker_name"], body["valid_from"]) == ("Zoey", None),
    ),
    patch("assignment: nothing sent", ZOE, {}),
    patch("assignment: the same values", ZOE, {"worker_name": "Zoe", "paid_basic_rate": "42.00"}),
    patch("assignment: changed twice", ZOE, {"note": "n"}, again=200, leaves=MOVED),
    patch("assignment: changed at once", ZOE, {"note": "n"}, together=3, leaves=MOVED),
    patch("assignment: unknown", API + "assignments/" + NOBODY, {"note": "n"}, 404),
    patch("assignment: change by a stranger", ZOE, {"note": "n"}, 404, who="stranger"),
    patch("assignment: change by an editor", ZOE, {"note": "n"}, 403, who="ann"),
    drop("assignment: removed", ZOE, leaves=rows("DELETE", "assignment")),
    drop("assignment: removed twice", ZOE, leaves=rows("DELETE", "assignment"), again=404),
    drop("assignment: removed at once", ZOE, 0, rows("DELETE", "assignment"), together=4, statuses=(204, 404)),
    drop("assignment: unknown, not removed", API + "assignments/" + NOBODY, 404),
    drop("assignment: removal by a stranger", ZOE, 404, who="stranger"),
]

# Writes.


def drop_week(name: str, week: str, expect: int = 204, leaves: dict | None = None, **how: Any) -> Case:
    how = {"who": "manager", **how}
    return Case(name, WEEK + week, method="DELETE", expect=expect, leaves=leaves or {}, **how)


GONE = {"DELETE oe_certpay_week": 1}

CASES += [
    drop_week("a draft week removed", "{certpay_draft}", leaves=GONE),
    drop_week("a draft week removed twice", "{certpay_draft}", leaves=GONE, again=404),
    drop_week("a certified week is not removed", "{certpay_week}", 409, by="python"),
    drop_week("a week removed by a stranger", "{certpay_draft}", 404, who="stranger"),
    drop_week("no such week removed", NOBODY, 404),
]
