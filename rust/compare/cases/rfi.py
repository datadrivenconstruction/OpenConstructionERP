"""Requests for information: the register, one request and the totals."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import shipped
from kit import Case, World

TABLES = ["oe_activity_log", "oe_rfi_rfi", "oe_rfi_request_type"]
LIST = "/api/v1/rfi/"
STATS = "/api/v1/rfi/stats/"
#: Half a day off, so that no count of days turns over during the run.
NOW = datetime.now(UTC)
START = NOW - timedelta(days=30, hours=12)
ID = "4f190000-0000-4000-8000-00000000000{}"
FULL, FOREIGN, FRACTION, ODD_DATE, PLAIN = (ID.format(i) for i in range(5))
UNKNOWN = ID.format(9)
STEP = "4f192222-0000-4000-8000-{:012}"
PLACE = "4f191111-0000-4000-8000-000000000001"
ASSIGNED, COSTED = "4f193333-0000-4000-8000-000000000001", "4f193333-0000-4000-8000-000000000002"
MINE, USED, SPARE = (f"4f192222-0000-4000-8000-00000000000{i}" for i in range(3))
TYPES, BATCH = LIST + "types/", LIST + "batch/"
#: A type that asks for an assignee and a discipline, and a place and a document of "shared".
STRICT, SPOT, FAR = ("4f193333-0000-4000-8000-00000000000" + str(i) for i in range(3))
DRAFT, OPENED, READY, BARE = ("4f194444-0000-4000-8000-00000000000" + str(i) for i in range(4))
BASE = {
    "DELETE /api/v1/rfi/types/{type_id}": TYPES + SPARE,
    "POST /api/v1/rfi/{rfi_id}/close/": LIST + READY + "/close/",
    "POST /api/v1/rfi/{rfi_id}/route/": LIST + OPENED + "/route/",
}
BODY = {
    "POST /api/v1/rfi/": {"project_id": "{project_id}", "subject": "x", "question": "?"},
    "PATCH /api/v1/rfi/{rfi_id}": {"priority": "low"},
    "POST /api/v1/rfi/{rfi_id}/route/": {"route_id": STEP.format(0)},
    "POST /api/v1/rfi/batch/delete/": {"ids": [PLAIN]},
    "PATCH /api/v1/rfi/batch/status/": {"ids": [PLAIN], "status": "closed"},
}

_MANY = """
    INSERT INTO oe_rfi_rfi (id, created_at, updated_at, project_id, rfi_number, request_type, subject, question,
                            raised_by, status, cost_impact, schedule_impact, response_due_date, responded_at)
    SELECT gen_random_uuid()::text, $1::timestamptz - i * interval '1 minute', $1, $2, 'B-' || i,
           CASE WHEN i % 5 = 0 THEN 'SQ' ELSE 'RFI' END, 'compare ' || i, repeat('x', 200), $3,
           (ARRAY['draft', 'open', 'answered', 'closed'])[i % 4 + 1], i % 7 = 0, i % 11 = 0, '2026-01-31',
           CASE WHEN i % 4 > 1 THEN to_char($1::timestamptz AT TIME ZONE 'UTC' + i * interval '7 minutes',
                                            'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"') END
      FROM generate_series(1, $4::int) AS i"""


def plain(world: World) -> dict[str, Any]:
    return {
        "rfi_number": "RFI-900",
        "subject": "rfi",
        "question": "?",
        "raised_by": world.people["ben"],
        "status": "open",
        "cost_impact": False,
        "schedule_impact": False,
    }


def add_rfi(**values: Any) -> Callable[[World], Awaitable[None]]:
    """A row that only Python can answer. It comes late, so that it is in nobody else's way."""

    async def change(world: World) -> None:
        await world.add(
            "oe_rfi_rfi",
            **{
                **plain(world),
                **values,
                "project_id": world.projects[values["project_id"]],
            },
        )

    return change


