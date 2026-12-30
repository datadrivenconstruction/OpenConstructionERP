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

    async def item(row_id: str, code: str, project: str) -> None:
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
        )

    await item(FULL, "P-1", "shared")
    await item(BARE, "P-2", "shared")
    await item(FOREIGN, "P-3", "foreign")
    world.objects |= {"item_id_shared": FULL, "item_id_foreign": FOREIGN}
    for at, project in ((1, "own"), (2, "company"), (4, "archived")):
        world.objects[f"item_id_{project}"] = ID.format(at)
        await item(ID.format(at), f"P-{at + 3}", project)

    async def add(table: str, at: int, item_id: str = FULL, project: str = "shared", **values: Any) -> None:
        row = {
            "project_id": world.projects[project],
            "created_at": START + timedelta(minutes=at, microseconds=at % 3 * 1200),
            **values,
        }
        if table != SERVICE:
            row["plant_item_id"] = item_id
        await world.add(table, **row)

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
        await add(SPARE, at, item_id, project, category=f"filter {at}")
        await add(SERVICE, at, item_id, project, kind=f"bms {at}", access_roles="[]")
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


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {MODEL} WHERE project_id = $1", world.projects["mine"])


CASES += [
    Case("settings", SETTINGS, check=may("not_equipment_owner", "manage_required")),
    Case("settings, viewer", SETTINGS, who="viewer", check=may("edit_permission_required", "manage_required")),
    Case("settings, manager", SETTINGS, who="manager", check=may(None, None)),
    Case("settings, nothing pinned", ROOT + "{foreign}/settings", who="admin", check=may(None, None, False)),
    Case("settings, stranger", SETTINGS, who="stranger", expect=404),
    Case("settings, a role without the permission", SETTINGS, who="nobody", expect=403),
    Case("settings with a governance model", ROOT + "{mine}/settings", before=governed, by="python"),
    Case("settings with a governance model, administrator", ROOT + "{mine}/settings", who="admin"),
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
