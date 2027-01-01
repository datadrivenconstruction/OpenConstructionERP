"""Cutting jobs with the figures of their newest plan, the plans of a job, and the edits of a job."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from kit import Case, World, changed_rules

TABLES = [
    "oe_cutting_plan",
    "oe_cutting_piece",
    "oe_cutting_stock",
    "oe_cutting_job",
    # Of modules compared elsewhere or not at all, for the lines of a proposal.
    "oe_procurement_req_item",
    "oe_procurement_requisition",
    "oe_boq_position",
    "oe_boq_boq",
]
ROOT = "/api/v1/cutting/jobs/"
PLAN = "/api/v1/cutting/plans/"
BASE = {
    ROOT + "{job_id}": ROOT + "{cut_job}",
    ROOT + "{job_id}/validate": ROOT + "{cut_job}/validate",
    PLAN + "{plan_id}": PLAN + "{cut_team}",
    PLAN + "{plan_id}/proposal": PLAN + "{cut_team}/proposal",
}
NOBODY = "00000000-0000-4000-8000-000000000000"
OFFCUT = "c0770000-0000-4000-8000-{:012}"
#: The store belongs to the cases of its own module, so its rows are put into a project apart.
STORE, OFFCUTS = OFFCUT.format(900), "/api/v1/cutting/inventory-offcuts/?project_id={cut_store}"
ITEM, MOVEMENT = "oe_site_inventory_item", "oe_site_inventory_movement"
STORED = (
    (1, {"kind": "linear", "material": " S235 ", "length_mm": "1200.50"}, {"INBOUND": "3", "TRANSFER": "9"}),
    (2, {"kind": "linear", "material": "s235", "length_mm": 2400}, {"INBOUND": "2.9", "WASTE": "0.5"}),
    (3, {"kind": "linear", "length_mm": 800.5, "width_mm": 0}, {"INBOUND": "5", "CONSUMPTION": "2"}),
    (4, {"kind": "sheet", "material": "Glas", "length_mm": "900", "width_mm": "450.0"}, {"INBOUND": "1"}),
    (5, {"kind": "sheet", "material": None, "length_mm": "900", "width_mm": "wide"}, {"INBOUND": "1"}),
    (6, {"kind": "linear", "length_mm": "5000"}, {"INBOUND": "1", "WASTE": "0.5"}),
    (7, {"kind": "linear", "length_mm": "long"}, {"INBOUND": "4"}),
    (8, {"kind": "linear", "length_mm": "5000"}, {}),
    (9, "linear", {"INBOUND": "4"}),
    (10, {"kind": "linear", "length_mm": "5000"}, {"INBOUND": "4"}),
    (11, {"kind": "linear", "material": "S235", "length_mm": "2400.000"}, {"INBOUND": "4"}),
)


def at(day: int) -> datetime:
    return datetime(2026, 5, day, 8, 0, 0, 120 if day % 2 else 0, tzinfo=UTC)


async def seed(world: World) -> None:
    project = world.projects["shared"]
    jobs = []
    for day, name, kind in ((1, "Stäbe", "linear"), (2, "Platten", "sheet"), (3, "Leer", "linear")):
        jobs.append(
            await world.add(
                "oe_cutting_job",
                project_id=project,
                name=name,
                kind=kind,
                material="S235" if day == 1 else "",
                status="draft",
                source_type="manual",
                created_at=at(day),
                updated_at=at(day),
            )
        )
    for order, quantity in enumerate((3, 4)):
        await world.add(
            "oe_cutting_piece",
            job_id=jobs[0],
            ref=f"P{order}",
            length_mm=Decimal("1200.5"),
            quantity=quantity,
            sort_order=order,
        )
    await world.add("oe_cutting_stock", job_id=jobs[0], ref="S1", length_mm=Decimal("6000"), unit_cost=Decimal("12.5"))
    for day, cost in ((4, "100"), (5, "87.1234")):
        world.objects["cut_team"] = await world.add(
            "oe_cutting_plan",
            job_id=jobs[0],
            project_id=project,
            kind="linear",
            algorithm="ffd",
            stock_count=day,
            pieces_placed=7,
            pieces_unplaced=0,
            stock_total=Decimal("6000"),
            pieces_total=Decimal("5000"),
            offcut_total=Decimal("900.5"),
            scrap_total=Decimal("99.5"),
            exact=False,
            elapsed_ms=1,
            layout="{}",
            stock_usage="[]",
            offcuts="[]",
            unplaced="[]",
            validation="{}",
            settings="{}",
            yield_pct=Decimal("91.5"),
            waste_pct=Decimal("8.5"),
            cost=Decimal(cost),
            currency="EUR",
            proven_optimal=day == 5,
            applied_at=at(day) if day == 5 else None,
            created_at=at(day),
        )
    world.objects["cut_job"] = jobs[0]
    await optimised(world)
    await proposals(world)
    await lists(world)


async def lists(world: World) -> None:
    """Cut lists of ann's own project with something to say about each."""

    async def job(name: str, kind: str, **values: Any) -> str:
        world.objects[name] = await world.fill(
            "oe_cutting_job", project_id=world.projects["mine"], name=name, kind=kind, **values
        )
        return world.objects[name]

    async def rows(table: str, of: str, *sizes: tuple[str, str, str | None, dict[str, Any]]) -> None:
        for order, (ref, length, width, more) in enumerate(sizes):
            across = Decimal(width) if width else None
            await world.fill(
                table, job_id=of, ref=ref, length_mm=Decimal(length), width_mm=across, sort_order=order, **more
            )

    bare = {"kerf_mm": Decimal("0"), "min_offcut_mm": Decimal("0")}
    sawn = {"kerf_mm": Decimal("3.2"), "trim_mm": Decimal("10.25"), "min_offcut_mm": Decimal("300")}
    priced, fixed = {"unit_cost": Decimal("0.0001")}, {"rotatable": False}
    await job("list_empty", "sheet", **bare)
    bars = await job("list_bars", "linear", **sawn)
    await rows(
        "oe_cutting_piece",
        bars,
        ("exact", "5989.7", None, {}),
        ("Träger «Ü»", "5989.8", "200", {}),
        ("", "7000", None, {}),
    )
    await rows(
        "oe_cutting_stock",
        bars,
        ("bar", "6000", None, priced),
        ("free", "100", None, {"unit_cost": Decimal("0")}),
        ("left", "200.5", None, {"unit_cost": Decimal("0"), "is_offcut": True}),
    )
    good = await job("list_good", "linear", **sawn)
    await rows("oe_cutting_piece", good, ("one", "100", None, {}))
    await rows("oe_cutting_stock", good, ("bar", "6000", None, priced))
    sheets = await job("list_sheets", "sheet", **{**bare, "trim_mm": Decimal("10")})
    await rows(
        "oe_cutting_piece",
        sheets,
        ("whole", "2480", "1230", fixed),
        ("turned", "1230", "2480", {}),
        ("grain", "1230", "2480", fixed),
        ("big", "2480.1", "1230", fixed),
        ("no width", "100", None, {}),
    )
    await rows("oe_cutting_stock", sheets, ("board", "2500", "1250", priced), ("roll", "9000", None, priced))
    turned = await job("list_grain", "sheet", **sawn)
    await rows("oe_cutting_piece", turned, ("grain", "1000", "2000", fixed))
    await rows("oe_cutting_stock", turned, ("board", "2500", "1250", priced))
    alone = await job("list_no_stock", "linear", **sawn)
    await rows("oe_cutting_piece", alone, ("one", "100", None, {}))