async def seed(world: World) -> None:
    people = world.people

    async def rfi(at: int, project: str = "shared", **values: Any) -> str:
        row = {
            **plain(world),
            "project_id": world.projects[project],
            "rfi_number": f"RFI-{at:03}",
            "subject": f"rfi {at}",
            "created_at": START + timedelta(minutes=at),
            **values,
        }
        return await world.add("oe_rfi_rfi", **row)

    await world.db.execute(_MANY, START, world.projects["shared"], people["ben"], min(world.scale, 5000))
    await rfi(
        1,
        id=FULL,
        request_type="TQ",
        subject="Tür Süd \u2013 Brandschutz",
        question='Смета «Б» "quoted"\n',
        assigned_to=people["ann"],
        status="answered",
        ball_in_court=people["ben"],
        official_response="100% bestätigt",
        responded_by=people["manager"],
        responded_at=(START + timedelta(days=4, hours=5)).isoformat(),
        cost_impact=True,
        cost_impact_value="1250.50",
        schedule_impact=True,
        schedule_impact_days=0,
        date_required="2026-06-01",
        response_due_date="2026-01-31",
        priority="high",
        discipline="mep",
        linked_drawing_ids=json.dumps(["d-2", "d-1"]),
        attachments=json.dumps(["uploads/rfi/attachments/a.pdf"]),
        document_id="doc",
        change_order_id="co",
        created_by=people["ann"],
        location_anchor=json.dumps({"kind": "sheet", "page": 2}),
        metadata=json.dumps({"b": 1, "a": {"z": None}}),
        location_id=PLACE,
    )
    await rfi(2, id=PLAIN)
    for at, (status, due, responded) in enumerate(
        (
            ("open", NOW.date().isoformat(), None),
            ("open", (NOW.date() - timedelta(days=1)).isoformat(), None),
            ("draft", (NOW + timedelta(hours=6)).isoformat(), None),
            (
                "draft",
                (NOW - timedelta(hours=6)).strftime(" %Y-%m-%dT%H:%M:%SZ "),
                None,
            ),
            ("open", "next week", None),
            ("open", "", None),
            ("void", "2020-01-01", None),
            ("closed", "2020-01-01", None),
            ("closed", None, (START + timedelta(days=2)).strftime("%Y-%m-%d")),
            ("closed", None, "2020-01-01T00:00:00"),
            ("answered", None, "unknown"),
            ("open", None, "2020-01-01"),
        ),
        start=3,
    ):
        await rfi(at, status=status, response_due_date=due, responded_at=responded)
    await rfi(
        20,
        ball_in_court="Architect",
        assigned_to="",
        location_anchor="null",
        request_type="",
    )
    await rfi(21, id=ASSIGNED, assigned_to=people["ann"])
    await rfi(22, id=COSTED, cost_impact=True, cost_impact_value="99.90", schedule_impact_days=3)
    old = {"created_at": START - timedelta(days=400), "updated_at": START - timedelta(days=400)}
    await rfi(15, id=DRAFT, status="draft", metadata=json.dumps({"b": 1, "a": 2}), **old)
    await rfi(16, id=OPENED, assigned_to=people["ben"], ball_in_court=people["ben"], **old)
    await rfi(17, id=READY, official_response="ja", response_due_date="2026-01-31", ball_in_court="Architect", **old)
    await rfi(18, id=BARE, status="draft", request_type="QQ", **old)
    await rfi(1, "foreign", id=FOREIGN)
    await rfi(2, "own", status="closed", responded_at=START.replace(microsecond=0).isoformat())
    await rfi(30, "mine", id=MINE, request_type="SQ")
    # A manager is a member of "shared", which already has requests of the type TQ.
    for type_id, code in ((USED, "TQ"), (SPARE, "ZZ")):
        await world.add(
            "oe_rfi_request_type",
            id=type_id,
            project_id=world.projects["shared"],
            code=code,
            name_i18n='{"de": "R\u00fcckfrage", "en": "Query"}' if code == "TQ" else "{}",
            description_i18n="{}",
            number_prefix=code,
            number_digits=4,
            default_response_days=7 if code == "TQ" else None,
            required_fields='["discipline"]' if code == "TQ" else "[]",
            is_active=True,
            sort_order=0,
        )
    await world.add(
        "oe_rfi_request_type", id=STRICT, project_id=world.projects["shared"], code="QQ", name_i18n="{}",
        description_i18n="{}", number_prefix="Q1", number_digits=3, default_response_days=3,
        required_fields=json.dumps(["assigned_to", "discipline"]), default_route_id=STEP.format(0), is_active=True,
        sort_order=0,
    )  # fmt: skip


