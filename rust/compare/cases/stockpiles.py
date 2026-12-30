"""Stockpiles: the list with the last survey, one pile with every survey, the totals."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World, removal_cases

TABLES = ["oe_core_audit_log", "oe_stockpile_adjustment", "oe_stockpile_survey", "oe_stockpile"]
ROOT = "/api/v1/stockpiles"
LIST = ROOT + "/projects/{project_id}/stockpiles"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
ID = "5a5d5a5d-0000-4000-8000-0000000000{:02}"
SAND, GRAVEL, BARE, FOREIGN, MINE = (ID.format(i) for i in range(5))
SURVEYS = [ID.format(i) for i in range(10, 20)]
BASE = {ROOT + "/stockpiles/{stockpile_id}": f"{ROOT}/stockpiles/{SAND}"}
SHARED = ROOT + "/projects/{shared}"


async def pile(world: World, id: str, project: str, code: str, **values: object) -> None:
    row = {"name": "Pile", "material": "", "location_note": "", "base_name": "", "note": "", "created_at": START}
    await world.add(
        "oe_stockpile", id=id, project_id=world.projects[project], code=code, updated_at=START, **{**row, **values}
    )


async def survey(world: World, id: str, of: str, project: str, day: int, minutes: int, **values: object) -> None:
    row = {
        "surveyed_on": date(2026, 3, day),
        "source_kind": "volume",
        "pile_name": "",
        "volume_m3": Decimal("100.000"),
        "density_t_m3": Decimal("1.6000"),
        "density_source": "measured",
        "tonnes": Decimal("160.00"),
        "status": "open",
        "note": "",
        "details": "{}",
        "created_at": START + timedelta(minutes=minutes),
        "updated_at": START,
    }
    await world.add(
        "oe_stockpile_survey", id=id, stockpile_id=of, project_id=world.projects[project], **{**row, **values}
    )


async def adjustment(world: World, of: str, pile: str, minutes: int, **values: object) -> None:
    row = {"delta_t": Decimal("-8.50"), "status": "proposed", "note": "", "confirmed_by_name": ""}
    await world.add(
        "oe_stockpile_adjustment",
        project_id=world.projects["shared"],
        stockpile_id=pile,
        survey_id=of,
        created_at=START + timedelta(minutes=minutes),
        updated_at=START,
        **{**row, **values},
    )


def compared(book: str, gap: str, percent: str) -> dict[str, Decimal]:
    return {"book_tonnes": Decimal(book), "variance_t": Decimal(gap), "variance_pct": Decimal(percent)}


async def seed(world: World) -> None:
    await pile(
        world, SAND, "shared", "SP-002", name="Sand", material="0/2", book_tonnes=Decimal("150.125"), note="a\nb"
    )
    await pile(
        world, GRAVEL, "shared", "SP-001", site_inventory_item_id=ID.format(80), variance_tolerance_pct=Decimal("6.50")
    )
    await pile(world, BARE, "shared", "SP-010", base_name="Gelände", book_tonnes=Decimal("0.000"))
    await pile(world, FOREIGN, "foreign", "SP-001", book_tonnes=Decimal("5.000"))
    await pile(world, MINE, "mine", "SP-001", book_tonnes=Decimal("0.000"))
    await survey(world, SURVEYS[0], SAND, "shared", 5, 1, **compared("168.500", "-8.50", "-5.04"), crs_epsg=25832)
    await survey(
        world,
        SURVEYS[1],
        SAND,
        "shared",
        5,
        2,
        **compared("155.335", "4.67", "3.00"),
        density_source="assumed",
        cell_size_m=Decimal("0.250"),
        coverage_pct=Decimal("98.75"),
        status="booked",
    )
    await survey(
        world, SURVEYS[2], SAND, "shared", 7, 0, tonnes=Decimal("160.01"), **compared("150.125", "9.89", "6.59")
    )
    await survey(
        world, SURVEYS[3], SAND, "shared", 1, 9, **compared("200.000", "-40.00", "-20.00"), density_source="supplier"
    )
    await survey(world, SURVEYS[4], GRAVEL, "shared", 6, 0, **compared("150.000", "9.75", "6.50"))
    await survey(world, SURVEYS[5], FOREIGN, "foreign", 6, 0)
    await survey(world, SURVEYS[6], MINE, "mine", 6, 0, **compared("0.000", "160.00", "0.00") | {"variance_pct": None})
    await adjustment(world, SURVEYS[0], SAND, 1, status="cancelled")
    done = {"status": "confirmed", "movement_id": ID.format(90), "confirmed_by_name": "Ann", "confirmed_at": START}
    await adjustment(world, SURVEYS[0], SAND, 2, **done, note="weighed")
    await adjustment(world, SURVEYS[4], GRAVEL, 1)
    for number in range(200):
        id = ID.replace("5a5d5a5d", f"{number:08x}")
        await pile(world, id.format(70), "foreign", f"M-{number}", book_tonnes=Decimal("1.500"))
        await survey(world, id.format(71), id.format(70), "foreign", 3, 0, **compared("1.500", "158.50", "9999.99"))
    world.objects |= {"survey_id_shared": SURVEYS[2], "survey_id_foreign": SURVEYS[5]}
    for number, place in enumerate(("own", "company", "archived"), 60):
        await pile(world, ID.format(number), place, "SP-900")
        world.objects[f"survey_id_{place}"] = ID.format(number + 10)
        await survey(world, ID.format(number + 10), ID.format(number), place, 5, number)
    # A measured tonnage that is the book stock, for "nothing to adjust".
    await pile(world, ID.format(80), "own", "SP-901")
    await survey(world, ID.format(90), ID.format(80), "own", 5, 90, **compared("158.500", "0.00", "0.00"))


EMPTY = [
    Case("no piles", SHARED + "/stockpiles", check=lambda body: body["items"] == []),
    Case("nothing to add up", SHARED + "/summary", check=lambda body: body["variance_pct"] is None),
]

CASES = [
    Case(
        "the piles",
        SHARED + "/stockpiles",
        check=lambda body: (
            [(row["code"], row["survey_count"]) for row in body["items"]]
            == [("SP-001", 1), ("SP-002", 4), ("SP-010", 0)]
        ),
    ),
    Case("a page", SHARED + "/stockpiles?limit=1&offset=1", check=lambda body: body["total"] == 3),
    Case("beyond the end", SHARED + "/stockpiles?offset=9", check=lambda body: body["items"] == []),
    Case("too many", SHARED + "/stockpiles?limit=5001", expect=422, by="python"),
    Case("a long language", SHARED + "/stockpiles?locale=" + "x" * 11, expect=422, by="python"),
    Case("in German", SHARED + "/stockpiles?locale=de", by="python"),
    Case("in German without a finding", SHARED + "/stockpiles?locale=de&limit=1"),
    Case("in English", SHARED + "/stockpiles?locale=en"),
    Case("a project of another user", ROOT + "/projects/{foreign}/stockpiles", who="ben"),
    Case(
        "one pile",
        f"{ROOT}/stockpiles/{SAND}",
        check=lambda body: [len(row["findings"]) for row in body["surveys"]] == [1, 1, 1, 1],
    ),
    Case(
        "a survey at the tolerance",
        f"{ROOT}/stockpiles/{GRAVEL}",
        check=lambda body: not body["surveys"][0]["findings"],
    ),
    Case("a pile without a survey", f"{ROOT}/stockpiles/{BARE}", check=lambda body: body["last_survey"] is None),
    Case("a pile in French", f"{ROOT}/stockpiles/{SAND}?locale=fr", by="python"),
    Case("a pile of another project", f"{ROOT}/stockpiles/{FOREIGN}", expect=404),
    Case("a pile and an administrator", f"{ROOT}/stockpiles/{FOREIGN}", who="admin"),
    Case("an unknown pile", f"{ROOT}/stockpiles/{ID.format(99)}", expect=404),
    Case("no id", f"{ROOT}/stockpiles/sand", expect=400, by="python"),
    Case("the totals", SHARED + "/summary", check=lambda body: body["surveyed_stockpiles"] == 2),
    Case("a book of nothing", ROOT + "/projects/{mine}/summary", check=lambda body: body["variance_pct"] is None),
    Case("the totals of another user", ROOT + "/projects/{foreign}/summary", who="ben"),
]


ONE = ROOT + "/surveys/{}"
RECORDS = {"DELETE " + ROOT + "/surveys/{survey_id}": True}
BASE["DELETE " + ROOT + "/surveys/{survey_id}"] = ONE.format(SURVEYS[2])
# No case of several at once: Python then writes one audit row for each of them.
CASES += removal_cases(ONE, SURVEYS[2], SURVEYS[5], without="viewer")
CASES += [
    Case("a survey with its adjustments removed", ONE.format(SURVEYS[0]), method="DELETE", expect=204),
    Case("removal of a booked survey", ONE.format(SURVEYS[1]), method="DELETE", expect=409, leaves={}),
    Case(
        "removal of a booked survey, German",
        ONE.format(SURVEYS[1]),
        method="DELETE",
        expect=409,
        headers={"Accept-Language": "de"},
        leaves={},
    ),
]

PILE = ROOT + "/stockpiles/{}"
PROPOSE = ONE + "/propose-adjustment"
RECORDS["DELETE " + ROOT + "/stockpiles/{stockpile_id}"] = True
RECORDS["POST " + ROOT + "/surveys/{survey_id}/propose-adjustment"] = True
BASE["DELETE " + ROOT + "/stockpiles/{stockpile_id}"] = PILE.format(BARE)
BASE["POST " + ROOT + "/surveys/{survey_id}/propose-adjustment"] = PROPOSE.format(SURVEYS[3])


def proposal(name: str, survey_id: str, expect: int, **how: Any) -> Case:
    how.setdefault("who", "manager")
    if expect != 201:
        how.setdefault("leaves", {})
    return Case(f"proposal {name}", PROPOSE.format(survey_id), method="POST", expect=expect, **how)


CASES += [replace(case, name=f"pile: {case.name}") for case in removal_cases(PILE, BARE, FOREIGN, without="viewer")]
CASES += [
    Case("a pile with an open proposal removed", PILE.format(GRAVEL), method="DELETE", who="manager", expect=204),
    Case("removal of a pile with a booked survey", PILE.format(SAND), method="DELETE", expect=409, leaves={}),
    Case(
        "removal of a pile with a booked survey, German",
        PILE.format(SAND),
        method="DELETE",
        expect=409,
        headers={"Accept-Language": "de"},
        leaves={},
    ),
    proposal("made", SURVEYS[3], 201),
    proposal("made twice", SURVEYS[3], 201, again=201),
    proposal("that was open", SURVEYS[4], 201),
    proposal("of a booked survey", SURVEYS[1], 409),
    proposal("without a book stock", "{survey_id_own}", 422, who="lead"),
    proposal("of a survey that matches", ID.format(90), 422, who="lead"),
    proposal("of a foreign survey", SURVEYS[5], 404),
    proposal("of nothing", ID.format(99), 404),
    proposal("of nothing, German", ID.format(99), 404, headers={"Accept-Language": "de"}),
    proposal("by a viewer", SURVEYS[3], 403, who="viewer"),
    proposal("by a stranger", SURVEYS[3], 404, who="stranger"),
]
