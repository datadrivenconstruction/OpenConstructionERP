"""Review cycles with the days left, their remarks, and the writes."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import (
    Case,
    World,
    as_sent,
)

CYCLE = "oe_review_authority_cycle"
REMARK = "oe_review_authority_remark"
TABLES = [REMARK, CYCLE]
ROOT = "/api/v1/review-authority/cycles/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8010-0000000000{:02}"
LATE, AHEAD, DONE, DRAFT, FOREIGN = (ID.format(i) for i in range(5))
UNKNOWN = ID.format(99)
#: Cycles the writes are asked with: a draft that can be submitted and a review with remarks in two states.
READY, WORK, UNDATED = ID.format(5), ID.format(6), ID.format(7)
OPEN, ANSWERED, SETTLED = ID.format(20), ID.format(21), ID.format(22)
SHARED = ROOT + "?project_id={shared}"


async def seed(world: World) -> None:
    now = datetime.now(UTC)

    async def cycle(row_id: str, at: int, project: str = "shared", **values: Any) -> None:
        row = {
            "id": row_id,
            "project_id": world.projects[project],
            "authority_name": f"Bauamt {at} – Süd",
            "metadata": "{}",
            "created_at": START + timedelta(minutes=at, microseconds=1200),
            **values,
        }
        await world.add(CYCLE, **row)

    await cycle(
        LATE,
        5,
        authority_kind="municipal",
        status="submitted",
        opened_at=START,
        sla_days=0,
        pinned_document_version="A",
        current_document_version="B",
        metadata=json.dumps({"b": 1.5}),
        submission_ref="S-1",
        jurisdiction="DE",
        notes="bitte prüfen",
        created_by=world.people["ben"],
    )
    await cycle(AHEAD, 4, status="submitted", opened_at=START, due_at=now + timedelta(days=10))
    await cycle(DONE, 3, status="approved", due_at=START, pinned_document_version="A", current_document_version="A")
    await cycle(DRAFT, 2, pinned_document_version="")
    await cycle(FOREIGN, 1, "foreign")
    for at in (2, 1):
        await world.add(
            REMARK,
            cycle_id=LATE,
            project_id=world.projects["shared"],
            ordinal=at,
            text=f"Anmerkung {at}",
            section="3.1" if at == 1 else None,
            responded_at=START if at == 2 else None,
            metadata="{}",
            created_at=START + timedelta(minutes=at, microseconds=3400),
        )
    await world.add(REMARK, cycle_id=DONE, project_id=world.projects["shared"], text="closed", metadata="{}")
    draft = {"current_document_version": "Rev 1", "metadata": json.dumps({"keep": "x", "b": 1})}
    await cycle(READY, 0, due_at=START + timedelta(days=900), **draft)
    await cycle(UNDATED, -2, **draft)
    await cycle(
        WORK,
        -1,
        status="under_review",
        opened_at=START,
        pinned_document_version="A",
        current_document_version="B",
    )
    for at, (row_id, status) in enumerate(((OPEN, "open"), (ANSWERED, "responded"), (SETTLED, "accepted")), 1):
        await world.add(
            REMARK,
            id=row_id,
            cycle_id=WORK,
            project_id=world.projects["shared"],
            ordinal=at,
            text="The fire door on level two has no rating" if status == "accepted" else f"Point {at}",
            status=status,
            metadata=json.dumps({"keep": "x"}),
            created_at=START,
        )


def moment(body: dict[str, Any], name: str) -> datetime:
    return datetime.fromisoformat(body[name])


def size(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


EMPTY = []

CASES = [
    Case("the vocabularies", "/api/v1/review-authority/meta"),
    Case("the vocabularies, German", "/api/v1/review-authority/meta", headers={"Accept-Language": "de-AT,en;q=0.5"}),
    Case(
        "the vocabularies, Russian by the query",
        "/api/v1/review-authority/meta?locale=ru_RU",
        headers={"Accept-Language": "es"},
    ),
    Case(
        "the vocabularies, a language without labels",
        "/api/v1/review-authority/meta",
        headers={"Accept-Language": "fr"},
    ),
    Case("the vocabularies, a role without the permission", "/api/v1/review-authority/meta", who="nobody", expect=403),
    Case("the vocabularies, no sign-in", "/api/v1/review-authority/meta", who=None, expect=401),
    Case("cycles, newest first", SHARED, check=lambda body: body[0]["overdue"] and body[1]["days_remaining"] == 10),
    Case("cycles in a state", SHARED + "&status=submitted", check=size(2)),
    Case("cycles of an empty state", SHARED + "&status=", check=size(0)),
    Case("cycles of an authority", SHARED + "&authority_kind=municipal", check=size(1)),
    Case("cycles, German", SHARED, headers={"Accept-Language": "de"}),
    Case("cycles of a foreign project", ROOT + "?project_id={foreign}", who="stranger", expect=404),
    Case("cycles, a role without the permission", SHARED, who="nobody", expect=403),
    Case("a cycle past its day", f"{ROOT}{LATE}/", check=lambda body: body["overdue"]),
    Case("a cycle decided", f"{ROOT}{DONE}/", check=lambda body: not body["overdue"]),
    Case("a cycle not submitted", f"{ROOT}{DRAFT}/", check=lambda body: body["days_remaining"] is None),
    Case("a cycle, no sign-in", f"{ROOT}{LATE}/", who=None, expect=401),
    Case("a cycle, a role without the permission", f"{ROOT}{LATE}/", who="nobody", expect=403),
    Case("a cycle of a foreign project", f"{ROOT}{FOREIGN}/", who="stranger", expect=404),
    Case("a cycle, unknown", f"{ROOT}{UNKNOWN}/", expect=404, by="python"),
    Case("a cycle, an id that is none", f"{ROOT}nothing/", expect=400, by="python"),
    Case("remarks in order", f"{ROOT}{LATE}/remarks/", check=lambda body: [r["ordinal"] for r in body] == [1, 2]),
    Case("remarks of an unchanged document", f"{ROOT}{DONE}/remarks/", check=size(1)),
    Case("remarks, a role without the permission", f"{ROOT}{LATE}/remarks/", who="nobody", expect=403),
    Case("remarks of a foreign project", f"{ROOT}{FOREIGN}/remarks/", who="stranger", expect=404),
    Case("stale remarks", f"{ROOT}{LATE}/stale-remarks", check=size(2)),
    Case("no stale remarks", f"{ROOT}{DONE}/stale-remarks", check=size(0)),
    Case("stale remarks, a role without the permission", f"{ROOT}{LATE}/stale-remarks", who="nobody", expect=403),
    Case("stale remarks of a foreign project", f"{ROOT}{FOREIGN}/stale-remarks", who="stranger", expect=404),
]

# The writes.

REMARKS = "/api/v1/review-authority/remarks/"
ONE_PATH = ROOT + "{cycle_id}/"
SUBMIT_PATH = ROOT + "{cycle_id}/submit"
MOVE_PATH = ROOT + "{cycle_id}/transition"
ADD_PATH = ROOT + "{cycle_id}/remarks"
RESPOND_PATH = REMARKS + "{remark_id}/respond"
DECIDE_PATH = REMARKS + "{remark_id}/decide"
_NEW = {"project_id": "{project_id}", "authority_name": "Bauamt"}
BODY = {
    f"POST {ROOT}": _NEW,
    f"PATCH {ONE_PATH}": {"notes": "neu"},
    f"POST {SUBMIT_PATH}": {},
    f"POST {MOVE_PATH}": {"target_status": "under_review"},
    f"POST {ADD_PATH}": {"text": "neu"},
    f"POST {RESPOND_PATH}": {"response_text": "done"},
    f"POST {DECIDE_PATH}": {"decision": "accepted"},
}
BASE = {
    f"PATCH {ONE_PATH}": f"{ROOT}{DRAFT}/",
    f"DELETE {ONE_PATH}": f"{ROOT}{DRAFT}/",
    f"POST {SUBMIT_PATH}": f"{ROOT}{READY}/submit",
    f"POST {MOVE_PATH}": f"{ROOT}{AHEAD}/transition",
    f"POST {ADD_PATH}": f"{ROOT}{AHEAD}/remarks",
    f"POST {RESPOND_PATH}": f"{REMARKS}{OPEN}/respond",
    f"POST {DECIDE_PATH}": f"{REMARKS}{ANSWERED}/decide",
}
GERMAN = {"Accept-Language": "de"}
ADDED, CHANGED, REMOVED = f"INSERT {CYCLE}", f"UPDATE {CYCLE}", f"DELETE {CYCLE}"
REMARKED, NOTED = f"INSERT {REMARK}", f"UPDATE {REMARK}"


def post(
    name: str, path: str, body: dict[str, Any], leaves: dict[str, int] | None, expect: int = 200, **how: Any
) -> Case:
    return Case(name, path, method="POST", body=body, expect=expect, leaves=leaves, **how)


def create(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", {ADDED: 1} if expect == 201 else {})
    return Case(name, ROOT, method="POST", body={"project_id": "{shared}", **body}, expect=expect, **how)


def patch(name: str, row: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", {CHANGED: 1} if expect == 200 else {})
    return Case(name, f"{ROOT}{row}/", method="PATCH", body=body, expect=expect, **how)


def delete(name: str, row: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("who", "manager")
    how.setdefault("leaves", {REMOVED: 1} if expect == 204 else {})
    return Case(name, f"{ROOT}{row}/", method="DELETE", expect=expect, **how)


_EVERY = {
    "authority_name": " Prüfamt Nord ",
    "authority_kind": "ahj",
    "submission_ref": " AZ 4/26 ",
    "current_document_version": " Rev 2 ",
    "sla_days": 30,
    "due_at": "2026-07-01T12:30:00.250000Z",
    "jurisdiction": "DE",
    "notes": " Frist beachten ",
    "metadata": {"b": "neu", "c": [1, 2.5]},
}
_REMARK = {
    "text": " Der Fluchtweg ist zu schmal ",
    "section": " 4.2 ",
    "norm_reference": " DIN 18065 ",
    "severity": "blocking",
    "metadata": {"page": 3},
}
_SUBMIT = f"{ROOT}{READY}/submit"
_MOVE = f"{ROOT}{AHEAD}/transition"
_ADD = f"{ROOT}{AHEAD}/remarks"
_RESPOND = f"{REMARKS}{OPEN}/respond"
_DECIDE = f"{REMARKS}{ANSWERED}/decide"

CASES += [
    create("cycle: every field", _EVERY),
    create("cycle: defaults", {"authority_name": "Bauamt"}),
    create("cycle: a moment without fraction", {"authority_name": "B", "due_at": "2026-07-01T00:00:00+00:00"}),
    create("cycle: twice", {"authority_name": "Bauamt"}, again=201, leaves={ADDED: 2}),
    create("cycle: at once", {"authority_name": "Bauamt"}, together=3, leaves={ADDED: 3}),
    create(
        "cycle: another offset",
        {"authority_name": "B", "due_at": "2026-07-01T12:00:00+02:00"},
        by="python",
        leaves=None,
    ),
    create(
        "cycle: a moment with no offset",
        {"authority_name": "B", "due_at": "2026-07-01T12:00:00"},
        0,
        by="python",
        leaves=None,
    ),
    create("cycle: an unknown kind", {"authority_name": "B", "authority_kind": "x"}, 422, by="python"),
    create("cycle: no days", {"authority_name": "B", "sla_days": 0}, 422, by="python"),
    create("cycle: no name", {"authority_name": "  "}, 422, by="python"),
    patch("cycle change: every field", DRAFT, _EVERY),
    patch("cycle change: nothing sent", READY, {}),
    patch(
        "cycle change: nulls", LATE, {"submission_ref": None, "due_at": None, "jurisdiction": None, "metadata": None}
    ),
    patch("cycle change: twice", DRAFT, _EVERY, again=200, leaves={CHANGED: 2}),
    patch("cycle change: at once", DRAFT, _EVERY, together=3),
    patch("cycle change: no name", DRAFT, {"authority_name": None}, 0, by="python", leaves=None),
    patch("cycle change: unknown", UNKNOWN, {"notes": "x"}, 404),
    patch("cycle change: unknown, German", UNKNOWN, {"notes": "x"}, 404, headers=GERMAN),
    patch("cycle change: of a foreign project", FOREIGN, {"notes": "x"}, 404),
    patch("cycle change: by someone outside", DRAFT, {"notes": "x"}, 404, who="stranger"),
    delete("cycle delete: with its remarks", WORK, leaves={REMOVED: 1, f"DELETE {REMARK}": 3}),
    delete("cycle delete: twice", DRAFT, again=404, leaves=None),
    delete("cycle delete: at once", DRAFT, together=3, statuses=(204, 404), leaves=None),
    delete("cycle delete: unknown", UNKNOWN, 404),
    delete("cycle delete: unknown, German", UNKNOWN, 404, headers=GERMAN),
    delete("cycle delete: of a foreign project", FOREIGN, 404),
    delete("cycle delete: by someone outside", DRAFT, 404, who="stranger"),
    post("submit: the current version", _SUBMIT, {}, {CHANGED: 1}),
    post(
        "submit: a version and a reference", _SUBMIT, {"document_version": " C ", "submission_ref": "S-9"}, {CHANGED: 1}
    ),
    # The day it is due is counted from now, so the two answers agree on the day and not on the time.
    post(
        "submit: without a day it is due",
        f"{ROOT}{UNDATED}/submit",
        {},
        {CHANGED: 1},
        random=r"(?<=\d{4}-\d\d-\d\d[T ])\d\d:\d\d:\d\d\.\d+",
        check=lambda body: moment(body, "due_at") - moment(body, "opened_at") == timedelta(days=body["sla_days"]),
    ),
    post("submit: an empty version", _SUBMIT, {"document_version": ""}, {CHANGED: 1}),
    post("submit: twice", _SUBMIT, {}, {CHANGED: 1}, again=400),
    post("submit: at once", _SUBMIT, {}, {CHANGED: 1}, together=3, statuses=(200, 400)),
    post("submit: nothing to pin", f"{ROOT}{DRAFT}/submit", {}, {}, 400),
    post("submit: nothing to pin, German", f"{ROOT}{DRAFT}/submit", {}, {}, 400, headers=GERMAN),
    post("submit: already", f"{ROOT}{LATE}/submit", {}, {}, 400),
    post("submit: unknown", f"{ROOT}{UNKNOWN}/submit", {}, {}, 404),
    post("submit: of a foreign project", f"{ROOT}{FOREIGN}/submit", {}, {}, 404),
    post("move: on", _MOVE, {"target_status": " under_review "}, {CHANGED: 1}),
    post("move: withdrawn", _MOVE, {"target_status": "withdrawn"}, {CHANGED: 1}),
    post("move: twice", _MOVE, {"target_status": "under_review"}, {CHANGED: 1}, again=400),
    post("move: at once", _MOVE, {"target_status": "under_review"}, {CHANGED: 1}, together=3, statuses=(200, 400)),
    post("move: not allowed", _MOVE, {"target_status": "approved"}, {}, 400),
    post("move: not allowed, German", _MOVE, {"target_status": "approved"}, {}, 400, headers=GERMAN),
    post("move: a state nobody knows", _MOVE, {"target_status": "gone"}, {}, 400),
    post("move: from an end", f"{ROOT}{DONE}/transition", {"target_status": "draft"}, {}, 400),
    post("move: a quoted state", _MOVE, {"target_status": "it's"}, {}, 400, by="python"),
    post("move: unknown", f"{ROOT}{UNKNOWN}/transition", {"target_status": "withdrawn"}, {}, 404),
    post("move: of a foreign project", f"{ROOT}{FOREIGN}/transition", {"target_status": "withdrawn"}, {}, 404),
    post("remark: every field", _ADD, _REMARK, {REMARKED: 1, CHANGED: 1}, 201),
    post("remark: no norm", _ADD, {"text": "x"}, {REMARKED: 1, CHANGED: 1}, 201),
    post("remark: an empty norm", _ADD, {"text": "x", "norm_reference": " "}, {REMARKED: 1, CHANGED: 1}, 201),
    post(
        "remark: a class of one's own", _ADD, {"text": "x", "classification": "defect"}, {REMARKED: 1, CHANGED: 1}, 201
    ),
    post("remark: on a draft", f"{ROOT}{DRAFT}/remarks", {"text": "x"}, {REMARKED: 1}, 201),
    post(
        "remark: a repeat",
        f"{ROOT}{WORK}/remarks",
        {"text": "No rating on the fire door of level two"},
        {REMARKED: 1, CHANGED: 1},
        201,
    ),
    post("remark: twice", _ADD, {"text": "x"}, {REMARKED: 2, CHANGED: 1}, 201, again=201),
    # Not asked at once: Python gives remarks raised together the same number.
    post("remark: an unknown severity", _ADD, {"text": "x", "severity": "x"}, {}, 422, by="python"),
    post("remark: unknown cycle", f"{ROOT}{UNKNOWN}/remarks", {"text": "x"}, {}, 404),
    post("remark: of a foreign project", f"{ROOT}{FOREIGN}/remarks", {"text": "x"}, {}, 404),
    post("respond: an open remark", _RESPOND, {"response_text": " Behoben "}, {NOTED: 1}),
    post("respond: twice", _RESPOND, {"response_text": "x"}, {NOTED: 1}, again=400),
    post("respond: at once", _RESPOND, {"response_text": "x"}, {NOTED: 1}, together=3, statuses=(200, 400)),
    post("respond: answered already", f"{REMARKS}{ANSWERED}/respond", {"response_text": "x"}, {}, 400),
    post(
        "respond: answered already, German",
        f"{REMARKS}{ANSWERED}/respond",
        {"response_text": "x"},
        {},
        400,
        headers=GERMAN,
    ),
    post("respond: nothing", _RESPOND, {"response_text": ""}, {}, 422, by="python"),
    post("respond: unknown", f"{REMARKS}{UNKNOWN}/respond", {"response_text": "x"}, {}, 404),
    post("respond: unknown, German", f"{REMARKS}{UNKNOWN}/respond", {"response_text": "x"}, {}, 404, headers=GERMAN),
    post("respond: by someone outside", _RESPOND, {"response_text": "x"}, {}, 404, who="stranger"),
    post("decide: accepted", _DECIDE, {"decision": "accepted"}, {NOTED: 1}),
    post("decide: with a note", _DECIDE, {"decision": "contested", "note": " siehe Anlage "}, {NOTED: 1}),
    post("decide: an empty note", _DECIDE, {"decision": "withdrawn", "note": ""}, {NOTED: 1}),
    post("decide: twice", _DECIDE, {"decision": "accepted"}, {NOTED: 1}, again=400),
    post("decide: at once", _DECIDE, {"decision": "accepted"}, {NOTED: 1}, together=3, statuses=(200, 400)),
    post("decide: too early", f"{REMARKS}{OPEN}/decide", {"decision": "accepted"}, {}, 400),
    post("decide: decided", f"{REMARKS}{SETTLED}/decide", {"decision": "contested"}, {}, 400),
    post("decide: no decision", _DECIDE, {"decision": "maybe"}, {}, 422, by="python"),
    post("decide: unknown", f"{REMARKS}{UNKNOWN}/decide", {"decision": "accepted"}, {}, 404),
    post("decide: by someone outside", _DECIDE, {"decision": "accepted"}, {}, 404, who="stranger"),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "cycle: every field", "metadata"),
    as_sent(CASES, "remark: every field", "metadata"),
]