async def optimised(world: World) -> None:
    """A sheet job of ann's own project that has a plan applied to it."""
    job = await world.add(
        "oe_cutting_job",
        project_id=world.projects["mine"],
        name="Fertig",
        kind="sheet",
        material="OSB",
        kerf_mm=Decimal("3"),
        unit_mass_kg=Decimal("7.85"),
        status="optimised",
        source_type="manual",
        notes="n",
        created_at=at(1),
        updated_at=at(1),
    )
    size = {"job_id": job, "length_mm": Decimal("1000"), "width_mm": Decimal("500")}
    await world.add("oe_cutting_piece", ref="A", **size)
    await world.add("oe_cutting_stock", ref="S", unit_cost=Decimal("4"), **size)
    world.objects["cut_done"] = job


async def targets(world: World) -> dict[str, list[str]]:
    """Lines of an open and a locked bill, items of a draft and a sent requisition, all in a unit each."""
    mine = world.projects["mine"]
    found: dict[str, list[str]] = {"open": [], "locked": [], "draft": [], "sent": []}
    for day, (name, unit) in enumerate(
        (("open", "m"), ("open", "St."), ("locked", "ft"), ("open", "t"), ("open", "h"))
    ):
        boq = await world.add(
            "oe_boq_boq",
            project_id=mine,
            name=f"Cut {day}",
            description="",
            status="draft",
            is_locked=name == "locked",
            created_at=at(day + 1),
        )
        found[name].append(
            await world.add(
                "oe_boq_position",
                boq_id=boq,
                ordinal=f"01.{day}",
                description="Träger" if day else "",
                unit=unit,
                quantity="12.50" if day else "many",
                unit_rate="0",
                total="0",
                source="manual",
                validation_status="pending",
                sort_order=day,
                created_at=at(day + 1),
            )
        )
    for day, (name, unit) in enumerate((("draft", "lfm"), ("sent", "kg"), ("draft", None), ("draft", "m²"))):
        requisition = await world.add(
            "oe_procurement_requisition",
            project_id=mine,
            req_number=f"R-{day}" if day else None,
            status=name if name == "draft" else "submitted",
            lead_time_days=0,
            created_at=at(day + 1),
        )
        found[name].append(
            await world.add(
                "oe_procurement_req_item",
                requisition_id=requisition,
                description=f"Profil {day}",
                unit=unit,
                quantity_requested="3",
                quantity_ordered="0",
                quantity_received="0",
                quantity_consumed="0",
                unit_cost=Decimal("0"),
                extended_cost=Decimal("0"),
                currency_code="EUR",
                sort_order=0,
                created_at=at(day + 1),
            )
        )
    return found


