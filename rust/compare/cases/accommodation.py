"""Workers' housing with rooms, stays and charges, read by the owner of the project and administrators."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, Reader, World

TABLES = [
    "oe_accommodation_charge",
    "oe_accommodation_booking",
    "oe_accommodation_room",
    "oe_accommodation_accommodation",
    "oe_contacts_contact",
]
ROOT = "/api/v1/accommodation/"
NOBODY = "00000000-0000-4000-8000-000000000000"
ID = "7e3c0000-0000-4000-8000-{:012d}"
DEVELOPMENT, PHASE, BLOCK, MEMBER = (ID.format(i) for i in range(1, 5))
FAR_DEVELOPMENT, FAR_PHASE, FAR_BLOCK, FAR_MEMBER = (ID.format(i) for i in range(11, 15))
BASE = {
    ROOT + "{accommodation_id}": ROOT + "{house}",
    ROOT + "{accommodation_id}/bookings": ROOT + "{house}/bookings",
    ROOT + "{accommodation_id}/rooms": ROOT + "{house}/rooms",
    ROOT + "rooms/{room_id}/bookings": ROOT + "rooms/{house_room}/bookings",
    ROOT + "bookings/{booking_id}": ROOT + "bookings/{house_stay}",
    ROOT + "bookings/{booking_id}/charges": ROOT + "bookings/{house_stay}/charges",
    ROOT + "rooms/{room_id}": ROOT + "rooms/{house_room}",
    ROOT + "{accommodation_id}/bootstrap-from-propdev/{block_id}": ROOT + "{house}/bootstrap-from-propdev/" + BLOCK,
    ROOT + "charges/{charge_id}": ROOT + "charges/{charge_open}",
}
# Rows of a project of ann, which nobody else but an administrator may read.
READERS = dict.fromkeys(BASE, Reader(("ann",), refused=404, by="rust")) | {
    "POST " + ROOT: Reader(("ann",), refused=404, by="rust"),
    "POST " + ROOT + "bookings/suggest-from-hr": Reader(("ann",), refused=404, by="rust"),
    # These hang on a stay in a project of lead.
    ROOT + "charges/{charge_id}": Reader(("lead",), refused=404, by="rust"),
}
BODY = {
    "POST " + ROOT: {"project_id": "{mine}", "name": "New"},
    "PATCH " + ROOT + "{accommodation_id}": {"name": "Renamed"},
    "POST " + ROOT + "{accommodation_id}/rooms": {"rooms": [{"label": "Z-1", "capacity": 2}]},
    "PATCH " + ROOT + "rooms/{room_id}": {"bim_element_id": "x8"},
    "POST " + ROOT + "rooms/{room_id}/bookings": {
        "occupant_name": "New",
        "check_in": "2026-02-01",
        "check_out": "2026-02-10",
    },
    "PATCH " + ROOT + "bookings/{booking_id}": {"occupant_name": "Renamed"},
    "POST " + ROOT + "bookings/{booking_id}/charges": {"amount": "12.50", "currency": "EUR"},
    "PATCH " + ROOT + "charges/{charge_id}": {"description": "Renamed"},
}
LARGE = [ROOT, ROOT + "{house}", ROOT + "{house}/bookings?limit=200", ROOT + "bookings/{house_stay}"]


def at(day: int, minute: int = 0) -> dict[str, datetime]:
    made = datetime(2026, 2, day, 9, 30, 0, 700 if day % 2 else 0, tzinfo=UTC) + timedelta(minutes=minute)
    return {"created_at": made, "updated_at": made}


async def seed(world: World) -> None:
    mine, shared, own = (world.projects[name] for name in ("mine", "shared", "own"))
    ann = world.people["ann"]

    async def house(project: str, day: int, **values: Any) -> str:
        fields = {"name": f"Haus {day}", "kind": "worker_camp", "capacity_total": 10 * day, **at(day), **values}
        return await world.add("oe_accommodation_accommodation", project_id=project, **fields)

    async def room(of: str, label: str, **values: Any) -> str:
        fields = {"base_rate": Decimal("0"), "base_rate_currency": "", "status": "available", **at(1), **values}
        return await world.add("oe_accommodation_room", accommodation_id=of, label=label, **fields)

    async def stay(of: str, day: int, minute: int = 0, **values: Any) -> str:
        fields = {"check_in": date(2026, 3, day), "status": "reserved", "source": "manual", **at(day, minute), **values}
        return await world.add("oe_accommodation_booking", room_id=of, **fields)

    main = await house(
        mine,
        1,
        name="Container „Süd“",
        address="Hafenstraße 1\nHamburg",
        geo_lat=Decimal("53.5"),
        geo_lon=Decimal("-0.0000001"),
        bim_model_id=NOBODY,
        property_dev_block_id=NOBODY,
        notes="",
        created_by=ann,
        metadata='{"b": 1.50, "a": {"z": null, "ä": [1e3]}}',
    )
    empty = await house(mine, 2)
    gone = await house(mine, 3, deleted_at=datetime(2026, 2, 4, tzinfo=UTC))
    theirs = await house(shared, 4)
    of_lead = await house(own, 5)

    first = await room(
        main, "B-2", capacity=4, base_rate=Decimal("35.5"), base_rate_currency="EUR", bim_element_id="x7"
    )
    second = await room(main, "A-10", status="occupied", metadata='{"wifi": true}')
    shut = await room(main, "Ä 1", status="maintenance")
    closed = await room(gone, "C-1")
    other = await room(theirs, "D-1")

    kept = await stay(
        first,
        4,
        occupant_name="Zoë",
        occupant_contact_id=None,
        roster_member_id=NOBODY,
        check_out=date(2026, 3, 20),
        created_by=ann,
        metadata='{"k": 2.0}',
    )
    lives = await stay(first, 4, 5, status="checked_in", occupant_name="B")
    left = await stay(first, 1, status="checked_out", check_out=date(2026, 3, 4), source="hr")
    bare = await stay(second, 9, status="cancelled", check_out=date(2026, 3, 10))
    lost = await stay(closed, 2)
    hidden = await stay(other, 2)
    for number in range(min(world.scale, 5000)):
        await stay(second, 11 + number % 9, number, status="checked_out", check_out=date(2026, 3, 28))

    for day, values in (
        (2, {"kind": "rent", "amount": Decimal("1065.5"), "currency": "EUR", "status": "paid"}),
        (
            1,
            {
                "kind": "utilities",
                "amount": Decimal("0"),
                "currency": "",
                "status": "pending",
                "description": "Strom",
                "period_start": date(2026, 3, 4),
                "period_end": date(2026, 3, 31),
                "metadata": '{"meter": 12.30}',
            },
        ),
    ):
        await world.add("oe_accommodation_charge", booking_id=kept, **at(day), **values)
    lead = world.people["lead"]
    own_room = await room(of_lead, "L-1")
    own_stay = await stay(own_room, 3)
    for name, values in (
        ("charge_open", {"status": "pending"}),
        ("charge_billed", {"status": "invoiced"}),
        ("charge_paid", {"status": "paid"}),
        ("charge_waived", {"status": "waived"}),
    ):
        fields = {"kind": "rent", "amount": Decimal("10"), "currency": "EUR", **at(3), **values}
        world.objects[name] = await world.add("oe_accommodation_charge", booking_id=own_stay, **fields)

    async def person(name: str, **values: Any) -> None:
        world.objects[name] = await world.add(
            "oe_contacts_contact",
            contact_type="subcontractor",
            first_name=name,
            is_platform_user=False,
            is_active=True,
            **values,
        )

    await person("worker", created_by=ann)
    await person("worker_of_tenant", tenant_id=ann, created_by=world.people["ben"])
    await person("worker_of_lead", created_by=lead)
    await person("worker_elsewhere", tenant_id=world.people["ben"], created_by=ann)

    world.objects |= {
        "house_own": of_lead,
        "house": main,
        "house_empty": empty,
        "house_gone": gone,
        "house_theirs": theirs,
        "house_room": first,
        "house_room_taken": second,
        "house_room_shut": shut,
        "house_stay_in": lives,
        "house_stay_done": left,
        "house_stay_own": own_stay,
        "house_stay": kept,
        "house_room_theirs": other,
        "house_stay_bare": bare,
        "house_stay_lost": lost,
        "house_stay_theirs": hidden,
    }


async def arrive(world: World) -> None:
    """A block with plots and a person on the roster, in tables of other modules."""
    for project, development, phase, block, member in (
        ("mine", DEVELOPMENT, PHASE, BLOCK, MEMBER),
        ("shared", FAR_DEVELOPMENT, FAR_PHASE, FAR_BLOCK, FAR_MEMBER),
    ):
        home = world.projects[project]
        await world.fill("oe_property_dev_development", id=development, project_id=home, code=f"ACC-{project}")
        await world.fill("oe_property_dev_phase", id=phase, development_id=development, code="P1")
        await world.fill("oe_property_dev_block", id=block, phase_id=phase, code="B1")
        await world.fill("oe_teams_roster_member", id=member, project_id=home, display_name="Zoë")
    for number, values in (
        (" W-1 ", {"currency": "EUR", "metadata": '{"bim_element_id": "e1"}'}),
        ("W-2", {"currency": "", "metadata": '{"bim_element_id": 7}'}),
        ("A-10", {}),
        ("", {}),
    ):
        await world.fill(
            "oe_property_dev_plot", development_id=DEVELOPMENT, block_id=BLOCK, plot_number=number, **values
        )


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_teams_roster_member WHERE id = ANY($1)", [MEMBER, FAR_MEMBER])
    # The phases, blocks and plots go with them.
    gone = [DEVELOPMENT, FAR_DEVELOPMENT]
    await world.db.execute("DELETE FROM oe_property_dev_plot WHERE development_id = ANY($1)", gone)
    await world.db.execute("DELETE FROM oe_property_dev_development WHERE id = ANY($1)", gone)


M = "?project_id={mine}"
STAYS = ROOT + "{house}/bookings"
EMPTY = [
    Case("no houses", ROOT, check=lambda body: body == []),
    Case("no houses of a project", ROOT + M, check=lambda body: body == []),
]
CASES = [
    Case("houses", ROOT, check=lambda body: [row["name"] for row in body] == ["Haus 2", "Container „Süd“"]),
    Case("houses, administrator", ROOT, who="admin", check=lambda body: len(body) == 4),
    Case("houses, owner of others", ROOT, who="ben", check=lambda body: len(body) == 1),
    Case("houses, no project", ROOT, who="stranger", check=lambda body: body == []),
    Case("houses of a project", ROOT + M + "&limit=1&offset=1", check=lambda body: len(body) == 1),
    Case("houses of a project of the team", ROOT + "?project_id={shared}", expect=404),
    Case("houses of a project, its owner", ROOT + "?project_id={shared}", who="ben"),
    Case("houses of no project", ROOT + "?project_id=" + NOBODY, expect=404),
    Case("too many houses", ROOT + "?limit=201", expect=422, by="python"),
    Case(
        "one house",
        ROOT + "{house}",
        check=lambda body: len(body["rooms"]) == 3 and body["active_bookings_count"] == 2,
    ),
    Case("one house, administrator", ROOT + "{house}", who="admin"),
    Case("an empty house", ROOT + "{house_empty}", check=lambda body: body["rooms"] == []),
    Case("a deleted house", ROOT + "{house_gone}", expect=404, by="python"),
    Case("a house of the team", ROOT + "{house_theirs}", expect=404),
    Case("no house", ROOT + NOBODY, expect=404, by="python"),
    Case("rooms", ROOT + "{house}/rooms", check=lambda body: len(body) == 3),
    Case("free rooms", ROOT + "{house}/rooms?status=available", check=lambda body: len(body) == 1),
    Case("rooms of an unknown kind", ROOT + "{house}/rooms?status=", check=lambda body: body == []),
    Case("rooms of others", ROOT + "{house_theirs}/rooms", expect=404),
    Case("stays in a house", STAYS, check=lambda body: body["total"] >= 4 and body["items"][0]["room_label"] == "A-10"),
    Case("a page of stays", STAYS + "?limit=2&offset=1"),
    Case(
        "stays of two kinds",
        STAYS + "?status=reserved&status=checked_in&status=reserved",
        check=lambda body: body["total"] == 2,
    ),
    Case("stays of an unknown kind", STAYS + "?status=lost", expect=422, by="python"),
    Case(
        "stays that overlap a week",
        STAYS + "?from_date=2026-03-04&to_date=2026-03-08",
        check=lambda body: body["total"] == 2,
    ),
    Case("stays from no day", STAYS + "?from_date=yesterday", expect=422, by="python"),
    Case("no stays", ROOT + "{house_empty}/bookings", check=lambda body: body["total"] == 0),
    Case("stays of others", ROOT + "{house_theirs}/bookings", expect=404),
    Case("stays in a room", ROOT + "rooms/{house_room}/bookings", check=lambda body: body["total"] == 3),
    Case("ended stays in a room", ROOT + "rooms/{house_room}/bookings?status=checked_out&limit=1"),
    Case("stays in a room of others", ROOT + "rooms/{house_room_theirs}/bookings", expect=404),
    Case("no room", ROOT + "rooms/" + NOBODY + "/bookings", expect=404, by="python"),
    Case(
        "one stay",
        ROOT + "bookings/{house_stay}",
        check=lambda body: body["room_label"] is None and len(body["charges"]) == 2,
    ),
    Case("a stay without charges", ROOT + "bookings/{house_stay_bare}", check=lambda body: body["charges"] == []),
    Case("a stay in a deleted house", ROOT + "bookings/{house_stay_lost}", expect=404, by="python"),
    Case("a stay of others", ROOT + "bookings/{house_stay_theirs}", expect=404),
    Case("charges", ROOT + "bookings/{house_stay}/charges", check=lambda body: body[0]["amount"] == "0.00"),
    Case("charges of others", ROOT + "bookings/{house_stay_theirs}/charges", expect=404),
    Case("charges of no stay", ROOT + "bookings/" + NOBODY + "/charges", expect=404, by="python"),
]


HOUSES = "oe_accommodation_accommodation"
CHARGES = "oe_accommodation_charge"
SUGGEST = ROOT + "bookings/suggest-from-hr"
CHARGE = ROOT + "charges/"


def drop(name: str, path: str, who: str = "admin", expect: int = 204, **how: Any) -> Case:
    if expect != 204 and "together" not in how:
        how.setdefault("leaves", {})
    return Case(name, path, who=who, expect=expect, method="DELETE", **how)


def suggest(name: str, contact: str, who: str = "ann", expect: int = 200, **how: Any) -> Case:
    body = {"employee_contact_id": contact, "start_date": "2026-03-02"}
    how.setdefault("leaves", {})
    how.setdefault("body", body)
    return Case(name, SUGGEST, who=who, expect=expect, method="POST", **how)


GONE_HOUSE = {f"UPDATE {HOUSES}": 1}
GONE_CHARGE = {f"DELETE {CHARGES}": 1}

CASES += [
    drop("delete a house", ROOT + "{house}", leaves=GONE_HOUSE),
    drop("delete a house, its owner who is a manager", ROOT + "{house_own}", "lead", leaves=GONE_HOUSE),
    drop("delete a house, an editor", ROOT + "{house}", "ann", 403),
    drop("delete a house of somebody else", ROOT + "{house}", "lead", 404),
    drop("delete a house of a team", ROOT + "{house_theirs}", "manager", 404),
    drop("delete a house that is gone", ROOT + "{house_gone}", expect=404),
    drop("delete no house", ROOT + NOBODY, expect=404),
    drop("delete a house, twice", ROOT + "{house}", again=404, leaves=GONE_HOUSE),
    drop(
        "delete a house, at once",
        ROOT + "{house}",
        expect=0,
        together=4,
        statuses=(204, 404),
        python_repeats=True,
        leaves=GONE_HOUSE,
    ),
    drop("delete a charge", CHARGE + "{charge_open}", "lead", leaves=GONE_CHARGE),
    drop("delete a billed charge", CHARGE + "{charge_billed}", leaves=GONE_CHARGE),
    drop("delete a paid charge", CHARGE + "{charge_paid}", "lead", 409, by="python"),
    drop("delete a waived charge", CHARGE + "{charge_waived}", "lead", 409, by="python"),
    drop("delete a charge, an editor", CHARGE + "{charge_open}", "ann", 403),
    drop("delete a charge of somebody else", CHARGE + "{charge_open}", "stranger", 404),
    drop("delete a paid charge of somebody else", CHARGE + "{charge_paid}", "stranger", 404),
    drop("delete no charge", CHARGE + NOBODY, expect=404),
    drop("delete a charge, twice", CHARGE + "{charge_open}", again=404, leaves=GONE_CHARGE),
    drop(
        "delete a charge, at once",
        CHARGE + "{charge_open}",
        expect=0,
        together=4,
        statuses=(204, 404),
        python_repeats=True,
        leaves=GONE_CHARGE,
    ),
    suggest("suggest a room", "{worker}", check=lambda body: body["room_label"] == "B-2"),
    suggest("suggest, a contact of the tenant", "{worker_of_tenant}"),
    suggest("suggest, an administrator and any contact", "{worker_of_lead}", "admin"),
    suggest(
        "suggest, a manager and only their own rooms",
        "{worker_of_lead}",
        "lead",
        check=lambda body: body["room_label"] == "L-1",
    ),
    suggest("suggest, a contact of somebody else", "{worker_of_lead}", expect=404),
    suggest("suggest, a contact of another tenant", "{worker_elsewhere}", expect=404),
    suggest("suggest, no contact", NOBODY, expect=404),
    suggest("suggest, a viewer", "{worker}", "viewer", 403),
    suggest("suggest, no day", "{worker}", expect=422, by="python", body={"employee_contact_id": NOBODY}),
    suggest("suggest, at once", "{worker}", together=4),
]

ROOMS, STAYED, ROOM = "oe_accommodation_room", "oe_accommodation_booking", ROOT + "rooms/"
STAY = ROOT + "bookings/"
GERMAN = {"Accept-Language": "de"}


def send(method: str, name: str, path: str, body: Any, expect: int, done: dict[str, int], **how: Any) -> Case:
    if expect:
        how.setdefault("leaves", done if expect < 300 else {})
    return Case(f"{method.lower()}: {name}", path, method=method, body=body, expect=expect, **how)


def make(name: str, path: str, body: Any, expect: int = 201, table: str = HOUSES, **how: Any) -> Case:
    return send("POST", name, path, body, expect, {f"INSERT {table}": 1}, **how)


def change(name: str, path: str, body: Any, expect: int = 200, table: str = HOUSES, **how: Any) -> Case:
    return send("PATCH", name, path, body, expect, {f"UPDATE {table}": 1}, **how)


def warned(rule: str, times: int = 1) -> Any:
    """The answer carries this many warnings, all of this rule."""
    return lambda body: [found["rule_id"] for found in body["validation_warnings"]] == [f"accommodation.{rule}"] * times


def refused(rule: str) -> Any:
    return lambda body: f"accommodation.{rule}" in str(body)


NEW_STAY = {"occupant_name": "New", "check_in": "2026-02-01", "check_out": "2026-02-10"}

# Houses
CASES += [
    make(
        "a house with everything",
        ROOT,
        {
            "project_id": "{mine}",
            "name": "  Hôtel ",
            "kind": "hotel",
            "address": " Weg 1 ",
            "geo_lat": "53.12345678",
            "geo_lon": -179.5,
            "bim_model_id": NOBODY,
            "property_dev_block_id": NOBODY,
            "capacity_total": 12,
            "notes": "",
            "metadata": {"b": 1, "a": [None, 0.5]},
        },
        check=lambda body: body["name"] == "Hôtel" and body["geo_lat"].startswith("53.123456"),
    ),
    make("a house of defaults", ROOT, {"project_id": "{mine}"}, check=lambda body: body["kind"] == "worker_camp"),
    make("a house of a project of the team", ROOT, {"project_id": "{shared}"}, 404),
    make("a house of no project", ROOT, {"project_id": NOBODY}, 404),
    make("a house, a viewer", ROOT, {"project_id": "{mine}"}, 403, who="viewer"),
    *(
        make(f"a house, refused {body}", ROOT, {"project_id": "{mine}", **body}, 422, by="python")
        for body in ({"kind": "tent"}, {"capacity_total": -1}, {"geo_lat": 91}, {"geo_lon": "-180.1"}, {"name": None})
    ),
    make("a house, at once", ROOT, {"project_id": "{mine}"}, 0, together=3, leaves={f"INSERT {HOUSES}": 3}),
    change("a house", ROOT + "{house}", {"name": " Neu ", "notes": None, "geo_lat": "1", "metadata": {"c": 1}}),
    change("nothing of a house", ROOT + "{house}", {"name": "Container „Süd“", "metadata": {}}, leaves={}),
    change("a house, no field", ROOT + "{house}", {}, leaves={}),
    change("a house too small", ROOT + "{house}", {"capacity_total": 2}, check=warned("capacity_covers_rooms")),
    change(
        "a house too small, German",
        ROOT + "{house}",
        {"capacity_total": 2},
        headers=GERMAN,
        check=warned("capacity_covers_rooms"),
    ),
    change("a house, null for its name", ROOT + "{house}", {"name": None}, 0, by="python"),
    change("a house of the team", ROOT + "{house_theirs}", {"name": "x"}, 404),
    change("a house that is gone", ROOT + "{house_gone}", {"name": "x"}, 404),
    change("no house", ROOT + NOBODY, {"name": "x"}, 404),
    change("a house, a viewer", ROOT + "{house}", {"name": "x"}, 403, who="viewer"),
    change("a house, twice", ROOT + "{house}", {"name": "x"}, again=200),
    change("a house, at once", ROOT + "{house}", {"capacity_total": 11}, 0, together=4, leaves={f"UPDATE {HOUSES}": 1}),
]


def rooms(name: str, body: list[Any], expect: int = 201, house: str = "{house}", **how: Any) -> Case:
    how.setdefault("leaves", {f"INSERT {ROOMS}": len(body)} if expect == 201 else {})
    return make(name, ROOT + house + "/rooms", {"rooms": body}, expect, ROOMS, **how)


# Rooms
CASES += [
    rooms(
        "rooms",
        [
            {"label": " Z ", "capacity": 2, "bim_element_id": "e", "status": "blocked", "metadata": {"a": 1.5}},
            {"label": "Y", "base_rate": 0, "base_rate_currency": "CHF"},
        ],
        check=lambda body: [row["label"] for row in body] == ["Z", "Y"],
    ),
    rooms(
        "rooms that are charged and too many",
        [{"label": "X", "capacity": 40, "base_rate": "80.005", "base_rate_currency": "EUR"}, {"label": "W"}],
        check=lambda body: all(
            {found["rule_id"] for found in row["validation_warnings"]}
            == {"accommodation.capacity_covers_rooms", "accommodation.room_rate"}
            for row in body
        ),
    ),
    rooms("rooms, one label twice", [{"label": "Z"}, {"label": "Z "}], 409),
    rooms("rooms, labels in use", [{"label": "B-2"}, {"label": "new"}, {"label": "A-10"}], 409),
    rooms("rooms, none", [], 422, by="python"),
    rooms("rooms without beds", [{"label": "Z", "capacity": 0}], 422, by="python"),
    rooms("rooms, a small currency", [{"label": "Z", "base_rate_currency": "eur"}], 422, by="python"),
    rooms("rooms in a house of the team", [{"label": "Z"}], 404, "{house_theirs}"),
    rooms("rooms in no house", [{"label": "Z"}], 404, NOBODY),
    rooms("rooms, a viewer", [{"label": "Z"}], 403, who="viewer"),
    rooms("rooms, sent again", [{"label": "Z"}], again=409, leaves={f"INSERT {ROOMS}": 1}),
    change(
        "a room",
        ROOM + "{house_room_taken}",
        {"label": " Neu ", "capacity": 2, "bim_element_id": None, "status": "blocked", "metadata": {"tv": False}},
        table=ROOMS,
        check=lambda body: body["label"] == "Neu" and body["metadata_"] == {"wifi": True, "tv": False},
    ),
    change("a rate", ROOM + "{house_room}", {"base_rate": "80"}, table=ROOMS, check=warned("room_rate")),
    change("a rate, German", ROOM + "{house_room}", {"base_rate": 80}, table=ROOMS, headers=GERMAN),
    change("a currency", ROOM + "{house_room}", {"base_rate_currency": ""}, table=ROOMS, check=warned("room_rate", 2)),
    change("the same rate", ROOM + "{house_room}", {"base_rate": "35.5"}, table=ROOMS, leaves={}),
    change("a room, null for its label", ROOM + "{house_room}", {"label": None}, 0, table=ROOMS, by="python"),
    change("a room of others", ROOM + "{house_room_theirs}", {"label": "x"}, 404),
    change("no room", ROOM + NOBODY, {"label": "x"}, 404),
    change("a room, a viewer", ROOM + "{house_room}", {"label": "x"}, 403, who="viewer"),
]


def book(name: str, expect: int = 201, room: str = "{house_room_taken}", **how: Any) -> Case:
    """A stay. Fields of the body are given in `body`."""
    return make(name, ROOM + room + "/bookings", NEW_STAY | how.pop("body", {}), expect, STAYED, **how)


# Stays
CASES += [
    book("a stay"),
    book(
        "a stay with everything",
        body={
            "occupant_contact_id": "{worker}",
            "occupant_name": " Zoë ",
            "roster_member_id": MEMBER,
            "check_out": None,
            "source": "hr_autobook",
            "metadata": {"k": 1},
        },
        check=lambda body: body["room_label"] is None and body["occupant_name"] == "Zoë",
    ),
    book(
        "a stay that begins now",
        room="{house_room}",
        body={"status": "checked_in"},
        leaves={f"INSERT {STAYED}": 1, f"UPDATE {ROOMS}": 1},
    ),
    book("a stay in a taken room begins", body={"status": "checked_in"}),
    book("a stay until another begins", room="{house_room}", body={"check_out": "2026-03-04"}),
    book("a stay that overlaps", 409, "{house_room}", body={"check_out": "2026-03-05"}),
    book("a stay without an end that overlaps", 409, "{house_room}", body={"check_out": None}),
    book("a stay in a room under repair", 409, "{house_room_shut}"),
    book("a stay of a person of another project", 404, body={"roster_member_id": FAR_MEMBER}),
    book("a stay of no person of the roster", 404, body={"roster_member_id": NOBODY}),
    book("a stay in a room of others", 404, "{house_room_theirs}"),
    book("a stay in no room", 404, NOBODY),
    book("a stay, a viewer", 403, who="viewer"),
    *(
        book(f"a stay, refused {body}", 422, by="python", body=body)
        for body in ({"occupant_name": " "}, {"check_out": "2026-02-01"}, {"status": "lost"}, {"check_in": None})
    ),
    book("a stay, sent again", again=409, leaves={f"INSERT {STAYED}": 1}),
    book(
        "a stay, at once",
        0,
        together=4,
        statuses=(201, 409),
        python_repeats=True,
        leaves={f"INSERT {STAYED}": 1},
    ),
    change("a stay", STAY + "{house_stay}", {"occupant_name": " N ", "metadata": {"n": None}}, table=STAYED),
    change("nothing of a stay", STAY + "{house_stay}", {"occupant_name": "Zoë"}, table=STAYED, leaves={}),
    change("the days of a stay", STAY + "{house_stay_bare}", {"check_out": "2026-03-12"}, table=STAYED),
    change("days that overlap", STAY + "{house_stay}", {"check_out": "2026-03-21"}, 409),
    change(
        "days the wrong way round",
        STAY + "{house_stay_bare}",
        {"check_out": "2026-03-09"},
        422,
        check=refused("booking_dates_ordered"),
    ),
    change(
        "days the wrong way round, German",
        STAY + "{house_stay_bare}",
        {"check_out": "2026-03-01"},
        422,
        headers=GERMAN,
        check=refused("booking_dates_ordered"),
    ),
    change(
        "both days the wrong way round",
        STAY + "{house_stay}",
        {"check_in": "2026-05-02", "check_out": "2026-05-01"},
        422,
        by="python",
    ),
    change(
        "a stay begins and ends",
        STAY + "{house_stay}",
        {"status": "checked_in"},
        table=STAYED,
        then=(("PATCH", STAY + "{house_stay}", {"status": "checked_out"}, 200),),
        leaves={f"UPDATE {STAYED}": 2, f"UPDATE {ROOMS}": 2},
    ),
    change("a stay is cancelled", STAY + "{house_stay}", {"status": "cancelled"}, table=STAYED),
    change("a stay that ended begins", STAY + "{house_stay_done}", {"status": "checked_in"}, 409),
    change("a stay that began is reserved", STAY + "{house_stay_in}", {"status": "reserved"}, 409),
    change("a stay of others", STAY + "{house_stay_theirs}", {"occupant_name": "x"}, 404),
    change("a stay in a deleted house", STAY + "{house_stay_lost}", {"occupant_name": "x"}, 404),
    change("no stay", STAY + NOBODY, {"occupant_name": "x"}, 404),
    change("a stay, a viewer", STAY + "{house_stay}", {"occupant_name": "x"}, 403, who="viewer"),
]


def bill(name: str, body: Any, expect: int = 201, stay: str = "{house_stay}", **how: Any) -> Case:
    return make(name, STAY + stay + "/charges", body, expect, CHARGES, **how)


# Charges
CASES += [
    bill(
        "a charge with everything",
        {
            "kind": "base_rent",
            "description": " März ",
            "amount": "12.345",
            "currency": "CHF",
            "period_start": "2026-03-04",
            "period_end": "2026-03-20",
            "status": "invoiced",
            "metadata": {"m": 1},
        },
        check=lambda body: body["validation_warnings"] == [] and body["currency"] == "CHF",
    ),
    bill("a charge in the currency of the room", {"amount": 10}, check=lambda body: body["currency"] == "EUR"),
    bill(
        "a charge beyond the stay",
        {"amount": 10, "period_start": "2026-03-04", "period_end": "2026-03-31"},
        check=warned("charge_period"),
    ),
    bill("a charge beyond the stay, German", {"amount": 10, "period_end": "2026-03-31"}, headers=GERMAN),
    bill(
        "a charge without a currency",
        {"amount": 10},
        422,
        "{house_stay_own}",
        who="lead",
        check=refused("charge_currency"),
    ),
    bill(
        "a charge without a currency, German",
        {"amount": 10},
        422,
        "{house_stay_own}",
        who="lead",
        headers=GERMAN,
        check=refused("charge_currency"),
    ),
    bill("nothing to pay, without a currency", {"amount": 0}, 201, "{house_stay_own}", who="lead"),
    *(
        bill(f"a charge, refused {body}", {"amount": 1, **body}, 422, by="python")
        for body in (
            {"amount": -1},
            {"amount": None},
            {"kind": "rent"},
            {"period_start": "2026-03-05", "period_end": "2026-03-04"},
        )
    ),
    bill("a charge of others", {"amount": 1}, 404, "{house_stay_theirs}"),
    bill("a charge of no stay", {"amount": 1}, 404, NOBODY),
    bill("a charge, a viewer", {"amount": 1}, 403, who="viewer"),
    bill("a charge, at once", {"amount": 1}, 0, together=3, leaves={f"INSERT {CHARGES}": 3}),
    change("a charge", CHARGE + "{charge_open}", {"amount": "10.5", "kind": "extra"}, table=CHARGES, who="lead"),
    change("the same amount", CHARGE + "{charge_open}", {"amount": "10"}, table=CHARGES, who="lead", leaves={}),
    change("a charge is paid", CHARGE + "{charge_billed}", {"status": "paid"}, table=CHARGES, who="lead"),
    change("a charge goes back", CHARGE + "{charge_billed}", {"status": "pending"}, 409, who="lead"),
    change("a paid charge", CHARGE + "{charge_paid}", {"amount": 1}, 409, who="lead"),
    change("a waived charge", CHARGE + "{charge_waived}", {"amount": 1}, 409, who="lead"),
    change(
        "a charge loses its currency",
        CHARGE + "{charge_open}",
        {"currency": None},
        422,
        who="lead",
        check=refused("charge_currency"),
    ),
    change(
        "a charge before the stay",
        CHARGE + "{charge_open}",
        {"period_start": "2026-01-01"},
        table=CHARGES,
        who="lead",
        check=warned("charge_period"),
    ),
    change("a charge of somebody else", CHARGE + "{charge_open}", {"amount": 1}, 404),
    change("no charge", CHARGE + NOBODY, {"amount": 1}, 404),
    change("a charge, a viewer", CHARGE + "{charge_open}", {"amount": 1}, 403, who="viewer"),
]


def plots(name: str, block: str = BLOCK, expect: int = 200, house: str = "{house}", **how: Any) -> Case:
    done = {f"INSERT {ROOMS}": 2, f"UPDATE {HOUSES}": 1}
    return send("POST", name, f"{ROOT}{house}/bootstrap-from-propdev/{block}", None, expect, done, **how)


CASES += [
    plots(
        "a room for each plot",
        check=lambda body: (body["rooms_created"], body["rooms_skipped"], body["total_rooms"]) == (2, 2, 5),
    ),
    plots("a room for each plot, sent again", again=200),
    plots("the plots of another project", FAR_BLOCK, 404),
    plots("no plots", NOBODY, 404),
    plots("plots for a house of others", BLOCK, 404, "{house_theirs}"),
    plots("plots, a viewer", expect=403, who="viewer"),
]
