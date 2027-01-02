"""Plant register: quotes, slots, limits, spares of an item, the information-technology services and settings."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import catalogues
from kit import Case, World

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
            item_class="equipment",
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

    for at, item_id, project in ((1, FULL, "shared"), (2, FULL, "shared"), (3, FOREIGN, "foreign")):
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
            world.objects |= {f"spare_id_{project}": spare, f"service_id_{project}": service}
    options = (
        '[{"code": "a", "title": "Ä", "scores": {"price": "5", "time": 2}}, '
        '{"code": "b", "scores": {"price": "1"}}, {"title": "no code"}]'
    )
    criteria = '[{"code": "price", "weight": "2"}, {"code": "time"}, {"title": "unnamed"}]'
    for at, item_id, project in ((1, FULL, "shared"), (2, FULL, "shared"), (3, FOREIGN, "foreign")):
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
    for project, item_id in (("own", ID.format(1)), ("company", ID.format(2)), ("archived", ID.format(4))):
        world.objects[f"spare_id_{project}"] = await add(SPARE, 4, item_id, project, category="seal")
        world.objects[f"service_id_{project}"] = await add(
            SERVICE, 4, item_id, project, kind="telecom", access_roles="[]"
        )
    for name, item_id, values in (
        ("strategic", ROUTED, {"category": "strategic_spares"}),
        ("tools", ROUTED, {"category": "special_tools", "status": "specified"}),
        ("closed_item", CLOSED, {"category": "special_tools"}),
        ("required", OPEN, {"category": "special_tools", "quantity": Decimal("2.5"), "supply_package_id": UNKNOWN}),
        ("delivered", OPEN, {"category": "special_tools", "status": "delivered"}),
        ("waived", OPEN, {"category": "special_tools", "status": "waived"}),
    ):
        world.objects[f"plant_spare_{name}"] = await add(SPARE, 5, item_id, "mine", **values)
    for name, values in (
        ("cde", {"kind": "cde_access"}),
        ("cde_linked", {"kind": "cde_access", "status": "provisioned", "cde_container_id": UNKNOWN}),
        ("network", {"kind": "site_network", "needed_from": date(2027, 2, 1), "needed_until": date(2027, 3, 1)}),
        ("running", {"kind": "site_network", "status": "provisioned"}),
        ("retired", {"kind": "cctv", "status": "retired"}),
    ):
        world.objects[f"plant_service_{name}"] = await add(
            SERVICE, 5, OPEN, "mine", **({"access_roles": '["Bauleitung"]'} | values)
        )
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
    await add(SPARE, 9, category="seal", quantity=Decimal("12.5"), unit="Stück", supply_package_id=UNKNOWN)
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


def count(wanted: int):  # noqa: ANN201
    return lambda body: body["total"] == wanted and body["limit"] == wanted and len(body["items"]) == wanted


def item_cases(what: str, rows: int) -> list[Case]:
    path = of(FULL, what)
    return [
        Case(f"{what}, all of an item", path, check=count(rows)),
        Case(f"{what}, German", path, headers={"Accept-Language": "de"}),
        Case(f"{what}, a query that means nothing", path + "?limit=x&offset=-1", check=count(rows)),
        Case(f"{what}, an item without any", of(BARE, what), check=count(0)),
        Case(f"{what}, an unknown item", of(UNKNOWN, what), expect=404, by="python"),
        Case(f"{what}, an item of another project", of(FOREIGN, what), expect=404, by="python"),
        Case(f"{what}, an item that is none", of("nothing", what), expect=400, by="python"),
        Case(f"{what}, a foreign project", of(FOREIGN, what, "{foreign}"), who="stranger", expect=404),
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
    Case("services, a foreign project", ROOT + "{foreign}/it-services", who="stranger", expect=404),
    Case("services, a role without the permission", SERVICES, who="nobody", expect=403),
]
PINNED = ROOT + "{}/catalogue"
SETTINGS, MODEL = ROOT + "{shared}/settings", "oe_governance_model"
AREA = "oe_governance_area"


def may(edit: str | None, manage: str | None, pinned: bool = True) -> Any:
    def check(body: dict[str, Any]) -> bool:
        can = body["can"]
        return (can["edit"]["reason"], can["manage"]["reason"], body["pinned"]) == (edit, manage, pinned)

    return check


async def governed(world: World) -> None:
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
    Case("settings, viewer", SETTINGS, who="viewer", check=may("edit_permission_required", "manage_required")),
    Case("settings, manager", SETTINGS, who="manager", check=may(None, None)),
    Case("settings, nothing pinned", ROOT + "{foreign}/settings", who="admin", check=may(None, None, False)),
    Case("settings, stranger", SETTINGS, who="stranger", expect=404),
    Case("settings, a role without the permission", SETTINGS, who="nobody", expect=403),
    Case(
        "settings with a governance model",
        ROOT + "{mine}/settings",
        before=governed,
        check=may("not_equipment_owner", "manage_required"),
    ),
    Case("settings with a governance model, administrator", ROOT + "{mine}/settings", who="admin"),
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


def send(name: str, method: str, path: str, body: Any, expect: int = 200, left: Any = None, **how: Any) -> Case:
    """A change by an administrator, who is no member of the project "mine"."""
    how = {"who": "admin", "leaves": left or {}} | how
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
PUT, MADE, CHANGED, GONE = of(OPEN, "delivery-limits", "{mine}"), "INSERT ", "UPDATE ", "DELETE "
CASES += [
    Case(
        "the matrix",
        ROOT + "{shared}/delivery-limits",
        check=lambda body: (
            body["steps"] == list(STEPS) and len(body["rows"]) == 2 and len(body["rows"][0]["cells"]) == 3
        ),
    ),
    Case("the matrix, nothing pinned", ROOT + "{foreign}/delivery-limits", who="admin"),
    Case("the matrix, a role without the permission", ROOT + "{shared}/delivery-limits", who="nobody", expect=403),
    Case("the matrix, stranger", ROOT + "{shared}/delivery-limits", who="stranger", expect=404),
    send("limits in the order sent", "PUT", PUT, limits(("test", "owner"), ("supply", "user")), 200, {MADE + LIMIT: 2}),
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
    send("limits, unknown step", "PUT", PUT, limits(("x", "")), 422, check=says("unknown_step")),
    send(
        "limits, one step twice",
        "PUT",
        PUT,
        limits(("test", "user"), ("test", "")),
        409,
        check=says("two_parties_on_one_step"),
    ),
    send("limits, no party", "PUT", PUT, limits(("test", " ")), 422, check=says("limit_needs_party")),
    send("limits, unknown party", "PUT", PUT, limits(("test", "x")), 422, check=says("unknown_party")),
    send("limits with a package", "PUT", PUT, {"limits": [{"step": "test", "contract_package_id": UNKNOWN}]}, 422),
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
    send("limits by a viewer", "PUT", of(FULL, "delivery-limits"), WHOLE, 403, who="viewer"),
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
    send("spare, no category", "POST", NEW, {"unit": "pcs"}, 422, check=says("unknown_spare_category")),
    send("spare, unknown category", "POST", NEW, {"category": "x"}, 422, check=says("unknown_spare_category")),
    *(
        send(f"spare refused {body}", "POST", NEW, {"category": "special_tools"} | body, 422)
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
    send("spare, nothing", "PATCH", spare_of(OPEN, "required"), {}, check=lambda body: body["quantity"] == "2.500"),
    send("spare, a null", "PATCH", spare_of(OPEN, "required"), {"unit": None}, 422),
    send(
        "spare, unknown category now",
        "PATCH",
        spare_of(OPEN, "required"),
        {"category": ""},
        422,
        check=says("unknown_spare_category"),
    ),
    send("spare that is waived", "PATCH", spare_of(OPEN, "waived"), {"unit": "m"}, 409, check=says("spare_closed")),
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
        for name, target in (("required", "delivered"), ("waived", "waived"), ("delivered", "specified"))
    ),
    send(
        "spare waived for no reason",
        "POST",
        spare_of(OPEN, "required", "/transition"),
        {"target": "waived", "reason": " "},
        422,
        check=says("waiver_needs_reason"),
    ),
    send("spare to nothing known", "POST", spare_of(OPEN, "required", "/transition"), {"target": "x"}, 422),
    send("spare removed", "DELETE", spare_of(OPEN, "required"), None, 204, {GONE + SPARE: 1}),
    send("spare removed twice", "DELETE", spare_of(OPEN, "required"), None, 204, {GONE + SPARE: 1}, again=404),
    send(
        "spare removed, delivered", "DELETE", spare_of(OPEN, "delivered"), None, 409, check=says("spare_not_deletable")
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
        "spare removed, cancelled item", "DELETE", spare_of(CLOSED, "closed_item"), None, 409, check=says("item_closed")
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
    send("service, no kind", "POST", MY_SERVICES, {}, 422, check=says("unknown_it_service_kind")),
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
    send("service, a day that is none", "POST", MY_SERVICES, {"kind": "cctv", "needed_from": "soon"}, 422),
    send("service by an editor", "POST", SERVICES, {"kind": "cctv"}, 403, who="ann", check=says("not_equipment_owner")),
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
        {"kind": "site_network", "needed_from": "2027-02-01", "access_roles": ["Bauleitung"]},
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
    send("service, unknown", "PATCH", f"{MY_SERVICES}/{UNKNOWN}", {}, 404, check=says("it_service_not_found")),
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
        for name, target in (("network", "retired"), ("retired", "planned"), ("network", "x"))
    ),
    send("service to an empty state", "POST", service_of("network", "/transition"), {"target": " "}, 422),
    send("service removed", "DELETE", service_of("retired"), None, 204, {GONE + SERVICE: 1}, again=404),
    send(
        "service removed, unknown", "DELETE", f"{MY_SERVICES}/{UNKNOWN}", None, 404, check=says("it_service_not_found")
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
        "spare by the owner of the area", "POST", NEW, {"category": "special_tools"}, 201, {MADE + SPARE: 1}, who="ann"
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
