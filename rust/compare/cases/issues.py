"""Cases for the issue list, its saved views and the answers of guests, read and written."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import (
    Case,
    Reader,
    World,
    as_sent,
)

API = "/api/v1/issues"
ID = "155e0000-0000-4000-8000-{:012}"
VIEWS = f"{API}/views/?project_id={{shared}}"
ANSWERS = f"{API}/guest-responses/?project_id={{shared}}"
START = datetime(2026, 4, 1, 12, 30, tzinfo=UTC)

EVENTS = f"{API}/share-links/{{link}}/events/"

TABLES = [
    "oe_issues_guest_response",
    "oe_issues_saved_view",
    "oe_documents_share_link_event",
    "oe_documents_share_link",
]
# What the role cases ask for: the project with the whole team.
LIST = f"{API}/?project_id={{shared}}"
KPIS = f"{API}/kpis/?project_id={{shared}}"
CHECKS = f"{API}/checks/?project_id={{shared}}"
BASE = {
    f"{API}/share-links/{{link_id}}/events/": VIEWS,
    f"{API}/": LIST,
    f"{API}/kpis/": KPIS,
    f"{API}/checks/": CHECKS,
}

VIEW = f"{API}/views/{{view_id}}/"
ACKNOWLEDGE = f"{API}/guest-responses/{{response_id}}/acknowledge/"
RECORDS = {ACKNOWLEDGE: True}
# Only the owner changes a view. A private one is unknown to everybody else, an administrator included.
READERS = {VIEW: Reader(("ann",), 404, admin=False, by="rust")}
BODY = {
    f"POST {API}/views/": {"project_id": "{project_id}", "name": "Offen"},
    VIEW: {"name": "Neu"},
}


async def seed(world: World) -> None:
    shared = world.projects["shared"]
    views = [("Mängel", "ann", False), ("Alle", "lead", True), ("Privat", "lead", False), ("b", "ann", True)]
    for at, (name, owner, open_) in enumerate(views):
        world.objects[("view_private", "view_lead", "view_lead_private", "view_shared_own")[at]] = await world.add(
            "oe_issues_saved_view", project_id=shared, owner_id=world.people[owner], name=name, is_shared=open_,
            filters='{"status": ["open"], "q": "Tür", "n": 2}' if at == 0 else "{}",
            created_at=START + timedelta(minutes=at),
        )  # fmt: skip
    link = ID.format(1)
    await world.add("oe_documents_share_link", id=link, token="t" * 40, created_by=world.people["ann"],
                    project_id=world.projects["mine"])  # fmt: skip
    for project in ("own", "company", "foreign", "archived"):
        world.objects[f"response_id_{project}"] = await world.add(
            "oe_issues_guest_response",
            project_id=world.projects[project],
            share_link_id=link,
            source="ncr",
            source_id="1",
            kind="comment",
            guest_name="Gast",
            guest_email="a@example.com",
            body="x",
            acknowledged=False,
            created_at=START,
        )
    links = {"issue_link": ("mine", "issue_set"), "bare_link": ("mine", "issue_set"),
             "document_link": ("mine", "document"), "foreign_link": ("foreign", "issue_set")}  # fmt: skip
    for at, (key, (project, scope)) in enumerate(links.items()):
        world.objects[key] = await world.add(
            "oe_documents_share_link", id=ID.format(10 + at), token=str(at) * 40, scope=scope,
            created_by=world.people["ann"], project_id=world.projects[project],
        )  # fmt: skip
    for at, action in enumerate(("created", "opened", "viewed", "responded")):
        await world.add(
            "oe_documents_share_link_event", link_id=world.objects["issue_link"], action=action,
            target_kind="ncr" if at > 1 else None, target_id=str(at) if at > 1 else None,
            guest_name="Jörg Gast" if at == 3 else None, guest_email="a@example.com" if at == 3 else None,
            ip_hash="0" * 32, user_agent="x", detail="internal", created_at=START + timedelta(minutes=at),
        )  # fmt: skip
    for at in range(6):
        world.objects["response_id_shared" if at == 1 else f"answer_{at}"] = await world.add(
            "oe_issues_guest_response", project_id=shared, share_link_id=link, source="punch" if at % 2 else "ncr",
            source_id=f"{at}:x" if at == 5 else str(at), kind="comment", guest_name=f"Gast {at}",
            guest_email="a@example.com", guest_company=None if at % 3 else "Bau «GmbH»", body="line\none",
            acknowledged=at % 3 == 0, created_at=START + timedelta(minutes=at),
        )  # fmt: skip


LATE = {"due_date": date(2026, 4, 20)}
PAPER, OLD_PAPER = ID.format(700), ID.format(701)
# What the list reads of other modules, on a project only these cases look at.
PLACED: list[tuple[str, str]] = []


async def arrive(world: World) -> None:
    """One or two records of every source, with the files, people and companies they name."""
    project = world.projects["mine"]
    people = world.people

    async def put(table: str, **values: Any) -> str:
        row = {"project_id": project} | values
        PLACED.append((table, await world.fill(table, **{key: value for key, value in row.items() if value != ...})))
        return PLACED[-1][1]

    def day(number: int) -> dict[str, Any]:
        moment = START + timedelta(days=number, microseconds=number % 2 * 120000)
        return {"created_at": moment, "updated_at": moment + timedelta(days=2, hours=7)}

    contact = world.objects["firm"] = await put("oe_contacts_contact", project_id=..., company_name="Bau «Süd» AG")
    team = await put("oe_teams_team", name="Rohbau")
    await put("oe_teams_roster_member", team_id=team, user_id=people["ann"], company_name=" Hochbau AG ")
    await put("oe_teams_roster_member", user_id=people["lead"], company_name="hochbau ag")
    await put("oe_teams_roster_member", team_id=team, contact_id=ID.format(770), company_name="Estrich KG")
    old = await put("oe_documents_document", id=OLD_PAPER, name="a.pdf", version=1, is_current_revision=False,
                    revision_code=" P01 ", **day(1))  # fmt: skip
    await put("oe_documents_document", id=PAPER, name="a.pdf", version=3, is_current_revision=True,
              parent_document_id=old, **day(2))  # fmt: skip
    versions = []
    for number, current in ((1, False), (2, True)):
        versions.append(
            await put(
                "oe_file_version", file_kind="document", file_id=PAPER, version_number=number, canonical_name="a.pdf",
                is_current=current,
            )
        )  # fmt: skip
    first, second = versions
    punch = {"status": "open", "title": "Tür klemmt", "priority": "high", **day(3)}
    await put("oe_punchlist_item", **punch, document_id=OLD_PAPER, file_version_id=first, area=" Achse 3 ",
              assigned_to=people["ann"], created_by=people["lead"], due_date=datetime(2026, 4, 20, tzinfo=UTC))  # fmt: skip
    await put("oe_punchlist_item", **punch | {"status": "in_progress", "title": " "}, asset_label="Pumpe 1")
    await put("oe_punchlist_item", **punch | {"status": "verified", "priority": "none"}, assigned_to=contact,
              verified_at=START + timedelta(days=9), document_id=PAPER)  # fmt: skip
    ncr = {"severity": "major", "ncr_type": "quality", "created_by": people["ann"], **day(4)}
    await put("oe_ncr_ncr", **ncr, ncr_number="NCR-901", title="Riss", status="under_review", due_date=date(2026, 5, 6),
              location_description="Keller", file_version_id=second, document_id="plan-7")  # fmt: skip
    asked = {"raised_by": people["ben"], "question": "x", **day(5)}
    await put("oe_rfi_rfi", **asked, rfi_number="RFI-901", subject="Höhe?", status="open", priority="urgent",
              assigned_to=ID.format(770), response_due_date="2026-05-04T00:00:00", date_required="2026-04-01")  # fmt: skip
    await put("oe_rfi_rfi", **asked, rfi_number="RFI-902", subject=" ", status="closed", ball_in_court=people["lead"],
              response_due_date="bald", date_required="2026-04-02", responded_at="2026-04-09T10:00:00+00:00")  # fmt: skip
    run = await put("oe_clash_run", name="R")
    clash = {"first_seen_run_id": run, "last_seen_run_id": run, **day(6)}
    await put("oe_clash_issue", **clash, signature_hash="abcdef0123456789", status="new", priority="blocker",
              server_assigned_id="", tags='["Lüftung", "x"]', **LATE)  # fmt: skip
    await put("oe_clash_issue", **clash, signature_hash="0123456789abcdef", status="reviewed", tags="[]",
              server_assigned_id="CL-2", assignee_id=people["ben"])  # fmt: skip
    for at, state in enumerate(("In Progress", " fixed ", "Done", "Neu")):
        await put("oe_bcf_topic", guid=ID.format(780 + at), title="" if at else "Thema", topic_status=state,
                  priority="Normal", topic_index=at or None, creation_author="a@example.com", assigned_to=" Büro ",
                  modified_date=START + timedelta(days=20), **day(7 + at))  # fmt: skip
    failed = {"inspection_type": "x", "inspector_id": people["clerk"], **day(8)}
    followed = await put("oe_inspections_inspection", **failed, inspection_number="QI-901", title="Beton", status="failed", location="Dach")
    await put("oe_inspections_inspection", **failed, inspection_number="QI-902", title="", status="completed", result="partial")
    await put("oe_inspections_inspection", **failed, inspection_number="QI-903", title="Gut", status="completed", result="pass")
    await put("oe_ncr_ncr", **ncr, ncr_number="NCR-902", title="", status="closed", linked_inspection_id=followed)
    visit = await put("oe_site_supervision_visit")
    remark = {"visit_id": visit, "ordinal": "7", **day(9)}
    await put("oe_site_supervision_entry", **remark, observation=" Zeile eins\nZeile zwei", category="deviation",
              status="open", structured_fields='{"due_date": "2026-05-09", "location": "Achse B"}')  # fmt: skip
    await put("oe_site_supervision_entry", **remark, observation=" ", category="remark", status="refused_motivated",
              structured_fields='{"due_date": null}')  # fmt: skip
    await put("oe_site_supervision_entry", **remark, observation="x", category="conformance", status="open")
    task = {"task_type": "issue", "status": "open", "priority": "urgent", "due_date": "2026-05-05", **day(10)}
    await put("oe_tasks_task", **task, title="Offen", created_by=people["ben"])
    await put("oe_tasks_task", **task, title="Privat, mine", is_private=True, responsible_id=people["ann"])
    await put("oe_tasks_task", **task, title="Privat, of another", is_private=True, created_by=people["ben"])
    await put("oe_tasks_task", **task | {"task_type": "task"}, title="Only a task")
    warranty = await put("oe_dlp_warranty")
    defect = {"warranty_id": warranty, "reference": "D-1", "responsible_party": " Estrich KG ", **day(11)}
    await put("oe_dlp_defect", **defect, description="Fuge", severity="minor", status="rectifying", **LATE)
    await put("oe_dlp_defect", **defect, description="", status="closed", raised_date=date(2026, 4, 3),
              rectified_date=date(2026, 4, 8))  # fmt: skip
    await put("oe_dlp_defect", **defect, description="As a punch item", status="open", punchlist_id="1")
    system = await put("oe_commissioning_system", name="Lüftung")
    found = {"project_id": ..., "system_id": system, "raised_by": people["ann"], **day(12)}
    await put("oe_commissioning_issue", **found, description="Laut", severity="Major", status="open")
    await put("oe_commissioning_issue", **found, description="", severity="x", status="closed", closed_at="2026-04-20")
    heard = {"kind": "noise", "response_due": date(2026, 5, 7), "reported_on": date(2026, 4, 1), **day(13)}
    await put("oe_site_logistics_neighbour_issue", **heard, description="Lärm\nnachts", state="received",
              location='{"label": "", "address": "Weg 1"}', overdue_notified_on=date(2026, 5, 8))  # fmt: skip
    await put("oe_site_logistics_neighbour_issue", **heard, description="", state="action_taken",
              owner_user_id=people["ann"])  # fmt: skip
    drawn = {"author_id": people["ann"], "geometry": "{}", **day(14)}
    await put("oe_markups_markup", **drawn, type="cloud", status="active", document_id=PAPER, page=2)
    await put("oe_markups_markup", **drawn, type="text", status="active", text="Erste\nZweite", page=0)
    await put("oe_markups_markup", **drawn, type="line", status="active", text=" ", page=1)
    await put("oe_markups_markup", **drawn, type="line", status="archived", label="Alt", page=1)
    hole = {"seq": 901, "number": "OP-901", "title": "", "level": " EG ", "host_element_name": "Wand", **day(15)}
    await put("oe_openings_request", **hole, status="approved", firestop_required=True, reviewer_id=people["clerk"])
    told = {"recipient_name": "x", "sender_name": "x", **day(16)}
    notice = await put("oe_site_notices_notice", **told, subject="Halt", kind="stop_work_order", status="issued",
                       recipient_user_ids=f'["{people["ann"]}"]', issued_by=" ", created_by=people["lead"])  # fmt: skip
    await put("oe_site_notices_notice", **told, subject="Entwurf", kind="x", status="draft")
    await put("oe_site_notices_notice", **told, subject="Alt", kind="x", status="closed", notice_number="N-1")
    for at, place in enumerate(("", " Hof ", "Dach")):
        await put("oe_site_notices_remark", notice_id=notice, ordinal=at, description="x", location=place)
    link = world.objects["issue_link"]
    task_id = next(key for table, key in PLACED if table == "oe_tasks_task")
    for at in range(2):
        await put("oe_issues_guest_response", share_link_id=link, source="task", source_id=task_id, kind="comment",
                  guest_name=f"Gast {at}", guest_email="a@example.com", body="x")  # fmt: skip


async def leave(world: World) -> None:
    while PLACED:
        table, key = PLACED.pop()
        await world.db.execute(f"DELETE FROM {table} WHERE id = $1", key)


MINE = f"{API}/?project_id={{mine}}&as_of=2026-05-06"


def listed(name: str, query: str = "", total: int | None = None, **how: Any) -> Case:
    if total is not None:
        how["check"] = lambda body: body["total"] == total
    return Case(f"the list, {name}", MINE + query, **how)


def seeded(body: Any, table: str) -> int:
    """How many rows of the page are the ones this module has put there."""
    return sum((table, item["raw_id"]) in PLACED for item in body["items"])


def from_(source: str) -> str:
    return f"&source={source}"


EVERY = "&status=open&status=in_progress&status=resolved&status=closed"
LISTED = [
    Case("the list of the team", LIST, expect=200),
    Case("the figures of the team", KPIS, expect=200),
    Case("the checks of the team", CHECKS, expect=200),
    Case("the list of someone else", f"{API}/?project_id={{foreign}}", expect=404),
    Case("the list, no project", f"{API}/", expect=422, by="python"),
    listed("what is open", check=lambda body: len(body["sources"]) == 14 and body["counts"]["by_source"]["bcf"] >= 3),
    listed("with what is closed", EVERY, check=lambda body: body["counts"]["by_status"]["closed"] > 5),
    *(
        listed(f"{source} alone", EVERY + from_(source), count)
        for source, count in (
            ("punch", 3),
            ("ncr", 2),
            ("rfi", 2),
            ("clash", 2),
            ("inspection", 2),
            ("supervision", 2),
            ("task", 2),
            ("defect", 2),
            ("commissioning", 2),
            ("neighbour", 2),
            ("markup", 3),
            ("opening", 1),
            ("site_notice", 2),
        )
    ),  # fmt: skip
    # Other modules keep topics in this project too.
    listed("bcf alone", EVERY + from_("bcf"), check=lambda body: seeded(body, "oe_bcf_topic") == 4),
    listed("only open ones of two", "&source=inspection&source=markup&status=open", 3),
    listed("words nobody knows", "&source=x&status=x&priority=x"),
    listed("closed alone", "&status=closed"),
    listed("by day", "&sort=due"),
    listed("the newest first", "&sort=created" + EVERY),
    listed("another order", "&sort=title", expect=422, by="python"),
    listed("a page", "&offset=3&limit=4", check=lambda body: len(body["items"]) == 4),
    listed("past the end", "&offset=900", check=lambda body: body["items"] == [] and body["total"] > 0),
    listed("too long a page", "&limit=501", expect=422, by="python"),
    listed("urgent", "&priority=critical&priority=high"),
    listed("given to me", "&assigned_to_me=true", check=lambda body: body["total"] == 4),
    listed("raised by me", "&issued_by_me=true"),
    listed("of my team", "&my_team=true"),
    listed("of nobody", "&assignee=__none__"),
    listed("of one person", "&assignee={ann}", check=lambda body: body["total"] == 4),
    listed("of a name", "&assignee=b%C3%BCro", 3),
    listed("of a company", "&company=hochbau%20AG"),
    listed("of a contact's company", "&company=%20Bau%20%C2%ABs%C3%BCd%C2%BB%20AG%20" + EVERY),
    listed("late", "&overdue=true"),
    listed("due this week", "&due_this_week=true"),
    listed("due between", "&due_from=2026-05-05&due_to=2026-05-07"),
    listed("due on no day", "&due_from=5.5.2026", expect=422, by="python"),
    listed("of a document", f"&document_id={PAPER}{EVERY}", 2),
    listed("of a document by name", "&document_id=plan-7", 1),
    listed("of an old file", "&stale_only=true", check=lambda body: body["counts"]["stale"] == 1),
    listed("of a place", "&location=ACHSE", 2),
    listed("searched", "&q=%20h%C3%96he", 1),
    listed("searched, a number", "&q=RFI-90" + EVERY, 2),
    listed("who opens it from outside", who="stranger", expect=404),
    Case(
        "the figures",
        f"{API}/kpis/?project_id={{mine}}&as_of=2026-05-06",
        check=lambda body: body["closed"] > 5 and body["avg_days_to_close"] > 0,
    ),  # fmt: skip
    Case("the figures of today", f"{API}/kpis/?project_id={{mine}}"),
    Case("the figures of someone else", f"{API}/kpis/?project_id={{foreign}}", expect=404),
    Case(
        "the checks",
        f"{API}/checks/?project_id={{mine}}",
        check=lambda body: len({found["rule_id"] for found in body["failed"]}) == 4,
    ),  # fmt: skip
    Case("the checks, German", f"{API}/checks/?project_id={{mine}}", headers={"Accept-Language": "de"}),
    Case("the checks of someone else", f"{API}/checks/?project_id={{foreign}}", expect=404),
]

SAVED = "oe_issues_saved_view"
ANSWERED = "oe_issues_guest_response"
NOWHERE = f"{API}/views/{ID.format(99)}/"


def create(what: str, expect: int = 201, project: str = "{shared}", **how: Any) -> Case:
    """A new view. What is no part of a case goes into the body."""
    case = {key: how.pop(key) for key in ("by", "who", "check", "leaves", "again", "together", "headers") if key in how}
    body = {"project_id": project, "name": "Offen", **how}
    case.setdefault("leaves", {f"INSERT {SAVED}": 1} if expect == 201 else {})
    return Case(what, f"{API}/views/", method="POST", expect=expect, body=body, **case)


def change(name: str, body: Any, expect: int = 200, of: str = "view_private", **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {SAVED}": 1} if expect == 200 else {})
    return Case(name, f"{API}/views/{{{of}}}/", method="PATCH", expect=expect, body=body, **how)


def delete(name: str, expect: int = 204, of: str = "view_private", **how: Any) -> Case:
    how.setdefault("leaves", {f"DELETE {SAVED}": 1} if expect == 204 else {})
    return Case(name, f"{API}/views/{{{of}}}/", method="DELETE", expect=expect, **how)


def acknowledge(name: str, of: str, expect: int = 200, **how: Any) -> Case:
    path = f"{API}/guest-responses/{of}/acknowledge/"
    return Case(name, path, method="POST", expect=expect, **how)


FILTERS = {
    "q": 'Tür "x"',
    "ids": ["punch:1", "ncr:2"],
    "stale_only": True,
    "location": "",
    "due_to": "2026-05-01",
    "due_from": None,
    "overdue": False,
    "my_team": True,
    "assignee": "a",
    "unknown": 1,
    "sources": [],
    "statuses": None,
}

WRITES = [
    create("a view", check=lambda body: body["filters"] == {} and body["is_mine"] and body["sort"] == "priority"),
    create("every field", name="  Mängel „x“  ", sort="due", is_shared=True, filters=FILTERS),
    create("a name of spaces", name=" "),
    create("no id list", filters={"ids": []}),
    create("a list of words", filters={"statuses": ["open"]}, by="python"),
    create("a long name", 422, name="x" * 121, by="python"),
    create("no name", 422, name=None, by="python"),
    create("filters that are null", 422, filters=None, by="python"),
    create("another sort", 422, sort="name", by="python"),
    create("a flag that is a text", filters={"overdue": "yes"}, by="python"),
    create("a project of someone else", 404, project="{foreign}", who="stranger"),
    create("sent twice", again=201, leaves={f"INSERT {SAVED}": 2}),
    create("sent four times at once", together=4, leaves={f"INSERT {SAVED}": 4}),
    change("another name", {"name": " Neu "}),
    change("every field of a view", {"name": "N", "filters": {"q": "a"}, "sort": "created", "is_shared": True}),
    change("nothing", {}, leaves={}),
    change("nulls", {"name": None, "filters": None, "sort": None, "is_shared": None}, leaves={}),
    change("the same name", {"name": "Mängel", "is_shared": False}, leaves={}),
    change("other filters", {"filters": {}}),
    change("a shared view of someone else", {}, 403, "view_lead"),
    change("a shared view of someone else, German", {}, 403, "view_lead", headers={"Accept-Language": "de"}),
    change("a private view of someone else", {}, 404, "view_lead_private"),
    change("a view of a project the owner cannot open", {}, 404, "view_lead", who="stranger"),
    Case("an unknown view", NOWHERE, method="PATCH", body={}, expect=404, leaves={}),
    change("changed twice", {"name": "x"}, again=200),
    change("changed four times at once", {"name": "x"}, together=4),
    delete("a view"),
    delete("a shared view of someone else", 403, "view_lead"),
    delete("a private view of someone else", 404, "view_lead_private"),
    delete("a view of a project the owner cannot open", 404, "view_lead", who="stranger"),
    Case("delete, an unknown view", NOWHERE, method="DELETE", expect=404, leaves={}),
    delete("deleted twice", again=404),
    delete("deleted four times at once", 0, together=4, statuses=(204, 404), leaves={f"DELETE {SAVED}": 1}),
    acknowledge("an answer", "{response_id_shared}", leaves={f"UPDATE {ANSWERED}": 1}),
    acknowledge("an answer already seen", "{answer_0}", leaves={}),
    acknowledge("an unknown answer", ID.format(99), 404, leaves={}),
    acknowledge("an unknown answer, German", ID.format(99), 404, headers={"Accept-Language": "de"}),
    acknowledge("an answer of someone else", "{response_id_foreign}", 404, who="stranger", leaves={}),
    acknowledge("seen twice", "{response_id_shared}", again=200, leaves={f"UPDATE {ANSWERED}": 1}),
    acknowledge("seen four times at once", "{response_id_shared}", together=4, leaves={f"UPDATE {ANSWERED}": 1}),
]

EMPTY = [
    Case("no views", VIEWS, check=lambda body: body == []),
    Case("no answers", ANSWERS, check=lambda body: body["total"] == 0),
]

CASES = [
    Case("views", VIEWS, check=lambda body: len(body) == 3 and any(view["is_mine"] for view in body)),
    Case("views of another", VIEWS, who="ben", check=lambda body: len(body) == 2),
    Case("views, someone else's", f"{API}/views/?project_id={{foreign}}", expect=404),
    Case("answers", ANSWERS, check=lambda body: body["total"] == 6),
    Case("answers of one issue", f"{ANSWERS}&issue_id=punch:1", check=lambda body: body["total"] == 1),
    Case("answers of an id with a colon", f"{ANSWERS}&issue_id=punch:5:x", check=lambda body: body["total"] == 1),
    Case("answers, no colon", f"{ANSWERS}&issue_id=punch", check=lambda body: body["total"] == 6),
    Case("answers, an empty id", f"{ANSWERS}&issue_id="),
    Case("answers, open", f"{ANSWERS}&unacknowledged=true", check=lambda body: body["total"] == 4),
    Case("answers, a page", f"{ANSWERS}&offset=2&limit=2"),
    Case("answers, too long an id", f"{ANSWERS}&issue_id={'x' * 81}", expect=422, by="python"),
    Case("events of a link", EVENTS.format(link="{issue_link}"), check=lambda body: body["total"] == 4),
    Case(
        "events, a page",
        EVENTS.format(link="{issue_link}") + "?offset=1&limit=2",
        check=lambda body: body["total"] == 4,
    ),
    Case(
        "events, past the end",
        EVENTS.format(link="{issue_link}") + "?offset=900",
        check=lambda body: body["items"] == [],
    ),
    Case("events of a link nobody used", EVENTS.format(link="{bare_link}"), check=lambda body: body["total"] == 0),
    Case("events, limit too large", EVENTS.format(link="{issue_link}") + "?limit=501", expect=422, by="python"),
    Case("events of a link to a document", EVENTS.format(link="{document_link}"), expect=404, by="python"),
    Case("events of no link", EVENTS.format(link="{unknown}"), expect=404, by="python"),
    Case("events of a foreign link", EVENTS.format(link="{foreign_link}"), expect=404),
    Case("events, stranger", EVENTS.format(link="{issue_link}"), who="stranger", expect=404),
    Case("events, no sign-in", EVENTS.format(link="{issue_link}"), who=None, expect=401),
    Case("answers, someone else's", f"{API}/guest-responses/?project_id={{foreign}}", expect=404),
    *WRITES,
    *LISTED,
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a view", "filters"),
]
