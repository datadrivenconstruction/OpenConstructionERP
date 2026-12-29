"""Site logistics: the delivery board, and deleting an area of the site plan."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, World

TABLES = [
    "oe_site_logistics_delivery_line",
    "oe_site_logistics_delivery",
    "oe_site_logistics_gate",
    "oe_site_logistics_area_allocation",
    "oe_site_logistics_laydown_zone",
    "oe_site_logistics_area",
    "oe_site_logistics_stage",
    "oe_boq_position",
    "oe_boq_boq",
]
AREA = "/api/v1/site-logistics/projects/{shared}/areas/"
OWN = "{area_id_shared}"


async def board(world: World, name: str) -> None:
    """Gates with and without limits, and deliveries in every state."""
    project = world.projects[name]
    gates = []
    for i, gate in enumerate(("Tor B", "Tor A Ü", "Tor C")):
        limits = {} if i else {"max_axle_load_t": Decimal("11.5"), "max_height_m": Decimal("0"), "max_gross_t": 40}
        gates.append(
            await world.add(
                "oe_site_logistics_gate",
                project_id=project,
                name=gate,
                open_time="07:00",
                close_time="18:00",
                capacity_per_slot=i,
                notes=None if i else "links",
                access_kind="vehicle" if i else None,
                created_by=world.people["ann"] if i else None,
                metadata='{"b": 1, "a": 2}',
                **limits,
            )
        )
    world.objects[f"gate_{name}"] = gates[0]
    bill = await world.add(
        "oe_boq_boq", project_id=project, name="LV", description="", status="draft", is_locked=False, metadata="{}"
    )
    positions = [
        await world.add(
            "oe_boq_position",
            boq_id=bill,
            ordinal=f"01.{n}",
            description="Beton",
            unit="m3",
            quantity="10",
            unit_rate="1",
            total="10",
            classification="{}",
            source="manual",
            cad_element_ids="[]",
            validation_status="pending",
            metadata="{}",
            sort_order=n,
            version=1,
        )
        for n in range(2)
    ]
    now = datetime.now(UTC)
    for i, status in enumerate(("requested", "approved", "approved", "rejected", "delivered", "requested")):
        delivery = await world.add(
            "oe_site_logistics_delivery",
            project_id=project,
            gate_id=gates[i % 3],
            supplier_name=f"Lieferant {i}",
            materials_desc="Stahl",
            window_start=now + timedelta(days=i - 1 if i != 1 else -3),
            window_end=now + timedelta(days=i, hours=1),
            status=status,
            metadata="{}",
        )
        if i in (1, 2, 4):
            for line, position in enumerate((positions[0], positions[1] if i == 4 else None)):
                await world.add(
                    "oe_site_logistics_delivery_line",
                    delivery_id=delivery,
                    boq_position_id=position,
                    position_ordinal="01",
                    description="Beton",
                    quantity=Decimal("2.5"),
                    unit="m3",
                    sort_order=line,
                )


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
                row = await world.add(
                    "oe_site_logistics_laydown_zone", project_id=project, name=zone, site_area_id=area, metadata="{}"
                )
                world.objects.setdefault(f"zone_{name}", row)
        if name != "own":
            await board(world, name)


def delete(name: str, area: str, expect: int, who: str = "manager", **how: Any) -> Case:
    return Case(name, AREA + area, who=who, expect=expect, method="DELETE", **how)


ROOT = "/api/v1/site-logistics/"
LISTS = [ROOT + tail for tail in ("gates/", "gates", "laydown-zones/", "laydown-zones", "can/", "stats/", "stats")]
ONE = {"gates": "gate", "laydown-zones": "zone"}


def reads() -> list[Case]:
    cases = []
    for path in LISTS:
        cases += [
            Case(path, path + "?project_id={shared}"),
            Case(f"nothing planned, {path}", path + "?project_id={own}", who="lead"),
            Case(f"no project, {path}", path, expect=422, by="python"),
        ]
    for kind, record in ONE.items():
        path = ROOT + kind + "/"
        cases += [
            Case(f"one of {kind}", path + f"{{{record}_shared}}"),
            Case(f"one of {kind}, viewer", path + f"{{{record}_shared}}", who="viewer", expect=0),
            Case(f"one of {kind}, foreign", path + f"{{{record}_foreign}}", who="stranger", expect=404),
            Case(f"one of {kind}, no sign-in", path + f"{{{record}_shared}}", who=None, expect=401),
            Case(f"one of {kind}, unknown", path + "{nowhere}", expect=404, by="python"),
        ]
    return cases


EMPTY = [delete("no area yet", OWN, 404, leaves={})]
CASES = [
    *reads(),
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
