"""Mobilisation: the plan of a project and its readiness items."""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_site_prep_item", "oe_site_prep_plan"]
ROOT = "/api/v1/site-prep/projects"
ITEMS = ROOT + "/{shared}/items"
READINESS = ROOT + "/{shared}/readiness"
GATES = ROOT + "/{shared}/gate-status"
START = datetime(2026, 1, 1, tzinfo=UTC)
#: One item of each project. The mobilisation and the temporary works routes both name it
#: `{item_id}`, and the two case files share these names, so they give the rows the same ids.
ITEM = {
    name: f"7e3b0000-0000-4000-8000-00000000000{i}"
    for i, name in enumerate(("shared", "own", "company", "foreign", "archived"))
}


async def seed(world: World) -> None:
    plan = await world.add(
        "oe_site_prep_plan",
        project_id=world.projects["shared"],
        target_start_date=date(2026, 3, 1),
        notes="Zufahrt über den Hof",
        created_by=world.people["ben"],
    )
    for i, (category, status) in enumerate(
        [("access", "not_started"), ("other", "ready"), ("access", "blocked"), ("temporary_works", "ready")]
    ):
        item = await world.add(
            "oe_site_prep_item",
            id=ITEM["shared"] if i == 0 else str(uuid.uuid4()),
            project_id=world.projects["shared"],
            plan_id=plan if i % 2 == 0 else None,
            category=category,
            status=status,
            title=f"Bauzaun {i} – Prüfung",
            due_date=date(2026, 2, 1 + i) if i else None,
            completed_date=date(2026, 1, 15) if status == "ready" else None,
            is_gate=i % 2 == 0,
            sort_order=3 - i // 2,
            created_at=START + timedelta(minutes=i),
        )
        if i == 0:
            world.objects["readiness_item"] = item
    world.objects["item_id_shared"] = world.objects["readiness_item"]
    world.objects["readiness_plan"] = plan
    # The cases of who may open a project ask each project for its plan and one item of its own.
    for name in ("own", "company", "foreign", "archived"):
        await world.add("oe_site_prep_plan", project_id=world.projects[name])
        world.objects[f"item_id_{name}"] = await world.add(
            "oe_site_prep_item", id=ITEM[name], project_id=world.projects[name], title="Zaun"
        )


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    Case("the plan", ROOT + "/{shared}/plan", check=lambda body: body["notes"] == "Zufahrt über den Hof"),
    Case("no plan", ROOT + "/{mine}/plan", expect=404, by="python"),
    Case("all items in their order", ITEMS, check=lambda body: len(body) == 4),
    Case("one category", ITEMS + "?category=access", check=lambda body: len(body) == 2),
    Case("one status", ITEMS + "?status=ready", check=lambda body: len(body) == 2),
    Case("both filters", ITEMS + "?category=access&status=blocked", check=lambda body: len(body) == 1),
    Case("nothing matches", ITEMS + "?category=logistics_laydown", check=lambda body: body == []),
    Case("no items", ROOT + "/{mine}/items", check=lambda body: body == []),
    Case("an unknown category", ITEMS + "?category=nothing", expect=422, by="python"),
    Case("an empty status", ITEMS + "?status=", expect=422, by="python"),
    Case("one item", ITEMS + "/{readiness_item}", check=lambda body: body["is_gate"] is True),
    Case("an unknown item", ITEMS + "/{nothing}", expect=404, by="python"),
    Case("an item of another project", ROOT + "/{own}/items/{readiness_item}", who="lead", expect=404, by="python"),
    Case("readiness today", READINESS, check=lambda body: body["readiness_percent"] == 50.0),
    *(
        Case(f"{report} as of {day}", ROOT + "/{shared}/" + report + "?as_of=" + day)
        for report in ("readiness", "gate-status")
        for day in ("2025-12-31", "2026-02-03", "2026-03-01", "2026-03-02")
    ),
    Case(
        "what is overdue",
        READINESS + "?as_of=2026-02-04",
        check=lambda body: len(body["overdue_items"]) == 1 and body["days_to_target"] == 25,
    ),
    Case("the gates", GATES, check=lambda body: body["gate_total"] == 2 and body["gate_ready_count"] == 0),
    Case("readiness without items or plan", ROOT + "/{mine}/readiness", check=lambda body: body["categories"] == []),
    Case("gates without items", ROOT + "/{mine}/gate-status", check=lambda body: body["gate_ready"] is True),
    Case("readiness, German", READINESS, headers={"Accept-Language": "de"}),
    Case("a day that is none", READINESS + "?as_of=2026-02-30", expect=422, by="python"),
    Case("gates as of a word", GATES + "?as_of=today", expect=422, by="python"),
]

# Writes. The plan is created in Python: every project here has one already.

PLAN, FIRST = ROOT + "/{shared}/plan", ITEMS + "/{readiness_item}"
PLANS, ROWS = "oe_site_prep_plan", "oe_site_prep_item"
BODY = {
    f"PATCH {ROOT}/{{project_id}}/plan": {"status": "active"},
    f"POST {ROOT}/{{project_id}}/items": {"category": "access", "title": "Zufahrt"},
    f"PATCH {ROOT}/{{project_id}}/items/{{item_id}}": {"status": "in_progress"},
}
GERMAN = {"Accept-Language": "de"}
NEW = {"category": "access", "title": "Zufahrt"}
FULL = {
    "plan_id": "{readiness_plan}",
    "category": "permits_consents",
    "title": " Genehmigung – Süd ",
    "description": " Antrag\nläuft ",
    "status": "blocked",
    "responsible_party": "Bauamt",
    "due_date": "2026-04-05",
    "completed_date": "2026-04-06",
    "is_gate": True,
    "sort_order": 7,
    "notes": "",
}
EMPTIED = dict.fromkeys(("plan_id", "description", "responsible_party", "due_date", "completed_date", "notes"), None)


