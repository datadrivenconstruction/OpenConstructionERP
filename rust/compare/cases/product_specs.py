"""Product specs: the history of a spec, the specs of each BOQ position and the default settings."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from kit import UNKNOWN, Case, World

TABLES = [
    "oe_product_specs_evidence",
    "oe_product_specs_candidate",
    "oe_product_specs_event",
    "oe_product_specs_position_link",
    "oe_product_specs_spec",
]
API = "/api/v1/product-specs/"
POSITIONS = API + "positions/specs?project_id={shared}"
BASE = {API + path: POSITIONS for path in ("specs/{spec_id}", "specs/{spec_id}/events")}
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


async def spec(world: World, project: str, code: str, **values) -> str:
    row = {
        "name": code,
        "spec_type": "performance",
        "unit": "pcs",
        "required_params": "[]",
        "currency": "EUR",
        "status": "unconfirmed",
        "derived_rules": "[]",
    }
    return await world.add("oe_product_specs_spec", project_id=project, code=code, **{**row, **values})


async def bill_position(world: World, bill: str, ordinal: str) -> str:
    return await world.add(
        "oe_boq_position",
        boq_id=bill,
        ordinal=ordinal,
        description=ordinal,
        unit="m2",
        quantity="2",
        unit_rate="10",
        total="20",
        classification="{}",
        source="manual",
        cad_element_ids="[]",
        validation_status="pending",
        metadata="{}",
        sort_order=0,
        version=1,
    )


async def candidates(world: World, of: str, ann: str) -> None:
    await world.db.execute(
        "UPDATE oe_product_specs_spec SET required_params = $1, benchmark_unit_rate = $2, derived_rules = $3, "
        "approved_at = $4, client_approval = $5 WHERE id = $6",
        json.dumps(
            [
                {"name": "U-Wert", "constraint": "max", "value": 1.3, "evidence_type": " Datasheet "},
                {"name": "Brand", "value": "T30", "evidence_type": "certificate", "mandatory": False},
                {"name": "Schall", "value": [32, 37], "evidence_type": "test_report"},
                {"name": "Farbe", "value": None, "evidence_type": ""},
            ]
        ),
        D("12.5"),
        json.dumps([{"derived_code": "SCR", "factor": "2.6000", "basis": "per_m2"}]),
        at(9, 120000),
        "pending",
        of,
    )
    for minute, sku in ((2, "B-2"), (1, "A-1")):
        candidate = await world.add(
            "oe_product_specs_candidate",
            spec_id=of,
            item_sku=sku,
            item_name=f"Fenster {sku}",
            unit_rate=D("99.9") if minute == 1 else None,
            currency="EUR",
            compliance=json.dumps({"U-Wert": {"ok": True, "got": 1.1}}),
            confidence=D("0.875") if minute == 1 else None,
            added_by=ann,
            decision="pending",
            decided_at=at(20) if minute == 2 else None,
            created_at=at(minute),
        )
        if minute == 1:
            for order, kind, until in ((1, "datasheet", None), (2, "Test_Report", at(0).date())):
                await world.add(
                    "oe_product_specs_evidence",
                    candidate_id=candidate,
                    evidence_type=kind,
                    ref=f"Nr. {order}",
                    valid_until=until,
                    created_at=at(order),
                )


async def seed(world: World) -> None:
    project, ann = world.projects["shared"], world.people["ann"]
    second = await spec(world, project, "TÜR-02", status="approved")
    first = await spec(world, project, "FEN-01")
    bare = await spec(world, project, "ZZ-03")
    bill = await world.add(
        "oe_boq_boq",
        project_id=world.projects["foreign"],
        name="Spec positions",
        description="",
        status="draft",
        is_locked=False,
        metadata="{}",
    )
    shared, single = [await bill_position(world, bill, ordinal) for ordinal in ("01", "02")]
    for of, position in ((second, shared), (first, shared), (second, single)):
        await world.add("oe_product_specs_position_link", spec_id=of, boq_position_id=position)
    item = str(uuid.uuid4())
    for minute, action, rate, reason in (
        (1, "created", None, None),
        (3, "supplier_changed", D("12.5"), "Lieferant gewechselt"),
        (2, "rate_changed", D("0"), ""),
    ):
        await world.add(
            "oe_product_specs_event",
            spec_id=first,
            action=action,
            from_item_id=item if rate is not None else None,
            to_item_id=item if rate else None,
            unit_rate=rate,
            reason=reason,
            actor_id=ann if minute > 1 else None,
            payload=json.dumps({"note": "Prüfung", "n": minute, "rate": 1.5}),
            created_at=at(minute, 500 * minute),
        )
    await spec(world, world.projects["foreign"], "F-1")
    await candidates(world, first, ann)
    world.objects.update(ps_spec=first, ps_bare=bare)


def case(name: str, path: str, expect: int = 200, **how) -> Case:
    return Case(name, API + path, expect=expect, **how)


EVENTS = "specs/{ps_spec}/events"
EMPTY = [case("no specs", "positions/specs?project_id={mine}")]
CASES = [
    case("list", "specs/?project_id={shared}"),
    case("list by status", "specs/?project_id={shared}&status=approved"),
    case("list, empty status", "specs/?project_id={shared}&status="),
    case("list, none", "specs/?project_id={mine}"),
    case("spec", "specs/{ps_spec}"),
    case("spec without candidates", "specs/{ps_bare}"),
    case("spec, someone else", "specs/{ps_spec}", 404, who="stranger"),
    case("spec, unknown", f"specs/{UNKNOWN}", 404, by="python"),
    case("spec, no id", "specs/nothing", 0, by="python"),
    case("positions", "positions/specs?project_id={shared}"),
    case("positions, none", "positions/specs?project_id={mine}"),
    case("settings by default", "settings?project_id={shared}"),
    case("events", EVENTS),
    case("events, administrator", EVENTS, who="admin"),
    case("events, someone else", EVENTS, 404, who="stranger"),
    case("events, none", "specs/{ps_bare}/events"),
    case("events, unknown", f"specs/{UNKNOWN}/events", 404, by="python"),
    case("events, no id", "specs/nothing/events", 0, by="python"),
    case("events, no token", EVENTS, 401, who=None),
]
