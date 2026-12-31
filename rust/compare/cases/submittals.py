"""Submittals: the register and one submittal, with what follows from their dates today."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

SUBMITTAL, CONTACT = TABLES = ["oe_submittals_submittal", "oe_contacts_contact"]
LIST = "/api/v1/submittals/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "7c2e0000-0000-4000-8007-00000000000{}"
FULL, NULLS, FOREIGN, ODD, FIRM, WEEK = (ID.format(i) for i in range(6))
UNKNOWN = ID.format(9)

_MANY = """
    INSERT INTO oe_submittals_submittal (id, created_at, updated_at, project_id, submittal_number, title,
                                         submittal_type, status, current_revision, ball_in_court, discipline,
                                         review_outcome, date_submitted, review_period_days, required_on_site_date,
                                         lead_time_weeks, long_lead)
    SELECT gen_random_uuid()::text, $1::timestamptz - i / 3 * interval '1 minute', $1, $2, 'B-' || i, 'compare ' || i,
           CASE WHEN i % 5 = 0 THEN 'sample' ELSE 'shop_drawing' END,
           (ARRAY['draft', 'submitted', 'under_review', 'approved', 'rejected', 'closed'])[1 + i % 6], 1, $4,
           CASE WHEN i % 4 = 0 THEN 'hvac' END, CASE WHEN i % 12 = 9 THEN 'approved_as_noted' END,
           to_char(current_date - i % 60, 'YYYY-MM-DD'), CASE WHEN i % 7 > 0 THEN i % 30 END,
           to_char(current_date + i % 200, 'YYYY-MM-DD'), CASE WHEN i % 3 > 0 THEN i % 20 END, i % 2 = 0
      FROM generate_series(1, $3::int) AS i"""

PLAIN = {"submittal_type": "product_data", "title": "submittal", "status": "draft", "current_revision": 1}
SORTS = (
    "created_at",
    "submittal_number",
    "title",
    "submittal_type",
    "discipline",
    "status",
    "review_outcome",
    "manufacturer",
    "date_submitted",
    "date_required",
    "date_returned",
    "required_on_site_date",
    "lead_time_weeks",
)


async def add_odd(world: World) -> None:
    """Rows that only Python can answer. They come late, so that they are in nobody else's way."""
    own = {**PLAIN, "project_id": world.projects["own"]}
    await world.add(SUBMITTAL, **own, id=ODD, submittal_number="O-1", metadata='{"share": 0.00001}')
    await world.add(SUBMITTAL, **own, id=WEEK, submittal_number="O-2", date_submitted="20260501 noon")


