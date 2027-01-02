"""Site logistics: the delivery board, deleting an area of the plan, and the writes of gates and zones."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import catalogues
from kit import (
    Case,
    World,
    as_sent,
)

TABLES = [
    "oe_site_logistics_concept",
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
    "oe_site_logistics_media_demand",
    "oe_site_logistics_transport",
    "oe_site_logistics_transport_permit",
    "oe_site_logistics_customs_case",
    "oe_site_logistics_permit_transport",
    "oe_site_logistics_customs_line",
    "oe_site_logistics_customs_document",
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
    world.objects[f"gate_{name}"] = world.objects[f"gate_id_{name}"] = gates[0]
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


async def records(world: World) -> None:
    """One record of each kind to delete, and those whose state keeps them."""
    project = world.projects["shared"]
    stage = await world.fill("oe_site_logistics_stage", project_id=project, code="s9", state="planned")
    world.objects["stage"] = stage
    world.objects["stage_active"] = await world.fill(
        "oe_site_logistics_stage", project_id=project, code="s10", state="active"
    )
    media = await world.fill("oe_site_logistics_media", project_id=project, media_kind="gas", state="offered")
    for key, of in (("demand", media), ("demand_loose", None)):
        world.objects[key] = await world.fill(
            "oe_site_logistics_media_demand",
            project_id=project,
            stage_id=stage,
            media_connection_id=of,
            media_kind="gas",
        )
    for state in ("planned", "in_transit", "arrived", "closed"):
        world.objects[f"transport_{state}"] = await world.fill(
            "oe_site_logistics_transport", project_id=project, transport_kind="truck", state=state
        )
    for state in ("draft", "granted"):
        world.objects[f"permit_{state}"] = await world.fill(
            "oe_site_logistics_transport_permit",
            project_id=project,
            transport_id=world.objects["transport_planned"],
            permit_kind="oversize_permit",
            state=state,
        )
    for state in ("open", "documents_complete", "declared"):
        world.objects[f"customs_{state}"] = await world.fill(
            "oe_site_logistics_customs_case",
            project_id=project,
            incoterm="DAP",
            state=state,
            direction="import",
            incoterm_version="2020",
        )
    world.objects["booking"] = await world.fill(
        "oe_site_logistics_delivery",
        project_id=project,
        transport_id=world.objects["transport_planned"],
        supplier_name="Booked",
        window_start=datetime(2026, 2, 1, 8, tzinfo=UTC),
        window_end=datetime(2026, 2, 1, 9, tzinfo=UTC),
        status="requested",
    )
    world.objects["complaint"] = await world.fill(
        "oe_site_logistics_neighbour_issue",
        project_id=project,
        kind="noise",
        reported_on=date(2026, 2, 2),
        overdue_notified_on=date(2026, 2, 3),
        state="closed",
    )
    world.objects["entry"] = await world.fill(
        "oe_site_logistics_coordination", project_id=project, entry_date=date(2026, 2, 2), body="police"
    )


CHECKLIST = {"direction": "import", "incoterm_version": "2020"}


async def seed(world: World) -> None:
    for name in ("shared", "own", "foreign", "company", "archived"):
        project = world.projects[name]
        stage = await world.add(
            "oe_site_logistics_stage", project_id=project, code="S1", title="Rohbau", ordinal=1, state="planned"
        )
        world.objects[f"stage_{name}"] = stage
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
                world.objects.setdefault(f"zone_id_{name}", row)
        if name != "own":
            await board(world, name)
            await registers(world, name)
    await bill(world)
    await records(world)
    await record_of_each(world)
    await plan_writes(world)
    await edited(world)


async def plan_writes(world: World) -> None:
    """Complaints that can still move in the shared project, and rows the link fields can name in "mine"."""
    project = world.projects["shared"]
    for name, state, response in (
        ("issue_new", "received", ""),
        ("issue_seen", "acknowledged", "Antwort"),
        ("issue_silent", "acknowledged", "  "),
        ("issue_acted", "action_taken", "Antwort"),
    ):
        world.objects[name] = await world.fill(
            "oe_site_logistics_neighbour_issue",
            project_id=project,
            kind="noise",
            reported_on=date(2026, 2, 4),
            response=response,
            overdue_notified_on=date(2026, 2, 5),
            state=state,
        )
    world.objects["issue_id_shared"] = world.objects["issue_new"]
    project = world.projects["mine"]
    schedule = await world.fill("oe_schedule_schedule", project_id=project)
    master = await world.fill("oe_schedule_advanced_master_schedule", project_id=project)
    takt = await world.fill("oe_schedule_advanced_takt_schedule", master_schedule_id=master, name="Takt Rohbau")
    for order, word in enumerate(("Aushub 100%", "Decke_EG"), start=1):
        await world.fill(
            "oe_schedule_activity",
            schedule_id=schedule,
            name=word,
            wbs_code=f"0{order}",
            start_date="2026-03-01",
            end_date="2026-03-05",
            sort_order=order,
        )
        await world.fill("oe_schedule_advanced_takt_location", takt_schedule_id=takt, name=word, sequence_order=order)
        await world.fill("oe_procurement_po", project_id=project, po_number=word, status="draft")
        await world.fill("oe_documents_document", project_id=project, name=word, mime_type="application/pdf")


async def record_of_each(world: World) -> None:
    """The records the standard cases delete, one of each kind in every project."""
    objects = world.objects
    objects["kind_shared"] = "document"
    for param, name in (
        ("stage", "stage"),
        ("demand", "demand"),
        ("transport", "transport_planned"),
        ("permit", "permit_draft"),
        ("case", "customs_open"),
        ("issue", "complaint"),
        ("entry", "entry"),
    ):
        objects[f"{param}_id_shared"] = objects[name]
    for name in ("own", "foreign", "company", "archived"):
        of = {"project_id": world.projects[name]}
        if name == "own":
            objects["gate_id_own"] = await world.fill(
                "oe_site_logistics_gate", name="Tor", open_time="07:00", close_time="18:00", **of
            )
        stage = await world.fill("oe_site_logistics_stage", code="S9", state="planned", **of)
        media = await world.fill("oe_site_logistics_media", media_kind="gas", state="offered", **of)
        booked = await world.fill("oe_site_logistics_transport", transport_kind="truck", state="planned", **of)
        for param, table, values in (
            ("stage", "stage", {"code": "S8", "state": "planned"}),
            ("demand", "media_demand", {"stage_id": stage, "media_connection_id": media, "media_kind": "gas"}),
            ("transport", "transport", {"transport_kind": "truck", "state": "planned"}),
            (
                "permit",
                "transport_permit",
                {"transport_id": booked, "permit_kind": "oversize_permit", "state": "draft"},
            ),
            ("case", "customs_case", {"incoterm": "DAP", "state": "open", **CHECKLIST}),
            ("issue", "neighbour_issue", {"kind": "noise", "reported_on": date(2026, 2, 2), "state": "received"}),
            ("entry", "coordination", {"entry_date": date(2026, 2, 2), "body": "police"}),
        ):
            objects[f"{param}_id_{name}"] = await world.fill(f"oe_site_logistics_{table}", **of, **values)


async def edited(world: World) -> None:
    """The records the plan writes change, one of each kind for the standard cases."""
    objects = world.objects
    for name in ("shared", "own", "foreign", "company", "archived"):
        of = {"project_id": world.projects[name]}
        if name == "shared":
            stage, case = objects["stage"], objects["customs_open"]
        else:
            stage, case = objects[f"stage_id_{name}"], objects[f"case_id_{name}"]
        # An area without a polygon, which Rust can change.
        bare = await world.fill("oe_site_logistics_area", code="B1", area_kind="storage", frame="local", **of)
        objects[f"area_bare_{name}"] = bare
        if name != "shared":
            objects[f"area_id_{name}"] = bare
        objects[f"media_id_{name}"] = await world.fill(
            "oe_site_logistics_media", media_kind="district_heat", state="requested", **of
        )
        objects[f"document_id_{name}"] = await world.fill(
            "oe_site_logistics_customs_document", customs_case_id=case, kind="cmr", state="missing", **of
        )
        objects[f"line_id_{name}"] = await world.fill(
            "oe_site_logistics_customs_line", customs_case_id=case, hs_code="730890", **of
        )
        objects[f"delivery_id_{name}"] = await world.fill(
            "oe_site_logistics_delivery",
            supplier_name="Gefragt",
            window_start=datetime(2026, 2, 3, 8, tzinfo=UTC),
            window_end=datetime(2026, 2, 3, 9, tzinfo=UTC),
            status="requested",
            direction="inbound",
            **of,
        )


def delete(name: str, area: str, expect: int, who: str = "manager", **how: Any) -> Case:
    return Case(name, AREA + area, who=who, expect=expect, method="DELETE", **how)


ROOT = "/api/v1/site-logistics/"
GATES, ZONES = ROOT + "gates/", ROOT + "laydown-zones/"
GATE, ZONE = GATES + "{gate_id}", ZONES + "{zone_id}"
PLAN_DELETES = {
    "demands/{demand_id}": "demand",
    "transports/{transport_id}": "transport_planned",
    "permits/{permit_id}": "permit_draft",
    "customs/{case_id}": "customs_open",
    "neighbour-issues/{issue_id}": "complaint",
    "coordination/{entry_id}": "entry",
    "stages/{stage_id}": "stage",
}
PLAN_PATH = "/api/v1/site-logistics/projects/{project_id}/"
SHARED_PATH = "/api/v1/site-logistics/projects/{shared}/"
#: method, path, record of the shared project that the path names, body.
PLAN_EDITS = [
    ("POST", "stages", "", {"code": "z1"}),
    ("PATCH", "stages/{stage_id}", "stage", {"title": "Neu"}),
    ("POST", "stages/{stage_id}/transition", "stage", {"target": "active"}),
    ("POST", "areas", "", {"code": "z1", "area_kind": "storage"}),
    ("PATCH", "areas/{area_id}", "area_bare_shared", {"name": "Neu"}),
    ("PUT", "areas/{area_id}/allocations", "area_bare_shared", {"items": [{"stage_id": "{stage_id}"}]}),
    ("POST", "media", "", {"media_kind": "water"}),
    ("PATCH", "media/{media_id}", "media_id_shared", {"provider_name": "Netz"}),
    ("POST", "media/{media_id}/transition", "media_id_shared", {"target": "offered"}),
    ("DELETE", "media/{media_id}", "media_id_shared", None),
    ("POST", "media/{media_id}/demands", "media_id_shared", {"stage_id": "{stage_id}"}),
    ("PATCH", "demands/{demand_id}", "demand", {"consumer": "Kran"}),
    ("POST", "customs/{case_id}/documents", "customs_open", {"kind": "packing_list"}),
    ("PATCH", "customs-documents/{document_id}", "document_id_shared", {"document_ref": "D-1"}),
    ("POST", "permits", "", {"permit_kind": "oversize_permit"}),
    ("PATCH", "permits/{permit_id}", "permit_draft", {"reference": "R-1"}),
    ("POST", "permits/{permit_id}/transition", "permit_draft", {"target": "applied"}),
    ("POST", "customs", "", {"incoterm": "DAP"}),
    ("PATCH", "customs/{case_id}", "customs_open", {"title": "Stahl"}),
    ("POST", "customs/{case_id}/transition", "customs_open", {"target": "documents_complete"}),
    ("POST", "customs/{case_id}/lines", "customs_open", {"hs_code": "7308.90"}),
    ("PATCH", "customs-lines/{line_id}", "line_id_shared", {"description": "Stahl"}),
    ("DELETE", "customs-lines/{line_id}", "line_id_shared", None),
    ("POST", "coordination", "", {"topic": "Zufahrt"}),
    ("PATCH", "coordination/{entry_id}", "entry", {"topic": "Zufahrt"}),
    ("PATCH", "neighbour-issues/{issue_id}", "issue_new", {"response": "Morgen"}),
    ("POST", "neighbour-issues/{issue_id}/transition", "issue_new", {"target": "acknowledged"}),
]


def shared_path(tail: str, key: str) -> str:
    """The path of the shared project, the record in braces replaced by the key of the seeded one."""
    return SHARED_PATH + "/".join(f"{{{key}}}" if part.startswith("{") else part for part in tail.split("/"))


ONE_DELIVERY = "/api/v1/site-logistics/deliveries/{delivery_id}"
DECISIONS = {f"POST {ONE_DELIVERY}/{step}/": step for step in ("approve", "reject")}
RECORDS = {
    "PATCH " + ONE_DELIVERY: True,
    **dict.fromkeys(DECISIONS, True),
    "PATCH " + GATE: True,
    "DELETE " + GATE: True,
    "DELETE " + ZONE: True,
    "PATCH " + ZONE: True,
    **{f"DELETE {PLAN_PATH}{tail}": True for tail in PLAN_DELETES},
    **{f"{method} {PLAN_PATH}{tail}": True for method, tail, key, _ in PLAN_EDITS if key},
    # The other area of the shared project has a polygon, which Python measures.
    f"PATCH {PLAN_PATH}areas/{{area_id}}": f"{PLAN_PATH}areas/{{area_bare}}",
}
BASE = {
    "PATCH " + ONE_DELIVERY: ROOT + "deliveries/{delivery_id_shared}",
    **{route: ROOT + f"deliveries/{{delivery_id_shared}}/{step}/" for route, step in DECISIONS.items()},
    "PATCH " + GATE: GATES + "{gate_shared}",
    "DELETE " + GATE: GATES + "{gate_shared}",
    "DELETE " + ZONE: ZONES + "{zone_shared}",
    "PATCH " + ZONE: ZONES + "{zone_shared}",
    **{
        f"DELETE {PLAN_PATH}{tail}": "/api/v1/site-logistics/projects/{shared}/" + tail.split("/")[0] + f"/{{{key}}}"
        for tail, key in PLAN_DELETES.items()
    },
    **{f"{method} {PLAN_PATH}{tail}": shared_path(tail, key) for method, tail, key, _ in PLAN_EDITS if key},
}
BODY = {
    f"POST {ROOT}deliveries/": {
        "project_id": "{project_id}",
        "supplier_name": "Stahlbau",
        "window_start": "2026-03-02T10:00:00Z",
        "window_end": "2026-03-02T11:00:00Z",
    },
    "PATCH " + ONE_DELIVERY: {"notes": "Kran bereit"},
    **{route: {"reason": "geprüft"} for route in DECISIONS},
    "POST " + GATES: {"project_id": "{project_id}", "name": "North", "max_gross_t": "40"},
    "PATCH " + GATE: {"name": "Renamed"},
    "POST " + ZONES: {"project_id": "{project_id}", "name": "Yard"},
    "PATCH " + ZONE: {"name": "Renamed"},
    **{f"{method} {PLAN_PATH}{tail}": body for method, tail, _, body in PLAN_EDITS if body is not None},
}
LISTS = [ROOT + tail for tail in ("gates/", "gates", "laydown-zones/", "laydown-zones", "can/", "stats/", "stats")]
ONE = {"gates": "gate", "laydown-zones": "zone"}
PLAN = ROOT + "projects/{shared}/"
REGISTERS = ("areas", "media", "neighbourhood", "neighbour-issues", "coordination")


PLAN_LISTS = (
    "stages",
    "permits",
    "concept",
    "customs",
    "customs/{customs_open}",
    "customs/{customs_open}/lines",
    "customs/{customs_open}/documents",
    "media/{media_id_shared}/demands",
)


def reads() -> list[Case]:
    cases = []
    for path in LISTS:
        cases += [
            Case(path, path + "?project_id={shared}"),
            Case(f"nothing planned, {path}", path + "?project_id={mine}"),
            Case(f"no project, {path}", path, expect=422, by="python"),
        ]
    for tail in REGISTERS:
        cases.append(Case(tail, PLAN + tail))
        cases.append(Case(f"{tail}, viewer", PLAN + tail, who="viewer", expect=0))
    for query in ("?state=received", "?state=", "?state=nothing"):
        cases.append(Case(f"neighbour issues {query}", PLAN + "neighbour-issues" + query))
    for tail in PLAN_LISTS:
        cases.append(Case(tail, PLAN + tail))
        cases.append(Case(f"{tail}, viewer", PLAN + tail, who="viewer", expect=0))
    for tail in ("stages", "permits", "customs", "concept"):
        cases.append(Case(f"nothing planned, {tail}", ROOT + "projects/{mine}/" + tail))
    for tail in (
        "media/{nowhere}/demands",
        "customs/{nowhere}",
        "customs/{nowhere}/lines",
        "customs/{nowhere}/documents",
    ):
        cases.append(Case(f"unknown, {tail}", PLAN + tail, expect=404))
    for state in ("documents_complete", "declared"):
        for tail in ("", "/lines", "/documents"):
            cases.append(Case(f"a {state} case{tail}", PLAN + f"customs/{{customs_{state}}}{tail}"))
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
            Case(f"bill coverage, nothing planned{slash}", coverage + "{mine}"),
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


GATE_TABLE, ZONE_TABLE = "oe_site_logistics_gate", "oe_site_logistics_laydown_zone"
ONE_GATE, ONE_ZONE = GATES + "{gate_shared}", ZONES + "{zone_shared}"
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


def change(name: str, body: Any, expect: int = 200, path: str = ONE_GATE, **how: Any) -> Case:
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
    change("the same name", {"name": "Tor B"}),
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
    change("a gate of others", {}, 404, ONE_GATE, who="stranger"),
    change("by a viewer", {}, 403, who="viewer"),
    change("changed twice", {"notes": "x"}, again=200, leaves={f"UPDATE {GATE_TABLE}": 2}),
    change("changed four times at once", {"notes": "x"}, together=4),
    remove(
        "a gate with bookings", ONE_GATE, leaves={f"DELETE {GATE_TABLE}": 1, "UPDATE oe_site_logistics_delivery": 3}
    ),
    remove("an unknown gate", GATES + "{nowhere}", 404, leaves={}),
    remove("a gate of others", ONE_GATE, 404, who="stranger", leaves={}),
    remove("a gate by a viewer", ONE_GATE, 403, who="viewer", leaves={}),
    remove("a gate deleted twice", GATES + "{gate_shared}", again=404),
    remove("a gate deleted at once", GATES + "{gate_shared}", 0, together=4, statuses=(204, 404)),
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


CONCEPT = TABLES[0]
CATALOGUE = "/api/v1/site-logistics/projects/{}/catalogue"


async def concept(world: World) -> None:
    await world.add(
        CONCEPT,
        project_id=world.projects["mine"],
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
        strategy="[]",
        rules_text="",
    )


def pinned_to(id: str) -> Any:
    return lambda body: body["pin"]["id"] == body["id"] == id and body["resolved_thresholds"]


CASES += [
    Case("catalogue without a concept", CATALOGUE.format("{shared}")),
    Case("catalogue, German", CATALOGUE.format("{shared}"), headers={"Accept-Language": "de"}),
    Case("catalogue, stranger", CATALOGUE.format("{shared}"), who="stranger", expect=404),
    Case("catalogue, a role without the permission", CATALOGUE.format("{shared}"), who="nobody", expect=403),
    Case("catalogue of a concept", CATALOGUE.format("{mine}"), before=concept, check=pinned_to("neutral")),
    Case("catalogue of a concept, UK", CATALOGUE.format("{mine}"), before=catalogues.pin(CONCEPT, code="uk")),
    Case("catalogue of a concept again", CATALOGUE.format("{mine}"), before=catalogues.pin(CONCEPT)),
    *catalogues.pinned(CONCEPT, CATALOGUE, 200),
    *catalogues.by_country(CATALOGUE),
]


def drop(tail: str, key: str, expect: int = 204, table: str = "", **how: Any) -> Case:
    """One record of the plan of the shared project."""
    project = how.pop("project", "{shared}")
    path = f"{ROOT}projects/{project}/{tail}/{key}"
    if table:
        how.setdefault("leaves", {f"DELETE oe_site_logistics_{table}": 1, "INSERT oe_activity_log": 1})
        if key == "{customs_open}":
            # The open case has a document and a line of its own.
            parts = ("customs_document", "customs_line")
            how["leaves"] |= {f"DELETE oe_site_logistics_{part}": 1 for part in parts}
    else:
        how.setdefault("leaves", {})
    return Case(f"delete {tail}: {how.pop('name', key)}", path, method="DELETE", expect=expect, **how)


for tail, key, table in (
    ("demands", "{demand}", "media_demand"),
    ("permits", "{permit_draft}", "transport_permit"),
    ("customs", "{customs_open}", "customs_case"),
    ("neighbour-issues", "{complaint}", "neighbour_issue"),
    ("coordination", "{entry}", "coordination"),
):
    CASES += [
        drop(tail, key, table=table),
        drop(tail, "{nowhere}", 404),
        drop(tail, "{nowhere}", 404, name="unknown, German", headers=GERMAN),
        drop(tail, key, 404, name="through another project", project="{own}", who="lead"),
        drop(tail, key, 404, name="a foreign project", who="stranger"),
        drop(tail, key, 403, name="by a viewer", who="viewer"),
        drop(tail, key, table=table, name="twice", again=404),
    ]
CASES += [
    drop(
        "transports",
        "{transport_planned}",
        leaves={
            "DELETE oe_site_logistics_transport": 1,
            "UPDATE oe_site_logistics_transport_permit": 2,
            "UPDATE oe_site_logistics_delivery": 1,
            "INSERT oe_activity_log": 1,
        },
    ),
    *(drop("transports", f"{{transport_{state}}}", 409) for state in ("in_transit", "arrived", "closed")),
    drop("transports", "{transport_in_transit}", 409, name="under way, German", headers=GERMAN),
    drop("transports", "{nowhere}", 404),
    drop("transports", "{transport_planned}", 404, name="through another project", project="{own}", who="lead"),
    drop("transports", "{transport_planned}", 403, name="by a viewer", who="viewer"),
    drop("permits", "{permit_granted}", 409),
    drop("customs", "{customs_documents_complete}", table="customs_case"),
    drop("customs", "{customs_declared}", 409),
    drop("demands", "{demand_loose}", table="media_demand", name="without a connection", by="python"),
]

ZONE_BODY = {"name": " Hof ", "capacity_desc": "40 t", "usage_note": None, "metadata": {"z": 1}}


def rezone(name: str, body: Any, expect: int = 200, path: str = ONE_ZONE, **how: Any) -> Case:
    how.setdefault("leaves", {f"UPDATE {ZONE_TABLE}": 1} if expect == 200 else {})
    return Case(f"change zone: {name}", path, method="PATCH", expect=expect, body=body, **how)


CASES += [
    rezone("every field", ZONE_BODY, check=lambda body: body["name"] == "Hof" and body["can"]["edit"]),
    rezone("the same name", {"name": "one"}),
    rezone("nothing", {}, leaves={}),
    rezone("another area", {"site_area_id": "{area_id_shared}"}),
    rezone("no area", {"site_area_id": None}),
    rezone("an area of another project", {"site_area_id": "{area_id_own}"}, 404),
    rezone("an unknown area", {"site_area_id": "{nowhere}"}, 404, headers=GERMAN),
    rezone("a name that is null", {"name": None}, 0, by="python"),
    rezone("an empty name", {"name": " "}, 422, by="python"),
    rezone("an unknown zone", {}, 404, ZONES + "{nowhere}"),
    rezone("a zone of others", {"name": "x"}, 404, who="stranger"),
    rezone("by a viewer", {"name": "x"}, 403, who="viewer"),
    rezone("changed twice", {"name": "x"}, again=200, leaves={f"UPDATE {ZONE_TABLE}": 2}),
    rezone("changed four times at once", {"name": "x"}, together=4),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "zone: every field", "metadata"),
]


async def only_stage(world: World) -> None:
    world.objects["stage_only"] = await world.fill(
        "oe_site_logistics_stage", project_id=world.projects["mine"], code="s1", state="planned"
    )


STAGE_GONE = {
    "DELETE oe_site_logistics_stage": 1,
    "DELETE oe_site_logistics_media_demand": 2,
    "INSERT oe_activity_log": 1,
}
CASES += [
    drop("stages", "{stage}", leaves=STAGE_GONE),
    drop("stages", "{stage}", leaves=STAGE_GONE, name="twice", again=404),
    drop("stages", "{stage_active}", 409),
    drop("stages", "{stage_active}", 409, name="in force, German", headers=GERMAN),
    drop("stages", "{stage_only}", 409, name="the last one", project="{mine}", who="admin", before=only_stage),
    drop("stages", "{nowhere}", 404),
    drop("stages", "{stage}", 404, name="through another project", project="{own}", who="lead"),
    drop("stages", "{stage}", 403, name="by a viewer", who="viewer"),
    drop("stages", "{stage}", 404, name="a foreign project", who="stranger"),
]


ISSUE = PLAN_PATH + "neighbour-issues/{issue_id}"
ENTRIES = PLAN + "coordination"
LOGGED = {"INSERT oe_site_logistics_coordination": 1, "INSERT oe_activity_log": 1}
EDITED = {"UPDATE oe_site_logistics_coordination": 1, "INSERT oe_activity_log": 1}
ANSWERED = {"UPDATE oe_site_logistics_neighbour_issue": 1, "INSERT oe_activity_log": 1}
NOTED = {"INSERT oe_activity_log": 1}
BOOKING = ROOT + "deliveries/{booking}"


async def started(world: World) -> None:
    """The first write of the shared plan has happened, and there are two letters to link."""
    for of in ("shared", "foreign"):
        world.objects[f"letter_{of}"] = await world.fill(
            "oe_correspondence_correspondence",
            project_id=world.projects[of],
            reference_number=f"SL-{uuid.uuid4().hex[:12]}",
        )
    # A case before this one may have left the concept behind, and a project has one.
    have = f"SELECT 1 FROM {CONCEPT} WHERE project_id = $1"
    if await world.db.fetchval(have, world.projects["shared"]):
        return
    await world.add(
        CONCEPT,
        project_id=world.projects["shared"],
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
        strategy="[]",
        rules_text="",
    )


async def unstarted(world: World) -> None:
    """Nothing has been written to the shared plan."""
    await world.db.execute(f"DELETE FROM {CONCEPT} WHERE project_id = $1", world.projects["shared"])


def log(name: str, body: Any, expect: int = 201, path: str = ENTRIES, **how: Any) -> Case:
    how.setdefault("leaves", LOGGED if expect == 201 else {})
    how.setdefault("before", started)
    return Case(f"coordination: {name}", path, method="POST", body=body, expect=expect, **how)


def edit(name: str, body: Any, expect: int = 200, key: str = "{entry}", **how: Any) -> Case:
    how.setdefault("leaves", EDITED if expect == 200 else {})
    how.setdefault("before", started if "{letter" in str(body) else None)
    return Case(f"coordination edit: {name}", f"{ENTRIES}/{key}", method="PATCH", body=body, expect=expect, **how)


def answer(name: str, body: Any, expect: int = 200, key: str = "{issue_new}", **how: Any) -> Case:
    how.setdefault("leaves", ANSWERED if expect == 200 else {})
    path = f"{PLAN}neighbour-issues/{key}"
    return Case(f"complaint: {name}", path, method="PATCH", body=body, expect=expect, **how)


def move(name: str, key: str, target: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", ANSWERED if expect == 200 else {})
    path = f"{PLAN}neighbour-issues/{key}/transition"
    return Case(f"complaint move: {name}", path, method="POST", body={"target": target}, expect=expect, **how)


ENTRY = {
    "entry_date": "2026-05-04",
    "body": "utility",
    "topic": "  Strom  ",
    "outcome": "Zugesagt",
    "next_action_due": "2026-05-11",
    "correspondence_id": "{letter_shared}",
}
EVERY_ANSWER = {
    "kind": "dust",
    "reported_on": "2026-03-07",
    "reporter": " Anwohner ",
    "location": {"z": 1, "a": 2},
    "description": "Staub",
    "response": "Gewässert",
    "response_due": None,
    "transport_id": "{transport_planned}",
}
CASES += [
    log("every field", ENTRY),
    log("the date alone", {"entry_date": "2026-05-04"}),
    log("empty fields", {"entry_date": "2026-05-04", "topic": "", "next_action_due": None, "correspondence_id": None}),
    log("no date is today on the site", {"body": "police"}),
    log("a body outside the list", {"entry_date": "2026-05-04", "body": "bank"}, 422, by="python"),
    log("an unknown field", {"entry_date": "2026-05-04", "colour": "red"}, 422, by="python"),
    log("a date that is none", {"entry_date": "2026-02-30"}, 422, by="python"),
    log("the letter of another project", {**ENTRY, "correspondence_id": "{letter_foreign}"}, 404),
    log("unknown letter, German", {**ENTRY, "correspondence_id": "{nowhere}"}, 404, headers=GERMAN),
    log(
        "the first write of a plan",
        {"body": "police"},
        before=unstarted,
        leaves={**LOGGED, "INSERT oe_site_logistics_concept": 1},
    ),
    log("by a viewer", ENTRY, 403, who="viewer"),
    log("a foreign project", ENTRY, 404, who="stranger"),
    log(
        "together", ENTRY, together=3, leaves={"INSERT oe_site_logistics_coordination": 3, "INSERT oe_activity_log": 3}
    ),
    edit("every field", ENTRY),
    edit("the same again", {"body": "police"}, leaves=NOTED),
    edit("nothing sent", {}, leaves=NOTED),
    edit("clear the due day", {"next_action_due": None}, leaves=NOTED),
    edit("a null topic", {"topic": None}, 422, by="python"),
    edit("the letter of another project", {"correspondence_id": "{letter_foreign}"}, 404),
    edit("unknown", {"topic": "x"}, 404, "{nowhere}"),
    edit("unknown, German", {"topic": "x"}, 404, "{nowhere}", headers=GERMAN),
    edit("by a viewer", {"topic": "x"}, 403, who="viewer"),
    edit("a foreign project", {"topic": "x"}, 404, who="stranger"),
    edit("twice", {"topic": "Neu"}, again=200, leaves={**EDITED, "INSERT oe_activity_log": 2}),
    answer("every field", EVERY_ANSWER),
    answer("nothing sent", {}, leaves=NOTED),
    answer("a response", {"response": "Morgen"}),
    answer("an owner who is the caller", {"owner_user_id": "{manager}"}, who="manager"),
    answer("an owner who is another", {"owner_user_id": "{nowhere}"}, 422, by="python"),
    answer("an unknown kind", {"kind": "smell_of_roses"}, 422, by="python"),
    answer("a null kind", {"kind": None}, 422, by="python"),
    answer("an unknown transport", {"transport_id": "{nowhere}"}, 404),
    answer("an unknown delivery, German", {"delivery_id": "{nowhere}"}, 404, headers=GERMAN),
    answer("closed", {"response": "x"}, 409, "{complaint}"),
    answer("closed, German", {"response": "x"}, 409, "{complaint}", headers=GERMAN),
    answer("unknown", {"response": "x"}, 404, "{nowhere}"),
    answer("by a viewer", {"response": "x"}, 403, who="viewer"),
    answer("a foreign project", {"response": "x"}, 404, who="stranger"),
    move("acknowledged", "{issue_new}", "acknowledged"),
    move("action taken", "{issue_seen}", "action_taken"),
    move("closed", "{issue_acted}", "closed"),
    move("without a response", "{issue_silent}", "closed", 422),
    move("without a response, German", "{issue_silent}", "action_taken", 422, headers=GERMAN),
    move("a step that is none", "{issue_new}", "closed", 409, by="python"),
    move("a state that is none", "{issue_new}", "lost", 409, by="python"),
    move("unknown", "{nowhere}", "acknowledged", 404),
    move("by a viewer", "{issue_new}", "acknowledged", 403, who="viewer"),
    move("a foreign project", "{issue_new}", "acknowledged", 404, who="stranger"),
]
for kind in ("activity", "takt_schedule", "takt_location", "purchase_order", "document"):
    path = ROOT + "projects/{mine}/link-options/" + kind
    CASES += [
        Case(f"link options: {kind}", path),
        Case(f"link options: {kind}, searched", path + "?search=%20aus%20"),
        Case(f"link options: {kind}, a wildcard is text", path + "?search=_"),
        Case(f"link options: {kind}, one", path + "?limit=1"),
    ]
CASES += [
    Case("link options: unknown kind", ROOT + "projects/{mine}/link-options/colour", expect=422, by="python"),
    Case(
        "link options: a limit too high",
        ROOT + "projects/{mine}/link-options/document?limit=501",
        expect=422,
        by="python",
    ),
    Case("link options: stranger", ROOT + "projects/{mine}/link-options/document", who="stranger", expect=404),
    Case(
        "link options: without the permission", ROOT + "projects/{mine}/link-options/document", who="nobody", expect=403
    ),
    Case("delete delivery", BOOKING, method="DELETE", expect=204, leaves={"DELETE oe_site_logistics_delivery": 1}),
    Case("delete delivery: unknown", ROOT + "deliveries/{nowhere}", method="DELETE", expect=404, leaves={}),
    Case("delete delivery: by a viewer", BOOKING, method="DELETE", who="viewer", expect=403, leaves={}),
    Case("delete delivery: a foreign project", BOOKING, method="DELETE", who="stranger", expect=404, leaves={}),
    Case(
        "delete delivery: twice",
        BOOKING,
        method="DELETE",
        expect=204,
        again=404,
        leaves={"DELETE oe_site_logistics_delivery": 1},
    ),
]


def plan(name: str, method: str, tail: str, body: Any = None, expect: int = 200, **how: Any) -> Case:
    """A write of the plan in the shared project, which has its concept."""
    how.setdefault("before", started)
    if expect >= 300:
        how.setdefault("leaves", {})
    return Case(f"plan: {name}", SHARED_PATH + tail, method=method, body=body, expect=expect, **how)


def refused(name: str, method: str, tail: str, body: Any, expect: int) -> Case:
    """A refusal whose answer only Python writes."""
    return plan(name, method, tail, body, expect, by="python")


STAGE_BODY = {
    "code": "z_2",
    "title": " Ausbau ",
    "ordinal": 3,
    "from_date": "2026-05-04",
    "to_date": None,
    "plan_metres_per_pixel": None,
}
MEDIUM_BODY = {
    "media_kind": "power",
    "phase": "both",
    "provider_name": " Netz ",
    "connection_point": "Nord",
    "available_capacity": "40",
    "contracted_capacity": 12.5,
    "applied_on": "2026-02-01",
    "document_ref": None,
}
DEMAND_BODY = {"stage_id": "{stage}", "consumer": "Kran", "peak_demand": "90.5", "simultaneity_factor": "0.75"}
STAGES, AREAS, MEDIA = "stages", "areas", "media"
ONE_STAGE = "stages/{stage}"
ONE_BARE = "areas/{area_bare_shared}"
ONE_MEDIUM = "media/{media_id_shared}"
SHARES = ONE_BARE + "/allocations"
NEEDS = ONE_MEDIUM + "/demands"
NEED = "demands/{demand}"
PAPERS = "customs/{customs_open}/documents"
PAPER = "customs-documents/{document_id_shared}"

CASES += [
    plan("stage, every field", "POST", STAGES, STAGE_BODY, 201),
    plan("stage, the code alone, first write", "POST", STAGES, {"code": "z3"}, 201, before=unstarted),
    plan("stage, a code in use", "POST", STAGES, {"code": "s10"}, 409),
    plan("stage, a code in use, German", "POST", STAGES, {"code": "s10"}, 409, headers=GERMAN),
    refused("stage, no code", "POST", STAGES, {"title": "x"}, 422),
    plan("stage, an unknown activity", "POST", STAGES, {"code": "z4", "from_activity_id": "{nowhere}"}, 404),
    plan("stage, a scale without a drawing", "POST", STAGES, {"code": "z5", "plan_metres_per_pixel": "0.5"}, 422),
    plan("stage edit, every field", "PATCH", ONE_STAGE, {**STAGE_BODY, "plan_origin_px": None}, by="python"),
    plan("stage edit, fields", "PATCH", ONE_STAGE, STAGE_BODY),
    plan("stage edit, the same", "PATCH", ONE_STAGE, {"code": "s9"}),
    plan("stage edit, a code in use", "PATCH", ONE_STAGE, {"code": "s10"}, 409),
    plan("stage edit, unknown", "PATCH", "stages/{nowhere}", {"title": "x"}, 404),
    plan("stage, active", "POST", ONE_STAGE + "/transition", {"target": "active"}),
    plan("stage, closed", "POST", "stages/{stage_active}/transition", {"target": "closed"}),
    refused("stage, a step that is none", "POST", ONE_STAGE + "/transition", {"target": "closed"}, 409),
    plan(
        "area, every field",
        "POST",
        AREAS,
        {
            "code": " B2 ",
            "name": "Hof",
            "area_kind": "laydown",
            "frame": "wgs84",
            "area_m2_declared": "120.5",
            "owner_party": "GU",
        },
        201,
    ),
    plan("area, a code in use", "POST", AREAS, {"code": "A1", "area_kind": "storage"}, 409),
    refused("area, an unknown kind", "POST", AREAS, {"code": "B3", "area_kind": "moat"}, 422),
    refused(
        "area, too many decimals",
        "POST",
        AREAS,
        {"code": "B3", "area_kind": "laydown", "area_m2_declared": "1.005"},
        422,
    ),
    plan("area edit", "PATCH", ONE_BARE, {"name": " Lager ", "area_m2_declared": 80, "frame": "local"}),
    plan("area edit, nothing", "PATCH", ONE_BARE, {}),
    plan("area edit, unknown, German", "PATCH", "areas/{nowhere}", {"name": "x"}, 404, headers=GERMAN),
    refused("area edit, smaller than allocated", "PATCH", "areas/{area_id_shared}", {"area_m2_declared": 1}, 422),
    plan(
        "shares, two stages",
        "PUT",
        SHARES,
        {
            "items": [
                {"stage_id": "{stage}", "allocated_m2": "12.5", "use_note": " Kran "},
                {"stage_id": "{stage_active}", "area_kind": "laydown", "allocated_m2": None},
            ]
        },
    ),
    plan("shares, none", "PUT", SHARES, {}),
    plan("shares, one stage twice", "PUT", SHARES, {"items": [{"stage_id": "{stage}"}, {"stage_id": "{stage}"}]}, 422),
    plan("shares, unknown stage", "PUT", SHARES, {"items": [{"stage_id": "{nowhere}"}]}, 404),
    plan("connection, every field", "POST", MEDIA, MEDIUM_BODY, 201),
    plan("connection, the kind alone", "POST", MEDIA, {"media_kind": "sewage"}, 201),
    plan("connection, unknown vendor", "POST", MEDIA, {"media_kind": "gas", "provider_vendor_id": "{nowhere}"}, 404),
    refused("connection, unknown kind", "POST", MEDIA, {"media_kind": "steam"}, 422),
    plan("connection edit", "PATCH", ONE_MEDIUM, {k: v for k, v in MEDIUM_BODY.items() if k != "media_kind"}),
    plan("connection edit, nothing", "PATCH", ONE_MEDIUM, {}),
    plan("connection edit, unknown", "PATCH", "media/{nowhere}", {"provider_name": "x"}, 404),
    plan("connection, offered", "POST", ONE_MEDIUM + "/transition", {"target": "offered"}),
    refused("connection, a step that is none", "POST", ONE_MEDIUM + "/transition", {"target": "connected"}, 409),
    plan("connection gone", "DELETE", ONE_MEDIUM, expect=204),
    plan("connection gone, unknown", "DELETE", "media/{nowhere}", expect=404),
    plan("demand, every field", "POST", NEEDS, DEMAND_BODY, 201),
    plan("demand, the stage alone", "POST", NEEDS, {"stage_id": "{stage}"}, 201),
    plan("demand, unknown stage", "POST", NEEDS, {"stage_id": "{nowhere}"}, 404),
    plan("demand, unknown connection", "POST", "media/{nowhere}/demands", DEMAND_BODY, 404),
    plan("demand edit, short of supply", "PATCH", NEED, {"peak_demand": "500", "simultaneity_factor": "1"}),
    plan("demand edit, another connection", "PATCH", NEED, {"media_connection_id": "{media_id_shared}"}),
    plan("demand edit, unknown", "PATCH", "demands/{nowhere}", {"consumer": "x"}, 404),
    plan("paper added", "POST", PAPERS, {"kind": "packing_list"}, 201),
    plan("paper added twice", "POST", PAPERS, {"kind": "cmr"}, 409),
    plan("paper, unknown case", "POST", "customs/{nowhere}/documents", {"kind": "cmr"}, 404),
    plan("paper, declared case", "POST", "customs/{customs_declared}/documents", {"kind": "cmr"}, 409),
    plan("paper received", "PATCH", PAPER, {"state": "received", "document_ref": " D-7 "}),
    plan("paper, received without a file", "PATCH", PAPER, {"state": "received"}, 422),
    plan("paper, a step that is none", "PATCH", PAPER, {"state": "verified", "document_ref": "D"}, 409),
    plan("paper, unknown", "PATCH", "customs-documents/{nowhere}", {"document_ref": "D"}, 404),
]

ONE_PERMIT = "permits/{permit_draft}"
PERMIT_BODY = {
    "permit_kind": "oversize_permit",
    "transport_id": "{transport_planned}",
    "covers_transport_ids": ["{transport_planned}", "{transport_planned}"],
    "authority": " Amt ",
    "valid_from": "2026-03-01",
    "valid_to": "2026-04-01",
    "allowed_windows": [{"from": "22:00", "to": "05:00", "weekdays": [5, 0, 5]}, {"to": "12:00", "from": "09:00"}],
}
ONE_CASE, LINES = "customs/{customs_open}", "customs/{customs_open}/lines"
ONE_LINE = "customs-lines/{line_id_shared}"
CASE_BODY = {
    "incoterm": "exw",
    "direction": "import",
    "transport_mode": "sea",
    "country_of_origin": "cn",
    "customs_value": "1200.5",
    "currency": "usd",
    "title": " Stahl ",
}
LINE_BODY = {
    "hs_code": "73.08 90",
    "quantity": "12.5",
    "net_mass_kg": 40,
    "value": "99",
    "preferential_origin": True,
    "origin_country": "cn",
}

CASES += [
    plan("permit, every field", "POST", "permits", PERMIT_BODY, 201),
    plan(
        "permit, the kind alone, first write", "POST", "permits", {"permit_kind": "oversize_permit"}, 201, before=None
    ),
    plan(
        "permit, ends before it starts",
        "POST",
        "permits",
        {"permit_kind": "oversize_permit", "valid_from": "2026-04-01", "valid_to": "2026-03-01"},
        422,
    ),
    plan(
        "permit, a day that is none",
        "POST",
        "permits",
        {"permit_kind": "oversize_permit", "allowed_windows": [{"from": "08:00", "to": "09:00", "weekdays": [7]}]},
        422,
    ),
    plan(
        "permit, unknown transport",
        "POST",
        "permits",
        {"permit_kind": "oversize_permit", "transport_id": "{nowhere}"},
        404,
    ),
    refused("permit, unknown kind", "POST", "permits", {"permit_kind": "moat"}, 422),
    plan("permit edit, every field", "PATCH", ONE_PERMIT, PERMIT_BODY),
    plan("permit edit, nothing", "PATCH", ONE_PERMIT, {}),
    plan("permit edit, unknown", "PATCH", "permits/{nowhere}", {"reference": "x"}, 404),
    plan("granted permit, the reference", "PATCH", "permits/{permit_granted}", {"reference": "G-1"}),
    refused("granted permit, the validity", "PATCH", "permits/{permit_granted}", {"valid_to": "2030-01-01"}, 409),
    plan("permit applied for", "POST", ONE_PERMIT + "/transition", {"target": "applied"}),
    plan("permit, a step that is none", "POST", ONE_PERMIT + "/transition", {"target": "granted"}, 409),
    plan("case, every field", "POST", "customs", CASE_BODY, 201),
    plan("case, the incoterm alone, first write", "POST", "customs", {"incoterm": "DDP"}, 201, before=unstarted),
    plan("case, no incoterm", "POST", "customs", {"title": "x"}, 422),
    plan("case, a value without currency", "POST", "customs", {"incoterm": "DAP", "customs_value": "1"}, 422,
         who="admin"),
    plan("case, unknown order", "POST", "customs", {"incoterm": "DAP", "po_id": "{nowhere}"}, 404),
    refused(
        "case, too many decimals",
        "POST",
        "customs",
        {"incoterm": "DAP", "customs_value": "1.005", "currency": "EUR"},
        422,
    ),
    plan("case, an editor sends a value", "POST", "customs", CASE_BODY, 201, who="ann"),
    plan("case edit, every field", "PATCH", ONE_CASE, CASE_BODY),
    plan("case edit, nothing", "PATCH", ONE_CASE, {}),
    plan("case edit, complete and no longer so", "PATCH", "customs/{customs_documents_complete}", CASE_BODY),
    plan("case edit, declared, a title", "PATCH", "customs/{customs_declared}", {"title": "Neu"}),
    refused("case edit, declared, the incoterm", "PATCH", "customs/{customs_declared}", {"incoterm": "EXW"}, 409),
    plan("case edit, unknown", "PATCH", "customs/{nowhere}", {"title": "x"}, 404),
    plan("case complete", "POST", ONE_CASE + "/transition", {"target": "documents_complete"}),
    plan(
        "case complete, no lines",
        "POST",
        "customs/{customs_documents_complete}/transition",
        {"target": "declared"},
        422,
    ),
    plan("case held", "POST", "customs/{customs_declared}/transition", {"target": "held"}),
    plan("case cleared", "POST", "customs/{customs_declared}/transition", {"target": "cleared"}),
    plan("case, a step that is none", "POST", ONE_CASE + "/transition", {"target": "closed"}, 409),
    plan("line, every field", "POST", LINES, LINE_BODY, 201),
    plan("line, the code alone", "POST", LINES, {"hs_code": "730890"}, 201),
    plan("line, declared case", "POST", "customs/{customs_declared}/lines", {"hs_code": "730890"}, 409),
    plan("line, unknown case", "POST", "customs/{nowhere}/lines", {"hs_code": "730890"}, 404),
    refused("line, a short code", "POST", LINES, {"hs_code": "73"}, 422),
    plan("line edit, every field", "PATCH", ONE_LINE, LINE_BODY),
    plan("line edit, nothing", "PATCH", ONE_LINE, {}),
    plan("line edit, unknown", "PATCH", "customs-lines/{nowhere}", {"unit": "t"}, 404),
    plan("line gone", "DELETE", ONE_LINE, expect=204),
    plan("line gone, unknown", "DELETE", "customs-lines/{nowhere}", expect=404),
]


DELIVERIES = ROOT + "deliveries/"
BOOKED, BOOKED_LINES = "oe_site_logistics_delivery", "oe_site_logistics_delivery_line"


def told(times: int = 1, **rows: int) -> dict[str, int]:
    """The rows a booking leaves: those of the delivery itself and of its events."""
    names = {"new": f"INSERT {BOOKED}", "changed": f"UPDATE {BOOKED}", "lines": f"INSERT {BOOKED_LINES}"}
    events = {"INSERT oe_integrations_delivery": times, "UPDATE oe_integrations_delivery": times} if times else {}
    return {names[key]: count for key, count in rows.items()} | events


def at(hour: str, until: str, day: str = "2026-03-02") -> dict[str, str]:
    return {"window_start": f"{day}T{hour}:00Z", "window_end": f"{day}T{until}:00Z"}


async def slots(world: World) -> None:
    """A site in Berlin whose gate is open from 6 to 20, with deliveries in every state around noon."""
    project = world.projects["shared"]
    await unstarted(world)
    await world.add(
        CONCEPT,
        project_id=project,
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
        strategy='[{"flow_code": "F1", "label": "Stahl"}]',
        rules_text="",
        site_timezone="Europe/Berlin",
        delivery_open="05:00",
        delivery_close="18:00",
        max_deliveries_per_hour=2,
    )
    gate = await world.add(
        "oe_site_logistics_gate",
        project_id=project,
        name="Tor D",
        open_time="06:00",
        close_time="20:00",
        capacity_per_slot=1,
        max_gross_t=40,
        metadata="{}",
    )
    world.objects["gate_slots"] = gate
    for name, status, hour, more in (
        ("asked", "requested", 10, {"metadata": '{"z": 1, "last_decision": 0, "a": 2}'}),
        ("holds", "approved", 12, {}),
        ("clashes", "requested", 12, {}),
        ("heavy", "requested", 14, {"gross_weight_t": Decimal("40.01")}),
        ("early", "requested", 3, {}),
        ("night", "requested", 22, {}),
        ("there", "arrived", 8, {}),
        ("over", "rejected", 15, {}),
    ):
        world.objects[name] = await world.fill(
            BOOKED,
            project_id=project,
            gate_id=gate,
            supplier_name=f"Firma {name}",
            window_start=datetime(2026, 3, 2, hour, 30, tzinfo=UTC),
            window_end=datetime(2026, 3, 2, hour + 1, 30, tzinfo=UTC),
            status=status,
            direction="inbound",
            **more,
        )
    for of in ("shared", "foreign"):
        world.objects[f"position_{of}"] = await world.db.fetchval(
            "SELECT p.id FROM oe_boq_position p JOIN oe_boq_boq b ON b.id = p.boq_id "
            "WHERE b.project_id = $1 AND p.ordinal = '01.0'",
            world.projects[of],
        )
    await world.add(
        BOOKED_LINES, delivery_id=world.objects["asked"], description="Alt", quantity=1, unit="t", sort_order=0
    )


async def no_zone(world: World) -> None:
    await slots(world)
    await world.db.execute(
        f"UPDATE {CONCEPT} SET site_timezone = NULL, max_deliveries_per_hour = NULL WHERE project_id = $1",
        world.projects["shared"],
    )


async def no_zone_but_a_limit(world: World) -> None:
    await slots(world)
    await world.db.execute(f"UPDATE {CONCEPT} SET site_timezone = NULL WHERE project_id = $1", world.projects["shared"])


async def busy(world: World) -> None:
    """Two more approved deliveries in the hour of the one that is asked for, at no gate."""
    await slots(world)
    for minute in (0, 59):
        await world.fill(
            BOOKED,
            project_id=world.projects["shared"],
            window_start=datetime(2026, 3, 2, 10, minute, tzinfo=UTC),
            window_end=datetime(2026, 3, 2, 11, minute, tzinfo=UTC),
            status="approved",
            direction="inbound",
        )


def booking(name: str, expect: int = 201, **how: Any) -> Case:
    """A new booking. What is no part of a case goes into the body."""
    names = ("by", "who", "check", "leaves", "again", "headers", "before", "project")
    case = {key: how.pop(key) for key in names if key in how}
    body = {"project_id": case.pop("project", "{shared}"), "supplier_name": "Stahlbau", **at("10:00", "11:00"), **how}
    case.setdefault("leaves", told(new=1) if expect == 201 else {})
    case.setdefault("before", slots)
    case.setdefault("borrowed", True)
    case.setdefault("who", "manager")
    return Case(f"booking: {name}", DELIVERIES, method="POST", expect=expect, body=body, **case)


def decision(name: str, tail: str, expect: int = 200, body: Any = None, **how: Any) -> Case:
    how.setdefault("leaves", told(changed=1) if expect == 200 else {})
    how.setdefault("before", slots)
    how.setdefault("borrowed", True)
    how.setdefault("who", "manager")
    return Case(f"decision: {name}", DELIVERIES + tail, method="POST", expect=expect, body=body or {}, **how)


def rebook(name: str, body: Any, expect: int = 200, key: str = "asked", **how: Any) -> Case:
    how.setdefault("leaves", told(0, changed=1) if expect == 200 else {})
    how.setdefault("before", slots)
    how.setdefault("borrowed", True)
    how.setdefault("who", "manager")
    return Case(f"rebook: {name}", f"{DELIVERIES}{{{key}}}", method="PATCH", expect=expect, body=body, **how)


ITEMS = [
    {"boq_position_id": "{position_shared}", "description": "ignored", "quantity": "2.50", "unit": "kg", "note": " x "},
    {"description": " Container ", "position_ordinal": "07"},
]
EVERY_FIELD = {
    "gate_id": "{gate_slots}",
    "supplier_name": " Stahl & Söhne ",
    "contact_name": "Büro",
    "contact_phone": "+49 1",
    "vehicle_type": "LKW",
    "materials_desc": "Träger",
    "po_ref": "PO-1",
    "notes": "hinten",
    "transport_id": "{transport_planned}",
    "direction": "outbound",
    "gross_weight_t": "39.5",
    "flow_code": "F1",
}


def may(body: Any, step: str) -> Any:
    return body["can"][step]["reason"]


CASES += [
    booking("the least", before=None, check=lambda body: body["can"]["approve"]["allowed"] and not body["warnings"]),
    booking(
        "every field",
        **EVERY_FIELD,
        lines=ITEMS,
        metadata={"z": 1, "a": [None, 0.5]},
        leaves=told(new=1, lines=2),
        check=lambda body: (
            [line["description"] for line in body["lines"]] == ["Beton", "Container"]
            and body["gross_weight_t"] == "39.50"
            and may(body, "approve") is None
        ),
    ),
    booking("approved at once", gate_id="{gate_slots}", status="approved", leaves=told(2, new=1)),
    booking(
        "by an editor, who decides nothing", who="ann", check=lambda body: may(body, "reject") == "permission_denied"
    ),
    booking(
        "the clock of the site",
        gate_id="{gate_slots}",
        window_start="2026-03-02T10:00:00",
        window_end="2026-03-02T11:30:00.250000",
        check=lambda body: body["window_start"] == "2026-03-02T09:00:00Z",
    ),
    booking(
        "no time zone on the site",
        gate_id="{gate_slots}",
        window_start="2026-03-02T01:00:00",
        window_end="2026-03-02T02:00:00",
        before=no_zone,
        check=lambda body: body["warnings"][0]["code"] == "gate_hours_unchecked",
    ),
    booking("another offset", window_start="2026-03-02T10:00:00+05:30", window_end="2026-03-02T11:00:00+05:30"),
    booking(
        "a slot that only touches",
        gate_id="{gate_slots}",
        status="approved",
        **at("11:30", "12:30"),
        leaves=told(2, new=1),
    ),
    booking(
        "a slot asked for that is taken",
        gate_id="{gate_slots}",
        **at("12:00", "13:00"),
        check=lambda body: may(body, "approve") == "slot_taken",
    ),
    booking("sent twice", again=201, leaves=told(2, new=2)),
    booking(
        "over midnight",
        400,
        gate_id="{gate_slots}",
        window_start="2026-03-02T22:00:00Z",
        window_end="2026-03-03T07:00:00Z",
    ),
    booking("before the gate opens", 400, gate_id="{gate_slots}", by="python", **at("04:30", "08:00")),
    booking("after the concept closes", 400, gate_id="{gate_slots}", by="python", **at("16:30", "17:30")),
    booking(
        "approved into a taken slot",
        400,
        gate_id="{gate_slots}",
        status="approved",
        by="python",
        **at("12:00", "13:00"),
    ),
    booking("approved too heavy", 400, gate_id="{gate_slots}", status="approved", by="python", gross_weight_t=41),
    booking("approved without a time zone", 400, status="approved", before=no_zone_but_a_limit),
    booking("approved in a busy hour", 400, status="approved", before=busy, by="python", **at("10:15", "11:00")),
    booking("an unknown gate", 404, gate_id="{nowhere}"),
    booking("an unknown gate, German", 404, gate_id="{nowhere}", headers=GERMAN),
    booking("a gate of another project", 400, gate_id="{gate_foreign}"),
    booking("an unknown transport", 404, transport_id="{nowhere}"),
    booking("an unknown flow", 400, flow_code="F9", by="python"),
    booking("an unknown place of the takt", 404, takt_location_id="{nowhere}", by="python"),
    booking("a bill position of another project", 400, lines=[{"boq_position_id": "{position_foreign}"}]),
    booking("an unknown bill position", 400, lines=[{"boq_position_id": "{nowhere}"}], by="python"),
    booking("a line that says nothing", 422, lines=[{"quantity": "1"}], by="python"),
    booking("a line of nothing", 422, lines=[{"description": "x", "quantity": "0"}], by="python"),
    booking("ends before it starts", 422, by="python", **at("11:00", "10:00")),
    booking("an unknown state", 422, status="lost", by="python"),
    booking("a foreign project", 404, project="{foreign}", who="stranger"),
    booking("by a viewer", 403, who="viewer"),
    decision(
        "approve",
        "{asked}/approve/",
        body={"reason": " passt "},
        check=lambda body: (
            body["metadata"]["last_decision"]["reason"] == "passt"
            and list(body["metadata"]) == ["z", "last_decision", "a"]
            and may(body, "approve") == "invalid_transition"
        ),
    ),
    decision("approve without a reason", "{asked}/approve/"),
    decision("approve twice", "{asked}/approve/", again=200),
    decision("approve what is approved", "{holds}/approve/", leaves={}),
    decision("approve what was rejected", "{over}/approve/"),
    decision("approve what has arrived", "{there}/approve/", 400, by="python"),
    decision("approve into a taken slot", "{clashes}/approve/", 400, by="python"),
    decision("approve what is too heavy", "{heavy}/approve/", 400, by="python"),
    decision("approve before the gate opens", "{early}/approve/", 400, by="python"),
    decision("approve over midnight", "{night}/approve/", 400),
    decision("approve in a busy hour", "{asked}/approve/", 400, before=busy, by="python"),
    decision("approve, unknown", "{nowhere}/approve/", 404),
    decision("approve, by an editor", "{asked}/approve/", 403, who="ann"),
    decision("approve, a foreign project", "{asked}/approve/", 404, who="stranger"),
    decision("reject", "{asked}/reject/", body={"reason": "zu spät"}, check=lambda body: may(body, "approve") is None),
    decision("reject what holds a slot", "{holds}/reject/", check=lambda body: body["status"] == "rejected"),
    decision(
        "reject what is too heavy", "{heavy}/reject/", check=lambda body: may(body, "approve") == "gate_load_exceeded"
    ),
    decision(
        "reject what comes early", "{early}/reject/", check=lambda body: may(body, "approve") == "outside_gate_hours"
    ),
    decision("reject what is rejected", "{over}/reject/", leaves={}),
    decision("reject what has arrived", "{there}/reject/", 400, by="python"),
    decision("reject, unknown, German", "{nowhere}/reject/", 404, headers=GERMAN),
    decision("reject, by an editor", "{asked}/reject/", 403, who="ann"),
    rebook(
        "every field",
        {**EVERY_FIELD, **at("13:30", "14:30"), "lines": ITEMS, "metadata": {"a": 3, "n": None}},
        leaves=told(0, changed=1, lines=2) | {f"DELETE {BOOKED_LINES}": 1},
        check=lambda body: list(body["metadata"].items()) == [("z", 1), ("last_decision", 0), ("a", 3), ("n", None)],
    ),
    rebook("nothing", {}, leaves={}),
    rebook("lines that are null", {"lines": None}, leaves={}),
    rebook("no lines", {"lines": []}, leaves={f"DELETE {BOOKED_LINES}": 1}, check=lambda body: body["lines"] == []),
    rebook("nulls", {"gate_id": None, "contact_name": None, "gross_weight_t": None, "flow_code": None}),
    rebook("approved", {"status": "approved"}, leaves=told(changed=1)),
    rebook("approved as it was", {"status": "approved", "notes": "x"}, key="holds"),
    rebook("an approved one, later", at("12:45", "13:45"), key="holds"),
    rebook(
        "arrived",
        {"status": "arrived"},
        key="holds",
        check=lambda body: may(body, "reject") == "delivery_already_on_site",
    ),
    rebook("the clock of the site", {"window_end": "2026-03-02T13:00:00"}),
    rebook("a window that ends before it starts", {"window_end": "2026-03-02T10:00:00Z"}, 400),
    rebook("over midnight", {"window_end": "2026-03-03T10:00:00Z"}, 400),
    rebook("no start", {"window_start": None}, 422, by="python"),
    rebook("approved into a taken slot", {"status": "approved"}, 400, key="clashes", by="python"),
    rebook("an approved one, too heavy now", {"gross_weight_t": "50"}, 400, key="holds", by="python"),
    rebook("an unknown transport", {"transport_id": "{nowhere}"}, 404),
    rebook("a gate of another project", {"gate_id": "{gate_foreign}"}, 400),
    rebook("a bill position of another project", {"lines": [{"boq_position_id": "{position_foreign}"}]}, 400),
    rebook("unknown, German", {"notes": "x"}, 404, key="nowhere", headers=GERMAN),
    rebook("by a viewer", {"notes": "x"}, 403, who="viewer"),
    rebook("a foreign project", {"notes": "x"}, 404, who="stranger"),
]
