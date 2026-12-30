"""Mobilisation: the plan of a project and its readiness items."""

import uuid
from datetime import UTC, date, datetime, timedelta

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
