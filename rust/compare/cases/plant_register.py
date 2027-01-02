"""Plant register: quotes, slots, limits, spares of an item, the information-technology services and settings."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import catalogues
from kit import PEOPLE, Case, Reader, World

QUOTE, SLOT, LIMIT, SPARE, SERVICE, ITEM = TABLES = [
    "oe_plant_lead_time_quote",
    "oe_plant_slot_reservation",
    "oe_plant_delivery_limit",
    "oe_plant_spare_part",
    "oe_plant_it_service",
    "oe_plant_item",
]
TABLES.append("oe_plant_settings")
TABLES.append("oe_plant_decision_paper")
POSITION, ZONE = "oe_site_logistics_plant_position", "oe_site_logistics_laydown_zone"
TABLES += [POSITION, ZONE, "oe_activity_log"]
ROOT = "/api/v1/plant-register/projects/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
#: The items the cases of who may open a project name have the ids of those of site_prep and temporary_works.
ID = "7e3b0000-0000-4000-8000-00000000000{}"
FULL, BARE, FOREIGN = (ID.format(i) for i in (0, 5, 3))
UNKNOWN = ID.format(9)
#: Items of the project "mine": with a chosen route, cancelled, and still open.
ROUTED, CLOSED, OPEN = (ID.format(i) for i in (6, 7, 8))
LISTS = ("quotes", "slot", "delivery-limits", "spares")
SERVICES = ROOT + "{shared}/it-services"


def of(item: str, what: str, project: str = "{shared}") -> str:
    return f"{ROOT}{project}/items/{item}/{what}"


async def seed(world: World) -> None:
    for name in ("shared", "own", "mine"):
        await world.add(
            "oe_plant_settings",
            project_id=world.projects[name],
            catalogue_source="shipped",
            catalogue_id="neutral",
            catalogue_version=1,
        )

    async def item(row_id: str, code: str, project: str, **values: Any) -> None:
        await world.add(
            ITEM,
            id=row_id,
            project_id=world.projects[project],
            code=code,
            title=code,
            component_class_code="chiller",
            item_class="main_component",
            bim_element_ids="[]",
            performance="[]",
            maintainability="{}",
            order_buffers="{}",
            **values,
        )

    await item(FULL, "P-1", "shared")
    await item(BARE, "P-2", "shared")
    await item(FOREIGN, "P-3", "foreign")
    world.objects |= {"item_id_shared": FULL, "item_id_foreign": FOREIGN}
    for at, project in ((1, "own"), (2, "company"), (4, "archived")):
        world.objects[f"item_id_{project}"] = ID.format(at)
        await item(ID.format(at), f"P-{at + 3}", project)
    await item(ROUTED, "M-1", "mine", status="route_set")
    await item(CLOSED, "M-2", "mine", status="cancelled")
    await item(OPEN, "M-3", "mine", status="specified")

    async def add(table: str, at: int, item_id: str = FULL, project: str = "shared", **values: Any) -> str:
        row = {
            "project_id": world.projects[project],
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        if table != SERVICE:
            row["plant_item_id"] = item_id
        return await world.add(table, **row)

    for at, item_id, project in (
        (1, FULL, "shared"),
        (2, FULL, "shared"),
        (3, FOREIGN, "foreign"),
    ):
        await add(
            QUOTE,
            at,
            item_id,
            project,
            source="vendor",
            enquiry_date=date(2026, 5, at),
            lead_weeks_min=at,
            lead_weeks_max=at + 10,
        )
        await add(SLOT, at, item_id, project)
        spare = await add(SPARE, at, item_id, project, category=f"filter {at}")
        service = await add(SERVICE, at, item_id, project, kind=f"bms {at}", access_roles="[]")
        if at != 2:
            world.objects |= {
                f"spare_id_{project}": spare,
                f"service_id_{project}": service,
            }
    options = (
        '[{"code": "a", "title": "Ä", "scores": {"price": "5", "time": 2}}, '
        '{"code": "b", "scores": {"price": "1"}}, {"title": "no code"}]'
    )
    criteria = '[{"code": "price", "weight": "2"}, {"code": "time"}, {"title": "unnamed"}]'
    for at, item_id, project in (
        (1, FULL, "shared"),
        (2, FULL, "shared"),
        (3, FOREIGN, "foreign"),
    ):
        await add(
            "oe_plant_decision_paper",
            at,
            item_id,
            project,
            question=f"Which? {at}",
            options=options if at != 2 else "[]",
            criteria=criteria if at != 2 else "[]",
            recommendation="a",
            rationale="",
            status="draft",
            snapshot='{"scores": {"a": "4.0000"}}' if at == 2 else None,
        )
    for project, item_id in (
        ("own", ID.format(1)),
        ("company", ID.format(2)),
        ("archived", ID.format(4)),
    ):
        world.objects[f"spare_id_{project}"] = await add(SPARE, 4, item_id, project, category="seal")
        world.objects[f"service_id_{project}"] = await add(
            SERVICE, 4, item_id, project, kind="telecom", access_roles="[]"
        )
    for name, item_id, values in (
        ("strategic", ROUTED, {"category": "strategic_spares"}),
        ("tools", ROUTED, {"category": "special_tools", "status": "specified"}),
        ("closed_item", CLOSED, {"category": "special_tools"}),
        (
            "required",
            OPEN,
            {
                "category": "special_tools",
                "quantity": Decimal("2.5"),
                "supply_package_id": UNKNOWN,
            },
        ),
        ("delivered", OPEN, {"category": "special_tools", "status": "delivered"}),
        ("waived", OPEN, {"category": "special_tools", "status": "waived"}),
    ):
        world.objects[f"plant_spare_{name}"] = await add(SPARE, 5, item_id, "mine", **values)
    for name, values in (
        ("cde", {"kind": "cde_access"}),
        (
            "cde_linked",
            {
                "kind": "cde_access",
                "status": "provisioned",
                "cde_container_id": UNKNOWN,
            },
        ),
        (
            "network",
            {
                "kind": "site_network",
                "needed_from": date(2027, 2, 1),
                "needed_until": date(2027, 3, 1),
            },
        ),
        ("running", {"kind": "site_network", "status": "provisioned"}),
        ("retired", {"kind": "cctv", "status": "retired"}),
    ):
        world.objects[f"plant_service_{name}"] = await add(
            SERVICE, 5, OPEN, "mine", **({"access_roles": '["Bauleitung"]'} | values)
        )
    await seed_register(world, item, add)
    await seed_positions(world)
    for step in ("supply", "Install", "äbnahme"):
        await add(LIMIT, 1, step=step)
    await add(LIMIT, 1, FOREIGN, "foreign", step="supply")

    await add(
        QUOTE,
        9,
        source="Ángebot",
        vendor_id=UNKNOWN,
        source_name="Müller – GmbH",
        enquiry_date=date(2024, 2, 29),
        response_date=date(2024, 3, 1),
        lead_weeks_min=0,
        lead_weeks_max=520,
        lead_basis="from_down_payment",
        valid_until=date(2026, 1, 1),
        document_ref="D-1",
        catalogue_entry_id=UNKNOWN,
        is_basis=True,
        superseded_by=UNKNOWN,
        note="line\nnext",
        created_by=world.people["ben"],
    )
    for at, fee in ((9, "1234567.05"), (10, "0"), (11, "0.10")):
        await add(
            SLOT,
            at,
            reservation_fee=Decimal(fee),
            currency="CHF",
            vendor_name="Zürich",
            slot_from=date(2027, 1, 1),
            fee_credited_to_order=True,
            convert_by_date=date(2026, 12, 31),
            vendor_id=UNKNOWN,
        )
    await add(
        SPARE,
        9,
        category="seal",
        quantity=Decimal("12.5"),
        unit="Stück",
        supply_package_id=UNKNOWN,
    )
    await add(
        SERVICE,
        9,
        kind="network",
        needed_from=date(2027, 2, 1),
        needed_until=date(2027, 3, 1),
        access_roles='["Ärger", "b"]',
        cde_container_id=UNKNOWN,
        needed_from_activity_id=UNKNOWN,
    )


#: Items of the project "mine" with quotes, slots and papers: specified, enquired, with a route, commissioned.
QUOTED, ENQUIRED, SLOTTED, DONE = (ID.format(i) for i in "abcd")
#: One more item without anything, and one ready to be handed over, in every project.
FREE, READY = (
    "7e3b0000-0000-4000-8000-0000000000f{}",
    "7e3b0000-0000-4000-8000-0000000000e{}",
)
PAPER = "oe_plant_decision_paper"


async def seed_register(world: World, item: Any, add: Any) -> None:
    mine = world.projects["mine"]
    submittal = await world.fill("oe_submittals_submittal", project_id=mine, review_period_days=10)
    schedule = await world.fill("oe_schedule_schedule", project_id=mine)
    activity = await world.fill(
        "oe_schedule_activity",
        schedule_id=schedule,
        late_start="2027-05-01",
        start_date="2027-04-01",
    )
    world.objects |= {"plant_submittal": submittal, "plant_activity": activity}
    await item(
        QUOTED,
        "V-1",
        "mine",
        status="specified",
        need_date_fixed=date(2027, 3, 1),
        submittal_id=submittal,
        redundancy_scheme="N+1",
        vendor_policy="bound",
    )
    await item(
        ENQUIRED,
        "V-2",
        "mine",
        status="enquired",
        critical_override=False,
        need_activity_id=activity,
    )
    await item(
        SLOTTED,
        "V-3",
        "mine",
        status="route_set",
        procurement_route="contractor_furnished_installed",
        need_date_fixed=date(2028, 1, 1),
        vendor_id=UNKNOWN,
    )
    await item(DONE, "V-4", "mine", status="commissioned", critical_override=False)

    async def quote(at: int, item_id: str, project: str, source: str, weeks: int, **values: Any) -> str:
        return await add(
            QUOTE,
            at,
            item_id,
            project,
            source=source,
            enquiry_date=date(2026, 5, 1),
            lead_weeks_min=1,
            lead_weeks_max=weeks,
            **values,
        )

    world.objects["plant_quote"] = await quote(
        20,
        QUOTED,
        "mine",
        "supplier_quote",
        30,
        is_basis=True,
        response_date=date(2026, 5, 10),
        lead_basis="from_approved_drawings",
    )
    world.objects["plant_quote_other"] = await quote(21, QUOTED, "mine", "expert_estimate", 50)
    await quote(22, ENQUIRED, "mine", "expert_estimate", 8, is_basis=True)
    await quote(23, SLOTTED, "mine", "historic_order", 60, is_basis=True)
    terms = {
        "reservation_fee": Decimal("0"),
        "currency": "CHF",
        "fee_refundable": "full",
        "convert_by_date": date(2027, 12, 1),
    }
    world.objects["plant_slot"] = await add(SLOT, 20, QUOTED, "mine", **terms)
    world.objects["plant_slot_held"] = await add(SLOT, 21, SLOTTED, "mine", status="held", **terms)
    await add(LIMIT, 20, SLOTTED, "mine", step="supply", party="owner")
    paper = {"options": '[{"code": "a"}]', "criteria": "[]", "question": "Which?"}
    world.objects["plant_paper"] = await add(PAPER, 20, QUOTED, "mine", status="draft", **paper)
    await add(PAPER, 21, ENQUIRED, "mine", status="approved", **paper)

    ids = {name: world.objects[f"item_id_{name}"] for name in ("own", "company", "archived")}
    for at, project in enumerate(("shared", "own", "company", "foreign", "archived")):
        free = BARE if project == "shared" else FREE.format(at)
        if project != "shared":
            await item(free, f"F-{at}", project)
        await item(
            READY.format(at),
            f"W-{at}",
            project,
            status="commissioned",
            critical_override=False,
        )
        world.objects |= {
            f"free_id_{project}": free,
            f"done_id_{project}": READY.format(at),
        }
    for project, item_id in ids.items():
        world.objects[f"quote_id_{project}"] = await quote(24, item_id, project, "expert_estimate", 5)
        world.objects[f"slot_id_{project}"] = await add(SLOT, 24, item_id, project)
        world.objects[f"paper_id_{project}"] = await add(PAPER, 24, item_id, project, status="draft", **paper)
    for project, item_id in (("shared", FULL), ("foreign", FOREIGN)):
        for name, table in (
            ("quote_id", QUOTE),
            ("slot_id", SLOT),
            ("paper_id", PAPER),
        ):
            world.objects[f"{name}_{project}"] = str(
                await world.db.fetchval(
                    f"SELECT id FROM {table} WHERE plant_item_id = $1 ORDER BY created_at",
                    item_id,
                )
            )


async def seed_positions(world: World) -> None:
    """A crane and an office on the plan of "mine", and one position in every project for who may open it."""

    async def position(project: str, at: int, **values: Any) -> str:
        row = {"kind": "hoist", "name": "H", "x": Decimal("1.000"), "y": Decimal("2.000"), "note": ""}
        return await world.fill(
            POSITION, project_id=world.projects[project], created_at=START + timedelta(minutes=at), **row | values
        )

    for at, project in enumerate(("shared", "own", "company", "foreign", "archived")):
        world.objects[f"position_id_{project}"] = await position(project, at)
    world.objects["plant_crane"] = await position(
        "mine",
        10,
        kind="tower_crane",
        name="K1",
        x=Decimal("10.500"),
        y=Decimal("-3.250"),
        reach_m=Decimal("45.00"),
        plant_item_id=QUOTED,
        from_date=date(2027, 1, 1),
        to_date=date(2027, 6, 30),
    )
    world.objects["plant_office"] = await position("mine", 11, kind="site_office", name="B\u00fcro")
    world.objects["plant_zone"] = await world.fill(ZONE, project_id=world.projects["mine"])


def count(wanted: int):  # noqa: ANN201
    return lambda body: body["total"] == wanted and body["limit"] == wanted and len(body["items"]) == wanted


def item_cases(what: str, rows: int) -> list[Case]:
    path = of(FULL, what)
    return [
        Case(f"{what}, all of an item", path, check=count(rows)),
        Case(f"{what}, German", path, headers={"Accept-Language": "de"}),
        Case(
            f"{what}, a query that means nothing",
            path + "?limit=x&offset=-1",
            check=count(rows),
        ),
        Case(f"{what}, an item without any", of(BARE, what), check=count(0)),
        Case(f"{what}, an unknown item", of(UNKNOWN, what), expect=404, by="python"),
        Case(
            f"{what}, an item of another project",
            of(FOREIGN, what),
            expect=404,
            by="python",
        ),
        Case(
            f"{what}, an item that is none",
            of("nothing", what),
            expect=400,
            by="python",
        ),
        Case(
            f"{what}, a foreign project",
            of(FOREIGN, what, "{foreign}"),
            who="stranger",
            expect=404,
        ),
        Case(f"{what}, a role without the permission", path, who="nobody", expect=403),
        Case(f"{what}, no sign-in", path, who=None, expect=401),
    ]


EMPTY = [Case("no services", SERVICES, check=count(0))]
CASES = [
    *item_cases("quotes", 3),
    *item_cases("slot", 5),
    *item_cases("delivery-limits", 3),
    *item_cases("spares", 3),
    Case("services, in order", SERVICES, check=count(3)),
    Case("services, German", SERVICES, headers={"Accept-Language": "de"}),
    Case(
        "services, a foreign project",
        ROOT + "{foreign}/it-services",
        who="stranger",
        expect=404,
    ),
    Case("services, a role without the permission", SERVICES, who="nobody", expect=403),
]
PINNED = ROOT + "{}/catalogue"
SETTINGS, MODEL = ROOT + "{shared}/settings", "oe_governance_model"
AREA = "oe_governance_area"


def may(edit: str | None, manage: str | None, pinned: bool = True) -> Any:
    def check(body: dict[str, Any]) -> bool:
        can = body["can"]
        return (can["edit"]["reason"], can["manage"]["reason"], body["pinned"]) == (
            edit,
            manage,
            pinned,
        )

    return check


async def governed(world: World) -> None:
    await world.db.execute(f"DELETE FROM {MODEL} WHERE project_id = $1", world.projects["mine"])
    await world.fill(
        MODEL,
        project_id=world.projects["mine"],
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
    )


def area(owner: str | None, deputy: str | None) -> Any:
    """Who owns the area that hosts the plant in the project "mine", and who stands in."""

    async def before(world: World) -> None:
        await world.db.execute(f"DELETE FROM {AREA} WHERE project_id = $1", world.projects["mine"])
        await world.fill(
            AREA,
            project_id=world.projects["mine"],
            code="resources",
            owner_user_id=world.people[owner] if owner else None,
            deputy_user_id=world.people[deputy] if deputy else None,
        )

    return before


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {AREA} WHERE project_id = $1", world.projects["mine"])
    await world.db.execute(f"DELETE FROM {MODEL} WHERE project_id = $1", world.projects["mine"])


CASES += [
    Case("settings", SETTINGS, check=may("not_equipment_owner", "manage_required")),
    Case(
        "settings, viewer",
        SETTINGS,
        who="viewer",
        check=may("edit_permission_required", "manage_required"),
    ),
    Case("settings, manager", SETTINGS, who="manager", check=may(None, None)),
    Case(
        "settings, nothing pinned",
        ROOT + "{foreign}/settings",
        who="admin",
        check=may(None, None, False),
    ),
    Case("settings, stranger", SETTINGS, who="stranger", expect=404),
    Case("settings, a role without the permission", SETTINGS, who="nobody", expect=403),
    Case(
        "settings with a governance model",
        ROOT + "{mine}/settings",
        before=governed,
        check=may("not_equipment_owner", "manage_required"),
    ),
    Case(
        "settings with a governance model, administrator",
        ROOT + "{mine}/settings",
        who="admin",
    ),
]

#: What the general cases send.
BODY = {
    "PUT " + ROOT + "{project_id}/items/{item_id}/delivery-limits": {"limits": [{"step": "supply", "party": "owner"}]},
    "POST " + ROOT + "{project_id}/items/{item_id}/spares": {"category": "special_tools"},
    "PATCH " + ROOT + "{project_id}/items/{item_id}/spares/{spare_id}": {"unit": "set"},
    "POST " + ROOT + "{project_id}/items/{item_id}/spares/{spare_id}/transition": {"target": "specified"},
    "POST " + ROOT + "{project_id}/it-services": {"kind": "cctv"},
    "PATCH " + ROOT + "{project_id}/it-services/{service_id}": {"description": "two masts"},
    "POST " + ROOT + "{project_id}/it-services/{service_id}/transition": {"target": "provisioned"},
}
GERMAN = {"Accept-Language": "de"}
MY_SERVICES = ROOT + "{mine}/it-services"


#: The changes that publish an event, which the webhook of the comparison hears.
_TOLD = {
    "POST item",
    "POST item with everything",
    "POST item in a project that pinned nothing",
    "PATCH title of an item",
    "PATCH item, what it has",
    "PATCH item with a route, classification",
    "POST item cancelled",
    "POST item enquired",
    "POST item read from its sources",
    "POST handover",
    "POST quote as the basis",
    "POST first quote of an item",
    "POST another basis",
    "POST the basis it has",
}
#: The first item of a project keeps the catalogue version it was judged by.
_PINS = {"POST item", "POST item with everything"}


def send(
    name: str,
    method: str,
    path: str,
    body: Any,
    expect: int = 200,
    left: Any = None,
    logs: int = 1,
    **how: Any,
) -> Case:
    """A change by an administrator, who is no member of the project "mine"."""
    rows = dict(left or {})
    if 200 <= expect < 300 and logs:
        # Every accepted change is written to the activity log.
        rows["INSERT oe_activity_log"] = logs
    if f"{method} {name}" in _TOLD:
        rows |= {"INSERT oe_integrations_delivery": 1, "UPDATE oe_integrations_delivery": 1}
    if f"{method} {name}" in _PINS:
        rows["INSERT oe_plant_settings"] = 1
    how = {"who": "admin", "leaves": rows} | how
    if expect == 422 and "check" not in how:
        how.setdefault("by", "python")
    return Case(f"{method} {name}", path, method=method, body=body, expect=expect, **how)


def says(code: str, info: str | None = None) -> Any:
    return lambda body: body["detail"]["code"] == code and body["detail"].get("info") == info


def blocks(code: str) -> Any:
    return lambda body: [row["code"] for row in body["detail"]["violations"]] == [code]


def spare_of(item: str, name: str, step: str = "") -> str:
    return of(item, f"spares/{{plant_spare_{name}}}{step}", "{mine}")


def service_of(name: str, step: str = "") -> str:
    return f"{MY_SERVICES}/{{plant_service_{name}}}{step}"


def limits(*rows: Any) -> dict[str, Any]:
    return {"limits": [{"step": step, "party": party} for step, party in rows]}


STEPS = (
    "supply", "deliver_to_site", "offload", "set_in_place", "connect", "test", "commission", "accept", "train",
    "document",
)  # fmt: skip
WHOLE = limits(*((step, "supplier") for step in reversed(STEPS)))
PUT, MADE, CHANGED, GONE = (
    of(OPEN, "delivery-limits", "{mine}"),
    "INSERT ",
    "UPDATE ",
    "DELETE ",
)
CASES += [
    Case(
        "the matrix",
        ROOT + "{shared}/delivery-limits",
        check=lambda body: (
            body["steps"] == list(STEPS) and len(body["rows"]) == 3 and len(body["rows"][0]["cells"]) == 3
        ),
    ),
    Case("the matrix, nothing pinned", ROOT + "{foreign}/delivery-limits", who="admin"),
    Case(
        "the matrix, a role without the permission",
        ROOT + "{shared}/delivery-limits",
        who="nobody",
        expect=403,
    ),
    Case(
        "the matrix, stranger",
        ROOT + "{shared}/delivery-limits",
        who="stranger",
        expect=404,
    ),
    send(
        "limits in the order sent",
        "PUT",
        PUT,
        limits(("test", "owner"), ("supply", "user")),
        200,
        {MADE + LIMIT: 2},
    ),
    send(
        "limits over others",
        "PUT",
        of(FULL, "delivery-limits"),
        limits(("test", "owner")),
        200,
        {MADE + LIMIT: 1, GONE + LIMIT: 3},
        who="manager",
    ),
    send("limits, none", "PUT", PUT, {"limits": []}, check=count(0)),
    send(
        "limits with a note",
        "PUT",
        PUT,
        {"limits": [{"step": " test ", "party": "user", "note": " ä "}]},
        200,
        {MADE + LIMIT: 1},
        check=lambda body: body["items"][0]["note"] == "ä",
    ),
    send(
        "limits, every step of an item with a route",
        "PUT",
        of(ROUTED, "delivery-limits", "{mine}"),
        WHOLE,
        200,
        {MADE + LIMIT: 10},
    ),
    *(
        send(
            f"limits with a gap {headers}",
            "PUT",
            of(ROUTED, "delivery-limits", "{mine}"),
            limits(("test", "user")),
            422,
            check=blocks("delivery_limit_gap"),
            headers=headers,
        )
        for headers in ({}, GERMAN)
    ),
    send(
        "limits, unknown step",
        "PUT",
        PUT,
        limits(("x", "")),
        422,
        check=says("unknown_step"),
    ),
    send(
        "limits, one step twice",
        "PUT",
        PUT,
        limits(("test", "user"), ("test", "")),
        409,
        check=says("two_parties_on_one_step"),
    ),
    send(
        "limits, no party",
        "PUT",
        PUT,
        limits(("test", " ")),
        422,
        check=says("limit_needs_party"),
    ),
    send(
        "limits, unknown party",
        "PUT",
        PUT,
        limits(("test", "x")),
        422,
        check=says("unknown_party"),
    ),
    send(
        "limits with a package",
        "PUT",
        PUT,
        {"limits": [{"step": "test", "contract_package_id": UNKNOWN}]},
        422,
    ),
    send("limits without a step", "PUT", PUT, {"limits": [{"party": "user"}]}, 422),
    send(
        "limits of a cancelled item",
        "PUT",
        of(CLOSED, "delivery-limits", "{mine}"),
        WHOLE,
        409,
        check=says("item_closed"),
    ),
    send(
        "limits of an unknown item",
        "PUT",
        of(UNKNOWN, "delivery-limits", "{mine}"),
        WHOLE,
        404,
        check=says("item_not_found"),
        headers=GERMAN,
    ),
    send(
        "limits by an editor",
        "PUT",
        of(FULL, "delivery-limits"),
        WHOLE,
        403,
        who="ann",
        check=says("not_equipment_owner"),
    ),
    send(
        "limits by a viewer",
        "PUT",
        of(FULL, "delivery-limits"),
        WHOLE,
        403,
        who="viewer",
    ),
]
NEW = of(OPEN, "spares", "{mine}")
CASES += [
    send(
        "spare of defaults",
        "POST",
        NEW,
        {"category": "special_tools"},
        201,
        {MADE + SPARE: 1},
        check=lambda body: (body["quantity"], body["unit"], body["status"]) == ("1", "pcs", "required"),
    ),
    send(
        "spare with everything",
        "POST",
        NEW,
        {
            "category": "strategic_spares",
            "description": " Ölfilter ",
            "quantity": "12.50",
            "unit": "",
            "supply_by": "x",
            "supply_package_id": None,
            "handover_target": "DOC-1",
        },
        201,
        {MADE + SPARE: 1},
        check=lambda body: (body["quantity"], body["unit"], body["description"]) == ("12.50", "", "Ölfilter"),
    ),
    send(
        "spare, a whole number",
        "POST",
        NEW,
        {"category": "special_tools", "quantity": 7},
        201,
        {MADE + SPARE: 1},
        check=lambda body: body["quantity"] == "7",
    ),
    send(
        "spare, no category",
        "POST",
        NEW,
        {"unit": "pcs"},
        422,
        check=says("unknown_spare_category"),
    ),
    send(
        "spare, unknown category",
        "POST",
        NEW,
        {"category": "x"},
        422,
        check=says("unknown_spare_category"),
    ),
    *(
        send(
            f"spare refused {body}",
            "POST",
            NEW,
            {"category": "special_tools"} | body,
            422,
        )
        for body in (
            {"quantity": 1.5},
            {"quantity": "0"},
            {"quantity": "1.2345"},
            {"unit": None},
            {"other": 1},
            {"supply_package_id": UNKNOWN},
        )
    ),
    send(
        "spare of a cancelled item",
        "POST",
        of(CLOSED, "spares", "{mine}"),
        {"unit": "x"},
        409,
        check=says("item_closed"),
    ),
    send(
        "spare of an unknown item",
        "POST",
        of(UNKNOWN, "spares", "{mine}"),
        {"unit": "x"},
        404,
        check=says("item_not_found"),
    ),
    send(
        "spare by an editor",
        "POST",
        of(FULL, "spares"),
        {"category": "special_tools"},
        403,
        who="ann",
        check=says("not_equipment_owner"),
        headers=GERMAN,
    ),
    send(
        "spare, all fields",
        "PATCH",
        spare_of(OPEN, "required"),
        {
            "category": "operating_consumables",
            "description": "a",
            "quantity": "3.10",
            "unit": "m",
            "supply_by": "b",
            "supply_package_id": None,
            "handover_target": "c",
        },
        200,
        {CHANGED + SPARE: 1},
        check=lambda body: body["quantity"] == "3.10" and body["supply_package_id"] is None,
    ),
    send(
        "spare, the quantity it has",
        "PATCH",
        spare_of(OPEN, "required"),
        {"quantity": "2.50"},
        check=lambda body: body["quantity"] == "2.50",
    ),
    send(
        "spare, nothing",
        "PATCH",
        spare_of(OPEN, "required"),
        {},
        check=lambda body: body["quantity"] == "2.500",
    ),
    send("spare, a null", "PATCH", spare_of(OPEN, "required"), {"unit": None}, 422),
    send(
        "spare, unknown category now",
        "PATCH",
        spare_of(OPEN, "required"),
        {"category": ""},
        422,
        check=says("unknown_spare_category"),
    ),
    send(
        "spare that is waived",
        "PATCH",
        spare_of(OPEN, "waived"),
        {"unit": "m"},
        409,
        check=says("spare_closed"),
    ),
    send(
        "spare of another item",
        "PATCH",
        spare_of(ROUTED, "required"),
        {"unit": "m"},
        404,
        check=says("spare_not_found"),
    ),
    send(
        "the last strategic spare",
        "PATCH",
        spare_of(ROUTED, "strategic"),
        {"category": "special_tools"},
        422,
        check=blocks("critical_without_strategic_spares"),
        headers=GERMAN,
    ),
    send(
        "the last strategic spare, its category again",
        "PATCH",
        spare_of(ROUTED, "strategic"),
        {"category": "strategic_spares"},
    ),
    send(
        "another spare becomes strategic",
        "PATCH",
        spare_of(ROUTED, "tools"),
        {"category": "strategic_spares"},
        200,
        {CHANGED + SPARE: 1},
    ),
    *(
        send(
            f"spare {name} to {target}",
            "POST",
            spare_of(item, name, "/transition"),
            {"target": target} | more,
            200,
            {CHANGED + SPARE: 1},
            check=lambda body, target=target: body["status"] == target,
        )
        for item, name, target, more in (
            (OPEN, "required", "specified", {"reason": "not kept"}),
            (ROUTED, "tools", "delivered", {}),
            (OPEN, "delivered", "handed_over", {}),
            (OPEN, "required", "waived", {"reason": " nicht nötig "}),
            (CLOSED, "closed_item", "specified", {}),
        )
    ),
    *(
        send(
            f"spare {name} to {target}, refused",
            "POST",
            spare_of(OPEN, name, "/transition"),
            {"target": target},
            409,
            check=says("invalid_transition"),
        )
        for name, target in (
            ("required", "delivered"),
            ("waived", "waived"),
            ("delivered", "specified"),
        )
    ),
    send(
        "spare waived for no reason",
        "POST",
        spare_of(OPEN, "required", "/transition"),
        {"target": "waived", "reason": " "},
        422,
        check=says("waiver_needs_reason"),
    ),
    send(
        "spare to nothing known",
        "POST",
        spare_of(OPEN, "required", "/transition"),
        {"target": "x"},
        422,
    ),
    send(
        "spare removed",
        "DELETE",
        spare_of(OPEN, "required"),
        None,
        204,
        {GONE + SPARE: 1},
    ),
    send(
        "spare removed twice",
        "DELETE",
        spare_of(OPEN, "required"),
        None,
        204,
        {GONE + SPARE: 1},
        again=404,
    ),
    send(
        "spare removed, delivered",
        "DELETE",
        spare_of(OPEN, "delivered"),
        None,
        409,
        check=says("spare_not_deletable"),
    ),
    send(
        "spare removed, the last strategic one",
        "DELETE",
        spare_of(ROUTED, "strategic"),
        None,
        422,
        check=blocks("critical_without_strategic_spares"),
    ),
    send(
        "spare removed, cancelled item",
        "DELETE",
        spare_of(CLOSED, "closed_item"),
        None,
        409,
        check=says("item_closed"),
    ),
]
CASES += [
    send(
        "service, its kind names the provider",
        "POST",
        MY_SERVICES,
        {"kind": "site_network"},
        201,
        {MADE + SERVICE: 1},
        check=lambda body: body["responsible_party"] == "contractor",
    ),
    send(
        "service with everything",
        "POST",
        MY_SERVICES,
        {
            "kind": "cctv",
            "description": " ä ",
            "responsible_party": "user",
            "needed_from": "2027-02-01",
            "needed_until": "2027-02-01",
            "needed_from_activity_id": None,
            "access_roles": [" Polier ", "ß"],
            "cde_container_id": None,
        },
        201,
        {MADE + SERVICE: 1},
        check=lambda body: body["access_roles"] == ["Polier", "ß"] and body["needed_until"] == "2027-02-01",
    ),
    send(
        "service, no kind",
        "POST",
        MY_SERVICES,
        {},
        422,
        check=says("unknown_it_service_kind"),
    ),
    send(
        "service, days in the wrong order",
        "POST",
        MY_SERVICES,
        {"kind": "cctv", "needed_from": "2027-02-02", "needed_until": "2027-02-01"},
        422,
        check=says("it_service_range_invalid"),
    ),
    *(
        send(
            f"service, unknown {name}",
            "POST",
            MY_SERVICES,
            {"kind": "cctv", name: UNKNOWN},
            404,
            check=says("link_not_found", name),
            headers=GERMAN,
        )
        for name in ("cde_container_id", "needed_from_activity_id")
    ),
    send(
        "service, a day that is none",
        "POST",
        MY_SERVICES,
        {"kind": "cctv", "needed_from": "soon"},
        422,
    ),
    send(
        "service by an editor",
        "POST",
        SERVICES,
        {"kind": "cctv"},
        403,
        who="ann",
        check=says("not_equipment_owner"),
    ),
    send(
        "service, all fields",
        "PATCH",
        service_of("network"),
        {
            "kind": "telecom",
            "description": "x",
            "responsible_party": "",
            "needed_from": None,
            "needed_until": "2027-04-01",
            "access_roles": [],
        },
        200,
        {CHANGED + SERVICE: 1},
        check=lambda body: body["needed_from"] is None and body["access_roles"] == [],
    ),
    send(
        "service, what it has",
        "PATCH",
        service_of("network"),
        {
            "kind": "site_network",
            "needed_from": "2027-02-01",
            "access_roles": ["Bauleitung"],
        },
    ),
    send(
        "service, ends before it starts",
        "PATCH",
        service_of("network"),
        {"needed_until": "2027-01-01"},
        422,
        check=says("it_service_range_invalid"),
    ),
    send(
        "service, unknown kind",
        "PATCH",
        service_of("retired"),
        {"kind": "x"},
        422,
        check=says("unknown_it_service_kind"),
    ),
    send(
        "service that is retired",
        "PATCH",
        service_of("retired"),
        {"description": "x"},
        409,
        check=says("it_service_retired"),
    ),
    send("service, a null", "PATCH", service_of("network"), {"access_roles": None}, 422),
    send(
        "service, unknown container",
        "PATCH",
        service_of("cde"),
        {"cde_container_id": UNKNOWN},
        404,
        check=says("link_not_found", "cde_container_id"),
    ),
    send(
        "service in use loses its container",
        "PATCH",
        service_of("cde_linked"),
        {"cde_container_id": None},
        422,
        check=blocks("it_cde_not_linked"),
    ),
    send(
        "service, unknown",
        "PATCH",
        f"{MY_SERVICES}/{UNKNOWN}",
        {},
        404,
        check=says("it_service_not_found"),
    ),
    send(
        "service provided",
        "POST",
        service_of("network", "/transition"),
        {"target": "provisioned"},
        200,
        {CHANGED + SERVICE: 1},
    ),
    send(
        "service retired",
        "POST",
        service_of("running", "/transition"),
        {"target": "retired"},
        200,
        {CHANGED + SERVICE: 1},
    ),
    send(
        "service provided without a container",
        "POST",
        service_of("cde", "/transition"),
        {"target": "provisioned"},
        422,
        check=blocks("it_cde_not_linked"),
    ),
    *(
        send(
            f"service {name} to {target}",
            "POST",
            service_of(name, "/transition"),
            {"target": target},
            409,
            check=says("invalid_transition"),
        )
        for name, target in (
            ("network", "retired"),
            ("retired", "planned"),
            ("network", "x"),
        )
    ),
    send(
        "service to an empty state",
        "POST",
        service_of("network", "/transition"),
        {"target": " "},
        422,
    ),
    send(
        "service removed",
        "DELETE",
        service_of("retired"),
        None,
        204,
        {GONE + SERVICE: 1},
        again=404,
    ),
    send(
        "service removed, unknown",
        "DELETE",
        f"{MY_SERVICES}/{UNKNOWN}",
        None,
        404,
        check=says("it_service_not_found"),
    ),
]
CASES += [
    Case(
        "settings, owner of the area",
        ROOT + "{mine}/settings",
        before=area("ann", None),
        check=may(None, "manage_required"),
    ),
    send(
        "spare by the owner of the area",
        "POST",
        NEW,
        {"category": "special_tools"},
        201,
        {MADE + SPARE: 1},
        who="ann",
    ),
    send(
        "service by who stands in",
        "POST",
        MY_SERVICES,
        {"kind": "cctv"},
        201,
        {MADE + SERVICE: 1},
        who="ann",
        before=area(None, "ann"),
    ),
    send(
        "service, the area of somebody else",
        "POST",
        MY_SERVICES,
        {"kind": "cctv"},
        403,
        who="ann",
        before=area("ben", None),
        check=says("not_equipment_owner"),
    ),
]
CASES += catalogues.pinned("oe_plant_settings", PINNED, 200)
CASES += item_cases("decision-paper", 2)
CASES.append(
    Case(
        "decision-paper, weighted scores",
        of(FULL, "decision-paper"),
        check=lambda body: body["items"][0]["scores"] == {"a": "4.0000", "b": "0.6667", "None": "0.0000"},
    )
)


# The register itself: items with their derived figures, and what is written about one item.

ITEMS, MINE_ITEMS = ROOT + "{shared}/items", ROOT + "{mine}/items"
TODAY = "today=2026-06-01"


def read(name: str, path: str, **how: Any) -> Case:
    return Case(name, path, **({"who": "admin"} | how))


def codes(*wanted: str) -> Any:
    return lambda body: [row["code"] for row in body["items"]] == list(wanted)


def mine(item_id: str, what: str = "") -> str:
    return f"{MINE_ITEMS}/{item_id}" + (f"/{what}" if what else "")


CASES += [
    Case("items of a project", ITEMS + f"?{TODAY}", check=lambda body: body["total"] == 3),
    Case("items, German", ITEMS + f"?{TODAY}", headers=GERMAN),
    Case("items, viewer", ITEMS + f"?{TODAY}", who="viewer"),
    *(
        read(f"items filtered by {query}", f"{MINE_ITEMS}?{query}&{TODAY}")
        for query in (
            "long_lead=true",
            "long_lead=false",
            "critical=false",
            "overdue=true",
            "route=unset",
            "route=contractor_furnished_installed",
            "class=chiller",
            "status=specified",
            "offset=2&limit=3",
        )
    ),
    read(
        "items of mine, all figures",
        f"{MINE_ITEMS}?{TODAY}",
        check=lambda body: body["total"] == 7,
    ),
    read("items of mine, today", MINE_ITEMS),
    read("items, a limit of zero", f"{MINE_ITEMS}?limit=0", expect=422, by="python"),
    *(
        read(
            f"item {name}",
            mine(item_id) + f"?{TODAY}",
            check=lambda body: body["latest_order_date"] is None or body["latest_order_date"] > "2000",
        )
        for name, item_id in (
            ("quoted", QUOTED),
            ("enquired", ENQUIRED),
            ("slotted", SLOTTED),
            ("done", DONE),
        )
    ),
    read("item, German", mine(QUOTED) + f"?{TODAY}", headers=GERMAN),
    read("item, owner of the area", mine(QUOTED), who="ann", before=area("ann", None)),
    read(
        "item, unknown",
        mine(UNKNOWN),
        expect=404,
        check=says("item_not_found"),
        headers=GERMAN,
    ),
    read(
        "long lead",
        ROOT + f"{{mine}}/long-lead?{TODAY}",
        check=lambda body: body["total"] == body["limit"] > 0,
    ),
    Case("long lead, shared", ROOT + f"{{shared}}/long-lead?{TODAY}"),
    read(
        "frame summary",
        ROOT + f"{{mine}}/frame-summary?{TODAY}",
        check=lambda body: body["item_count"] == 6,
    ),
    Case("frame summary, shared", ROOT + f"{{shared}}/frame-summary?{TODAY}"),
    read(
        "readiness",
        ROOT + f"{{mine}}/readiness?{TODAY}",
        check=lambda body: body["ready"] is False,
    ),
    Case("readiness, shared", ROOT + f"{{shared}}/readiness?{TODAY}"),
    read("readiness with gates", ROOT + f"{{mine}}/readiness?{TODAY}", before=governed),
    read(
        "findings",
        ROOT + f"{{mine}}/validation?{TODAY}",
        check=lambda body: body["total"] > 10,
    ),
    read("findings, German", ROOT + f"{{mine}}/validation?{TODAY}", headers=GERMAN),
    read("findings with gates", ROOT + f"{{mine}}/validation?{TODAY}", before=governed),
    Case("findings, shared", ROOT + f"{{shared}}/validation?{TODAY}"),
    read(
        "lead time of a submittal",
        ROOT + "{mine}/submittals/{plant_submittal}/lead-time",
        check=lambda body: body["plant_item_code"] == "V-1",
    ),
    read(
        "lead time of a submittal nothing owns",
        ROOT + "{mine}/submittals/" + UNKNOWN + "/lead-time",
        check=lambda body: body["owned_by_plant_item"] is False,
    ),
]

NEW_ITEM = {"code": "N-1", "title": " Ümwälzpumpe ", "component_class_code": "chiller"}
ADDED, MOVED = {MADE + ITEM: 1}, {CHANGED + ITEM: 1}
CASES += [
    send("item", "POST", MINE_ITEMS, NEW_ITEM, 201, ADDED),
    send(
        "item with everything",
        "POST",
        MINE_ITEMS,
        NEW_ITEM
        | {
            "quantity": "2.50",
            "unit": "set",
            "description": "ä",
            "performance": [
                {"key": "capacity", "value": "500", "unit": "kW"},
                {"key": "x"},
            ],
            "maintainability": {"access": "roof"},
            "order_buffers": {"transport_days": 3},
            "bim_element_ids": ["a", "b"],
            "need_date_fixed": "2027-06-01",
            "need_activity_id": "{plant_activity}",
            "submittal_id": "{plant_submittal}",
            "redundancy_scheme": "2N",
            "vendor_policy": "bound",
            "vendor_bound_reason": "warranty",
            "critical_override": False,
            "critical_reason": "spare capacity",
        },
        201,
        ADDED,
    ),
    send(
        "item in a project that pinned nothing",
        "POST",
        ROOT + "{foreign}/items",
        NEW_ITEM,
        201,
        {MADE + ITEM: 1, MADE + "oe_plant_settings": 1},
    ),
    send(
        "item, a code that is taken",
        "POST",
        MINE_ITEMS,
        NEW_ITEM | {"code": "M-3"},
        409,
        check=says("item_code_taken"),
    ),
    send(
        "item, unknown class",
        "POST",
        MINE_ITEMS,
        NEW_ITEM | {"component_class_code": "x"},
        422,
        check=says("unknown_component_class"),
    ),
    send(
        "item, no quantity",
        "POST",
        MINE_ITEMS,
        NEW_ITEM | {"quantity": "0"},
        422,
        check=says("quantity_not_positive"),
    ),
    send(
        "item, bound without a reason",
        "POST",
        MINE_ITEMS,
        NEW_ITEM | {"vendor_policy": "bound"},
        422,
        check=says("vendor_bound_needs_reason"),
    ),
    send(
        "item, override without a reason",
        "POST",
        MINE_ITEMS,
        NEW_ITEM | {"long_lead_override": True},
        422,
        check=says("long_lead_override_needs_reason"),
    ),
    send(
        "item, unknown position",
        "POST",
        MINE_ITEMS,
        NEW_ITEM | {"boq_position_id": UNKNOWN},
        404,
        check=says("link_not_found", "boq_position_id"),
    ),
    send(
        "item, classified by an editor",
        "POST",
        MINE_ITEMS,
        NEW_ITEM | {"critical_override": True},
        403,
        who="ann",
        before=area("ann", None),
        check=says("manage_required"),
    ),
    send("item, a code with a space", "POST", MINE_ITEMS, NEW_ITEM | {"code": "a b"}, 422),
    send("item by a viewer", "POST", MINE_ITEMS, NEW_ITEM, 403, who="viewer"),
    send(
        "title of an item",
        "PATCH",
        mine(OPEN),
        {"title": "other", "quantity": "3"},
        200,
        MOVED,
    ),
    send("item, what it has", "PATCH", mine(OPEN), {"title": "M-3", "quantity": 1}),
    send(
        "item with a route, specification",
        "PATCH",
        mine(SLOTTED),
        {"redundancy_scheme": "N"},
        409,
        check=says("specification_frozen"),
    ),
    send(
        "item with a route, classification",
        "PATCH",
        mine(SLOTTED),
        {"critical_override": None},
        200,
    ),
    send(
        "item with a route, reason",
        "PATCH",
        mine(SLOTTED),
        {"critical_reason": "x"},
        409,
        check=says("classification_frozen"),
    ),
    send(
        "cancelled item changed",
        "PATCH",
        mine(CLOSED),
        {"title": "x"},
        409,
        check=says("item_closed"),
    ),
    send(
        "unknown item changed",
        "PATCH",
        mine(UNKNOWN),
        {"title": "x"},
        404,
        check=says("item_not_found"),
    ),
    send(
        "item, unknown order",
        "PATCH",
        mine(OPEN),
        {"purchase_order_id": UNKNOWN},
        404,
        check=says("link_not_found", "purchase_order_id"),
    ),
    send("item, a null title", "PATCH", mine(OPEN), {"title": None}, 422),
    send(
        "item cancelled",
        "POST",
        mine(OPEN, "transition"),
        {"target": "cancelled"},
        200,
        MOVED,
    ),
    send(
        "item enquired",
        "POST",
        mine(QUOTED, "transition"),
        {"target": "enquired"},
        200,
        MOVED,
    ),
    *(
        send(
            f"item enquired without a quote {headers}",
            "POST",
            mine(OPEN, "transition"),
            {"target": "enquired"},
            422,
            check=blocks("basis_quote_required"),
            headers=headers,
        )
        for headers in ({}, GERMAN)
    ),
    send(
        "critical item to a route",
        "POST",
        mine(ENQUIRED, "transition"),
        {"target": "route_set"},
        422,
        headers=GERMAN,
        check=lambda body: body["detail"]["violations"],
    ),
    send(
        "item, a step too far",
        "POST",
        mine(OPEN, "transition"),
        {"target": "route_set"},
        409,
        check=says("invalid_transition"),
    ),
    send(
        "item, a state that is read",
        "POST",
        mine(OPEN, "transition"),
        {"target": "ordered"},
        409,
        check=says("state_read_from_source"),
    ),
    send(
        "unknown item moved",
        "POST",
        mine(UNKNOWN, "transition"),
        {"target": "cancelled"},
        404,
        check=says("item_not_found"),
    ),
    send("item read from its sources", "POST", mine(DONE, "sync"), None, 200, MOVED),
    send("item its sources leave alone", "POST", mine(SLOTTED, "sync"), None, 200, logs=0),
    send("item before a route is not read", "POST", mine(OPEN, "sync"), None, 200, logs=0),
    send(
        "unknown item read",
        "POST",
        mine(UNKNOWN, "sync"),
        None,
        404,
        check=says("item_not_found"),
    ),
    send(
        "handover",
        "POST",
        mine(DONE, "handover"),
        {"confirm": True, "no_asset_reason": "kept"},
        200,
        MOVED,
    ),
    send(
        "handover without an asset",
        "POST",
        mine(DONE, "handover"),
        {"confirm": True},
        422,
        check=blocks("handover_needs_service_asset"),
        headers=GERMAN,
    ),
    send(
        "handover not confirmed",
        "POST",
        mine(DONE, "handover"),
        {"no_asset_reason": "x"},
        422,
        check=says("handover_needs_confirmation"),
    ),
    send(
        "handover too early",
        "POST",
        mine(OPEN, "handover"),
        {"confirm": True},
        409,
        check=says("handover_needs_commissioned"),
    ),
]

A_QUOTE = {
    "source": "market_sounding",
    "enquiry_date": "2026-05-02",
    "lead_weeks_min": 4,
    "lead_weeks_max": 9,
}
QUOTED_TOO, RE_BASED = {MADE + QUOTE: 1}, {MADE + QUOTE: 1, CHANGED + QUOTE: 1}
CASES += [
    send(
        "quote beside the basis",
        "POST",
        mine(QUOTED, "quotes"),
        A_QUOTE,
        201,
        QUOTED_TOO,
    ),
    send(
        "quote as the basis",
        "POST",
        mine(QUOTED, "quotes"),
        A_QUOTE | {"set_basis": True},
        201,
        {**RE_BASED, CHANGED + QUOTE: 2},
    ),
    send(
        "first quote of an item",
        "POST",
        mine(OPEN, "quotes"),
        A_QUOTE
        | {
            "source_name": " Müller ",
            "response_date": "2026-05-09",
            "note": "ä",
            "document_ref": "D",
        },
        201,
        {**QUOTED_TOO, CHANGED + QUOTE: 1},
        check=lambda body: body["is_basis"],
    ),
    send(
        "quote without an enquiry",
        "POST",
        mine(OPEN, "quotes"),
        A_QUOTE | {"enquiry_date": None},
        422,
        check=blocks("lead_time_without_enquiry_date"),
    ),
    send(
        "quote with wrong days and weeks",
        "POST",
        mine(OPEN, "quotes"),
        A_QUOTE
        | {
            "enquiry_date": "2099-01-01",
            "response_date": "2026-01-01",
            "lead_weeks_min": 10,
        },
        422,
        check=lambda body: len(body["detail"]["violations"]) == 3,
        headers=GERMAN,
    ),
    send(
        "quote, unknown source",
        "POST",
        mine(OPEN, "quotes"),
        A_QUOTE | {"source": "x"},
        422,
        check=says("unknown_lead_time_source"),
    ),
    send(
        "quote of a catalogue without an entry",
        "POST",
        mine(OPEN, "quotes"),
        A_QUOTE | {"source": "supplier_catalogue"},
        422,
        check=says("catalogue_entry_required"),
    ),
    send(
        "quote, unknown vendor",
        "POST",
        mine(OPEN, "quotes"),
        A_QUOTE | {"vendor_id": UNKNOWN},
        404,
        check=says("link_not_found", "vendor_id"),
    ),
    send(
        "quote of a cancelled item",
        "POST",
        mine(CLOSED, "quotes"),
        A_QUOTE,
        409,
        check=says("item_closed"),
    ),
    send(
        "quote of an unknown item",
        "POST",
        mine(UNKNOWN, "quotes"),
        A_QUOTE,
        404,
        check=says("item_not_found"),
    ),
    send(
        "quote without weeks",
        "POST",
        mine(OPEN, "quotes"),
        {"source": "historic_order"},
        422,
    ),
    send(
        "another basis",
        "POST",
        mine(QUOTED, "quotes/{plant_quote_other}/basis"),
        None,
        200,
        {CHANGED + QUOTE: 2},
    ),
    send(
        "the basis it has",
        "POST",
        mine(QUOTED, "quotes/{plant_quote}/basis"),
        None,
        200,
    ),
    send(
        "basis, a quote of another item",
        "POST",
        mine(OPEN, "quotes/{plant_quote}/basis"),
        None,
        404,
        check=says("quote_not_found"),
    ),
    send(
        "basis of a cancelled item",
        "POST",
        mine(CLOSED, "quotes/{plant_quote}/basis"),
        None,
        409,
        check=says("item_closed"),
    ),
]

A_SLOT = {
    "vendor_name": " Zürich AG ",
    "reservation_fee": "1500.5",
    "currency": "EUR",
    "slot_from": "2027-01-01",
}
SLOT_MADE, SLOT_MOVED = {MADE + SLOT: 1}, {CHANGED + SLOT: 1}
HELD, ASKED = mine(SLOTTED, "slot/{plant_slot_held}"), mine(QUOTED, "slot/{plant_slot}")
CASES += [
    send("slot", "POST", mine(OPEN, "slot"), A_SLOT, 201, SLOT_MADE),
    send("slot, nothing said", "POST", mine(OPEN, "slot"), {}, 201, SLOT_MADE),
    send(
        "slot beside a live one",
        "POST",
        mine(SLOTTED, "slot"),
        A_SLOT,
        409,
        check=says("slot_exists"),
    ),
    send(
        "slot of an item that is ordered",
        "POST",
        mine(DONE, "slot"),
        A_SLOT,
        409,
        check=says("item_already_ordered"),
    ),
    send(
        "slot, a fee without a currency",
        "POST",
        mine(OPEN, "slot"),
        {"reservation_fee": "5"},
        422,
        check=says("fee_needs_currency"),
    ),
    send(
        "slot, ends before it starts",
        "POST",
        mine(OPEN, "slot"),
        {"slot_from": "2027-02-01", "slot_to": "2027-01-01"},
        422,
        check=says("slot_range_invalid"),
    ),
    send(
        "slot with a commitment",
        "POST",
        mine(OPEN, "slot"),
        {"commitment_item_id": UNKNOWN},
        422,
        check=says("commitment_release_unavailable"),
    ),
    send(
        "slot, unknown vendor",
        "POST",
        mine(OPEN, "slot"),
        {"vendor_id": UNKNOWN},
        404,
        check=says("link_not_found", "vendor_id"),
    ),
    send(
        "slot, a float fee",
        "POST",
        mine(OPEN, "slot"),
        {"reservation_fee": 1.5, "currency": "EUR"},
        422,
    ),
    send(
        "held slot renamed",
        "PATCH",
        HELD,
        {"vendor_name": "x", "slot_to": None},
        200,
        SLOT_MOVED,
    ),
    send(
        "held slot loses its terms",
        "PATCH",
        HELD,
        {"convert_by_date": None},
        422,
        check=blocks("slot_terms_incomplete"),
        headers=GERMAN,
    ),
    send(
        "held slot takes a fee",
        "PATCH",
        HELD,
        {"reservation_fee": "10", "currency": "EUR"},
        422,
        check=blocks("slot_fee_needs_commitment"),
    ),
    send(
        "slot changed",
        "PATCH",
        ASKED,
        {"reservation_fee": "7", "currency": "CHF", "terms": "t"},
        200,
        SLOT_MOVED,
    ),
    send(
        "slot of another item",
        "PATCH",
        mine(OPEN, "slot/{plant_slot}"),
        {},
        404,
        check=says("slot_not_found"),
    ),
    send("slot held", "POST", ASKED + "/transition", {"target": "held"}, 200, SLOT_MOVED),
    send(
        "slot released",
        "POST",
        ASKED + "/transition",
        {"target": "released"},
        200,
        SLOT_MOVED,
    ),
    send(
        "slot converted",
        "POST",
        HELD + "/transition",
        {"target": "converted_to_order"},
        200,
        SLOT_MOVED,
    ),
    send(
        "slot expired by hand",
        "POST",
        HELD + "/transition",
        {"target": "expired"},
        409,
        check=says("state_read_from_source"),
    ),
    send(
        "slot back to requested",
        "POST",
        HELD + "/transition",
        {"target": "requested"},
        409,
        check=says("invalid_transition"),
    ),
    send(
        "slot released in an own project",
        "POST",
        ROOT + "{own}/items/{item_id_own}/slot/{slot_id_own}/transition",
        {"target": "released"},
        200,
        check=lambda body: print("SLOTBODY", body) or body.get("status") == "released",
        who="lead",
    ),
    send(
        "slot released in a shared project",
        "POST",
        of(FULL, "slot/{slot_id_shared}/transition"),
        {"target": "released"},
        200,
        SLOT_MOVED,
        check=lambda body: body["status"] == "released",
    ),
    send(
        "slot without terms held",
        "POST",
        of(FULL, "slot/{slot_id_shared}/transition"),
        {"target": "held"},
        422,
        check=blocks("slot_terms_incomplete"),
    ),
    send(
        "unknown slot moved",
        "POST",
        mine(QUOTED, f"slot/{UNKNOWN}/transition"),
        {"target": "held"},
        404,
        check=says("slot_not_found"),
    ),
]

A_PAPER = {
    "question": " Which one? ",
    "options": [
        {
            "code": "a",
            "title": "Ä",
            "cost": "10.50",
            "currency": "EUR",
            "scores": {"price": "5", "time": 2},
        },
        {"code": "b", "lead_weeks": 7, "scores": {"price": "1"}},
    ],
    "criteria": [{"code": "price", "weight": "2"}, {"code": "time"}],
    "recommendation": "a",
    "rationale": "r",
}
PAPER_MADE, PAPER_MOVED = {MADE + PAPER: 1}, {CHANGED + PAPER: 1}
DRAFT = mine(QUOTED, "decision-paper/{plant_paper}")
CASES += [
    send("paper", "POST", mine(OPEN, "decision-paper"), A_PAPER, 201, PAPER_MADE),
    send("paper, nothing said", "POST", mine(OPEN, "decision-paper"), {}, 201, PAPER_MADE),
    send(
        "paper over an approved one",
        "POST",
        mine(ENQUIRED, "decision-paper"),
        {},
        201,
        PAPER_MADE,
        check=lambda body: body["supersedes_id"],
    ),
    send(
        "paper beside a draft",
        "POST",
        mine(QUOTED, "decision-paper"),
        {},
        409,
        check=says("paper_open"),
    ),
    send(
        "paper of a cancelled item",
        "POST",
        mine(CLOSED, "decision-paper"),
        {},
        409,
        check=says("item_closed"),
    ),
    send(
        "paper, one code twice",
        "POST",
        mine(OPEN, "decision-paper"),
        {"options": [{"code": "a"}, {"code": "a"}]},
        422,
        check=says("paper_option_codes_invalid"),
    ),
    send(
        "paper, recommends nothing it has",
        "POST",
        mine(OPEN, "decision-paper"),
        {"recommendation": "z"},
        422,
        check=says("paper_recommendation_unknown"),
    ),
    send(
        "paper, a cost without a currency",
        "POST",
        mine(OPEN, "decision-paper"),
        {"options": [{"code": "a", "cost": "1"}]},
        422,
        check=says("cost_needs_currency"),
    ),
    send(
        "paper, a quote of another item",
        "POST",
        mine(OPEN, "decision-paper"),
        {"options": [{"code": "a", "quote_id": "{plant_quote}"}]},
        404,
        check=says("link_not_found", "options.quote_id"),
    ),
    send(
        "paper, unknown vendor",
        "POST",
        mine(OPEN, "decision-paper"),
        {"options": [{"code": "a", "vendor_id": UNKNOWN}]},
        404,
        check=says("link_not_found", "options.vendor_id"),
    ),
    send(
        "paper, a float score",
        "POST",
        mine(OPEN, "decision-paper"),
        {"options": [{"code": "a", "scores": {"price": 1.5}}]},
        422,
    ),
    send("paper changed", "PATCH", DRAFT, A_PAPER, 200, PAPER_MOVED),
    send("paper, a null", "PATCH", DRAFT, {"question": None}, 422),
    send(
        "unknown paper",
        "PATCH",
        mine(QUOTED, f"decision-paper/{UNKNOWN}"),
        {},
        404,
        check=says("paper_not_found"),
    ),
]

ITEM_PATH = ROOT + "{project_id}/items/{item_id}"
BODY |= {
    "POST " + ROOT + "{project_id}/items": {
        "code": "G-1",
        "title": "G",
        "component_class_code": "chiller",
    },
    "PATCH " + ITEM_PATH: {"title": "z"},
    "POST " + ITEM_PATH + "/transition": {"target": "cancelled"},
    "POST " + ITEM_PATH + "/handover": {"confirm": True, "no_asset_reason": "none"},
    "POST " + ITEM_PATH + "/quotes": A_QUOTE,
    "POST " + ITEM_PATH + "/slot": {"vendor_name": "x"},
    "PATCH " + ITEM_PATH + "/slot/{slot_id}": {"vendor_name": "y"},
    "POST " + ITEM_PATH + "/slot/{slot_id}/transition": {"target": "released"},
    "POST " + ITEM_PATH + "/decision-paper": {"question": "Which?"},
    "PATCH " + ITEM_PATH + "/decision-paper/{paper_id}": {"question": "Why?"},
}
#: The general cases need an item that has nothing yet, or one that is ready to be handed over.
RECORDS = {
    "POST " + ITEM_PATH + "/slot": ROOT + "{project_id}/items/{free_id}/slot",
    "POST " + ITEM_PATH + "/decision-paper": ROOT + "{project_id}/items/{free_id}/decision-paper",
    "POST " + ITEM_PATH + "/handover": ROOT + "{project_id}/items/{done_id}/handover",
}

# Where plant stands on the site plan.

POSITIONS = ROOT + "{mine}/site-plant-positions"
CRANE, OFFICE = POSITIONS + "/{plant_crane}", POSITIONS + "/{plant_office}"
PLACED, MOVED_ONE, LIFTED = {MADE + POSITION: 1}, {CHANGED + POSITION: 1}, {GONE + POSITION: 1}
_HOIST = {"kind": "hoist", "x": "12.5", "y": -4}


def kinds(*wanted: str) -> Any:
    return lambda body: [row["kind"] for row in body["items"]] == list(wanted)


def put(name: str, path: str, method: str, body: Any, expect: int = 200, left: Any = None, **how: Any) -> Case:
    return send(f"position {name}", method, path, body, expect, left, **how)


CASES += [
    read("positions of a project", POSITIONS, check=kinds("site_office", "tower_crane")),
    read("positions, a page", POSITIONS + "?offset=1&limit=1", check=kinds("tower_crane")),
    read("positions of one item", POSITIONS + f"?plant_item_id={QUOTED}", check=kinds("tower_crane")),
    read("positions of a stage", POSITIONS + f"?stage_id={UNKNOWN}", check=kinds()),
    read("positions, a viewer", ROOT + "{shared}/site-plant-positions", who="viewer", check=kinds("hoist")),
    read("positions, stranger", POSITIONS, who="stranger", expect=404),
    read("positions, a limit of zero", POSITIONS + "?limit=0", expect=422, by="python"),
    read("position", CRANE, check=lambda body: body["x"] == "10.500" and body["plant_item_code"] == "V-1"),
    read("position, unknown", POSITIONS + f"/{UNKNOWN}", expect=404),
    read("position, unknown, German", POSITIONS + f"/{UNKNOWN}", expect=404, headers=GERMAN),
    read("position of another project", ROOT + "{shared}/site-plant-positions/{plant_crane}", expect=404),
    put("placed", POSITIONS, "POST", _HOIST, 201, PLACED, check=lambda body: body["x"] == "12.5"),
    put(
        "placed with every field",
        POSITIONS,
        "POST",
        _HOIST
        | {
            "kind": " tower_crane ",
            "name": " K2 ",
            "reach_m": "40.5",
            "max_load_t": 8,
            "power_demand_kva": "63",
            "from_date": "2027-02-01",
            "to_date": "2027-02-01",
            "plant_item_id": ENQUIRED,
            "laydown_zone_id": "{plant_zone}",
            "note": None,
        },
        201,
        PLACED,
    ),
    put("an unknown kind", POSITIONS, "POST", _HOIST | {"kind": "spaceship"}, 422, by="rust"),
    put(
        "ends before it starts",
        POSITIONS,
        "POST",
        _HOIST | {"from_date": "2027-02-02", "to_date": "2027-02-01"},
        422,
        by="rust",
        check=says("position_range_invalid"),
    ),
    put("a cancelled item", POSITIONS, "POST", _HOIST | {"plant_item_id": CLOSED}, 409, check=says("item_closed")),
    put("an unknown item", POSITIONS, "POST", _HOIST | {"plant_item_id": UNKNOWN}, 404),
    put("a stage", POSITIONS, "POST", _HOIST | {"stage_id": UNKNOWN}, 422, by="rust", check=says("stage_unavailable")),
    put("an unknown zone", POSITIONS, "POST", _HOIST | {"laydown_zone_id": UNKNOWN}, 404),
    put("a float", POSITIONS, "POST", _HOIST | {"x": 1.5}, 422),
    put("too many decimals", POSITIONS, "POST", _HOIST | {"x": "1.2345"}, 422),
    put("without a point", POSITIONS, "POST", {"kind": "hoist"}, 422),
    put("placed by a stranger", POSITIONS, "POST", _HOIST, 404, who="stranger"),
    put("moved", CRANE, "PATCH", {"x": "11", "y": "-3.25", "name": "K1"}, 200, MOVED_ONE),
    put("cleared", CRANE, "PATCH", {"plant_item_id": None, "to_date": None, "note": "x"}, 200, MOVED_ONE),
    put("nothing changed", CRANE, "PATCH", {"x": "10.5", "kind": "tower_crane", "reach_m": "45"}, logs=0),
    put("nothing sent", OFFICE, "PATCH", {}, logs=0),
    put("moved before its start", CRANE, "PATCH", {"to_date": "2026-12-31"}, 422, by="rust"),
    put("moved, an unknown kind", OFFICE, "PATCH", {"kind": "spaceship"}, 422, by="rust"),
    put("a null point", CRANE, "PATCH", {"x": None}, 422),
    put("moved, unknown", POSITIONS + f"/{UNKNOWN}", "PATCH", {"x": "1"}, 404),
    put("moved by a stranger", CRANE, "PATCH", {"x": "1"}, 404, who="stranger"),
    put("removed", OFFICE, "DELETE", None, 204, LIFTED),
    put("removed, unknown", POSITIONS + f"/{UNKNOWN}", "DELETE", None, 404),
    put("removed by a stranger", OFFICE, "DELETE", None, 404, who="stranger"),
]
BODY |= {
    "POST " + ROOT + "{project_id}/site-plant-positions": _HOIST,
    "PATCH " + ROOT + "{project_id}/site-plant-positions/{position_id}": {"name": "neu"},
}

# A change needs plant.manage, or owning the area that hosts the plant; nobody owns one as seeded.
_KEEPERS = Reader(tuple(name for name, about in PEOPLE.items() if about["role"] in ("manager", "superuser")), by="rust")
_DELETED = (
    ITEM_PATH + "/spares/{spare_id}",
    ROOT + "{project_id}/it-services/{service_id}",
    ROOT + "{project_id}/site-plant-positions/{position_id}",
)
#: Changes without a body.
_ACTED = (ITEM_PATH + "/sync", ITEM_PATH + "/quotes/{quote_id}/basis")
READERS = (
    dict.fromkeys([key for key in BODY if key.startswith(("POST ", "PUT ", "PATCH "))], _KEEPERS)
    | {f"DELETE {path}": _KEEPERS for path in _DELETED}
    | {f"POST {path}": _KEEPERS for path in _ACTED}
)
#: A member who may not change the register is refused, so the item of this one is in a project with members.
BASE = {
    "PUT " + ITEM_PATH + "/delivery-limits": of(FULL, "delivery-limits"),
    "POST " + ITEM_PATH + "/sync": of(FULL, "sync"),
    # Read by every role that may read, most of whom are no members of "mine".
    ITEM_PATH: ROOT + "{shared}/items/" + FULL,
    ROOT + "{project_id}/submittals/{submittal_id}/lead-time": ROOT + "{shared}/submittals/" + UNKNOWN + "/lead-time",
    ROOT + "{project_id}/site-plant-positions/{position_id}": ROOT
    + "{shared}/site-plant-positions/{position_id_shared}",
}
