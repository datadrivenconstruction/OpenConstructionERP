"""Site logistics: deleting an area of the site plan, and the writes of gates and laydown zones."""

from datetime import UTC, datetime
from typing import Any

from kit import Case, World

TABLES = [
    "oe_site_logistics_area_allocation",
    "oe_site_logistics_laydown_zone",
    "oe_site_logistics_area",
    "oe_site_logistics_stage",
    "oe_site_logistics_gate",
    "oe_site_logistics_delivery",
]
AREA = "/api/v1/site-logistics/projects/{shared}/areas/"
OWN = "{area_id_shared}"

ROOT = "/api/v1/site-logistics/"
GATES, ZONES = ROOT + "gates/", ROOT + "laydown-zones/"
GATE, ZONE = GATES + "{gate_id}", ZONES + "{zone_id}"
RECORDS = {"PATCH " + GATE: True, "DELETE " + GATE: True, "DELETE " + ZONE: True}
BASE = {
    "PATCH " + GATE: GATES + "{gate_id_shared}",
    "DELETE " + GATE: GATES + "{gate_id_shared}",
    "DELETE " + ZONE: ZONES + "{zone_id_shared}",
}
BODY = {
    "POST " + GATES: {"project_id": "{project_id}", "name": "North", "max_gross_t": "40"},
    "PATCH " + GATE: {"name": "Renamed"},
    "POST " + ZONES: {"project_id": "{project_id}", "name": "Yard"},
}


async def seed(world: World) -> None:
    for name in ("shared", "own", "foreign", "company", "archived"):
        project = world.projects[name]
        stage = await world.add(
            "oe_site_logistics_stage", project_id=project, code="S1", title="Rohbau", ordinal=1, state="planned"
        )
        for code in ("A1", "A2"):
            area = await world.add(
                "oe_site_logistics_area",
                project_id=project,
                code=code,
                name='Lager "Süd", \\ 1',
                area_kind="storage",
                geometry='{"type": "Polygon", "b": 1, "a": 2}',
                frame="local",
                owner_party="",
            )
            world.objects.setdefault(f"area_id_{name}", area)
            await world.add(
                "oe_site_logistics_area_allocation",
                project_id=project,
                site_area_id=area,
                stage_id=stage,
                area_kind="storage",
                allocated_m2=12,
                use_note="",
            )
            for zone in ("one", "two"):
                made = await world.add(
                    "oe_site_logistics_laydown_zone", project_id=project, name=zone, site_area_id=area, metadata="{}"
                )
                world.objects.setdefault(f"zone_id_{name}", made)
        world.objects[f"gate_id_{name}"] = await world.add(
            "oe_site_logistics_gate",
            project_id=project,
            name="Tor S\u00fcd",
            open_time="06:00",
            close_time="20:00",
            capacity_per_slot=2,
            max_gross_t=40,
            metadata='{"b": 1, "a": 2}',
        )
    # A booking at the gate of the shared project, far from the days the haul tickets look at.
    await world.add(
        "oe_site_logistics_delivery",
        project_id=world.projects["shared"],
        gate_id=world.objects["gate_id_shared"],
        supplier_name="Stahl",
        window_start=datetime(2019, 3, 4, 8, tzinfo=UTC),
        window_end=datetime(2019, 3, 4, 9, tzinfo=UTC),
        status="requested",
        metadata="{}",
    )


def delete(name: str, area: str, expect: int, who: str = "manager", **how: Any) -> Case:
    return Case(name, AREA + area, who=who, expect=expect, method="DELETE", **how)