async def proposals(world: World) -> None:
    """Plans of ann's own project, one for every way a proposal can go."""
    of = await targets(world)
    usage = (
        '[{"count": 2, "length_mm": "6000.000", "width_mm": null, "is_offcut": false},'
        ' {"count": 1, "length_mm": "1500", "is_offcut": true}, {"count": 3, "length_mm": 2500.5}]'
    )
    sheets = '[{"count": 3, "length_mm": "2500", "width_mm": "1250.5", "is_offcut": false}]'
    for name, kind, line, item, mass, unplaced, optimal, share, total in (
        ("cut_plan", "linear", of["open"][0], of["draft"][0], "7.85", 0, True, "91.5", "5000"),
        ("cut_count", "linear", of["open"][1], of["sent"][0], "7.85", 0, False, "91.5", "5000.125"),
        ("cut_locked", "linear", of["locked"][0], of["sent"][0], None, 0, False, "50", "5000.125"),
        ("cut_unplaced", "sheet", of["open"][2], of["draft"][2], "39.25", 2, True, "50", "10.0625"),
        ("cut_other", "sheet", of["open"][3], of["draft"][1], "39.25", 0, False, "80", "10.0625"),
        ("cut_lost", "linear", NOBODY, NOBODY, None, 0, False, "80", "0"),
        ("cut_bare", "linear", None, None, None, 0, False, "80", "3"),
    ):
        job = await world.add(
            "oe_cutting_job",
            project_id=world.projects["mine"],
            name=name,
            kind=kind,
            material="",
            status="draft",
            source_type="manual",
            yield_threshold_pct=Decimal("80"),
            unit_mass_kg=Decimal(mass) if mass else None,
            boq_position_id=line,
            procurement_req_item_id=item,
            created_at=at(1),
            updated_at=at(1),
        )
        world.objects[name] = await world.add(
            "oe_cutting_plan",
            job_id=job,
            project_id=world.projects["mine"],
            kind=kind,
            algorithm="ffd",
            stock_count=5,
            pieces_placed=7,
            pieces_unplaced=unplaced,
            stock_total=Decimal("6000"),
            pieces_total=Decimal(total),
            offcut_total=Decimal("900.5"),
            scrap_total=Decimal("99.5"),
            exact=False,
            elapsed_ms=1,
            layout='{"bars": [{"x": 1.0, "ref": "Stück"}]}',
            stock_usage=sheets if kind == "sheet" else usage,
            offcuts='[{"length_mm": "900.5"}]',
            unplaced="[]",
            validation='{"status": "passed", "score": 1.0}',
            settings='{"b": 1, "a": null}',
            yield_pct=Decimal(share),
            waste_pct=Decimal("8.5"),
            cost=Decimal("10"),
            currency="EUR",
            proven_optimal=optimal,
            inventory_synced_at=at(2) if optimal else None,
            created_by=world.people["ann"] if optimal else None,
            created_at=at(1),
        )


