"""Product specs: the history of a spec, the specs of each BOQ position and the default settings."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from kit import UNKNOWN, Case, World

TABLES = ["oe_product_specs_event", "oe_product_specs_position_link", "oe_product_specs_spec"]
API = "/api/v1/product-specs/"
POSITIONS = API + "positions/specs?project_id={shared}"
BASE = {API + "specs/{spec_id}/events": POSITIONS}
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
    world.objects.update(ps_spec=first, ps_bare=bare)


def case(name: str, path: str, expect: int = 200, **how) -> Case:
    return Case(name, API + path, expect=expect, **how)


EVENTS = "specs/{ps_spec}/events"
EMPTY = [case("no specs", "positions/specs?project_id={mine}")]
CASES = [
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
