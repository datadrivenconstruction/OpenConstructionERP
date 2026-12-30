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
BASE = {
    ROOT + "{accommodation_id}": ROOT + "{house}",
    ROOT + "{accommodation_id}/bookings": ROOT + "{house}/bookings",
    ROOT + "{accommodation_id}/rooms": ROOT + "{house}/rooms",
    ROOT + "rooms/{room_id}/bookings": ROOT + "rooms/{house_room}/bookings",
    ROOT + "bookings/{booking_id}": ROOT + "bookings/{house_stay}",
    ROOT + "bookings/{booking_id}/charges": ROOT + "bookings/{house_stay}/charges",
}
# Rows of a project of ann, which nobody else but an administrator may read.
READERS = dict.fromkeys(BASE, Reader(("ann",), refused=404, by="rust"))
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
    await room(main, "Ä 1", status="maintenance")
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
    await stay(first, 4, 5, status="checked_in", occupant_name="B")
    await stay(first, 1, status="checked_out", check_out=date(2026, 3, 4), source="hr")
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
        "house_stay": kept,
        "house_room_theirs": other,
        "house_stay_bare": bare,
        "house_stay_lost": lost,
        "house_stay_theirs": hidden,
    }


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
