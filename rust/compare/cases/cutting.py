"""Cutting jobs with the figures of their newest plan, and the plans of a job."""

from datetime import UTC, datetime
from decimal import Decimal

from kit import Case, World

TABLES = [
    "oe_cutting_plan",
    "oe_cutting_piece",
    "oe_cutting_stock",
    "oe_cutting_job",
]
ROOT = "/api/v1/cutting/jobs/"
NOBODY = "00000000-0000-4000-8000-000000000000"


def at(day: int) -> datetime:
    return datetime(2026, 5, day, 8, 0, 0, 120 if day % 2 else 0, tzinfo=UTC)


async def seed(world: World) -> None:
    project = world.projects["shared"]
    jobs = []
    for day, name, kind in ((1, "Stäbe", "linear"), (2, "Platten", "sheet"), (3, "Leer", "linear")):
        jobs.append(
            await world.add(
                "oe_cutting_job",
                project_id=project,
                name=name,
                kind=kind,
                material="S235" if day == 1 else "",
                status="draft",
                source_type="manual",
                created_at=at(day),
                updated_at=at(day),
            )
        )
    for order, quantity in enumerate((3, 4)):
        await world.add(
            "oe_cutting_piece",
            job_id=jobs[0],
            ref=f"P{order}",
            length_mm=Decimal("1200.5"),
            quantity=quantity,
            sort_order=order,
        )
    await world.add("oe_cutting_stock", job_id=jobs[0], ref="S1", length_mm=Decimal("6000"), unit_cost=Decimal("12.5"))
    for day, cost in ((4, "100"), (5, "87.1234")):
        await world.add(
            "oe_cutting_plan",
            job_id=jobs[0],
            project_id=project,
            kind="linear",
            algorithm="ffd",
            stock_count=day,
            pieces_placed=7,
            pieces_unplaced=0,
            stock_total=Decimal("6000"),
            pieces_total=Decimal("5000"),
            offcut_total=Decimal("900.5"),
            scrap_total=Decimal("99.5"),
            exact=False,
            elapsed_ms=1,
            layout="{}",
            stock_usage="[]",
            offcuts="[]",
            unplaced="[]",
            validation="{}",
            settings="{}",
            yield_pct=Decimal("91.5"),
            waste_pct=Decimal("8.5"),
            cost=Decimal(cost),
            currency="EUR",
            proven_optimal=day == 5,
            applied_at=at(day) if day == 5 else None,
            created_at=at(day),
        )
    world.objects["cut_job"] = jobs[0]


EMPTY = [Case("no jobs yet", ROOT + "?project_id={shared}", check=lambda body: body["total"] == 0)]
CASES = [
    Case("jobs", ROOT + "?project_id={shared}", check=lambda body: body["total"] == 3),
    Case("jobs of a kind", ROOT + "?project_id={shared}&kind=sheet", check=lambda body: body["total"] == 1),
    Case("jobs from the second", ROOT + "?project_id={shared}&offset=1&limit=1"),
    Case("jobs of an unknown kind", ROOT + "?project_id={shared}&kind=round", expect=422, by="python"),
    Case("plans of a job", ROOT + "{cut_job}/plans", check=lambda body: body["total"] == 2),
    Case("plans of a job, team member", ROOT + "{cut_job}/plans", who="manager"),
    Case("plans of a job, stranger", ROOT + "{cut_job}/plans", who="stranger", expect=404, by="python"),
    Case("plans of no job", ROOT + NOBODY + "/plans", expect=404, by="python"),
]
