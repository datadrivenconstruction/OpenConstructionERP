"""Source documents with their expiry, the checklist and the notice drawn from both."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_source_data_checklist_item", "oe_source_data_document"]
ROOT = "/api/v1/source-data"
NOBODY = "00000000-0000-4000-8000-000000000000"
LARGE = [ROOT + "/documents?project_id={mine}"]
ITEMS = ROOT + "/checklist"
ITEM = ITEMS + "/{item_id}"
PAPER = ROOT + "/documents/{document_id}"
RECORDS = {ITEM: True, f"DELETE {PAPER}": True}
BODY = {f"POST {ITEMS}": {"project_id": "{project_id}", "label": "Plan"}, ITEM: {"label": "Neu"}}


def at(day: int) -> datetime:
    return datetime(2026, 6, day, 9, 0, 0, 1500 if day % 2 else 0, tzinfo=UTC)


async def document(world: World, project: str, day: int, name: str, status: str, **values: object) -> str:
    fields = {
        "doc_type": "permit",
        "notify_days_before": 30,
        "blocks_schedule": False,
        "notes": "",
        "metadata": "{}",
        "created_at": at(day),
        "updated_at": at(day),
        **values,
    }
    return await world.add("oe_source_data_document", project_id=project, name=name, status=status, **fields)


async def seed(world: World) -> None:
    today = datetime.now(UTC).date()
    shared = world.projects["shared"]
    first = await document(
        world,
        shared,
        1,
        "Baugenehmigung",
        "expired",
        owner="Bauamt",
        authority="Stadt Köln",
        identifier="B-17/4",
        issued_at=date(2024, 2, 29),
        valid_until=date(2025, 2, 28),
        shelf_life_days=365,
        blocks_schedule=True,
        notes="Verlängern",
        metadata='{"b": 1, "a": {"y": 0.5}}',
        created_by=world.people["ann"],
    )
    await document(world, shared, 2, "Vermessung", "expired", owner="Büro Nord", valid_until=date(2025, 3, 1))
    await document(world, shared, 3, "Lageplan", "expired", owner="Büro Nord", valid_until=date(2025, 3, 2))
    await document(
        world, shared, 4, "Baugrund", "expiring_soon", doc_type="geotech", valid_until=today + timedelta(days=9)
    )
    world.objects["document_id_shared"] = await document(
        world, shared, 5, "Grundbuch", "verified", doc_type="title_deed"
    )
    world.objects["source_doc_old"] = await document(world, shared, 6, "Alt", "superseded", superseded_by_id=first, valid_until=today)
    for order, (label, required, status, kind) in enumerate(
        [
            ("Permit", True, "satisfied", "permit"),
            ("Soil report", True, "pending", "geotech"),
            ("Survey", True, "waived", None),
            ("Photos", False, "pending", None),
            ("Access road", True, "pending", None),
        ]
    ):
        world.objects[f"item_{order}"] = await world.add(
            "oe_source_data_checklist_item",
            project_id=shared,
            label=label,
            required=required,
            status=status,
            doc_type=kind,
            satisfied_by_id=first if status == "satisfied" else None,
            created_at=at(order + 1),
            updated_at=at(order + 1),
        )
    world.objects["item_id_shared"] = world.objects["item_1"]
    world.objects["document_id_foreign"] = await document(
        world, world.projects["foreign"], 7, "Fremd", "received", valid_until=today
    )
    for project in ("own", "company", "foreign", "archived"):
        if project != "foreign":
            world.objects[f"document_id_{project}"] = await document(world, world.projects[project], 7, "P", "received")
        world.objects[f"item_id_{project}"] = await world.add(
            "oe_source_data_checklist_item",
            project_id=world.projects[project],
            label="P",
            required=True,
            status="pending",
        )
    for number in range(world.scale // 10):
        await document(
            world, world.projects["mine"], 8, f"D{number}", "received", valid_until=today + timedelta(days=number)
        )
    world.objects["source_doc"] = first


ITEM_TABLE = "oe_source_data_checklist_item"
PAPERS = "oe_source_data_document"
NEW_ITEM = {"project_id": "{shared}", "label": "Plan"}


def create(what: str, expect: int = 201, **how: Any) -> Case:
    """A new checklist item. What is no part of a case goes into the body."""
    case = {key: how.pop(key) for key in ("by", "who", "check", "leaves", "again", "together") if key in how}
    case.setdefault("leaves", {f"INSERT {ITEM_TABLE}": 1} if expect == 201 else {})
    return Case(what, ITEMS, method="POST", expect=expect, body=NEW_ITEM | how, **case)


def change(what: str, body: Any, expect: int = 200, of: str = "item_id_shared", **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {ITEM_TABLE}": 1} if expect == 200 else {})
    return Case(what, ITEMS + f"/{{{of}}}", method="PATCH", expect=expect, body=body, **how)


def remove(what: str, path: str, expect: int = 204, **how: Any) -> Case:
    how.setdefault("who", "manager")
    return Case(what, path, method="DELETE", expect=expect, **how)


ONE_ITEM = ITEMS + "/{item_id_shared}"
ONE_PAPER = ROOT + "/documents/{document_id_shared}"

WRITES = [
    create("an item", check=lambda body: body["status"] == "pending" and body["required"]),
    create(
        "every field of an item",
        label="  Baugrund  ",
        required=False,
        doc_type="geotech",
        satisfied_by_id="{document_id_shared}",
        status="waived",
        check=lambda body: body["label"] == "Baugrund",
    ),
    create("an unknown kind", 422, doc_type="nothing", by="python"),
    create("no label", 422, label=" ", by="python"),
    create("a long label", 422, label="x" * 256, by="python"),
    create("satisfied by a document that is not there", 0, satisfied_by_id=NOBODY, by="python"),
    create("an item sent twice", again=201, leaves={f"INSERT {ITEM_TABLE}": 2}),
    create("an item sent four times at once", together=4, leaves={f"INSERT {ITEM_TABLE}": 4}),
    change(
        "named by a document",
        {"satisfied_by_id": "{document_id_shared}"},
        check=lambda body: body["status"] == "satisfied",
    ),
    change(
        "named by a document and still open",
        {"satisfied_by_id": "{document_id_shared}", "status": "pending"},
        check=lambda body: body["status"] == "pending",
    ),
    change("another label", {"label": " Neu ", "required": False, "doc_type": "survey", "status": "waived"}),
    change("the kind taken away", {"doc_type": None}),
    change("nothing of an item", {}, leaves={}),
    change("the same label", {"label": "Soil report", "satisfied_by_id": None}, leaves={}),
    change("a label that is null", {"label": None}, 0, by="python"),
    change("an unknown item", {}, 404, of="none"),
    change("an item of someone else", {}, 404, of="item_id_foreign", who="stranger"),
    change("an item changed twice", {"label": "x"}, again=200),
    change("an item changed four times at once", {"label": "x"}, together=4),
    remove("an item removed", ONE_ITEM, leaves={f"DELETE {ITEM_TABLE}": 1}),
    remove("an unknown item removed", ITEMS + "/{none}", 404, leaves={}),
    remove("an item removed twice", ONE_ITEM, again=404, leaves={f"DELETE {ITEM_TABLE}": 1}),
    remove(
        "an item removed four times at once",
        ONE_ITEM,
        0,
        together=4,
        statuses=(204, 404),
        leaves={f"DELETE {ITEM_TABLE}": 1},
    ),
    remove("a document removed", ONE_PAPER, leaves={f"DELETE {PAPERS}": 1}),
    remove(
        "a document others point at",
        ROOT + "/documents/{source_doc}",
        leaves={f"DELETE {PAPERS}": 1, f"UPDATE {PAPERS}": 1, f"UPDATE {ITEM_TABLE}": 1},
    ),
    remove("an unknown document removed", ROOT + "/documents/{none}", 404, leaves={}),
    remove("a document removed twice", ONE_PAPER, again=404, leaves={f"DELETE {PAPERS}": 1}),
    remove(
        "a document removed four times at once",
        ONE_PAPER,
        0,
        together=4,
        statuses=(204, 404),
        leaves={f"DELETE {PAPERS}": 1},
    ),
]

P = "?project_id={shared}"
EMPTY = [
    Case("no documents", ROOT + "/documents" + P, check=lambda body: body == []),
    Case("no checklist", ROOT + "/checklist/summary" + P, check=lambda body: body["complete"]),
    Case(
        "nothing to complain about", ROOT + "/defective-inputs-notice" + P, check=lambda body: not body["has_defects"]
    ),
]
CASES = [
    Case("vocabulary", ROOT + "/meta", check=lambda body: len(body["doc_types"]) == 8),
    Case("vocabulary in Russian", ROOT + "/meta?locale=ru-RU", headers={"Accept-Language": "de"}),
    Case("vocabulary by the header", ROOT + "/meta", headers={"Accept-Language": "es-MX,es;q=0.9"}),
    Case("vocabulary, second language", ROOT + "/meta", headers={"Accept-Language": "fr, de"}),
    Case("vocabulary, unknown language", ROOT + "/meta?locale=xx", headers={"Accept-Language": "de"}),
    Case("documents", ROOT + "/documents" + P, check=lambda body: len(body) == 6 and body[-1]["name"] == "Grundbuch"),
    Case("documents by status", ROOT + "/documents" + P + "&status=expired", check=lambda body: len(body) == 3),
    Case("documents by type", ROOT + "/documents" + P + "&doc_type=geotech", check=lambda body: len(body) == 1),
    Case("documents of no status", ROOT + "/documents" + P + "&status=", check=lambda body: body == []),
    Case("expiring", ROOT + "/expiring-soon" + P, check=lambda body: len(body) == 4),
    Case("expiring, two", ROOT + "/expiring-soon" + P + "&limit=2", check=lambda body: len(body) == 2),
    Case("expiring, none", ROOT + "/expiring-soon" + P + "&limit=0", expect=422, by="python"),
    Case(
        "a bad limit for a foreign project",
        ROOT + "/expiring-soon?project_id={foreign}&limit=201",
        who="stranger",
        expect=422,
        by="python",
    ),
    Case("blocking", ROOT + "/blocking-schedule" + P, check=lambda body: len(body) == 1),
    Case(
        "notice",
        ROOT + "/defective-inputs-notice" + P,
        check=lambda body: body["recipient"] == "Büro Nord" and len(body["missing_items"]) == 2,
    ),
    Case("one document", ROOT + "/documents/{source_doc}", check=lambda body: body["days_until_expiry"] < 0),
    Case("one document, stranger", ROOT + "/documents/{source_doc}", who="stranger", expect=404),
    Case("no document", ROOT + "/documents/" + NOBODY, expect=404, by="python"),
    Case("checklist", ROOT + "/checklist" + P, check=lambda body: len(body) == 5 and not body[-1]["required"]),
    Case("summary", ROOT + "/checklist/summary" + P, check=lambda body: body["missing_required"][0] == "Access road"),
    *WRITES,
]


# Source documents: registered, changed, verified. Running out is announced once.
PAPER_LIST = ROOT + "/documents"
VERIFY = PAPER + "/verify"
NEW_PAPER = {"project_id": "{shared}", "name": "Baugrund 2", "doc_type": "geotech"}
BODY |= {f"POST {PAPER_LIST}": {"project_id": "{project_id}", "name": "Plan", "doc_type": "survey"}, f"PATCH {PAPER}": {}}
RECORDS |= {f"PATCH {PAPER}": True, VERIFY: True}
_PAPER_NEW = {f"INSERT {PAPERS}": 1}
_PAPER_CHANGED = {f"UPDATE {PAPERS}": 1}


def later(days: int) -> str:
    return (datetime.now(UTC).date() + timedelta(days=days)).isoformat()


def paper(what: str, more: dict, expect: int = 201, **how: Any) -> Case:
    how.setdefault("leaves", _PAPER_NEW if expect == 201 else {})
    return Case(what, PAPER_LIST, method="POST", expect=expect, body=NEW_PAPER | more, **how)


def amend(what: str, body: dict, expect: int = 200, of: str = "{document_id_shared}", **how: Any) -> Case:
    how.setdefault("leaves", _PAPER_CHANGED if expect == 200 else {})
    return Case(what, f"{PAPER_LIST}/{of}", method="PATCH", expect=expect, body=body, **how)


def verify(what: str, expect: int = 200, of: str = "{document_id_shared}", **how: Any) -> Case:
    how.setdefault("leaves", _PAPER_CHANGED if expect == 200 else {})
    return Case(what, f"{PAPER_LIST}/{of}/verify", method="POST", expect=expect, **how)


CASES += [
    paper(
        "a document with every field",
        {
            "owner": " Büro ",
            "authority": "Amt",
            "identifier": "G-1",
            "issued_at": "2026-01-02",
            "valid_until": "2099-01-01",
            "shelf_life_days": 90,
            "notify_days_before": 0,
            "blocks_schedule": True,
            "superseded_by_id": "{source_doc}",
            "status": "received",
            "notes": " n ",
            "metadata": {"zz": 1, "a": {"y": 0.5}},
        },
    ),
    paper("a document only asked for", {"valid_until": "2000-01-01"}),
    # Announced: the deliveries and the rest of what hears it are compared without a count.
    paper("a document that has run out", {"status": "received", "valid_until": "2000-01-01"}, leaves=None),
    paper("a document that runs out soon", {"status": "verified", "valid_until": later(10)}, leaves=None),
    paper("days the wrong way round", {"issued_at": "2026-02-02", "valid_until": "2026-02-01"}, 422, by="python"),
    paper("a state nobody sets", {"status": "expired"}, 422, by="python"),
    paper("superseded by a document that is not there", {"superseded_by_id": NOBODY}, 0, by="python"),
    paper("a document by someone outside", {}, 404, who="stranger"),
    paper("a document sent twice", {}, again=201, leaves={f"INSERT {PAPERS}": 2}),
    amend("a document changed", {"name": " Neu ", "owner": None, "notes": "x", "metadata": {"zz": 1, "a": 2}}),
    amend("a document with nothing sent", {}),
    amend("a document that now has run out", {"status": "received", "valid_until": "2000-01-01"}, leaves=None),
    amend("a document that stays run out", {"name": "x"}, of="{source_doc}"),
    amend("days that end before they begin", {"valid_until": "2000-01-01"}, 400, of="{source_doc}"),
    amend("a superseded one revived", {"status": "received"}, 400, of="{source_doc_old}"),
    amend("a document changed by a viewer", {}, 403, who="viewer", by="python"),
    amend("an unknown document changed", {}, 404, of=NOBODY, by="python"),
    amend("a document of someone else changed", {}, 404, of="{document_id_foreign}", who="stranger"),
    amend("a document changed at once", {"name": "y"}, together=3),
    verify("a document verified"),
    verify("a run out document verified", of="{source_doc}"),
    verify("a superseded document verified", 400, of="{source_doc_old}"),
    verify("a superseded document verified, German", 400, of="{source_doc_old}", headers={"Accept-Language": "de"}),
    verify("an unknown document verified", 404, of=NOBODY, by="python"),
    verify("a document verified twice", again=200, leaves=_PAPER_CHANGED),
]
