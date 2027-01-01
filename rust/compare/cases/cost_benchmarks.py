"""The cost benchmarks a user has kept."""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from kit import Case, Reader, World

TABLES = ["oe_cost_benchmarks_element", "oe_cost_benchmarks_record"]
LIST = "/api/v1/cost-benchmarks/records/"
ID = "be0c0000-0000-4000-8000-0000000000{:02}"
DROP, BENS, ADMINS = ID.format(1), ID.format(2), ID.format(3)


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
    await record(5, "lead", id=DROP)
    await record(6, "ben", id=BENS)
    await record(7, "admin", id=ADMINS)


def names(*wanted: str):  # noqa: ANN201
    return lambda body: [row["name"] for row in body["items"]] == list(wanted) and body["total"] == len(wanted)


EMPTY = [Case("nothing kept", LIST, check=names())]
CASES = [
    Case(
        "the own ones, newest first",
        LIST,
        check=lambda body: body["total"] == 3 and [e["code"] for e in body["items"][2]["elements"]] == ["300", "400"],
    ),
    Case("of another user", LIST, who="ben", check=names("record 6", "record 4")),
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
    Case("reference bands, no token", REFERENCE, who=None, expect=401),
]

NEW = {"name": "Halle Δ", "currency": "EUR", "cost_date": "2026-03-04"}
FULL = {
    **NEW,
    "kind": "estimate",
    "project_type": "school",
    "country": "de",
    "region": "BY",
    "standard": "nrm1",
    "gfa_m2": "1200.5",
    "functional_unit": "pupil",
    "functional_units": 300,
    "total_cost": "3000000.1",
    "notes": "Zeile",
    "elements": [{"code": "400", "label": "Technik", "amount": "12.505"}, {"code": "300", "amount": 100}],
}
ADD = {"INSERT oe_cost_benchmarks_record": 1}
TWO = {**ADD, "INSERT oe_cost_benchmarks_element": 2}


def new(name: str, sent: dict, expect: int = 201, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, LIST, method="POST", body=sent, expect=expect, **how)


def drop(name: str, record: str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, LIST + record, method="DELETE", expect=expect, **how)


BODY = {"POST " + LIST: NEW}
# A record is its owner's alone, so the standard cases ask for one the administrator has kept.
BASE = {"DELETE " + LIST + "{record_id}": LIST + ADMINS}
READERS = dict.fromkeys(BASE, Reader((), refused=404, by="rust"))
CASES += [
    new("a record with every field", FULL, leaves=TWO),
    new("a record with the defaults", NEW, leaves=ADD),
    new("a total from the elements", {**FULL, "total_cost": None}, leaves=TWO),
    new("a total of zero with elements", {**FULL, "total_cost": "0"}, leaves=TWO),
    new("a standard Python does not know", {**NEW, "standard": "x"}, 422, by="python"),
    new("an amount below zero", {**NEW, "total_cost": "-1"}, 422, by="python"),
    new("an element without a code", {**NEW, "elements": [{"amount": "1"}]}, 422, by="python"),
    new("a record, no sign-in", NEW, 401, who=None),
    drop("delete a record", DROP, who="lead", leaves={"DELETE oe_cost_benchmarks_record": 1}, again=404),
    drop("delete at once", DROP, who="lead", together=4, statuses=(204, 404)),
    drop("delete someone else's record", BENS, 404, leaves={}),
    drop("delete no record", ID.format(99), 404, leaves={}),
]