def subjects(*wanted: str):  # noqa: ANN201
    return lambda body: [item["subject"] for item in body["items"]] == list(wanted) and body["total"] == len(wanted)


FIRST = "Tür Süd \u2013 Brandschutz"
SHARED = LIST + "?project_id={shared}"


async def arrive(world: World) -> None:
    # Other modules file bare requests, without a person and with objects for lists: Python cannot list those.
    await world.db.execute(
        "UPDATE oe_rfi_rfi SET raised_by = $1, linked_drawing_ids = '[]', attachments = '[]' WHERE raised_by = ''",
        world.people["ben"],
    )
    await approvals(world)


async def approvals(world: World) -> None:
    """Approvals of requests, which other modules list as well, two places and the versions of a document."""
    for key, project in ((SPOT, "shared"), (FAR, "foreign")):
        await world.fill("oe_locations_location", id=key, project_id=world.projects[project], code=key[-4:])
    for number in (1, 2):
        await world.fill(
            "oe_file_version", id=STEP.format(90 + number), project_id=world.projects["shared"], file_kind="document",
            file_id="rfi-plan", version_number=number, canonical_name="rfi-plan.pdf", is_current=number == 2,
            uploaded_at=START,
        )  # fmt: skip
    start = START.replace(microsecond=0)
    for at, (of, low) in enumerate(((FULL, None), (FOREIGN, None), (PLAIN, 100))):
        await world.fill(
            "oe_approval_routes_route", id=STEP.format(at), name="Prüfweg", target_kind="rfi", is_active=True
        )
        for order in (1, 2):
            await world.fill(
                "oe_approval_routes_step", id=STEP.format(10 * (at + 1) + order), route_id=STEP.format(at), ordinal=order,
                mode="all", amount_min=low,
            )  # fmt: skip
        for run in (0, 1):
            await world.fill(
                "oe_approval_routes_instance", id=STEP.format(50 + 2 * at + run), route_id=STEP.format(at),
                target_kind="rfi", target_id=of, current_step_ordinal=run + 1, status=("rejected", "pending")[run],
                started_at=start + timedelta(days=run), completed_at=None if run else start,
                started_by=world.people["ann"], amount="12.50" if run else None, amount_currency="EUR" if run else None,
            )  # fmt: skip
        for order in (2, 1):
            await world.fill(
                "oe_approval_routes_step_state", instance_id=STEP.format(51 + 2 * at),
                step_id=STEP.format(10 * (at + 1) + order), decision="approved" if order == 1 else "pending",
                approver_user_id=world.people["ben"], comment="gut" if order == 1 else None,
                decided_at=start if order == 1 else None, created_at=start + timedelta(minutes=order),
            )  # fmt: skip
    # The same id under another kind is no approval of the request.
    await world.fill(
        "oe_approval_routes_instance", id=STEP.format(80), route_id=STEP.format(0), target_kind="invoice", target_id=FULL,
        status="pending", started_at=start + timedelta(days=9),
    )  # fmt: skip


async def leave(world: World) -> None:
    routes = [STEP.format(at) for at in range(3)]
    await world.db.execute("DELETE FROM oe_approval_routes_instance WHERE route_id = ANY($1)", routes)
    await world.db.execute("DELETE FROM oe_approval_routes_route WHERE id = ANY($1)", routes)
    await world.db.execute("DELETE FROM oe_locations_location WHERE id = ANY($1)", [SPOT, FAR])
    await world.db.execute("DELETE FROM oe_file_version WHERE file_id = 'rfi-plan'")