EMPTY = [delete("no area yet", OWN, 404, leaves={})]
CASES = [
    delete(
        "an area with allocations and zones",
        OWN,
        204,
        leaves={
            "UPDATE oe_site_logistics_laydown_zone": 2,
            "DELETE oe_site_logistics_area": 1,
            "DELETE oe_site_logistics_area_allocation": 1,
            "INSERT oe_activity_log": 1,
            "INSERT oe_integrations_delivery": 1,
            "UPDATE oe_integrations_delivery": 1,
        },
    ),
    delete("an area of another project", "{area_id_own}", 404, leaves={}),
    delete("a user who only reads", OWN, 403, who="viewer", leaves={}),
    *(
        delete(f"unknown area, {language}", "{nowhere}", 404, headers={"Accept-Language": language}, leaves={})
        for language in ("en", "de", "ru", "zh-TW", "pt-BR", "ar", "xx")
    ),
    delete("an id in capitals", "0B9D0C52-6F0B-4B38-8B1E-0D8A3F0D9A11", 404, by="python"),
    delete("with an idempotency key", OWN, 204, by="python", headers={"Idempotency-Key": "k-1"}),
]


GATE_TABLE, ZONE_TABLE = "oe_site_logistics_gate", "oe_site_logistics_laydown_zone"
ONE, ONE_ZONE = GATES + "{gate_id_shared}", ZONES + "{zone_id_shared}"
GERMAN = {"Accept-Language": "de"}


def create(path: str, table: str, what: str, expect: int = 201, project: str = "{shared}", **how: Any) -> Case:
    """A new row. What is no part of a case goes into the body."""
    case = {key: how.pop(key) for key in ("by", "who", "check", "leaves", "again", "together", "headers") if key in how}
    body = {"project_id": project, "name": "New", **how}
    plain = expect == 201 and "again" not in case and "together" not in case
    case.setdefault("leaves", {f"INSERT {table}": 1} if plain else {})
    return Case(what, path, method="POST", expect=expect, body=body, **case)


def gate(what: str, expect: int = 201, **how: Any) -> Case:
    return create(GATES, GATE_TABLE, f"gate: {what}", expect, **how)


def zone(what: str, expect: int = 201, **how: Any) -> Case:
    return create(ZONES, ZONE_TABLE, f"zone: {what}", expect, **how)


