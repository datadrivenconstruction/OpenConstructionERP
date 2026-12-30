"""Site logistics: the delivery board, and deleting an area of the site plan."""

from datetime import UTC, date, datetime, timedelta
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
    "oe_site_logistics_media",
    "oe_site_logistics_coordination",
    "oe_site_logistics_neighbour_issue",
    "oe_site_logistics_neighbourhood",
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


async def registers(world: World, name: str) -> None:
    """Supply connections, neighbours and coordination in the states that change a flag."""
    project = world.projects[name]
    for kind, state, contracted in (
        ("power", "offered", None),
        ("water", "offered", Decimal("12.5")),
        ("data", "disconnected", None),
    ):
        await world.add(
            "oe_site_logistics_media",
            project_id=project,
            media_kind=kind,
            phase="construction",
            provider_name="Stadtwerke",
            connection_point="",
            connection_point_geometry='{"type": "Point", "coordinates": [8.5, 49.25]}' if contracted else None,
            capacity_unit="kW",
            available_capacity=Decimal("0") if contracted else None,
            contracted_capacity=contracted,
            application_ref="",
            applied_on=date(2026, 3, 1) if contracted else None,
            state=state,
        )
    states = ("received", "received", "acknowledged", "action_taken", "closed")
    for day, state in enumerate(states, start=1):
        await world.add(
            "oe_site_logistics_neighbour_issue",
            project_id=project,
            kind="noise",
            reported_on=date(2026, 3, day),
            reporter="",
            description="",
            response="  " if day % 2 else "Antwort",
            response_due=date(2026, 3, 9) if day == 1 else None,
            # Already announced, so that the sweep of Python writes nothing during the write cases.
            overdue_notified_on=date(2026, 3, 10) if day == 1 else None,
            state=state,
        )
        await world.add(
            "oe_site_logistics_coordination",
            project_id=project,
            entry_date=date(2026, 4, day),
            body="police",
            topic="Zufahrt",
            outcome="",
        )
    if name == "shared":
        await world.add(
            "oe_site_logistics_neighbourhood",
            project_id=project,
            zone_type="mixed",
            noise_limit_source="",
            day_dba=Decimal("60"),
            quiet_hours='[{"to": "07:00", "from": "20:00"}]',
            parking_note="",
            municipality_contact="",
        )


async def bill(world: World) -> None:
    """A second bill with a section, a position below another and numbers written in other ways."""
    project = world.projects["shared"]
    boq = await world.add(
        "oe_boq_boq", project_id=project, name="LV 2", description="", status="draft", is_locked=False, metadata="{}"
    )
    rows: dict[str, str] = {}
    for n, (key, unit, quantity, rate, above) in enumerate(
        (
            ("head", "section", "", "", None),
            ("top", "m2", "1", "1", None),
            ("part", "m2", "007.50", "0.10", "top"),
            ("short", "m2", "0.000", "-3", None),
            ("blank", "m", " ", "12.3456", None),
        )
    ):
        rows[key] = await world.add(
            "oe_boq_position",
            boq_id=boq,
            parent_id=rows.get(above or ""),
            ordinal=f"09.{n}",
            description=f"Wand {key} Ärger",
            unit=unit,
            quantity=quantity,
            unit_rate=rate,
            total="0",
            classification="{}",
            source="manual",
            cad_element_ids="[]",
            validation_status="pending",
            metadata="{}",
            sort_order=n,
            version=1,
        )
    world.objects["bill_two"] = boq
    delivery = await world.add(
        "oe_site_logistics_delivery",
        project_id=project,
        gate_id=world.objects["gate_shared"],
        supplier_name="Nachlieferung",
        materials_desc="Stein",
        window_start=datetime(2026, 1, 5, 8, tzinfo=UTC),
        window_end=datetime(2026, 1, 5, 9, tzinfo=UTC),
        status="completed",
        metadata="{}",
    )
    for line, (position, quantity) in enumerate((("part", "9.250"), ("blank", "1"), (None, "4"))):
        await world.add(
            "oe_site_logistics_delivery_line",
            delivery_id=delivery,
            boq_position_id=rows.get(position or ""),
            position_ordinal="09",
            description="Stein",
            quantity=quantity,
            unit="m2",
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
            await registers(world, name)
    await bill(world)


def delete(name: str, area: str, expect: int, who: str = "manager", **how: Any) -> Case:
    return Case(name, AREA + area, who=who, expect=expect, method="DELETE", **how)


ROOT = "/api/v1/site-logistics/"
LISTS = [ROOT + tail for tail in ("gates/", "gates", "laydown-zones/", "laydown-zones", "can/", "stats/", "stats")]
ONE = {"gates": "gate", "laydown-zones": "zone"}
PLAN = ROOT + "projects/{shared}/"
REGISTERS = ("areas", "media", "neighbourhood", "neighbour-issues", "coordination")


def reads() -> list[Case]:
    cases = []
    for path in LISTS:
        cases += [
            Case(path, path + "?project_id={shared}"),
            Case(f"nothing planned, {path}", path + "?project_id={own}", who="lead"),
            Case(f"no project, {path}", path, expect=422, by="python"),
        ]
    for tail in REGISTERS:
        cases.append(Case(tail, PLAN + tail))
        cases.append(Case(f"{tail}, viewer", PLAN + tail, who="viewer", expect=0))
    for query in ("?state=received", "?state=", "?state=nothing"):
        cases.append(Case(f"neighbour issues {query}", PLAN + "neighbour-issues" + query))
    cases.append(Case("no neighbourhood yet", ROOT + "projects/{company}/neighbourhood", who="clerk", expect=0))
    for kind, record in ONE.items():
        path = ROOT + kind + "/"
        cases += [
            Case(f"one of {kind}", path + f"{{{record}_shared}}"),
            Case(f"one of {kind}, viewer", path + f"{{{record}_shared}}", who="viewer", expect=0),
            Case(f"one of {kind}, foreign", path + f"{{{record}_foreign}}", who="stranger", expect=404),
            Case(f"one of {kind}, no sign-in", path + f"{{{record}_shared}}", who=None, expect=401),
            Case(f"one of {kind}, unknown", path + "{nowhere}", expect=404, by="python"),
        ]
    for slash in ("/", ""):
        coverage = ROOT + "bill-coverage" + slash + "?project_id="
        cases += [
            Case(f"bill coverage{slash}", coverage + "{shared}", check=lambda body: body["detached_line_count"] >= 1),
            Case(f"bill coverage, nothing planned{slash}", coverage + "{own}", who="lead"),
            Case(f"bill coverage, foreign{slash}", coverage + "{foreign}", who="stranger", expect=404),
            Case(f"bill coverage, no permission{slash}", coverage + "{shared}", who="nobody", expect=403),
        ]
    coverage = ROOT + "bill-coverage/?project_id={shared}"
    cases += [
        Case("bill coverage of one bill", coverage + "&boq_id={bill_two}", check=lambda body: body["total"] == 3),
        Case("bill coverage, searched", coverage + "&search=%20WAND%20part%20", check=lambda body: body["total"] == 1),
        Case("bill coverage, an empty search", coverage + "&search="),
        Case("bill coverage, capped", coverage + "&limit=1", check=lambda body: body["truncated"]),
        Case("bill coverage, a bill of nobody", coverage + "&boq_id=" + "0" * 8 + "-0000-0000-0000-" + "0" * 12),
        *(
            Case(f"bill coverage with {query}", f"{coverage}&{query}", expect=422, by="python")
            for query in ("limit=0", "limit=201", "boq_id=x", "search=" + "a" * 121)
        ),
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