async def arrive(world: World) -> None:
    await world.project_apart(STORE)
    world.objects["cut_store"] = world.objects.pop("shared")
    for number, offcut, movements in STORED:
        item = OFFCUT.format(number)
        metadata = json.dumps({"cutting_offcut": offcut, "other": 1})
        await world.fill(
            ITEM, id=item, project_id=STORE, name=f"Rest {number} ä", metadata=metadata, is_active=number != 10
        )
        for kind, quantity in movements.items():
            await world.fill(
                MOVEMENT,
                project_id=STORE,
                item_id=item,
                movement_type=kind,
                quantity=Decimal(quantity),
                occurred_at=at(1),
            )
    await world.fill(ITEM, id=OFFCUT.format(12), project_id=STORE, name="none", is_active=True)


async def leave(world: World) -> None:
    await world.clear_apart(STORE, MOVEMENT, ITEM)


def offcuts(*numbers: int):
    return lambda body: [item["inventory_item_id"] for item in body["items"]] == [OFFCUT.format(n) for n in numbers]


def reasons(*expected: str | None):
    return lambda body: [line["reason"] for line in body["lines"]] == list(expected)


def missed(*expected: str):
    return lambda body: [r["rule_id"] for r in body["results"] if not r["passed"]] == [f"cutting.{n}" for n in expected]


EMPTY = [Case("no jobs yet", ROOT + "?project_id={shared}", check=lambda body: body["total"] == 0)]
CASES = [
    Case("offcuts", OFFCUTS, check=offcuts(2, 11, 1, 3)),
    Case("offcuts of sheets", OFFCUTS + "&kind=sheet", check=offcuts(4, 5)),
    Case("offcuts of a material", OFFCUTS + "&material=%20s235", check=offcuts(2, 11, 1)),
    Case("offcuts of any material", OFFCUTS + "&material=%20", check=offcuts(2, 11, 1, 3)),
    Case("offcuts of no such material", OFFCUTS + "&material=wood", check=offcuts()),
    Case("offcuts of an unknown kind", OFFCUTS + "&kind=round", expect=422, by="python"),
    Case("offcuts of a material too long", OFFCUTS + "&material=" + "x" * 121, expect=422, by="python"),
    Case(
        "offcuts, unknown kind of a strange project", OFFCUTS + "&kind=round", who="stranger", expect=422, by="python"
    ),
    Case("offcuts, stranger", OFFCUTS, who="stranger", expect=404),
    Case("jobs", ROOT + "?project_id={shared}", check=lambda body: body["total"] == 3),
    Case("jobs of a kind", ROOT + "?project_id={shared}&kind=sheet", check=lambda body: body["total"] == 1),
    Case("jobs from the second", ROOT + "?project_id={shared}&offset=1&limit=1"),
    Case("jobs of an unknown kind", ROOT + "?project_id={shared}&kind=round", expect=422, by="python"),
    Case("plans of a job", ROOT + "{cut_job}/plans", check=lambda body: body["total"] == 2),
    Case("plans of a job, team member", ROOT + "{cut_job}/plans", who="manager"),
    Case("plans of a job, stranger", ROOT + "{cut_job}/plans", who="stranger", expect=404),
    Case("plans of no job", ROOT + NOBODY + "/plans", expect=404, by="python"),
    Case("a job", ROOT + "{cut_job}", check=lambda body: len(body["pieces"]) == 2 and len(body["stocks"]) == 1),
    Case("a job, stranger", ROOT + "{cut_job}", who="stranger", expect=404),
    Case("no such job", ROOT + NOBODY, expect=404, by="python"),
    Case("a plan", PLAN + "{cut_plan}"),
    Case("a plan, stranger", PLAN + "{cut_plan}", who="stranger", expect=404),
    Case("no such plan", PLAN + NOBODY, expect=404, by="python"),
    Case("proposal", PLAN + "{cut_plan}/proposal", check=reasons(None, None)),
    Case("proposal, stranger", PLAN + "{cut_plan}/proposal", who="stranger", expect=404),
    Case("proposal in pieces", PLAN + "{cut_count}/proposal", check=reasons(None, "requisition_not_draft")),
    Case("proposal, locked bill", PLAN + "{cut_locked}/proposal", check=reasons("boq_locked", "unit_mass_missing")),
    Case(
        "proposal, pieces left over",
        PLAN + "{cut_unplaced}/proposal",
        check=reasons("pieces_unplaced", "pieces_unplaced"),
    ),
    Case(
        "proposal, no such unit",
        PLAN + "{cut_other}/proposal",
        check=reasons("unit_not_convertible", "unit_not_convertible"),
    ),
    Case("proposal, lines gone", PLAN + "{cut_lost}/proposal", check=reasons("not_found", "not_found")),
    Case("proposal, no lines", PLAN + "{cut_bare}/proposal", check=reasons()),
    *(
        Case(f"{name}, {language}", ROOT + f"{{{name}}}/validate", headers={"Accept-Language": language}, check=check)
        for name, check in (
            ("list_empty", missed("has_pieces", "has_stock", "kerf_set", "min_offcut_set")),
            ("list_bars", missed("piece_fits_stock", "piece_fits_stock", "stock_priced")),
            ("list_good", missed()),
            (
                "list_sheets",
                missed(
                    "sheet_dimensions",
                    "sheet_dimensions",
                    "piece_fits_stock",
                    "grain_allows_fit",
                    "kerf_set",
                    "min_offcut_set",
                ),
            ),
            ("list_grain", missed("grain_allows_fit")),
            ("list_no_stock", missed("has_stock")),
        )
        for language in ("en", "de")
    ),
    Case("a cut list, team member", ROOT + "{cut_job}/validate", who="manager"),
    Case("a cut list, stranger", ROOT + "{cut_job}/validate", who="stranger", expect=404),
    Case("a cut list of somebody else", ROOT + "{list_good}/validate", who="stranger", expect=404),
    Case("a cut list of no job", ROOT + NOBODY + "/validate", expect=404, by="python"),
]

