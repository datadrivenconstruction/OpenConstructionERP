"""CAD sessions of two people, the bill lines of a shared and a foreign project, AI runs, scope items,
the past table imports."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import ADMINS, UNKNOWN, Case, Reader, World

CAD = "oe_takeoff_cad_session"
BOQ, POSITION = "oe_boq_boq", "oe_boq_position"
TABLES = [CAD, POSITION, BOQ]
API = "/api/v1/takeoff"
SESSIONS = f"{API}/cad-data/sessions/"
LINES = f"{API}/scope/boq-lines/?project_id="
IMPORTS = f"{API}/import/batches/"
BATCHES = IMPORTS + "?project_id={shared}"
APART = "7c2e0000-0000-4000-8a77-000000000002"
#: The bills outside the project apart, taken away by their ids.
BILLS = {name: f"7c2e0000-0000-4000-8a77-0000000000{at}" for at, name in (("e1", "mine"), ("e2", "foreign"))}
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def ids(world: World, project: str) -> str:
    return APART if project == "shared" else world.projects[project]


async def sessions(world: World) -> None:
    ahead = datetime.now(UTC) + timedelta(days=30)
    for minutes, name, who, project, permanent, expires in (
        (1, "kept", "ann", "shared", True, START),
        (2, "live", "ann", None, False, ahead),
        (3, "expired", "ann", None, False, START),
        (4, "bens", "ben", None, True, ahead),
        (5, "in-anns-project", "ben", "mine", False, ahead),
        (6, "foreign", "ben", "foreign", True, ahead),
    ):
        await world.fill(
            CAD,
            session_id=name,
            user_id=world.people[who],
            filename=f"{name}.rvt",
            file_format="rvt",
            display_name="Gebäude" if name == "kept" else ("" if name == "live" else None),
            element_count=minutes,
            extraction_time=1.5 * minutes,
            project_id=ids(world, project) if project else None,
            is_permanent=permanent,
            expires_at=expires,
            elements_data="[]",
            columns_metadata="{}",
            created_at=START + timedelta(minutes=minutes, microseconds=120 if minutes % 2 else 0),
        )


async def lines(world: World) -> None:
    for project, count in (("shared", 3), ("foreign", 1), ("mine", 55)):
        extra = {"id": BILLS[project]} if project in BILLS else {}
        bill = await world.fill(BOQ, **extra, project_id=ids(world, project), name="LV", metadata="{}")
        for n in range(count):
            heading = project == "shared" and n == 0
            await world.fill(
                POSITION,
                boq_id=bill,
                ordinal=f"01.{n:03}",
                description="Stahlbeton – Ärger 50%" if n == 1 else f"Zeile {n}",
                unit="section" if heading else "m3",
                quantity="0" if heading else "2.5",
                unit_rate="" if heading else "100",
                sort_order=n,
                classification="{}",
                cad_element_ids="[]",
                metadata="{}",
            )


ELEMENTS = [
    {"category": "Walls", "type name": "W1", "volume": 2.5, "count": 1, "note": "a"},
    {"category": "Walls", "type name": "W2", "volume": "3.25", "count": 2, "note": None},
    {"category": "Doors", "volume": 0.1, "flag": True, "note": "Türblatt"},
    {"category": " None ", "type name": "W1", "volume": None},
]
MEASURE, RUN = "oe_takeoff_measurement", "oe_ai_takeoff_run"
SCOPE, PROFILE = "oe_takeoff_scope_item", "oe_takeoff_recognition_profile"
BASIS = "oe_estimate_basis_document"


async def changing(world: World) -> None:
    """What the writes need: a session with elements, runs with proposals, scope items, a basis."""
    await world.fill(
        CAD,
        session_id="cad-el",
        user_id=world.people["ben"],
        filename="haus.ifc",
        file_format="ifc",
        element_count=len(ELEMENTS),
        project_id=APART,
        is_permanent=False,
        expires_at=datetime.now(UTC) + timedelta(days=30),
        elements_data=json.dumps(ELEMENTS),
        columns_metadata="{}",
        created_at=START,
    )
    runs = {"mode": "pipeline", "user_id": world.people["ben"], "status": "review", "metadata": "{}"}
    world.objects["run_id"] = await world.fill(RUN, project_id=APART, **runs)
    world.objects["rooms_run"] = await world.fill(RUN, project_id=APART, **runs | {"mode": "rooms"})
    world.objects["far_run"] = await world.fill(RUN, project_id=world.projects["foreign"], **runs)
    for n, (value, confidence, status, unsure, linked) in enumerate(
        (
            (5, 0.9, "proposed", False, None),
            (2, 0.4, "proposed", False, None),
            (3, 0.8, "proposed", True, None),
            (None, 0.9, "proposed", False, None),
            (4, 0.9, "confirmed", False, None),
            (4, 0.9, "rejected", False, None),
            (1, 0.9, "proposed", False, "position"),
        ),
        1,
    ):
        metadata = {"ai_takeoff_run_id": world.objects["run_id"], "label": "Büro"} | (
            {"unsure": True} if unsure else {}
        )
        world.objects[f"m{n}"] = await world.fill(
            MEASURE,
            project_id=APART,
            type="area",
            points="[]",
            measurement_value=value,
            measurement_unit="m2",
            confidence=confidence,
            review_status=status,
            linked_boq_position_id=linked,
            metadata=json.dumps(metadata),
            created_at=START + timedelta(minutes=n),
        )
    for name, trade, zone, reason, who in (
        ("item_id", "Masonry", "", " by the client ", "excluded"),
        ("item_zone", "Drywall", "Attic", "later", "excluded"),
        ("item_own", "Drywall", "", "", "own"),
    ):
        world.objects[name] = await world.fill(
            SCOPE,
            project_id=APART,
            trade=trade,
            zone=zone,
            title=f"{trade} works",
            unit="m2",
            reason=reason,
            responsibility=who,
        )
    await world.fill(PROFILE, key="compare_profile", name="Compare", data="{}")
    for project, status in ((APART, "draft"), (world.projects["mine"], "final")):
        await world.fill(
            BASIS,
            project_id=project,
            title="LV basis",
            status=status,
            inclusions="[]",
            exclusions=json.dumps([{"id": "keep", "text": "Gerüst"}]),
            assumptions="[]",
        )


async def imports(world: World) -> None:
    """Three imports, a row drawn by hand and one without a stamp."""

    async def add(batch: Any, group: str, project: str = "shared", source: str = "table_import", **more: Any) -> None:
        stamp = {"batch_id": batch, "file_name": f"{batch}.csv", "file_sha256": "ab" * 32}
        stamp["imported_at"] = {"one": "2026-01-02T03:04:05+00:00", "two": "2026-02-02T03:04:05+00:00"}.get(batch)
        await world.add(
            MEASURE,
            project_id=ids(world, project),
            page=1,
            type="area",
            group_name=group,
            measurement_value=Decimal("1.5"),
            measurement_unit="m2",
            source=source,
            metadata=json.dumps({"import": stamp} if batch else {}),
            created_by=world.people["ann"],
            **more,
        )

    for group in ("Walls", "Äußen", "walls", "Walls"):
        await add("one", group)
    await add("one", "Walls", linked_boq_position_id="7c2e0000-0000-4000-8007-000000000001")
    await add("two", "Floors")
    await add(None, "No stamp")
    await add("one", "Drawn", source="manual")
    await add("far", "Theirs", "foreign")


async def seed(world: World) -> None:
    """Nothing: the rows are only there while these cases run."""


async def documents(world: World) -> None:
    """Drawings of several kinds, and a plan-read run."""
    pages = [{"page": 1, "text": "x"}, {"page": 2, "text": " "}, {"page": 3, "has_text": False}]
    for at, (key, project, who, status, data, meta) in enumerate(
        (
            ("doc_pages", APART, "ben", "analyzed", pages, {"stage": "done", "processing_started_at": "2026-01-01"}),
            ("doc_meta", APART, "ben", "error", [], {"error_code": "bad_file", "pages_without_text": 2}),
            ("doc_own", None, "ann", "uploaded", [], {"pages_without_text_list": [4, 5]}),
            ("doc_far", world.projects["foreign"], "ben", "uploaded", [], {}),
        )
    ):
        world.objects[key] = await world.fill(
            "oe_takeoff_document",
            project_id=project,
            owner_id=world.people[who],
            filename=f"{key} Ü.pdf",
            pages=3,
            size_bytes=1000,
            status=status,
            page_data=json.dumps(data),
            analysis="{}",
            metadata=json.dumps(meta),
            created_at=START + timedelta(hours=at),
        )


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    await sessions(world)
    await lines(world)
    await changing(world)
    await imports(world)
    await documents(world)


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_takeoff_document WHERE filename LIKE 'doc\\_%'")
    await world.db.execute(f"DELETE FROM {CAD}")
    await world.db.execute(f"DELETE FROM {PROFILE} WHERE key = 'compare_profile'")
    await world.db.execute(f"DELETE FROM {RUN} WHERE id = $1", world.objects["far_run"])
    await world.db.execute(f"DELETE FROM {BASIS} WHERE title = 'LV basis'")
    await world.db.execute(f"DELETE FROM {MEASURE} WHERE group_name = 'Theirs'")
    await world.clear_apart(APART, BOQ, MEASURE, RUN, SCOPE)
    for bill in BILLS.values():
        await world.db.execute(f"DELETE FROM {BOQ} WHERE id = $1", bill)


def names(*wanted: str):  # noqa: ANN201
    return lambda body: [row["session_id"] for row in body] == list(wanted)


def found(count: int, truncated: bool = False):  # noqa: ANN201
    return lambda body: len(body["items"]) == count and body["truncated"] is truncated


def batches(*names: str):  # noqa: ANN201
    return lambda body: [b["batch_id"] for b in body["items"]] == list(names) and body["total"] == len(names)


EMPTY = [
    Case("no sessions", SESSIONS, check=lambda body: body == []),
    Case("no batches yet", BATCHES, check=lambda body: body == {"items": [], "total": 0}),
]

CASES = [
    Case("sessions", SESSIONS, check=names("in-anns-project", "live", "kept")),
    Case("saved sessions", SESSIONS + "?saved_only=true", check=names("kept")),
    Case("sessions of an administrator", SESSIONS, who="admin", check=lambda body: len(body) == 6),
    Case("sessions of a project", SESSIONS + "?project_id={shared}", check=names("kept", "cad-el")),
    Case("sessions of another person", SESSIONS, who="stranger", check=names()),
    Case("sessions of a foreign project", SESSIONS + "?project_id={foreign}", expect=404),
    Case("sessions, no such id", SESSIONS + "?project_id=x", expect=400, by="python"),
    Case("sessions, no sign-in", SESSIONS, who=None, expect=401),
    Case("sessions, a role without the permission", SESSIONS, who="nobody", expect=403),
    Case("bill lines", LINES + "{shared}", check=found(2)),
    Case("bill lines, searched", LINES + "{shared}&q=%C3%A4rger", check=found(1)),
    Case("bill lines, a percent sign", LINES + "{shared}&q=50%25", check=found(1)),
    Case("bill lines by number", LINES + "{shared}&q=%2001.002%20", check=found(1)),
    Case("bill lines, many", LINES + "{mine}", check=found(50, True)),
    Case("bill lines, a foreign project", LINES + "{foreign}", expect=404),
    Case("bill lines, an outsider", LINES + "{shared}", who="stranger", expect=404),
    Case("bill lines, no project", f"{API}/scope/boq-lines/", expect=422, by="python"),
    Case("bill lines, no sign-in", LINES + "{shared}", who=None, expect=401),
    Case("bill lines, a role without the permission", LINES + "{shared}", who="nobody", expect=403),
]


COUNTS = f"{API}/cad-data/value-counts/"
MEMBERS = f"{API}/cad-group/elements/"
DESCRIBE = f"{API}/cad-data/describe/"
AGGREGATE = f"{API}/cad-data/aggregate/"
ITEM = f"{API}/scope/{{item_id}}/"
COPY = f"{API}/scope/copy-exclusions/?project_id="
PROFILES = f"{API}/ai-takeoff/profiles/"
RUNS = f"{API}/ai-takeoff/runs/"
ACCEPT, REJECT, UNDO = (RUNS + "{run_id}/" + name for name in ("accept", "reject", "undo"))


def post(name: str, path: str, body=None, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def delete(name: str, path: str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="DELETE", expect=expect, **how)


def says(**wanted):  # noqa: ANN003, ANN201
    return lambda body: all(body[name] == value for name, value in wanted.items())


def rows(measured: int, run: int = 0) -> dict[str, int]:
    changed = {f"UPDATE {MEASURE}": measured} if measured else {}
    return changed | ({f"UPDATE {RUN}": run} if run else {})


def asked(**more) -> dict:  # noqa: ANN003
    return {"session_id": "cad-el", **more}


GONE = {f"DELETE {SCOPE}": 1}
BY_CATEGORY = {"group_by": ["category"], "aggregations": {"volume": "sum", "count": "max"}}

CANDIDATE = RUNS + "{run_id}/candidates/"
BASE = {"PATCH " + RUNS + "{run_id}/candidates/{measurement_id}": CANDIDATE + "{m0}"}
BODY = {
    "PATCH " + RUNS + "{run_id}/candidates/{measurement_id}": {"annotation": "Flur"},
    "POST " + COUNTS: asked(column="category"),
    "POST " + MEMBERS: asked(group_key={"category": "Walls"}),
    "POST " + DESCRIBE: asked(),
    "POST " + AGGREGATE: asked(**BY_CATEGORY),
    "POST " + f"{API}/ai-takeoff/runs/{{run_id}}/accept": {},
    "POST " + f"{API}/ai-takeoff/runs/{{run_id}}/reject": {},
}

#: Copying exclusions also asks to write the basis of estimate; profiles belong to administrators.
READERS = {
    f"{API}/scope/copy-exclusions/": Reader(("ann", "ben", "moved_on", "estimator", "manager", "superuser")),
    f"{PROFILES}{{key}}": ADMINS,
}

WRITES = [
    post("value counts", COUNTS, asked(column="category"), check=says(total=4, null_count=0)),
    post("value counts with gaps", COUNTS, asked(column="type name", limit=1), check=says(null_count=1)),
    post("value counts of fractions", COUNTS, asked(column="volume"), check=says(non_null_total=3)),
    post("value counts, no such column", COUNTS, asked(column="x"), 400, by="python"),
    post("value counts, no such session", COUNTS, {"session_id": "nope", "column": "x"}, 404, by="python"),
    post("value counts, an outsider", COUNTS, asked(column="category"), 404, who="stranger"),
    post("value counts, German", COUNTS, asked(column="x"), 400, by="python", headers={"Accept-Language": "de"}),
    post("value counts at once", COUNTS, asked(column="category"), together=3, statuses=(200,)),
    post("elements of a group", MEMBERS, asked(group_key={"category": "Walls"}), check=says(total_elements=2)),
    post("elements without a value", MEMBERS, asked(group_key={"category": "(empty)"}), check=says(total_elements=1)),
    post("elements of everything", MEMBERS, asked(group_key={}), check=says(total_elements=4)),
    post("elements of one's own session", MEMBERS, {"session_id": "live", "group_key": {}}),
    post(
        "elements of somebody else's session",
        MEMBERS,
        {"session_id": "live", "group_key": {}},
        404,
        who="ben",
        by="python",
    ),
    post("elements, a number as key", MEMBERS, asked(group_key={"count": 1}), 422, by="python"),
    post("description", DESCRIBE, asked(), check=says(total_elements=4, total_columns=6)),
    post("description of nothing", DESCRIBE, {"session_id": "live"}, check=says(total_columns=0)),
    post("description, expired", DESCRIBE, {"session_id": "expired"}, 410, by="python"),
    post("aggregate", AGGREGATE, asked(**BY_CATEGORY), check=says(total_count=4)),
    post(
        "aggregate every function",
        AGGREGATE,
        asked(group_by=["type name", "flag"], aggregations={"volume": "AVG", "count": "min", "note": "count"}),
    ),
    post(
        "aggregate, no such function",
        AGGREGATE,
        asked(group_by=["category"], aggregations={"volume": "p50"}),
        400,
        by="python",
    ),
    post("aggregate, no such column", AGGREGATE, asked(group_by=["x"], aggregations={}), 400, by="python"),
    delete("take an item off", ITEM, leaves=GONE),
    delete("take an item off twice", ITEM, again=404),
    delete("take an unknown item off", f"{API}/scope/{UNKNOWN}/", 404, by="python", leaves={}),
    delete("take an item off, German", f"{API}/scope/{UNKNOWN}/", 404, by="python", headers={"Accept-Language": "de"}),
    delete("take an item off, an outsider", ITEM, 404, who="stranger", leaves={}),
    delete("take an item off, a viewer", ITEM, 403, who="viewer", leaves={}),
    post("copy exclusions", COPY + "{shared}", check=says(copied=2), leaves={f"UPDATE {BASIS}": 1}),
    post("copy exclusions twice", COPY + "{shared}", again=200),
    post("copy exclusions at once", COPY + "{shared}", together=3, statuses=(200,)),
    post("copy exclusions into a final basis", COPY + "{mine}", None, 409, by="python", leaves={}),
    post("copy exclusions without a basis", COPY + "{foreign}", None, 409, who="admin", by="python", leaves={}),
    post("copy exclusions, an outsider", COPY + "{shared}", None, 404, who="stranger", leaves={}),
    post("copy exclusions, a viewer", COPY + "{shared}", None, 403, who="viewer", by="python", leaves={}),
    delete("delete a profile", PROFILES + "compare_profile", 200, who="admin", check=says(removed=True)),
    delete("delete a profile that is not there", PROFILES + "nothing", 200, who="admin", leaves={}),
    delete("delete a profile twice", PROFILES + "compare_profile", 200, who="admin", again=200),
    delete("delete a profile at once", PROFILES + "compare_profile", 200, who="admin", together=3, statuses=(200,)),
    delete("delete a profile as a manager", PROFILES + "compare_profile", 403, who="manager", leaves={}),
    post("accept a run", ACCEPT, {}, check=says(confirmed=3, unsure_skipped=1, blocked=1), leaves=rows(3, 1)),
    post("accept the confident", ACCEPT, {"min_confidence": 0.5}, check=says(confirmed=2, skipped=1)),
    post(
        "accept an unsure one by name",
        ACCEPT,
        {"measurement_ids": ["{m3}"], "acknowledge_unsure": True},
        check=says(confirmed=1, skipped=4),
        leaves=rows(1, 1),
    ),
    post("accept none of the named", ACCEPT, {"measurement_ids": ["{m5}"]}, check=says(confirmed=0), leaves={}),
    post("accept a run twice", ACCEPT, {}, again=200),
    post("accept, sure beyond one", ACCEPT, {"min_confidence": 2}, 422, by="python"),
    post("reject a run", REJECT, {}, check=says(rejected=5), leaves=rows(5)),
    post("reject one", REJECT, {"measurement_ids": ["{m1}"]}, check=says(rejected=1), leaves=rows(1)),
    post("reject a run twice", REJECT, {}, again=200),
    post("reject a run at once", REJECT, {}, together=3, statuses=(200,)),
    post("undo a run", UNDO, check=says(undone=5, kept_linked=1), leaves=rows(5, 1)),
    post("undo a run twice", UNDO, again=200),
    post("undo a run at once", UNDO, together=3, statuses=(200,)),
    *[
        post(f"{name} {what}", path.replace("{run_id}", run), body, 404, who=who, leaves={})
        for name, path, body in (("accept", ACCEPT, {}), ("reject", REJECT, {}), ("undo", UNDO, None))
        for what, run, who in (
            ("an unknown run", UNKNOWN, "ann"),
            ("a run of rooms", "{rooms_run}", "ann"),
            ("a run of a foreign project", "{far_run}", "ann"),
            ("a run, an outsider", "{run_id}", "stranger"),
        )
    ],
    post("undo an unknown run, German", f"{RUNS}{UNKNOWN}/undo", None, 404, headers={"Accept-Language": "de"}),
    post("accept, a viewer", ACCEPT, {}, 403, who="viewer", leaves={}),
]
CASES += WRITES
CASES += [
    Case("batches, newest first", BATCHES, check=batches("two", "one")),
    Case("batches, a group once", BATCHES, check=lambda b: b["items"][1]["groups"] == ["Walls", "walls", "Äußen"]),
    Case("batches, German", BATCHES, headers={"Accept-Language": "de"}),
    Case("batches, a project without any", IMPORTS + "?project_id={mine}", check=batches()),
    Case("batches of a foreign project", IMPORTS + "?project_id={foreign}", who="stranger", expect=404),
    Case("batches of a foreign project, administrator", IMPORTS + "?project_id={foreign}", who="admin"),
    Case("batches, no project", IMPORTS, expect=422, by="python"),
    Case("batches, not a project", IMPORTS + "?project_id=seven", expect=400, by="python"),
    Case("batches, a role without the permission", BATCHES, who="nobody", expect=403),
    Case("batches, no sign-in", BATCHES, who=None, expect=401),
]


def edit(name: str, row: str, body: dict, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, CANDIDATE + row, method="PATCH", body=body, expect=expect, **how)


CASES += [
    edit("note a proposal", "{m0}", {"annotation": "Flur «Ü»"}, leaves=rows(1)),
    edit("note a proposal with nothing", "{m0}", {}, leaves=rows(1)),
    edit("note a proposal with null", "{m2}", {"annotation": None, "class_key": None}, leaves=rows(1)),
    edit("an empty note", "{m0}", {"annotation": ""}, leaves=rows(1)),
    edit("note a decided proposal", "{m4}", {"annotation": "x"}, 409, leaves={}),
    edit("note no proposal", UNKNOWN, {"annotation": "x"}, 404, leaves={}),
    edit("note a proposal, a viewer", "{m0}", {"annotation": "x"}, 403, who="viewer", leaves={}),
    edit("note a proposal, an outsider", "{m0}", {"annotation": "x"}, 404, who="stranger", leaves={}),
    edit("a note too long", "{m0}", {"annotation": "x" * 501}, 422, by="python"),
    Case(
        "note through a run of rooms",
        RUNS + "{rooms_run}/candidates/{m0}",
        method="PATCH",
        body={"annotation": "x"},
        expect=404,
        leaves={},
    ),
]
DRAWINGS = f"{API}/documents/"
SAVED = f"{API}/measurements/"
SUMMARY = f"{API}/measurements/summary/"
ONE_SAVED = f"{API}/measurements/{{measurement_id}}"
AI_RUN = f"{API}/ai-takeoff/runs/{{run_id}}"
PLAN_RUN = f"{API}/plan-read/runs/{{run_id}}"
UNKNOWN_ID = "7c2e0000-0000-4000-8a77-0000000009ff"


def at(path: str, key: str, rest: str = "") -> str:
    """The path with the id of a seeded row, filled in when the case runs."""
    return path.replace("{measurement_id}", "{" + key + "}").replace("{run_id}", "{" + key + "}") + rest


BASE |= {
    DRAWINGS: DRAWINGS + "?project_id={shared}",
    SAVED: SAVED + "?project_id=" + APART,
    SUMMARY: SUMMARY + "?project_id=" + APART,
    ONE_SAVED: at(ONE_SAVED, "m1"),
    AI_RUN: at(AI_RUN, "run_id"),
    AI_RUN + "/candidates/": at(AI_RUN, "run_id", "/candidates/"),
    PLAN_RUN: at(PLAN_RUN, "rooms_run"),
    PLAN_RUN + "/proposals": at(PLAN_RUN, "run_id", "/proposals"),
}

CASES += [
    Case("drawings of a project", DRAWINGS + "?project_id=" + APART, check=lambda b: len(b) == 2),
    Case("drawings of all my projects", DRAWINGS),
    Case("drawings of an administrator", DRAWINGS, who="admin"),
    Case("drawings, somebody outside", DRAWINGS, who="stranger"),
    Case("drawings of a project of others", DRAWINGS + "?project_id={foreign}", expect=404),
    Case("drawings, no such id", DRAWINGS + "?project_id=x", expect=400, by="python"),
    Case("measurements", SAVED + "?project_id=" + APART),
    Case("measurements of one kind", SAVED + "?project_id=" + APART + "&type=area&page=1&limit=2&offset=1"),
    Case("measurements of a group that is empty text", SAVED + "?project_id=" + APART + "&group="),
    Case("measurements of a project of others", SAVED + "?project_id={foreign}", expect=404),
    Case("measurement totals", SUMMARY + "?project_id=" + APART),
    Case("measurement totals, somebody outside", SUMMARY + "?project_id=" + APART, who="stranger", expect=404),
    Case("a measurement", at(ONE_SAVED, "m1"), check=lambda b: b["measurement_value"] == 5.0),
    Case("a measurement, somebody outside", at(ONE_SAVED, "m1"), who="stranger", expect=404),
    Case("a measurement, unknown", ONE_SAVED.replace("{measurement_id}", UNKNOWN_ID), expect=404, by="python"),
    Case("a run", at(AI_RUN, "run_id"), check=lambda b: b["unit_system"] == "metric"),
    Case("a run of another kind", at(AI_RUN, "rooms_run"), expect=404, by="python"),
    Case("a run of others", at(AI_RUN, "far_run"), who="stranger", expect=404),
    Case("candidates", at(AI_RUN, "run_id", "/candidates/"), check=lambda b: len(b["candidates"]) == 7),
    Case("candidates of others", at(AI_RUN, "far_run", "/candidates/"), who="stranger", expect=404),
    Case("a plan read", at(PLAN_RUN, "rooms_run"), check=lambda b: b["cost_usd_estimate"] == "0.0"),
    Case("a plan read of others", at(PLAN_RUN, "far_run"), who="stranger", expect=404),
    Case("a plan read, unknown", PLAN_RUN.replace("{run_id}", UNKNOWN_ID), expect=404, by="python"),
    Case("plan read proposals", at(PLAN_RUN, "run_id", "/proposals"), check=lambda b: len(b) == 7),
    Case("plan read proposals of others", at(PLAN_RUN, "far_run", "/proposals"), who="stranger", expect=404),
]