async def seed(world: World) -> None:
    def day(ahead: int) -> str:
        return (datetime.now(UTC).date() + timedelta(days=ahead)).isoformat()

    async def submittal(at: int, project: str = "shared", **values: Any) -> str:
        row = {
            **PLAIN,
            "project_id": world.projects[project],
            "submittal_number": f"SUB-{at:03}",
            "title": f"submittal {at}",
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        return await world.add(SUBMITTAL, **row)

    ben, ann = world.people["ben"], world.people["ann"]
    contact = {"contact_type": "supplier", "is_platform_user": False, "is_active": True}
    await world.add(CONTACT, **contact, id=FIRM, company_name=" Öz Klima GmbH ")
    await world.db.execute(_MANY, START, world.projects["shared"], min(world.scale, 5000), ben)
    await submittal(
        1,
        id=FULL,
        title="Lüftung \u2013 Gerät",
        spec_section="23 05 00",
        submittal_type="certificate",
        status="under_review",
        ball_in_court=ben,
        current_revision=2,
        submitted_by_org="Bau AG",
        reviewer_id=ann,
        approver_id="Ada, typed by hand",
        date_submitted=day(-20),
        date_required=day(5),
        linked_boq_item_ids=json.dumps(["a", UNKNOWN]),
        created_by=ben,
        metadata=json.dumps(
            {
                "description": 'Смета «Б» "quoted"\n',
                "review_notes": None,
                "n": 0.5,
                "attachments": [
                    {
                        "document_id": UNKNOWN,
                        "label": "Datenblatt Ü",
                        "added_by": ben,
                        "added_at": "2026-05-01T10:00:00+00:00",
                        "path": "x/y.pdf",
                        "size_bytes": 1234,
                    },
                    {"document_id": FULL, "path": ""},
                    "text",
                    {"document_id": NULLS, "size_bytes": "12"},
                ],
            }
        ),
        discipline="mechanical",
        manufacturer="Öz",
        model_reference="",
        country_of_origin="TR",
        supplier=FIRM,
        review_period_days=14,
        required_on_site_date=day(30),
        long_lead=True,
        lead_time_weeks=6,
        linked_drawing_ids=json.dumps([UNKNOWN]),
        distribution_list=json.dumps([ann, UNKNOWN, "typed", ben]),
        review_history=json.dumps([{"revision": 1, "outcome": "rejected", "code": "4"}, "text"]),
    )
    noted = [{"revision": 1, "resubmit_for_record": True}, {"revision": 2, "resubmit_for_record": False}]
    await submittal(
        2,
        id=NULLS,
        ball_in_court="",
        reviewer_id="",
        linked_boq_item_ids="null",
        metadata="null",
        linked_drawing_ids="null",
        distribution_list="null",
        review_history="null",
        supplier=" ",
        date_submitted="",
    )
    returned = {"date_submitted": "2026-03-01T10:00", "date_returned": "2026-03-15"}
    await submittal(
        3, status="closed", review_outcome="approved_as_noted", review_history=json.dumps(noted), **returned
    )
    await submittal(4, status="approved_as_noted", current_revision=2, review_history=json.dumps(noted), **returned)
    await submittal(5, status="closed", review_outcome=" rejected ", review_code=" 4 ", supplier=" Ada, by hand ")
    await submittal(6, status="revise_and_resubmit", date_submitted="2026-03-01", date_returned="2026-02-01")
    await submittal(7, status="submitted", date_submitted=day(3), review_period_days=0, lead_time_weeks=2)
    await submittal(8, status="submitted", date_submitted="1.5.2026 or so", review_period_days=-1, supplier=UNKNOWN)
    await submittal(9, supplier=ben, ball_in_court=ben, required_on_site_date=day(14), lead_time_weeks=2)
    await submittal(10, "foreign", id=FOREIGN)


def titles(*wanted: str):  # noqa: ANN201
    return lambda body: [item["title"] for item in body] == list(wanted)


FIRST = "Lüftung \u2013 Gerät"
SHARED = LIST + "?project_id={shared}"
SUMMARY = LIST + "summary/?project_id={shared}"
FILES = "/attachments/"
EMPTY = [
    Case("no submittals", SHARED, check=lambda body: body == []),
    Case("the summary of none", SUMMARY, check=lambda body: body["total"] == 0 and body["by_status"] == []),
]
CASES = [
    Case(
        "newest first, with the names",
        SHARED,
        check=lambda body: (
            [item["supplier_name"] for item in body[1:9]]
            == [None, None, None, "Ada, by hand", None, None, None, "Öz Klima GmbH"]
        ),
    ),
    Case("a page", SHARED + "&limit=3&offset=2", check=lambda body: len(body) == 3),
    Case("the largest page", SHARED + "&limit=100&offset=9", check=lambda body: len(body) == 100),
    Case("a page after the end", SHARED + "&offset=1000000", check=titles()),
    Case("by type", SHARED + "&type=certificate", check=titles(FIRST)),
    Case("by discipline", SHARED + "&discipline=mechanical", check=titles(FIRST)),
    Case("by status", SHARED + "&status=revise_and_resubmit", check=titles("submittal 6")),
    Case("by the mark on the stamp", SHARED + "&review_code=%204%20", check=titles("submittal 5")),
    Case("by the decision, also of older rows", SHARED + "&outcome=approved_as_noted&limit=5"),
    Case("by the decision in the status only", SHARED + "&outcome=approved&limit=5"),
    Case("by an unknown status", SHARED + "&status=nothing", check=titles()),
    Case("by an unknown discipline", SHARED + "&discipline=x_1", check=titles()),
    Case("all stored filters", SHARED + "&type=sample&status=draft&discipline=hvac&long_lead=true&limit=5"),
    *(
        Case(f"with {query}", f"{SHARED}&{query}")
        for query in (
            "review_overdue=true",
            "review_overdue=false&limit=5",
            "approval_late=true",
            "approval_late=0&offset=7&limit=5",
            "review_overdue=1&approval_late=1&long_lead=1",
            "review_overdue=true&type=sample&sort=title&order=asc",
            "review_overdue=true&offset=1000000",
        )
    ),
    *(
        Case(f"sorted by {name}, {order}", f"{SHARED}&sort={name}&order={order}&limit=20")
        for name in SORTS
        for order in ("asc", "desc")
    ),
    Case("only the direction is given", SHARED + "&order=asc", check=lambda body: body[0]["title"] == "submittal 9"),
    Case("German", SHARED + "&limit=5", headers={"Accept-Language": "de"}),
    *(
        Case(f"list with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in (
            "limit=0",
            "limit=101",
            "offset=-1",
            "type=x",
            "type=",
            "discipline=HVAC",
            "outcome=x",
            "review_code=" + "x" * 21,
            "long_lead=x",
            "sort=id",
            "order=up",
        )
    ),
    Case("a flag written as yes", SHARED + "&long_lead=yes&limit=5", by="python"),
    Case("no project", LIST, expect=422, by="python"),
    Case(
        "the summary",
        SUMMARY,
        check=lambda body: (
            body["total"] > 9
            and [entry["code"] for entry in body["by_outcome"]][:2] == ["approved", "approved_as_noted"]
        ),
    ),
    Case("the summary, German", SUMMARY, headers={"Accept-Language": "de"}),
    Case("a summary without a project", LIST + "summary/", expect=422, by="python"),
    Case("attachments", LIST + FULL + FILES, check=lambda body: len(body) == 3 and body[0]["downloadable"] is True),
    Case("no attachments", LIST + NULLS + FILES, check=lambda body: body == []),
    Case("attachments of a foreign project", LIST + FOREIGN + FILES, who="stranger", expect=404),
    Case("attachments of an unknown submittal", LIST + UNKNOWN + FILES, expect=404),
    Case(
        "one submittal",
        LIST + FULL,
        check=lambda body: (
            (body["days_in_review"], body["review_overdue_days"], body["approval_late_days"]) == (20, 6, 12)
            and len(body["distribution_names"]) == 2
            and len(body["review_history"]) == 1
        ),
    ),
    Case("a submittal of nulls", LIST + NULLS, check=lambda body: body["metadata"] == {}),
    Case("submittal of a foreign project", LIST + FOREIGN, who="stranger", expect=404),
    Case("submittal of the default company", LIST + FOREIGN, who="clerk"),
    Case("submittal of a foreign project, administrator", LIST + FOREIGN, who="admin"),
    Case("unknown submittal", LIST + UNKNOWN, expect=404),
    Case("submittal id that is none", LIST + "nothing", expect=400, by="python"),
    Case("submittal id in capitals", LIST + FULL.upper(), by="python"),
    Case("a tiny number in the metadata", LIST + "?project_id={own}", who="lead", by="python", before=add_odd),
    Case("a submittal with a tiny number", LIST + ODD, who="lead", by="python"),
    Case("a submittal with a date without dashes", LIST + WEEK, who="lead", by="python"),
]


DOCUMENT = "oe_documents_document"
TABLES.append(DOCUMENT)
LINKED = {f"UPDATE {SUBMITTAL}": 1}


async def to_link(world: World) -> None:
    """A submittal with two documents to link, made late and outside the project other modules count."""
    if "linked" in world.objects:
        return
    for name, project in (("plan", "company"), ("elsewhere", "own")):
        of = world.projects[project]
        world.objects[f"doc_{name}"] = await world.fill("oe_documents_document", project_id=of, name="Plan Ü.pdf")
    of = world.projects["company"]
    world.objects["linked"] = await world.fill(SUBMITTAL, project_id=of, status="draft", metadata="{}")


def link(name: str, expect: int, body: object = None, of: str = "{linked}", **how: Any) -> Case:
    how.setdefault("who", "admin")
    how.setdefault("before", to_link)
    how.setdefault("leaves", {})
    path = LIST + of + FILES
    return Case(f"link: {name}", path, method="POST", expect=expect, body=body, **how)


def unlink(name: str, expect: int, document: str = UNKNOWN, of: str = FULL, **how: Any) -> Case:
    how.setdefault("who", "manager")
    how.setdefault("leaves", LINKED if expect == 204 else {})
    path = f"{LIST}{of}/attachments/{document}"
    return Case(f"unlink: {name}", path, method="DELETE", expect=expect, **how)


PLAN = {"document_id": "{doc_plan}", "label": "  Zeichnung  "}
CASES += [
    link("a document", 201, PLAN, leaves=LINKED),
    link("the name of the document", 201, {"document_id": "{doc_plan}"}, leaves=LINKED),
    link("without a label of its own", 201, {"document_id": "{doc_plan}", "label": ""}, leaves=LINKED),
    link("twice", 201, PLAN, again=409, leaves=LINKED),
    link("an unknown document", 404, {"document_id": UNKNOWN}, by="python"),
    link("a document of another project", 0, {"document_id": "{doc_elsewhere}"}, by="python", leaves=None),
    link("an unknown submittal", 404, PLAN, of=UNKNOWN),
    link("a long label", 422, PLAN | {"label": "x" * 256}, by="python"),
    link("no document", 422, {}, by="python"),
    link("by a viewer", 403, PLAN, of=FULL, who="viewer"),
    link("by a stranger", 404, PLAN, of=FULL, who="stranger"),
    unlink("one", 204),
    unlink("twice", 204, again=404, leaves=LINKED),
    unlink("one that is not there", 404, UNKNOWN[:-1] + "8"),
    unlink("one that is not there, German", 404, UNKNOWN[:-1] + "8", headers={"Accept-Language": "de"}),
    unlink("from a submittal of nulls", 404, of=NULLS),
    unlink("from an unknown submittal", 404, of=UNKNOWN),
    unlink("by a viewer", 403, who="viewer"),
    unlink("by a stranger", 404, who="stranger"),
]


async def to_close(world: World) -> None:
    """Submittals to close, made late and outside the project other modules count."""
    if "close_approved" in world.objects:
        return
    of, ben = world.projects["company"], world.people["ben"]
    for status in ("approved", "rejected", "closed", "draft"):
        row = {**PLAIN, "project_id": of, "status": status, "ball_in_court": ben}
        world.objects[f"close_{status}"] = await world.fill(SUBMITTAL, **row)


TABLES.append("oe_activity_log")
CLOSED = {f"UPDATE {SUBMITTAL}": 1, "INSERT oe_activity_log": 1}


def close(name: str, of: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "admin")
    how.setdefault("before", to_close)
    how.setdefault("leaves", CLOSED if expect == 200 else {})
    return Case(f"close: {name}", LIST + of + "/close/", method="POST", expect=expect, **how)


def validated(name: str, one: str, **how: Any) -> Case:
    return Case(f"validate: {name}", f"{LIST}{one}/validate/", **how)


CASES += [
    close("an approved one", "{close_approved}", check=lambda body: body["status"] == "closed"),
    close("a rejected one", "{close_rejected}"),
    close("by a manager, still under review", FULL, 400, who="manager"),
    close("what is closed already", "{close_closed}", leaves={}),
    close("a draft", "{close_draft}", 400),
    close("by an editor", "{close_approved}", 403, who="ben"),
    close("by an editor, in German", "{close_approved}", 403, who="ben", headers={"Accept-Language": "de"}),
    close("unknown", UNKNOWN, 404),
    validated(
        "errors and warnings",
        FULL,
        check=lambda body: body["counts"]["total"] == 16 and body["status"] == "errors",
    ),
    validated("errors and warnings, German", FULL, headers={"Accept-Language": "de"}),
    validated("a submittal of nulls", NULLS, check=lambda body: body["counts"]["total"] == 16),
    validated("of a foreign project", FOREIGN, who="stranger", expect=404),
    validated("unknown", UNKNOWN, expect=404),
]