# The writes.

ONE = ROOT + "{job_id}"
PIECES_PATH = ROOT + "{job_id}/pieces"
STOCKS_PATH = ROOT + "{job_id}/stocks"
_PIECE = {"ref": "P1", "length_mm": "1200.55", "width_mm": "300", "quantity": 2}
_STOCK = {"ref": "S1", "length_mm": 6000, "width_mm": "1250", "unit_cost": "12.345678", "available": 3}
BODY = {
    f"POST {ROOT}": {"project_id": "{project_id}", "name": "neu"},
    f"PATCH {ONE}": {"name": "neu"},
    f"PUT {PIECES_PATH}": {"pieces": [_PIECE]},
    f"PUT {STOCKS_PATH}": {"stocks": [_STOCK]},
}
BASE |= {
    f"POST {ROOT}": ROOT,
    f"PATCH {ONE}": ROOT + "{cut_job}",
    f"DELETE {ONE}": ROOT + "{cut_job}",
    f"PUT {PIECES_PATH}": ROOT + "{cut_job}/pieces",
    f"PUT {STOCKS_PATH}": ROOT + "{cut_job}/stocks",
}
JOBS, CUTS, OFFERS, PLANS = TABLES[3], TABLES[1], TABLES[2], TABLES[0]
GERMAN = {"Accept-Language": "de"}


def create(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {f"INSERT {JOBS}": 1} if expect == 201 else {})
    return Case(name, ROOT, method="POST", body={"project_id": "{shared}", "name": "Neu", **body}, expect=expect, **how)


def change(name: str, body: dict, expect: int = 200, job: str = "{cut_job}", **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {f"UPDATE {JOBS}": 1} if expect == 200 else {})
    return Case(name, ROOT + job, method="PATCH", body=body, expect=expect, **how)