EMPTY = [
    Case(
        "no requests",
        SHARED,
        check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 50},
    ),
    Case(
        "no totals",
        STATS + "?project_id={shared}",
        check=lambda b: b["total"] == 0 and b["by_status"] == {},
    ),
]
CASES = [
    Case(
        "newest first",
        SHARED,
        check=lambda body: body["items"][0]["subject"] == "rfi 22" and len(body["items"]) == 50,
    ),
    Case(
        "a page",
        SHARED + "&limit=3&offset=2",
        check=lambda body: len(body["items"]) == 3 and body["offset"] == 2,
    ),
    Case("the largest page", SHARED + "&limit=100"),
    Case(
        "a page after the end",
        SHARED + "&offset=1000000",
        check=lambda body: body["items"] == [],
    ),
    *(Case(f"status {s}", f"{SHARED}&status={s}") for s in ("draft", "open", "answered", "closed", "void")),
    Case("by type", SHARED + "&request_type=tq", check=subjects(FIRST)),
    Case("by an unknown type", SHARED + "&request_type=ZZ_9", check=subjects()),
    Case("by place", SHARED + "&location_id=" + PLACE, check=subjects(FIRST)),
    Case(
        "by place and status",
        SHARED + "&location_id=" + PLACE + "&status=open",
        check=subjects(),
    ),
    Case("search in another case", SHARED + "&search=TÜR", check=subjects(FIRST)),
    Case("search in the question", SHARED + "&search=%20смета%20", check=subjects(FIRST)),
    Case("search in the answer", SHARED + "&search=0% b", check=subjects(FIRST)),
    Case("search by number", SHARED + "&search=rfi-003", check=subjects("rfi 3")),
    Case(
        "a blank search",
        SHARED + "&search=%20&limit=2",
        check=lambda body: len(body["items"]) == 2,
    ),
    Case("German", SHARED + "&limit=5", headers={"Accept-Language": "de"}),
    *(
        Case(f"list with {query}", f"{SHARED}&{query}", expect=0, by="python")
        for query in (
            "limit=0",
            "limit=101",
            "offset=-1",
            "limit=x",
            "status=bogus",
            "status=",
            "request_type=1A",
            "request_type=",
            "location_id=x",
            "location_id=",
            "search=a%5C",
        )
    ),
    Case(
        "a search that is too long",
        SHARED + "&search=" + "x" * 201,
        expect=422,
        by="python",
    ),
    Case("no project", LIST, expect=422, by="python"),
    Case(
        "a bad status of a foreign project",
        LIST + "?project_id={foreign}&status=x",
        expect=422,
        by="python",
    ),
    Case(
        "totals",
        STATS + "?project_id={shared}",
        check=lambda body: list(body["by_type"])[:2] == ["RFI", "TQ"],
    ),
    Case(
        "totals of a small register",
        STATS + "?project_id={own}",
        who="lead",
        check=lambda body: body["avg_days_to_response"] == 0.0,
    ),
    Case("no project for the totals", STATS, expect=422, by="python"),
    Case(
        "one request",
        LIST + FULL,
        check=lambda body: (body["days_open"], body["is_overdue"]) == (4, False),
    ),
    Case("a plain request", LIST + PLAIN, check=lambda body: body["days_open"] == 30),
    Case("request of a foreign project", LIST + FOREIGN, who="stranger", expect=404),
    Case("request of the default company", LIST + FOREIGN, who="clerk"),
    Case("request of a foreign project, administrator", LIST + FOREIGN, who="admin"),
    Case("unknown request", LIST + UNKNOWN, expect=404),
    Case("request id that is none", LIST + "nothing", expect=400, by="python"),
    Case("request id in capitals", LIST + FULL.upper(), by="python"),
    Case(
        "a fraction in the metadata",
        LIST + "?project_id={own}",
        who="lead",
        by="python",
        before=add_rfi(id=FRACTION, project_id="own", metadata='{"share": 0.5}'),
    ),
    Case("a request with a fraction", LIST + FRACTION, who="lead", by="python"),
    Case(
        "a deadline in another form",
        LIST + "?project_id={company}",
        who="lead",
        by="python",
        before=add_rfi(id=ODD_DATE, project_id="company", response_due_date="31.01.2026"),
    ),
    Case(
        "a request with a deadline in another form",
        LIST + ODD_DATE,
        who="lead",
        by="python",
    ),
    Case(
        "totals with a deadline in another form",
        STATS + "?project_id={company}",
        who="lead",
        by="python",
    ),
]


async def with_history(world: World) -> None:
    """The register as above, and three entries in the journal of one request."""
    await seed_register(world)
    for i, action in enumerate(["created", "status_changed", "status_changed"]):
        await world.add(
            "oe_activity_log",
            entity_type="rfi",
            entity_id=FULL,
            action=action,
            actor_id=world.people["ben"] if i else None,
            from_status="draft" if i else None,
            to_status="open" if i else None,
            reason="Rückfrage" if i == 2 else None,
            metadata='{"n": 1}',
            created_at=START + timedelta(minutes=i),
        )


