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
        await world.add(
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
    Case("no permits", ROOT + "/{own}/permits", who="lead", check=lambda body: body == []),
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