def change(name: str, body: Any, expect: int = 200, path: str = ONE, **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {GATE_TABLE}": 1} if expect == 200 else {})
    return Case(f"change: {name}", path, method="PATCH", expect=expect, body=body, **how)


def remove(name: str, path: str, expect: int = 204, **how: Any) -> Case:
    return Case(f"remove: {name}", path, method="DELETE", expect=expect, **how)


CASES += [
    gate(
        "every field",
        name="  Tor Nord ",
        open_time="00:00",
        close_time="23:59",
        capacity_per_slot=100,
        notes=" Br\u00fccke ",
        access_kind="truck",
        max_axle_load_t="11.5",
        max_gross_t=40,
        max_height_m=4.0,
        max_width_m="2.555",
        max_length_m="18.75",
        turning_radius_m=0,
        metadata={"z": 1, "a": [None, 0.5]},
        check=lambda body: body["max_width_m"] == "2.56" and body["name"] == "Tor Nord" and body["can"]["edit"],
    ),
    gate("defaults", check=lambda body: (body["open_time"], body["capacity_per_slot"]) == ("07:00", 1)),
    gate("nulls", notes=None, access_kind=None, max_gross_t=None, turning_radius_m=None),
    gate("closes before it opens", 422, open_time="10:00", close_time="10:00", by="python"),
    *(
        gate(f"refused: {name}", 422, by="python", **values)
        for name, values in {
            "no name": {"name": None},
            "an empty name": {"name": " "},
            "an hour that is none": {"open_time": "24:00"},
            "a short time": {"open_time": "7:00"},
            "no capacity": {"capacity_per_slot": 0},
            "a large capacity": {"capacity_per_slot": 101},
            "a negative load": {"max_gross_t": "-1"},
            "a load too large for the column": {"max_height_m": "1000000"},
            "a long kind": {"access_kind": "x" * 41},
        }.items()
    ),
    gate("a foreign project", 404, project="{foreign}", who="stranger"),
    gate("a foreign project, German", 404, project="{foreign}", who="stranger", headers=GERMAN),
    gate("by a viewer", 403, who="viewer"),
    gate("sent twice", again=201, leaves={f"INSERT {GATE_TABLE}": 2}),
    gate("sent four times at once", together=4, leaves={f"INSERT {GATE_TABLE}": 4}),
    change("another name", {"name": "Tor Ost"}, check=lambda body: body["max_gross_t"] == "40.00"),
    change("the same name", {"name": "Tor S\u00fcd"}),
    change("nothing", {}, leaves={}),
    change("nulls", {"notes": None, "access_kind": None, "max_gross_t": None}),
    change(
        "every field",
        {
            "open_time": "05:30",
            "close_time": "21:00",
            "capacity_per_slot": 3,
            "max_axle_load_t": "10.005",
            "max_height_m": 4,
            "metadata": {"c": 3, "b": 9},
        },
        check=lambda body: list(body["metadata"].items()) == [("a", 2), ("b", 9), ("c", 3)],
    ),
    change("opens after it closes", {"open_time": "20:00"}, 400),
    change("closes before it opens, German", {"close_time": "05:00"}, 400, headers=GERMAN),
    change("a name that is null", {"name": None}, 0, by="python"),
    change("a time that is none", {"open_time": "25:00"}, 422, by="python"),
    change("an unknown gate", {}, 404, GATES + "{nowhere}"),
    change("an unknown gate, German", {}, 404, GATES + "{nowhere}", headers=GERMAN),
    change("a gate of others", {}, 404, ONE, who="stranger"),
    change("by a viewer", {}, 403, who="viewer"),
    change("changed twice", {"notes": "x"}, again=200, leaves={f"UPDATE {GATE_TABLE}": 2}),
    change("changed four times at once", {"notes": "x"}, together=4),
    remove("a gate with a booking", ONE, leaves={f"DELETE {GATE_TABLE}": 1, "UPDATE oe_site_logistics_delivery": 1}),
    remove("an unknown gate", GATES + "{nowhere}", 404, leaves={}),
    remove("a gate of others", ONE, 404, who="stranger", leaves={}),
    remove("a gate by a viewer", ONE, 403, who="viewer", leaves={}),
    remove("a gate deleted twice", GATES + "{gate_id_shared}", again=404),
    remove("a gate deleted at once", GATES + "{gate_id_shared}", 0, together=4, statuses=(204, 404)),
    zone(
        "every field",
        name=" Lager ",
        capacity_desc=" 200 m2 / 40 t ",
        usage_note="Stahl\nHolz",
        site_area_id="{area_id_shared}",
        metadata={"k": "v"},
        check=lambda body: body["name"] == "Lager" and body["can"]["delete"]["allowed"],
    ),
    zone("defaults", check=lambda body: body["site_area_id"] is None and body["metadata"] == {}),
    zone("an area of another project", 404, site_area_id="{area_id_own}"),
    zone("an unknown area", 404, site_area_id="{nowhere}"),
    zone("an unknown area, German", 404, site_area_id="{nowhere}", headers=GERMAN),
    zone("a foreign project", 404, project="{foreign}", who="stranger"),
    zone("by a viewer", 403, who="viewer"),
    zone("no name", 422, name=None, by="python"),
    zone("a long description", 422, capacity_desc="x" * 256, by="python"),
    zone("metadata that is null", 422, metadata=None, by="python"),
    zone("sent twice", again=201, leaves={f"INSERT {ZONE_TABLE}": 2}),
    zone("sent four times at once", together=4, leaves={f"INSERT {ZONE_TABLE}": 4}),
    remove("a zone", ONE_ZONE, leaves={f"DELETE {ZONE_TABLE}": 1}),
    remove("an unknown zone", ZONES + "{nowhere}", 404, leaves={}),
    remove("a zone of others", ONE_ZONE, 404, who="stranger", leaves={}),
    remove("a zone deleted twice", ONE_ZONE, again=404),
    remove("a zone deleted at once", ONE_ZONE, 0, together=4, statuses=(204, 404)),
]