seed_register, seed = seed, with_history
ACTIVITY = LIST + FULL + "/activity/"

CASES += [
    Case(
        "the journal of a request",
        ACTIVITY,
        check=lambda body: body["total"] == 3 and body["items"][0]["action"] == "created",
    ),
    Case("a page of the journal", ACTIVITY + "?limit=1&offset=1", check=lambda body: len(body["items"]) == 1),
    Case("behind its end", ACTIVITY + "?offset=9", check=lambda body: body["items"] == [] and body["total"] == 3),
    Case("too large a page", ACTIVITY + "?limit=101", expect=422, by="python"),
    Case("the journal of an unknown request", LIST + UNKNOWN + "/activity/", expect=404, by="python"),
]

CASES += [
    Case(
        "the latest approval",
        f"{LIST}{FULL}/route/",
        check=lambda body: (
            body["status"] == "pending" and [row["decision"] for row in body["step_states"]] == ["approved", "pending"]
        ),
    ),
    Case("no approval", f"{LIST}{FRACTION}/route/", who="lead", check=lambda body: body is None),
    Case("an approval with amount bands", f"{LIST}{PLAIN}/route/", by="python"),
    Case("the approval of a foreign request", f"{LIST}{FOREIGN}/route/", expect=404),
    Case("an approval for somebody outside", f"{LIST}{FULL}/route/", who="stranger", expect=404),
    Case("the approval of no request", f"{LIST}{UNKNOWN}/route/", expect=404, by="python"),
]
CASES += shipped.cases("/api/v1/rfi/types/presets/")
CASES += [
    Case("types of a project", TYPES + "?project_id={shared}", check=lambda body: body["total"] >= 3),
    Case("types of a project with none of its own", TYPES + "?project_id={foreign}", who="ben"),
    Case("types of someone else", TYPES + "?project_id={foreign}", expect=404),
    Case("types without a project", TYPES, expect=422, by="python"),
]

GERMAN = {"Accept-Language": "de"}
ROW = "oe_rfi_rfi"


def drop(name: str, one: str = SPARE, expect: int = 204, **how: Any) -> Case:
    how.setdefault("leaves", {"DELETE oe_rfi_request_type": 1} if expect == 204 else {})
    how.setdefault("who", "manager")
    return Case(f"delete type: {name}", TYPES + one, method="DELETE", expect=expect, **how)


def many(name: str, ids: Any, expect: int = 200, status: str | None = None, **how: Any) -> Case:
    path, method = (BATCH + "status/", "PATCH") if status else (BATCH + "delete/", "POST")
    body = {"ids": ids} | ({"status": status} if status else {})
    how.setdefault("who", "manager")
    return Case(
        f"{'status' if status else 'delete'} of many: {name}",
        path,
        method=method,
        expect=expect,
        body=body,
        **how,
    )


