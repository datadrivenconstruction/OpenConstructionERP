"""Evidence packs: what a project has on record behind a claim."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_moc_entry", "oe_variations_order", "oe_variations_request", "oe_variations_notice"]
ROOT = "/api/v1/claims-evidence/projects/{}/pack"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "ec1de0ce-0000-4000-8000-0000000000{:02}"
QUERY = {ROOT.format("{project_id}"): "?subject_ref=Claim%201"}
OWN, MINE = ROOT.format("{own}"), ROOT.format("{mine}")

CHANGES = {
    "oe_variations_notice": {
        "description": "",
        "recipient_type": "owner",
        "recipient_name": "",
        "response_summary": "",
        "status": "issued",
    },
    "oe_variations_request": {
        "description": "",
        "classification": "scope_change",
        "urgency": "med",
        "estimated_cost_impact": Decimal("0"),
        "estimated_schedule_days": 0,
        "currency": "",
        "status": "draft",
        "decision_notes": "",
    },
    "oe_variations_order": {
        "final_cost_impact": Decimal("0"),
        "final_schedule_days": 0,
        "currency": "",
        "status": "issued",
    },
    "oe_changeorders_order": {
        "description": "",
        "reason_category": "client_request",
        "status": "draft",
        "cost_impact": Decimal("0"),
        "schedule_impact_days": 0,
        "currency": "",
    },
    "oe_moc_entry": {
        "description": "",
        "change_category": "engineering",
        "risk_level": "medium",
        "review_notes": "",
        "decision_notes": "",
        "cost_impact": Decimal("0"),
        "schedule_delta_days": 0,
        "currency": "",
        "status": "proposed",
    },
}


async def activity(world: World, number: int, at: timedelta, project: str, **values: object) -> None:
    row = {"entity_type": "rfi", "action": "created", "module": None, "metadata": "{}", "updated_at": START}
    scope = {} if "entity_id" in values else {"parent_entity_id": world.projects[project]}
    await world.add(
        "oe_activity_log",
        id=ID.format(number),
        tenant_id=None,
        created_at=START + at,
        **{**row, **scope, **values},
    )


async def seed(world: World) -> None:
    for number, (table, row) in enumerate(CHANGES.items()):
        for part, (code, title) in enumerate((("C-1", " Mehr Beton “C30” "), (" ", " "), ("", ""))):
            id = ID.format(10 * number + part + 40)
            at = START + timedelta(hours=part, microseconds=number)
            scope = {"id": id, "project_id": world.projects["own"], "created_at": at, "updated_at": START}
            await world.add(table, code=code, title=title, **scope, **row)
    second = timedelta(seconds=1)
    await activity(world, 1, second, "own", module="ncr", action="Approved", actor_id=world.people["ann"])
    await activity(world, 2, second, "own", module="ncr", action="raised", reason="Risse\nim Putz")
    await activity(world, 3, second / 2, "own", module=" Email ", action="", entity_type="")
    await activity(world, 4, second * 3, "own", module="", action="closed", entity_type="")
    await activity(world, 5, -second, "own", module="tasks", action="eot_granted", entity_id=world.projects["own"])
    await activity(world, 6, second, "mine", module=" ")
    await activity(world, 7, second, "foreign", module="ncr")
    for number in range(world.scale * 100):
        id = ID.replace("ec1de0ce", f"{number:08x}").format(9)
        values = {"entity_type": "rfi", "action": f"step {number % 7}", "module": "rfi", "metadata": "{}"}
        scope = {"parent_entity_id": world.projects["foreign"], "created_at": START - timedelta(minutes=number)}
        await world.add("oe_activity_log", id=id, **values, **scope)


EMPTY = [Case("a project without changes", ROOT.format("{shared}") + "?subject_ref=a")]

CASES = [
    Case(
        "the pack",
        OWN + "?subject_ref=Claim%201",
        who="lead",
        check=lambda body: body["entry_count"] >= 20 and body["warnings"] == [],
    ),
    Case("another basis", OWN + "?subject_ref=%20%C3%BC&basis=Bauzeit", who="lead"),
    Case("the newest activity", OWN + "?subject_ref=a&limit=2", who="lead", check=lambda b: b["entry_count"] >= 17),
    Case("a project of the caller", ROOT.format("{foreign}") + "?subject_ref=a", who="ben"),
    Case("all of a long history", ROOT.format("{foreign}") + "?subject_ref=a&limit=2000", who="admin"),
    Case("a project of somebody else", OWN + "?subject_ref=a", expect=404),
    Case("another language", OWN + "?subject_ref=a", who="lead", headers={"Accept-Language": "de"}),
    Case("no subject", OWN, who="lead", expect=422, by="python"),
    Case("a blank subject", OWN + "?subject_ref=%20", who="lead", expect=422, by="python"),
    Case("a blank basis", OWN + "?subject_ref=a&basis=", who="lead", expect=422, by="python"),
    Case("too many", OWN + "?subject_ref=a&limit=2001", who="lead", expect=422, by="python"),
    Case("an entry of no module", MINE + "?subject_ref=a", expect=422, by="python"),
]
