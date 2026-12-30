"""Sets of design options and their figures."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = ["oe_design_options_option", "oe_design_options_set"]
ROOT = "/api/v1/design-options/sets/"
LIST = ROOT + "?project_id={shared}"
FULL, BARE, FOREIGN, FIRST = (f"7d040000-0000-4000-8000-00000000000{i}" for i in range(1, 5))
UNKNOWN = "7d040000-0000-4000-8000-000000000009"
BASE = {ROOT + "{set_id}": ROOT + FULL}
START = datetime(2026, 5, 6, 7, 8, 9, 120000, tzinfo=UTC)


PLACES: dict[str, str] = {}
HELD: dict[str, str | None] = {}


async def arrive(world: World) -> None:
    """Other modules have records under the same names, so these are named while these cases run."""
    HELD.update({name: world.objects.get(name) for name in PLACES})
    world.objects.update(PLACES)


async def leave(world: World) -> None:
    for name, before in HELD.items():
        world.objects.pop(name, None)
        if before:
            world.objects[name] = before


async def seed(world: World) -> None:
    async def option_set(at: int, row: str, project: str = "shared", **values: Any) -> None:
        plain = {"name": f"set {at}", "created_at": START + timedelta(minutes=at)}
        await world.add("oe_design_options_set", id=row, project_id=world.projects[project], **{**plain, **values})

    async def option(order: int, **values: Any) -> None:
        row = {"set_id": FULL, "project_id": world.projects["shared"], "name": f"option {order}", "sort_order": order}
        await world.add("oe_design_options_option", **{**row, **values})

    await option_set(
        1,
        FULL,
        name="Tragwerk Süd",
        baseline_option_id=FIRST,
        comparison_currency="EUR",
        decision_criteria=json.dumps({"cost": 0.5, "carbon": 1}),
        created_by=world.people["ann"],
    )
    await option_set(2, BARE)
    await option_set(3, FOREIGN, "foreign")
    # One set of each project with an option, for the writes.
    for i, project in enumerate(("shared", "own", "company", "foreign", "archived")):
        owned, first = (f"7d040000-0000-4000-8000-0000000000{kind}{i}" for kind in ("a", "b"))
        PLACES[f"set_id_{project}"], PLACES[f"option_id_{project}"] = owned, first
        await option_set(-10 - i, owned, project, baseline_option_id=first)
        await option(4, id=first, set_id=owned, project_id=world.projects[project])
    await option(2, breakdown=json.dumps([{"code": "330", "total": "12.50"}]), validation_score="0.9", currency="EUR")
    await option(
        1,
        id=FIRST,
        name="Holz",
        boq_id=UNKNOWN,
        boq_source="existing",
        status="ready",
        direct_cost="100.00",
        grand_total="119.00",
        gfa="12",
        gfa_unit="m2",
        element_count=7,
        position_count=3,
        validation_status="passed",
    )


EMPTY = [Case("no sets", LIST, check=lambda body: body == [])]
CASES = [
    Case(
        "newest first",
        LIST,
        check=lambda body: (
            [(row["name"], len(row["options"])) for row in body] == [("set 2", 0), ("Tragwerk Süd", 2), ("set -10", 1)]
        ),
    ),
    Case("no project", ROOT, expect=422, by="python"),
    Case("one set", ROOT + FULL, check=lambda body: [row["name"] for row in body["options"]] == ["Holz", "option 2"]),
    Case("a set without options", ROOT + BARE, check=lambda body: body["options"] == []),
    Case("a set of a foreign project", ROOT + FOREIGN, who="stranger", expect=404, by="python"),
    Case("an unknown set", ROOT + UNKNOWN, expect=404, by="python"),
]

# Writes.

SETS, OPTION = "oe_design_options_set", "oe_design_options_option"
OF_SET, OF_OPTION = ROOT + "{set_id}", "/api/v1/design-options/options/{option_id}"
OWN, GONE = ROOT + "{set_id_shared}", OF_OPTION.replace("{option_id}", "{option_id_shared}")
RECORDS = dict.fromkeys(
    (f"POST {OF_SET}/options/", f"POST {OF_SET}/baseline/", f"DELETE {OF_SET}", f"DELETE {OF_OPTION}"), True
)
BODY = {
    f"POST {ROOT}": {"project_id": "{project_id}", "name": "Neu"},
    f"POST {OF_SET}/options/": {"name": "Stahl"},
    f"POST {OF_SET}/baseline/": {"option_id": "{option_id}"},
}
GERMAN = {"Accept-Language": "de"}
NEW = {"project_id": "{shared}", "name": "Neu"}


def write(method: str, name: str, path: str, body: Any = None, expect: int = 0, **how: Any) -> Case:
    """A write that succeeds, or a refusal that leaves nothing."""
    good = {"POST": 200 if path.endswith("/baseline/") else 201, "DELETE": 204}[method]
    if expect not in (0, good):
        how = {"leaves": {}, **how}
    title = f"{method} {path.removeprefix('/api/v1/design-options/').split('/')[0]}, {name}"
    return Case(title, path, method=method, body=body, expect=expect or good, **how)


CASES += [
    write("POST", "a set, defaults", ROOT, NEW, leaves={f"INSERT {SETS}": 1}, check=lambda body: body["options"] == []),
    write(
        "POST",
        "a set, every field",
        ROOT,
        {**NEW, "name": " Tragwerk Nord ", "comparison_currency": " chf "},
        leaves={f"INSERT {SETS}": 1},
        check=lambda body: (body["name"], body["comparison_currency"]) == ("Tragwerk Nord", "CHF"),
    ),
    write("POST", "a set, twice", ROOT, NEW, again=201, leaves={f"INSERT {SETS}": 2}),
    write("POST", "a set, at once", ROOT, NEW, together=3, leaves={f"INSERT {SETS}": 3}),
    write("POST", "a set, capitals beyond ASCII", ROOT, {**NEW, "comparison_currency": "straße"}, by="python"),
    write("POST", "a set, by a viewer", ROOT, NEW, 403, who="viewer"),
    write("POST", "a set, unknown project, German", ROOT, {**NEW, "project_id": UNKNOWN}, 404, headers=GERMAN),
    *(
        write("POST", f"a set, bad {name}", ROOT, {**NEW, name: value}, 422, by="python")
        for name, value in (("name", "  "), ("name", "x" * 256), ("comparison_currency", None), ("project_id", "x"))
    ),
    write(
        "POST",
        "an option",
        ROOT + FULL + "/options/",
        {"name": " Stahl "},
        leaves={f"INSERT {OPTION}": 1},
        check=lambda body: (body["name"], body["sort_order"], body["breakdown"]) == ("Stahl", 3, []),
    ),
    write(
        "POST", "the first option", ROOT + BARE + "/options/", {"name": "Holz"}, check=lambda b: b["sort_order"] == 0
    ),
    write("POST", "an option, twice", OWN + "/options/", {"name": "Holz"}, again=201, leaves={f"INSERT {OPTION}": 2}),
    write("POST", "an option, no name", OWN + "/options/", {}, 422, by="python"),
    write("POST", "an option, long name", OWN + "/options/", {"name": "x" * 256}, 422, by="python"),
    write("POST", "an option, unknown set", ROOT + UNKNOWN + "/options/", {"name": "x"}, 404),
    write("POST", "an option, unknown set, German", ROOT + UNKNOWN + "/options/", {"name": "x"}, 404, headers=GERMAN),
    write("POST", "an option, foreign set", ROOT + FOREIGN + "/options/", {"name": "x"}, 404, who="stranger"),
    write("POST", "an option, by a viewer", OWN + "/options/", {"name": "x"}, 403, who="viewer"),
    write(
        "POST",
        "a baseline, twice",
        ROOT + FULL + "/baseline/",
        {"option_id": FIRST},
        again=200,
        leaves={f"UPDATE {SETS}": 2},
        check=lambda body: body["baseline_option_id"] == FIRST and len(body["options"]) == 2,
    ),
    write("POST", "a baseline, at once", ROOT + FULL + "/baseline/", {"option_id": FIRST}, together=3),
    write("POST", "a baseline of another set", OWN + "/baseline/", {"option_id": FIRST}, 404),
    write("POST", "a baseline of another set, German", OWN + "/baseline/", {"option_id": FIRST}, 404, headers=GERMAN),
    write("POST", "an unknown baseline", OWN + "/baseline/", {"option_id": UNKNOWN}, 404),
    write("POST", "no baseline", OWN + "/baseline/", {"option_id": None}, 422, by="python"),
    write("POST", "a baseline, unknown set", ROOT + UNKNOWN + "/baseline/", {"option_id": FIRST}, 404),
    write("POST", "a baseline, foreign set", ROOT + FOREIGN + "/baseline/", {"option_id": FIRST}, 404, who="stranger"),
    write("POST", "a baseline, by a viewer", OWN + "/baseline/", {"option_id": FIRST}, 403, who="viewer"),
    write("DELETE", "with its options", ROOT + FULL, leaves={f"DELETE {SETS}": 1, f"DELETE {OPTION}": 2}, again=404),
    write("DELETE", "at once", OWN, together=3, statuses=(204, 404)),
    write("DELETE", "unknown", ROOT + UNKNOWN, None, 404),
    write("DELETE", "unknown, German", ROOT + UNKNOWN, None, 404, headers=GERMAN),
    write("DELETE", "foreign project", ROOT + FOREIGN, None, 404, who="stranger"),
    write("DELETE", "by a viewer", OWN, None, 403, who="viewer"),
    write("DELETE", "the baseline", GONE, leaves={f"DELETE {OPTION}": 1, f"UPDATE {SETS}": 1}, again=404),
    write("DELETE", "at once", GONE, together=3, statuses=(204, 404)),
    write("DELETE", "unknown", OF_OPTION.replace("{option_id}", UNKNOWN), None, 404),
    write("DELETE", "unknown, German", OF_OPTION.replace("{option_id}", UNKNOWN), None, 404, headers=GERMAN),
    write("DELETE", "foreign", OF_OPTION.replace("{option_id}", "{option_id_foreign}"), None, 404, who="stranger"),
    write("DELETE", "by a viewer", GONE, None, 403, who="viewer"),
]
