"""The cost benchmarks a user has kept."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = ["oe_cost_benchmarks_element", "oe_cost_benchmarks_record"]
LIST = "/api/v1/cost-benchmarks/records/"


async def seed(world: World) -> None:
    async def record(day: int, who: str = "ann", **values: Any) -> str:
        row = {
            "tenant_id": world.people[who],
            "name": f"record {day}",
            "cost_date": date(2026, 3, day),
            "country": "DE",
        }
        return await world.add("oe_cost_benchmarks_record", **{**row, **values})

    full = await record(
        1,
        name="Schule Süd",
        kind="project",
        project_id=world.projects["shared"],
        project_type="school",
        region="BY",
        currency="EUR",
        standard="din276",
        gfa_m2=Decimal("1200.50"),
        functional_unit="pupil",
        functional_units=Decimal(300),
        total_cost=Decimal("3000000.10"),
        is_synthetic=False,
        source="own",
    )
    for code, amount in (("400", "12.5"), ("300", "0")):
        element = {"code": code, "label": f"KG {code}", "amount": Decimal(amount)}
        await world.add("oe_cost_benchmarks_element", id=str(uuid.uuid4()), record_id=full, **element)
    await record(2, country="us", project_type="school")
    await record(3, kind="external", project_type="office")
    await record(4, "ben")


def names(*wanted: str):  # noqa: ANN201
    return lambda body: [row["name"] for row in body["items"]] == list(wanted) and body["total"] == len(wanted)


EMPTY = [Case("nothing kept", LIST, check=names())]
CASES = [
    Case(
        "the own ones, newest first",
        LIST,
        check=lambda body: body["total"] == 3 and [e["code"] for e in body["items"][2]["elements"]] == ["300", "400"],
    ),
    Case("of another user", LIST, who="ben", check=names("record 4")),
    Case("of one kind", LIST + "?kind=external", check=names("record 3")),
    Case("of one kind of building", LIST + "?project_type=school", check=names("record 2", "Schule Süd")),
    Case("of one country", LIST + "?country=us", check=names("record 2")),
    Case("of an empty country", LIST + "?country=", check=lambda body: body["total"] == 3),
    Case(
        "a page", LIST + "?limit=1&offset=1", check=lambda body: [row["name"] for row in body["items"]] == ["record 2"]
    ),
    Case("a page that is too long", LIST + "?limit=101", expect=422, by="python"),
]

REFERENCE = "/api/v1/cost-benchmarks/reference/"
CASES += [
    Case("reference bands", REFERENCE, check=lambda body: isinstance(body, dict) and bool(body)),
    Case("reference bands for anybody who may read", REFERENCE, who="viewer"),
    Case("reference bands, no token", REFERENCE, who="nobody", expect=401, by="python"),
]