def put(name: str, what: str, rows: list, expect: int = 200, job: str = "{cut_job}", **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", None if expect == 200 else {})
    return Case(name, f"{ROOT}{job}/{what}", method="PUT", body={what: rows}, expect=expect, **how)


def drop(name: str, job: str, expect: int = 204, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", None if expect == 204 else {})
    return Case(name, ROOT + job, method="DELETE", expect=expect, **how)


CASES += [
    create(
        "job: every field",
        {
            "name": " Holz ",
            "kind": "sheet",
            "material": " OSB ",
            "kerf_mm": "3.005",
            "trim_mm": 10,
            "min_offcut_mm": "250.05",
            "yield_threshold_pct": "92.5",
            "unit_mass_kg": "7.85",
            "currency": "EUR",
            "boq_position_id": NOBODY,
            "procurement_req_item_id": NOBODY,
            "notes": " n ",
            "pieces": [_PIECE, {**_PIECE, "ref": "P2", "label": " Seite ", "rotatable": False, "source_ref": "x"}],
            "stocks": [
                _STOCK,
                {**_STOCK, "ref": "S2", "available": None, "is_offcut": True, "inventory_item_id": NOBODY},
            ],
        },
        leaves={f"INSERT {JOBS}": 1, f"INSERT {CUTS}": 2, f"INSERT {OFFERS}": 2},
    ),
    create("job: defaults", {}),
    create("job: twice", {}, again=201, leaves={f"INSERT {JOBS}": 2}),
    create("job: at once", {}, together=3, leaves={f"INSERT {JOBS}": 3}),
    create("job: a sheet without width", {"kind": "sheet", "pieces": [{"ref": "A", "length_mm": 1}]}, 422, by="python"),
    create("job: a ref twice", {"pieces": [_PIECE, _PIECE]}, 422, by="python"),
    create("job: no length", {"pieces": [{"ref": "A", "length_mm": 0}]}, 422, by="python"),
    create("job: by someone outside", {}, 404, who="stranger"),
    change(
        "job change: every field",
        {
            "name": "neu",
            "material": "S355",
            "kerf_mm": "2.5",
            "trim_mm": "1",
            "min_offcut_mm": 5,
            "yield_threshold_pct": 70,
            "unit_mass_kg": "1.5",
            "currency": "CHF",
            "boq_position_id": NOBODY,
            "procurement_req_item_id": NOBODY,
            "notes": "x",
        },
    ),
    change("job change: the same values", {"name": "Stäbe", "material": "S235", "kerf_mm": "0.00"}, leaves={}),
    change("job change: nothing sent", {}, leaves={}),
    change(
        "job change: nulls", {"name": None, "material": None, "unit_mass_kg": None, "notes": None}, job="{cut_done}"
    ),
    change("job change: nothing sent, optimised", {}, job="{cut_done}"),
    change("job change: twice", {"name": "neu"}, again=200),
    change("job change: at once", {"name": "neu"}, together=3),
    change("job change: no name", {"name": " "}, 422, by="python"),
    change("job change: unknown", {}, 404, job=NOBODY, by="python"),
    change("job change: by someone outside", {}, 404, who="stranger"),
    put("pieces: replaced", "pieces", [_PIECE]),
    put("pieces: none", "pieces", []),
    put("pieces: of an optimised job", "pieces", [_PIECE], job="{cut_done}"),
    put("pieces: a sheet without width", "pieces", [{"ref": "A", "length_mm": 1}], 422, job="{cut_done}"),
    put(
        "pieces: a sheet without width, German",
        "pieces",
        [{"ref": "A", "length_mm": 1}],
        422,
        job="{cut_done}",
        headers=GERMAN,
    ),
    put("pieces: a ref twice", "pieces", [_PIECE, _PIECE], 422, by="python"),
    put("pieces: twice", "pieces", [_PIECE], again=200),
    put(
        "pieces: at once",
        "pieces",
        [_PIECE],
        together=3,
        statuses=(200,),
        python_repeats=True,
        leaves={"DELETE oe_cutting_piece": 2, "INSERT oe_cutting_piece": 1},
    ),
    put("pieces: unknown job", "pieces", [], 404, job=NOBODY, by="python"),
    put("pieces: by someone outside", "pieces", [], 404, who="stranger"),
    put("stock: replaced", "stocks", [_STOCK, {**_STOCK, "ref": "S2"}]),
    put("stock: none", "stocks", []),
    put("stock: of an optimised job", "stocks", [_STOCK], job="{cut_done}"),
    put("stock: a sheet without width", "stocks", [{"ref": "A", "length_mm": 1}], 422, job="{cut_done}"),
    put("stock: a ref twice", "stocks", [_STOCK, _STOCK], 422, by="python"),
    put(
        "stock: at once",
        "stocks",
        [_STOCK],
        together=3,
        statuses=(200,),
        python_repeats=True,
        leaves={"DELETE oe_cutting_stock": 1, "INSERT oe_cutting_stock": 1},
    ),
    put("stock: by someone outside", "stocks", [], 404, who="stranger"),
    drop("job delete: with everything of it", "{cut_job}"),
    drop("job delete: twice", "{cut_done}", again=404),
    drop("job delete: at once", "{cut_done}", together=3, statuses=(204, 404)),
    drop("job delete: unknown", NOBODY, 404, by="python"),
    drop("job delete: by someone outside", "{cut_job}", 404, who="stranger"),
]

CASES += changed_rules("cutting", ROOT + "{list_good}/validate")
