"""Temporary works: items and permits of a project."""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_temp_works_permit", "oe_temp_works_item"]
ROOT = "/api/v1/temporary-works/projects"
ITEMS = ROOT + "/{shared}/items"
PERMITS = ROOT + "/{shared}/permits"
REGISTER = ROOT + "/{shared}/register"
LOADS = ROOT + "/{shared}/load-status"
START = datetime(2026, 1, 1, tzinfo=UTC)
#: One item of each project. The mobilisation and the temporary works routes both name it
#: `{item_id}`, and the two case files share these names, so they give the rows the same ids.
ITEM = {
    name: f"7e3b0000-0000-4000-8000-00000000000{i}"
    for i, name in enumerate(("shared", "own", "company", "foreign", "archived"))
}


async def seed(world: World) -> None:
    kinds = [("scaffold", "identified", "1"), ("formwork", "loaded", "2"), ("scaffold", "loaded", None)]
    for i, (kind, status, category) in enumerate(kinds):
        item = await world.add(
            "oe_temp_works_item",
            id=ITEM["shared"] if i == 1 else str(uuid.uuid4()),
            project_id=world.projects["shared"],
            reference=f"TW-{i:03}",
            title=f"Gerüst Süd {i}",
            tw_type=kind,
            status=status,
            design_check_category=category,
            required_load_date=date(2026, 4, 1 + i),
            sort_order=i % 2,
            required_strike_date=date(2026, 5, 1) if i == 2 else None,
            twc_user_id=world.people["ben"] if i else None,
            created_at=START + timedelta(minutes=i),
        )
        world.objects[f"tw{i}"] = item
    world.objects["item_id_shared"] = world.objects["tw1"]
    # The cases of who may open a project ask each project for one item of its own.
    for name in ("own", "company", "foreign", "archived"):
        world.objects[f"item_id_{name}"] = await world.add(
            "oe_temp_works_item",
            id=ITEM[name],
            project_id=world.projects[name],
            reference="TW-900",
            title="Schalung",
            tw_type="formwork",
        )
    for i, status in enumerate(["draft", "issued", "issued"]):
        world.objects["permit_id_shared"] = await world.add(
            "oe_temp_works_permit",
            project_id=world.projects["shared"],
            item_id=world.objects[f"tw{i % 2}"],
            permit_number=f"PTL-{i}",
            permit_type="permit_to_strike" if i == 1 else "permit_to_load",
            status=status,
            valid_from=date(2026, 4, 1) if i else None,
            valid_to=date(2026, 6, 30) if i == 2 else None,
            prereq_design_check_accepted=bool(i),
            prereq_inspection_passed=i == 2,
            created_at=START + timedelta(minutes=i),
        )
    for name in ("own", "company", "foreign", "archived"):
        world.objects[f"permit_id_{name}"] = await world.add(
            "oe_temp_works_permit",
            project_id=world.projects[name],
            item_id=ITEM[name],
            permit_number="PTL-900",
            permit_type="permit_to_strike",
            status="draft",
        )


