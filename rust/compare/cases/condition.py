"""Condition: assessments and actions of a project, with exact quantities and unit costs."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from kit import Case, World

TABLES = ["oe_condition_action", "oe_condition_assessment"]
ASSESSMENTS = "/api/v1/condition/assessments?project_id={shared}"
ACTIONS = "/api/v1/condition/actions?project_id={shared}"
START = datetime(2026, 1, 1, tzinfo=UTC)


async def seed(world: World) -> None:
    amounts = [(Decimal("12.50"), Decimal("0")), (Decimal("1000"), Decimal("0.0001")), (None, None)]
    for i, (quantity, cost) in enumerate(amounts):
        assessment = await world.add(
            "oe_condition_assessment",
            project_id=world.projects["shared"],
            element_name=f"Außenwand {i}",
            rating=i + 1,
            area="Nord" if i < 2 else "Süd",
            asset_ref=f"A-{i % 2}",
            quantity=quantity,
            unit_cost=cost,
            currency="EUR" if cost is not None else None,
            assessed_at=date(2026, 1, 10 + i),
            suggestion_confidence=0.75 if i else None,
            photos='[{"id": "p1", "caption": "Riss"}]' if i == 0 else "[]",
            created_at=START + timedelta(minutes=i),
        )
        await world.add(
            "oe_condition_action",
            project_id=world.projects["shared"],
            assessment_id=assessment,
            element_name=f"Außenwand {i}",
            action_type="repair",
            description="Fugen erneuern",
            first_year=2027 + i,
            priority=1,
            quantity=quantity,
            unit_cost=cost,
            status="proposed" if i < 2 else "approved",
            created_at=START + timedelta(minutes=i),
        )


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    Case("assessments, newest first", ASSESSMENTS, check=lambda body: body["total"] == 3),
    Case("one area", ASSESSMENTS + "&area=Nord", check=lambda body: body["total"] == 2),
    Case("one asset", ASSESSMENTS + "&asset_ref=A-1", check=lambda body: body["total"] == 1),
    Case("empty filters", ASSESSMENTS + "&area=&asset_ref=&inspection_id=", check=lambda body: body["total"] == 3),
    Case("of an unknown inspection", ASSESSMENTS + "&inspection_id=nothing", check=lambda body: body["total"] == 0),
    Case("too long an area", ASSESSMENTS + "&area=" + "x" * 256, expect=422, by="python"),
    Case(
        "no assessments",
        "/api/v1/condition/assessments?project_id={own}",
        who="lead",
        check=lambda body: body["items"] == [],
    ),
    Case("actions by year", ACTIONS, check=lambda body: body["total"] == 3),
    Case("approved actions", ACTIONS + "&status=approved", check=lambda body: body["total"] == 1),
    Case("an unknown status", ACTIONS + "&status=nothing", expect=422, by="python"),
]
