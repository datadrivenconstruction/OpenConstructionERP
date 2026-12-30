"""Change entries with their impacts."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_moc_impact", "oe_moc_entry"]
ROOT = "/api/v1/moc/"
LIST = ROOT + "?project_id={shared}"
ENTRY = "7b1c0d0e-0000-4000-8000-000000000001"
BARE = "7b1c0d0e-0000-4000-8000-000000000002"
ONE = ROOT + ENTRY


async def seed(world: World) -> None:
    start = datetime(2025, 1, 1, tzinfo=UTC)
    for i in range(60):
        row = {"id": {0: ENTRY, 1: BARE}[i]} if i < 2 else {}
        found = await world.add(
            "oe_moc_entry",
            project_id=world.projects["shared"],
            code=f"MOC-{i:03}",
            title=f"Änderung {i}",
            description="",
            change_category="engineering",
            risk_level="medium",
            review_notes="",
            decision_notes="",
            cost_impact=Decimal("1234.50") if i % 2 == 0 else Decimal(0),
            schedule_delta_days=i - 3,
            currency="EUR",
            status="approved" if i % 3 == 0 else "proposed",
            proposed_by=str(world.people["ann"]) if i % 2 else None,
            variation_order_id=ENTRY if i == 0 else None,
            response_due_date="2026-01-01" if i == 0 else None,
            metadata='{"source": "Ü", "n": [1, 2.5]}' if i == 0 else "{}",
            created_at=start + timedelta(minutes=i),
            **row,
        )
        world.objects[f"moc{i}"] = found
        for j in range(3 if i % 5 == 0 else 0):
            world.objects[f"moc{i}_impact{j}"] = await world.add(
                "oe_moc_impact",
                moc_entry_id=found,
                impact_area="cost",
                description=f"Impact {j}",
                severity="low",
                cost_impact=Decimal("-10.05") * j,
                schedule_delta_days=j,
                currency="",
                mitigation="",
                created_at=start + timedelta(minutes=i, seconds=j),
            )


EMPTY = [Case("no entries", LIST, check=lambda body: body == [])]
CASES = [
    Case("entries", LIST, check=lambda body: len(body) == 50),
    Case("entries, a page", LIST + "&offset=55&limit=200", check=lambda body: len(body) == 5),
    Case("entries of a status", LIST + "&status=approved&limit=7", check=lambda body: len(body) == 7),
    Case("entries of no status", LIST + "&status=nope", check=lambda body: body == []),
    Case("an entry", ONE, check=lambda body: len(body["impacts"]) == 3 and body["cost_impact"] == "1234.50"),
    Case("an entry without impacts", ROOT + BARE, check=lambda body: body["impacts"] == []),
    Case("impacts", ONE + "/impacts", check=lambda body: len(body) == 3),
    Case("impacts, none", ROOT + BARE + "/impacts", check=lambda body: body == []),
    Case("an entry, foreign", ONE, who="stranger", expect=404, by="python"),
    Case("impacts, foreign", ONE + "/impacts", who="stranger", expect=404, by="python"),
    Case("no such entry", ROOT + "{nothing}", expect=404, by="python"),
    Case("entries, foreign", ROOT + "?project_id={foreign}", who="stranger", expect=404),
]
LARGE = [LIST + "&limit=200"]

I, E = TABLES
#: Proposed, with three impacts.
FULL = ROOT + "{moc5}"
IMPACT = FULL + "/impacts/{moc5_impact0}"


def write(method: str, name: str, path: str, expect: int = 204, **how) -> Case:
    how = {"who": "manager", "leaves": {}} | how
    return Case(name, path, method=method, expect=expect, **how)


def refused(name: str, path: str, expect: int, **how) -> Case:
    return write("DELETE", name, path, expect, **({"by": "python"} | how))


CASES += [
    write("DELETE", "delete an entry", FULL, again=404, leaves={f"DELETE {E}": 1, f"DELETE {I}": 3}),
    write("DELETE", "delete a bare entry", ROOT + BARE, leaves={f"DELETE {E}": 1}),
    refused("delete an approved entry", ONE, 409),
    refused("delete an entry as editor", FULL, 403, who="ann"),
    refused("delete an entry from outside", FULL, 404, who="stranger"),
    refused("delete no entry", ROOT + "{nothing}", 404),
    write("DELETE", "delete an impact", IMPACT, again=404, who="ann", leaves={f"DELETE {I}": 1}),
    refused("delete an impact of another entry", FULL + "/impacts/{moc10_impact0}", 404, who="ann"),
    refused("delete an impact as viewer", IMPACT, 403, who="viewer"),
    refused("delete an impact from outside", IMPACT, 404, who="stranger"),
    refused("delete no impact", FULL + "/impacts/{nothing}", 404, who="ann"),
]