#: What the general cases send.
BODY = {
    "POST " + ROOT + "/{project_id}/items": {"reference": "TW-950", "title": "New", "tw_type": "propping"},
    "PATCH " + ROOT + "/{project_id}/items/{item_id}": {"title": "Renamed"},
    "POST " + ROOT + "/{project_id}/items/{item_id}/permits": {
        "permit_number": "PTL-950",
        "permit_type": "permit_to_load",
    },
    "PATCH " + ROOT + "/{project_id}/permits/{permit_id}": {"conditions": "dry"},
}
#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    Case("all items", ITEMS, check=lambda body: len(body) == 3),
    Case("one type", ITEMS + "?tw_type=scaffold", check=lambda body: len(body) == 2),
    Case("one status", ITEMS + "?status=loaded", check=lambda body: len(body) == 2),
    Case("one check category", ITEMS + "?category=2", check=lambda body: len(body) == 1),
    Case("all filters", ITEMS + "?tw_type=formwork&status=loaded&category=2", check=lambda body: len(body) == 1),
    Case("no items", ROOT + "/{mine}/items", check=lambda body: body == []),
    Case("an unknown type", ITEMS + "?tw_type=nothing", expect=422, by="python"),
    Case("one item", ITEMS + "/{tw1}", check=lambda body: body["reference"] == "TW-001"),
    Case("an unknown item", ITEMS + "/{nothing}", expect=404, by="python"),
    Case("an item of another project", ROOT + "/{own}/items/{tw1}", who="lead", expect=404, by="python"),
    Case("all permits", PERMITS, check=lambda body: len(body) == 3),
    Case("permits of an item", PERMITS + "?item_id={tw0}", check=lambda body: len(body) == 2),
    Case("issued permits of an item", PERMITS + "?item_id={tw0}&status=issued", check=lambda body: len(body) == 1),
    Case("permits of an unknown item", PERMITS + "?item_id={nothing}", expect=404, by="python"),
    Case("an unknown permit status", PERMITS + "?status=x", expect=422, by="python"),
    Case("no permits", ROOT + "/{mine}/permits", check=lambda body: body == []),
    Case("the register today", REGISTER, check=lambda body: body["design_clearance_pct"] == "66.67"),
    *(
        Case(f"{report} as of {day}", ROOT + "/{shared}/" + report + "?as_of=" + day)
        for report in ("register", "load-status")
        for day in ("2026-03-31", "2026-04-01", "2026-06-30", "2026-07-01")
    ),
    Case(
        "two items bear load without a permit to load",
        LOADS + "?as_of=2026-04-02",
        check=lambda body: (
            len(body["compliance_breaches"]) == 2
            and [gate["cleared_to_load"] for gate in body["gate_statuses"]].count(True) == 1
        ),
    ),
    Case(
        "what is late",
        REGISTER + "?as_of=2026-05-02",
        check=lambda body: len(body["overdue_to_load"]) == 1 and len(body["overdue_to_strike"]) == 1,
    ),
    Case("an empty register", ROOT + "/{mine}/register", check=lambda body: body["design_clearance_pct"] is None),
    Case("no load to say", ROOT + "/{mine}/load-status", check=lambda body: body["is_compliant"] is True),
    Case("the register, German", REGISTER, headers={"Accept-Language": "de"}),
    Case("the register as of a word", REGISTER + "?as_of=today", expect=422, by="python"),
]

DELETED = {"DELETE oe_temp_works_item": 1, "DELETE oe_temp_works_permit": 2}