def write(method: str, name: str, path: str, body: Any = None, expect: int = 0, **how: Any) -> Case:
    """A write that leaves one change, or a refusal by Python that leaves nothing."""
    table = PLANS if path.endswith("/plan") else ROWS
    kind, good = {"POST": ("INSERT", 201), "PATCH": ("UPDATE", 200), "DELETE": ("DELETE", 204)}[method]
    if expect in (0, good):
        how = {"leaves": {f"{kind} {table}": how.pop("times", 1)}, **how}
    else:
        how = {"leaves": {}, "by": "python", **how}
    return Case(f"{method} {table}, {name}", path, method=method, body=body, expect=expect or good, **how)


def bad(method: str, path: str, good: dict[str, Any], **wrong: Any) -> list[Case]:
    """One request per value that Python does not take."""
    return [write(method, f"bad {name}", path, {**good, name: value}, 422) for name, value in wrong.items()]


CASES += [
    write(
        "PATCH",
        "every field",
        PLAN,
        {"target_start_date": "2026-05-04", "status": "complete", "notes": " Tor 2 "},
        check=lambda body: (body["target_start_date"], body["notes"]) == ("2026-05-04", "Tor 2"),
    ),
    write("PATCH", "emptied", PLAN, {"target_start_date": None, "notes": None}),
    write("PATCH", "nothing sent", PLAN, {}, leaves={}),
    write("PATCH", "the same values", PLAN, {"target_start_date": "2026-03-01", "status": "draft"}, leaves={}),
    write("PATCH", "twice", PLAN, {"status": "active"}, again=200),
    write("PATCH", "at once", PLAN, {"status": "active"}, together=3),
    write("PATCH", "no plan", ROOT + "/{mine}/plan", {"status": "active"}, 404),
    write("PATCH", "no plan, German", ROOT + "/{mine}/plan", {"status": "active"}, 404, headers=GERMAN),
    write("PATCH", "by a viewer", PLAN, {"status": "active"}, 403, who="viewer", by="rust"),
    write("PATCH", "by a stranger", PLAN, {"status": "active"}, 404, who="stranger", by="rust"),
    *bad("PATCH", PLAN, {}, target_start_date="2026-02-30", status="lost", notes="x" * 20001),
    write("POST", "defaults", ITEMS, NEW, check=lambda body: body["status"] == "not_started" and not body["is_gate"]),
    write("POST", "every field", ITEMS, FULL, check=lambda body: body["title"] == "Genehmigung – Süd"),
    write("POST", "nulls", ITEMS, {**NEW, **EMPTIED}),
    write("POST", "twice", ITEMS, NEW, again=201, times=2),
    write("POST", "at once", ITEMS, NEW, together=3, times=3),
    write("POST", "unknown plan", ITEMS, {**NEW, "plan_id": "{nothing}"}, 404),
    write("POST", "unknown plan, German", ITEMS, {**NEW, "plan_id": "{nothing}"}, 404, headers=GERMAN),
    write("POST", "plan of another project", ROOT + "/{mine}/items", {**NEW, "plan_id": "{readiness_plan}"}, 404),
    write("POST", "by a viewer", ITEMS, NEW, 403, who="viewer", by="rust"),
    write("POST", "by a stranger", ITEMS, NEW, 404, who="stranger", by="rust"),
    *bad(
        "POST",
        ITEMS,
        NEW,
        plan_id="x",
        category="crane",
        title="  ",
        status=None,
        responsible_party="x" * 256,
        due_date="soon",
        is_gate=None,
        sort_order=-1,
    ),
    write("PATCH", "every field", FIRST, FULL, check=lambda body: body["sort_order"] == 7),
    write("PATCH", "emptied", FIRST, EMPTIED, check=lambda body: body["plan_id"] is None),
    write("PATCH", "nothing sent", FIRST, {}, leaves={}),
    write("PATCH", "the same values", FIRST, {"status": "not_started", "is_gate": True, "sort_order": 3}, leaves={}),
    write("PATCH", "twice", FIRST, {"title": "Neu"}, again=200),
    write("PATCH", "at once", FIRST, {"title": "Neu"}, together=3),
    write("PATCH", "unknown", ITEMS + "/{nothing}", {"title": "x"}, 404),
    write("PATCH", "unknown, German", ITEMS + "/{nothing}", {"title": "x"}, 404, headers=GERMAN),
    write("PATCH", "unknown plan", FIRST, {"plan_id": "{nothing}"}, 404),
    write("PATCH", "of another project", ROOT + "/{own}/items/{readiness_item}", {"title": "x"}, 404, who="lead"),
    write("PATCH", "by a viewer", FIRST, {"title": "x"}, 403, who="viewer", by="rust"),
    *bad("PATCH", FIRST, {}, category="", title="", status="done", completed_date="1", sort_order=-1),
    write("DELETE", "twice", FIRST, again=404),
    write("DELETE", "at once", FIRST, together=3, statuses=(204, 404)),
    write("DELETE", "unknown", ITEMS + "/{nothing}", None, 404),
    write("DELETE", "unknown, German", ITEMS + "/{nothing}", None, 404, headers=GERMAN),
    write("DELETE", "of another project", ROOT + "/{own}/items/{readiness_item}", None, 404, who="lead"),
    write("DELETE", "by a viewer", FIRST, None, 403, who="viewer", by="rust"),
]
