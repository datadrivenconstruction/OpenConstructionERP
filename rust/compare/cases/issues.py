"""Cases for the saved views of the issue list and the answers of guests, read and written."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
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
BASE = {API + "/share-links/{link_id}/events/": VIEWS}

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
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a view", "filters"),
]