def delete(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    """An item that is removed with its permits, or a refusal by Python that leaves nothing."""
    how = {"leaves": DELETED, **how} if expect == 204 else {"leaves": {}, "by": "python", **how}
    return Case(f"an item is removed, {name}", path, method="DELETE", expect=expect, **how)


CASES += [
    delete("with its permits", ITEMS + "/{tw0}"),
    delete("without permits", ITEMS + "/{tw2}", leaves={"DELETE oe_temp_works_item": 1}),
    delete("twice", ITEMS + "/{tw0}", again=404),
    delete("at once", ITEMS + "/{tw0}", together=3, statuses=(204, 404)),
    delete("unknown", ITEMS + "/{nothing}", 404),
    delete("unknown, German", ITEMS + "/{nothing}", 404, headers={"Accept-Language": "de"}),
    delete("of another project", ROOT + "/{own}/items/{tw1}", 404, who="lead"),
    delete("by a viewer", ITEMS + "/{tw0}", 403, who="viewer", by="rust"),
    delete("by a stranger", ITEMS + "/{tw0}", 404, who="stranger", by="rust"),
]

TW, PTL = "oe_temp_works_item", "oe_temp_works_permit"
GERMAN = {"Accept-Language": "de"}
NOBODY = "00000000-0000-4000-8000-00000000dead"


def send(method: str, name: str, path: str, body: Any, expect: int, done: str, **how: Any) -> Case:
    if expect:
        how.setdefault("leaves", {done: 1} if expect < 300 else {})
    return Case(f"{method.lower()}: {name}", path, method=method, body=body, expect=expect, **how)


def new_item(name: str, expect: int = 201, project: str = "{shared}", body: Any = None, **how: Any) -> Case:
    sent = {"reference": "TW-100", "title": "New", "tw_type": "scaffold", **(body or {})}
    return send("POST", name, f"{ROOT}/{project}/items", sent, expect, f"INSERT {TW}", **how)


def new_permit(name: str, expect: int = 201, item: str = "{tw0}", body: Any = None, **how: Any) -> Case:
    sent = {"permit_number": "PTL-100", "permit_type": "permit_to_load", **(body or {})}
    return send("POST", name, f"{ITEMS}/{item}/permits", sent, expect, f"INSERT {PTL}", **how)


def change_item(name: str, body: Any, expect: int = 200, item: str = "{tw1}", **how: Any) -> Case:
    return send("PATCH", f"item: {name}", f"{ITEMS}/{item}", body, expect, f"UPDATE {TW}", **how)


def change_permit(name: str, body: Any, expect: int = 200, permit: str = "{permit_id_shared}", **how: Any) -> Case:
    return send("PATCH", f"permit: {name}", f"{PERMITS}/{permit}", body, expect, f"UPDATE {PTL}", **how)


def names(*rules: str) -> Any:
    """The refusal names each of these rules."""
    return lambda body: all(f"temporary_works.{rule}" in str(body) for rule in rules)


READY = {
    "status": "approved_to_load",
    "design_check_category": "2",
    "designer_name": "A. Designer",
    "checker_name": "B. Checker",
    "twc_name": "C. Coordinator",
    "required_load_date": "2026-05-01",
    "required_strike_date": "2026-06-01",
    "design_due_date": "2026-04-01",
}
FORCE = {
    "status": "issued",
    "issued_at": "2026-04-28",
    "valid_from": "2026-05-01",
    "valid_to": "2026-06-01",
    "prereq_design_check_accepted": True,
    "prereq_inspection_passed": True,
}

CASES += [
    new_item("an item of defaults", check=lambda body: body["status"] == "identified" and body["sort_order"] == 0),
    new_item(
        "an item with everything",
        body=READY
        | {
            "reference": " TW-ü ",
            "description": "",
            "twc_user_id": NOBODY,
            "location": " Achse 1 ",
            "sort_order": 7,
            "notes": "a\nb",
            "formwork_assignment_id": NOBODY,
            "design_document_id": NOBODY,
            "check_certificate_document_id": NOBODY,
            "schedule_activity_id": NOBODY,
        },
        check=lambda body: body["reference"] == "TW-ü" and body["location"] == "Achse 1",
    ),
    new_item("an item, only a warning", body=READY | {"design_due_date": "2026-05-20"}),
    *(
        new_item(f"an item, {rule} {why}", 422, body=READY | body, check=names(rule), headers=headers)
        for headers in ({}, GERMAN)
        for rule, why, body in (
            ("independent_check", "nobody", {"checker_name": None}),
            ("independent_check", "the designer", {"checker_name": "a. designer"}),
            ("coordinator_assigned", "blank", {"twc_name": " "}),
            ("dates_in_order", "strike first", {"required_strike_date": "2026-04-15"}),
        )
    ),
    new_item(
        "an item, three rules",
        422,
        body=READY | {"checker_name": None, "twc_name": None, "required_strike_date": "2026-04-15"},
        check=names("independent_check", "coordinator_assigned", "dates_in_order"),
    ),
    new_item(
        "an item, names beyond ASCII",
        422,
        body=READY | {"designer_name": "Müller", "checker_name": "MÜLLER"},
        by="python",
    ),
    new_item("an item, a reference in use", 409, body={"reference": "TW-001"}),
    new_item("an item, in use before the rules", 409, body=READY | {"reference": "TW-001", "checker_name": None}),
    *(
        new_item(f"an item, refused {body}", 422, body=body, by="python")
        for body in (
            {"title": " "},
            {"tw_type": "x"},
            {"sort_order": -1},
            {"required_load_date": "soon"},
            {"status": None},
        )
    ),
    new_item("an item, a viewer", 403, who="viewer"),
    new_item("an item, a project of others", 404, "{own}"),
    new_item("an item, sent again", again=409, leaves={f"INSERT {TW}": 1}),
    change_item("texts", {"title": " Neu ", "notes": None, "location": "x", "sort_order": 3}),
    change_item("nothing", {}, leaves={}),
    change_item("the same", {"title": "Gerüst Süd 1", "status": "loaded"}, leaves={}),
    change_item("a new reference", {"reference": "TW-101"}),
    change_item("a reference in use", {"reference": "TW-000"}, 409),
    change_item("an old fault stays", {"status": "in_use"}),
    change_item("a new fault", {"required_strike_date": "2026-01-01"}, 422, check=names("dates_in_order")),
    change_item(
        "loaded without a coordinator", {"status": "loaded"}, 422, "{tw0}", check=names("coordinator_assigned")
    ),
    change_item("loaded without one, German", {"status": "loaded"}, 422, "{tw0}", headers=GERMAN),
    change_item("null for a status", {"status": None}, 0, by="python"),
    change_item("no item", {"title": "x"}, 404, NOBODY),
    change_item("an item of another project", {"title": "x"}, 404, "{item_id_own}"),
    change_item("a viewer", {"title": "x"}, 403, who="viewer"),
    change_item("twice", {"title": "x"}, again=200),
    change_item("at once", {"title": "x"}, 0, together=4, leaves={f"UPDATE {TW}": 1}),
    new_permit("a permit of defaults", check=lambda body: body["status"] == "draft"),
    new_permit(
        "a permit with everything",
        body=FORCE
        | {
            "issued_by": " Zoë ",
            "closed_at": "2026-05-30",
            "closed_by": NOBODY,
            "inspection_id": " i-1 ",
            "conditions": "dry",
        },
        check=lambda body: body["issued_by"] == "Zoë" and body["inspection_id"] == "i-1",
    ),
    *(
        new_permit(f"a permit, {rule} {body}", 422, body=FORCE | body, check=names(rule), headers=headers)
        for headers in ({}, GERMAN)
        for rule, body in (
            ("permit_validity_window", {"valid_to": "2026-04-01"}),
            ("permit_validity_window", {"closed_at": "2026-04-01"}),
            ("permit_to_load_prerequisites", {"prereq_design_check_accepted": False}),
            ("permit_to_load_prerequisites", {"prereq_inspection_passed": False}),
        )
    ),
    new_permit("a permit, refused", 422, body={"permit_type": "x"}, by="python"),
    new_permit("a permit for no item", 404, NOBODY),
    new_permit("a permit for an item of another project", 404, "{item_id_own}"),
    new_permit("a permit, a viewer", 403, who="viewer"),
    new_permit("a permit, at once", 0, together=3, leaves={f"INSERT {PTL}": 3}),
    change_permit("texts", {"conditions": " wet ", "issued_by": "x", "closed_by": NOBODY}),
    change_permit("nothing", {"status": "issued"}, leaves={}),
    change_permit("closed", {"status": "closed", "closed_at": "2026-06-01"}),
    change_permit(
        "without its inspection",
        {"prereq_inspection_passed": False},
        422,
        check=names("permit_to_load_prerequisites"),
    ),
    change_permit("ends before it starts", {"valid_to": "2026-03-01"}, 422, headers=GERMAN),
    change_permit("null for a prerequisite", {"prereq_inspection_passed": None}, 0, by="python"),
    change_permit("no permit", {"conditions": "x"}, 404, NOBODY),
    change_permit("a permit of another project", {"conditions": "x"}, 404, "{permit_id_own}"),
    change_permit("a viewer", {"conditions": "x"}, 403, who="viewer"),
]