CASES += [
    drop("one no request has"),
    drop("one in use", USED, 409),
    drop("one in use, German", USED, 409, headers=GERMAN),
    drop("by an editor", expect=403, who="ann"),
    drop("of others", expect=404, who="stranger"),
    drop("unknown", UNKNOWN, 404),
    drop("unknown, German", UNKNOWN, 404, headers=GERMAN),
    drop("twice", again=404, leaves={"DELETE oe_rfi_request_type": 1}),
    drop(
        "four at once",
        expect=0,
        together=4,
        statuses=(204, 404),
        leaves={"DELETE oe_rfi_request_type": 1},
    ),
    many("two", [PLAIN, FULL], leaves={f"DELETE {ROW}": 2}),
    many("one twice over", [PLAIN, PLAIN], leaves={f"DELETE {ROW}": 1}),
    many(
        "one of a foreign project among them",
        [PLAIN, FOREIGN],
        leaves={f"DELETE {ROW}": 1},
    ),
    many("of others", [PLAIN, FOREIGN], who="stranger", leaves={}),
    many("an administrator", [PLAIN, FOREIGN], who="admin", leaves={f"DELETE {ROW}": 2}),
    many("unknown", [UNKNOWN], leaves={}),
    many("by an editor", [PLAIN], 403, who="ann", leaves={}),
    many("no ids", [], 422, by="python", leaves={}),
    many("an id that is none", ["x"], 0, by="python"),
    many("sent twice", [PLAIN], again=200),
    many("four at once, nothing to delete", [UNKNOWN], together=4, leaves={}),
    many("one", [PLAIN], status="answered", who="ann", leaves={f"UPDATE {ROW}": 1}),
    many("void", [PLAIN, FULL], status="void", leaves={f"UPDATE {ROW}": 2}),
    many("of others", [PLAIN, FOREIGN], status="open", who="stranger", leaves={}),
    many(
        "an administrator",
        [PLAIN, FOREIGN],
        status="draft",
        who="admin",
        leaves={f"UPDATE {ROW}": 2},
    ),
    many("a status that is none", [PLAIN], 400, status="done", leaves={}),
    many(
        "a status that is none, German",
        [PLAIN],
        400,
        status="done",
        headers=GERMAN,
        leaves={},
    ),
    many("a long status", [PLAIN], 422, status="x" * 51, by="python", leaves={}),
    many("by a viewer", [PLAIN], 403, status="open", who="viewer", leaves={}),
    many("sent twice", [PLAIN], status="closed", again=200),
    many("four at once", [PLAIN], status="closed", together=4),
]


def preset(name: str, expect: int = 200, code: str = "general_construction", of: str = "shared", **how: Any) -> Case:
    how.setdefault("who", "manager")
    path = f"{TYPES}presets/{code}/load/?project_id={{{of}}}"
    return Case(f"load preset: {name}", path, method="POST", expect=expect, **how)


CASES += [
    preset("general", check=lambda body: "TQ" not in body["created"]),
    preset("oil and gas", code="epc_oil_gas", check=lambda body: "TQ" in body["skipped"]),
    preset("into an empty catalogue", who="lead", of="own", check=lambda body: body["skipped"] == []),
    preset("twice", again=200),
    preset("an unknown one", 404, code="nothing", leaves={}),
    preset("an unknown one, German", 404, code="nothing", leaves={}, headers={"Accept-Language": "de"}),
    preset("into a foreign project", 404, of="foreign", leaves={}),
    preset("by a viewer", 403, who="viewer", leaves={}),
    preset("without a sign-in", 401, who=None, leaves={}),
]


ANSWER = {"official_response": "Siehe Plan A-101."}


def answered(logged: int, events: int) -> dict[str, int]:
    return {
        f"UPDATE {ROW}": 1,
        "INSERT oe_activity_log": logged,
        "INSERT oe_notifications_notification": 1,
        "INSERT oe_integrations_delivery": events,
        "UPDATE oe_integrations_delivery": events,
    }


def answer(name: str, one: str = PLAIN, expect: int = 200, body: Any = ANSWER, **how: Any) -> Case:
    how.setdefault("who", "manager")
    how.setdefault("leaves", answered(1, 2) if expect == 200 else {})
    return Case(f"answer: {name}", f"{LIST}{one}/respond/", method="POST", expect=expect, body=body, **how)


CASES += [
    answer("unassigned", who="ann", check=lambda body: body["status"] == "answered"),
    answer("assigned to another, by an editor", ASSIGNED, 403, who="ben"),
    answer("assigned to another, by a manager", ASSIGNED),
    answer("assigned to oneself", ASSIGNED, who="ann"),
    answer("with money attached", COSTED, leaves=answered(2, 4)),
    answer("already answered", FULL, 400),
    answer("of someone else", FOREIGN, 404, who="stranger"),
    answer("unknown", UNKNOWN, 404),
    answer("by a viewer", expect=403, who="viewer"),
    answer("nothing said", expect=422, by="python", body={"official_response": ""}),
    answer("with a tag", by="python", body={"official_response": "a <b>x</b>"}),
    answer("twice", again=400),
]


def heard(events: int) -> dict[str, int]:
    """The deliveries of the webhook that the events of a change leave."""
    return {"INSERT oe_integrations_delivery": events, "UPDATE oe_integrations_delivery": events}


def one(name: str, method: str, path: str, expect: int = 200, body: Any = None, **how: Any) -> Case:
    if expect >= 400:
        how.setdefault("leaves", {})
    return Case(name, LIST + path, method=method, expect=expect, body=body, **{"who": "ann", **how})


def new(name: str, body: dict[str, Any] | None = None, expect: int = 201, **how: Any) -> Case:
    if expect == 201:
        how.setdefault("leaves", {f"INSERT {ROW}": 1, **heard(1)})
    body = {"project_id": "{shared}", "subject": " Tür ", "question": " \u00dcber? ", **(body or {})}
    return one(f"new: {name}", "POST", "", expect, body, **how)


def edit(name: str, body: Any, of: str = OPENED, expect: int = 200, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", {f"UPDATE {ROW}": 1, **heard(1)})
    return one(f"edit: {name}", "PATCH", of, expect, body, **how)


def close(name: str, of: str, expect: int = 200, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", {f"UPDATE {ROW}": 1, "INSERT oe_activity_log": 1, **heard(1)})
    return one(f"close: {name}", "POST", f"{of}/close/", expect, **{"who": "manager", **how})


def route(name: str, of: str, body: Any, expect: int = 201, **how: Any) -> Case:
    how.setdefault("who", "manager")
    return one(f"approval: {name}", "POST", f"{of}/route/", expect, body, **how)


ALL = {
    "request_type": " tq ", "location_id": SPOT, "assigned_to": "", "status": "answered", "ball_in_court": " Architect ",
    "cost_impact": True, "cost_impact_value": " 1250.50 ", "schedule_impact": True, "schedule_impact_days": 0,
    "date_required": "2026-02-30", "response_due_date": "2027-01-31", "linked_drawing_ids": [" b ", "a"],
    "change_order_id": "co", "document_id": "rfi-plan", "priority": "critical", "discipline": " mep ",
    "metadata": {"b": 1, "a": {"z": None}}, "raised_by": UNKNOWN, "x": 1,
}  # fmt: skip
CHANGED = {name: value for name, value in ALL.items() if name not in ("request_type", "status", "raised_by")}
NULLS = dict.fromkeys(("location_id", "ball_in_court", "cost_impact_value", "schedule_impact_days", "date_required", "response_due_date", "change_order_id", "document_id", "file_version_id", "priority", "discipline"))  # fmt: skip
# Python tells of the approval before it finds a field missing and takes the approval back.
STARTED = r'(?<="instance_id": ")[0-9a-f-]{36}'
CASES += [
    new("a draft", check=lambda body: body["rfi_number"] == "RFI-023" and body["response_due_date"] is None),
    new("open", {"status": "open"}, check=lambda body: body["response_due_date"] is not None),
    new("all of it", ALL, check=lambda b: (b["rfi_number"], b["file_version_id"]) == ("TQ-0001", STEP.format(92))),
    new("nulls", NULLS | {"assigned_to": None}),
    new("a version by name", {"document_id": "rfi-plan", "file_version_id": STEP.format(91)}),
    new("a document without versions", {"document_id": "none"}, check=lambda body: body["file_version_id"] is None),
    new("for somebody", {"assigned_to": "{ben}"}, leaves=None),
    new("the first of a project", {"project_id": "{own}"}, who="lead"),
    new("in the default company", {"project_id": "{foreign}"}, who="clerk", expect=0, leaves=None),
    new("of a strict type", {"request_type": "QQ"}, check=lambda body: body["rfi_number"] == "Q1-001"),
    new("of a strict type, open", {"request_type": "QQ", "status": "open", "assigned_to": "Polier",
                                    "discipline": "mep"}, leaves=None),
    new("of a strict type, open and bare", {"request_type": "QQ", "status": "open"}, 422, by="python"),
    new("of a type that is none", {"request_type": "NO"}, 422, by="python"),
    new("a place of another project", {"location_id": FAR}, 422, by="python"),
    new("markup", {"subject": "<b>x</b>"}, by="python"),
    new("no subject", {"subject": " "}, 422, by="python"),
    new("a cost that is none", {"cost_impact_value": "cheap"}, 422, by="python"),
    new("a cost in another form", {"cost_impact_value": "1e3"}, by="python"),
    new("days below zero", {"schedule_impact_days": -1}, 422, by="python"),
    new("a priority that is none", {"priority": "urgent"}, 422, by="python"),
    new("into a foreign project", {"project_id": "{foreign}"}, 404, who="stranger"),
    new("by a viewer", None, 403, who="viewer"),
    new("four at once", None, together=4, leaves=None),
    edit("one field", {"priority": "low"}),
    edit("all of it", CHANGED, who="manager", leaves=None),
    edit("nulls", NULLS),
    edit("nothing", {}, leaves={}),
    edit("metadata", {"metadata": {"c": 3, "b": 9}}, DRAFT),
    edit("the same person", {"assigned_to": "{ben}", "ball_in_court": "Architect"}),
    edit("somebody else", {"assigned_to": "{ann}"}, who="manager", leaves=None),
    edit("nobody", {"assigned_to": None}, who="manager", check=lambda body: body["ball_in_court"] is None),
    edit("somebody else by an editor", {"assigned_to": "{ann}"}, expect=403, by="python"),
    edit("issued", {"status": "open"}, DRAFT, check=lambda body: body["response_due_date"] is not None),
    edit("issued with a deadline", {"status": "open", "response_due_date": "2027-02-01"}, DRAFT),
    edit("issued without what its type asks for", {"status": "open"}, BARE, 422, by="python"),
    edit("issued with it", {"status": "open", "discipline": "mep", "assigned_to": "Polier"}, BARE, who="manager",
         leaves=None),
    edit("void", {"status": "void"}),
    edit("closed", {"status": "closed"}, READY),
    edit("closed without an answer", {"status": "closed"}, expect=400, by="python"),
    edit("answered without the answer", {"status": "answered"}, expect=400, by="python"),
    edit("a move that is none", {"status": "closed"}, DRAFT, 400, by="python"),
    edit("opened again", {"status": "open"}, FULL, who="manager"),
    edit("opened again by an editor", {"status": "open"}, FULL, 403, by="python"),
    edit("a null subject", {"subject": None}, expect=0, by="python", leaves=None),
    edit("a place", {"location_id": SPOT}),
    edit("a place of another project", {"location_id": FAR}, expect=422, by="python"),
    edit("foreign", {"priority": "low"}, FOREIGN, 404, who="stranger"),
    edit("unknown", {"priority": "low"}, UNKNOWN, 404),
    edit("by a viewer", {"priority": "low"}, expect=403, who="viewer"),
    edit("four at once", {"priority": "low"}, together=4, leaves=None),
    close("open with an answer", READY),
    close("answered", FULL),
    close("without an answer", OPENED, 400, by="python"),
    close("a draft", DRAFT, 400, by="python"),
    close("twice", READY, again=400, leaves=None),
    close("foreign", FOREIGN, 404),
    close("unknown", UNKNOWN, 404),
    close("by an editor", READY, 403, who="ann"),
    route("an open request", OPENED, {"route_id": STEP.format(0)},
          leaves={"INSERT oe_approval_routes_instance": 1, "INSERT oe_activity_log": 1, f"UPDATE {ROW}": 1, **heard(1)}),
    route("a draft", DRAFT, {"route_id": STEP.format(2)}, leaves=None),
    route("the route of the type, but not all fields", BARE, {}, 422, by="python",
          leaves=heard(1), random=STARTED),
    route("a type without a route", OPENED, {}, 422, by="python"),
    route("no route", OPENED, {"route_id": UNKNOWN}, 404, by="python"),
    route("one still runs", FULL, {"route_id": STEP.format(0)}, 409, by="python"),
    route("no body", OPENED, None, 422, by="python"),
    route("foreign", FOREIGN, {"route_id": STEP.format(1)}, 404),
    route("unknown", UNKNOWN, {"route_id": STEP.format(0)}, 404),
    route("by a viewer", OPENED, {"route_id": STEP.format(0)}, 403, who="viewer"),
    one("deleted", "DELETE", PLAIN, 204, who="manager", leaves={f"DELETE {ROW}": 1, **heard(1)}),
    one("deleted twice", "DELETE", DRAFT, 204, who="manager", again=404, leaves=None),
    one("deleted by an editor", "DELETE", DRAFT, 403),
    one("deleted, foreign", "DELETE", FOREIGN, 404, who="manager"),
    one("deleted, unknown", "DELETE", UNKNOWN, 404, who="manager"),
]  # fmt: skip
