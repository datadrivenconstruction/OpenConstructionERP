"""Bills of quantities: bills, their lines, markups, links and the activity feed."""

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import shipped
from kit import Case, Reader, World

TABLES = [
    "oe_boq_change_flag",
    "oe_boq_exchange_report",
    "oe_boq_layout",
    "oe_boq_position_copilot_message",
    "oe_boq_quantity_history",
    "oe_boq_quantity_link",
    "oe_boq_activity_log",
    "oe_boq_markup",
    "oe_boq_position",
    "oe_boq_boq",
    "oe_supplier_catalogs_vendor",
    "oe_boq_template",
    "oe_boq_rate_card",
    "oe_boq_snapshot",
    "oe_boq_branch",
    "oe_activity_log",
    "oe_projects_project",
]
ROOT = "/api/v1/boq"
START = datetime(2026, 3, 1, 8, 30, 15, 250000, tzinfo=UTC)
LOOKUP = f"{ROOT}/projects/{{project_id}}/resource-by-code/"
QUERY = {LOOKUP: "?code=R-1"}


def fixed(name: str) -> str:
    """The same id in every run, so that the cases can name it."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"compare/boq/{name}"))


def bill(name: str, view: str = "") -> str:
    return f"{ROOT}/boqs/{fixed(name)}{view}"


def line(name: str, view: str = "") -> str:
    return f"{ROOT}/positions/{fixed(name)}{view}"


LAYOUTS = f"{ROOT}/boq-layouts/"
LARGE = [bill("large"), bill("large", "/structured/"), bill("large", "/statistics/")]

_LINES = """
    INSERT INTO oe_boq_position (id, created_at, updated_at, boq_id, parent_id, ordinal, description, unit, quantity,
                                 unit_rate, total, classification, source, confidence, cad_element_ids,
                                 validation_status, metadata, sort_order, version)
    SELECT gen_random_uuid()::text, $2::timestamptz + i * interval '1 second', $2::timestamptz, $1,
           ($3::text[])[1 + i % cardinality($3::text[])], 'L' || lpad(i::text, 6, '0'),
           'Reinforced concrete wall C30/37, thickness 24 cm, line ' || i, (ARRAY['m2','m3','kg','pcs'])[1 + i % 4],
           (i % 90 + 0.5)::text, (i % 70 + 0.25)::text, ((i % 90 + 0.5) * (i % 70 + 0.25))::text,
           '{"din276": "330", "nrm": "2.1"}'::json, 'cwicr', '0.85', '[]'::json, 'pending',
           ('{"resources": [{"code": "C-' || i || '", "name": "Concrete C30/37", "type": "material", "unit": "m3", '
            || '"quantity": 0.24, "unit_rate": 118.5, "total": 28.44}, {"name": "Formwork", "type": "labor", '
            || '"unit": "h", "quantity": 0.8, "unit_rate": 41.2}], "note": "line ' || i || '"}')::json,
           1000 + i, 1
      FROM generate_series(1, $4::int) AS i"""


class Seed:
    """Rows with the defaults Python writes, each a second younger than the one before."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.count = 0

    async def add(self, table: str, name: str, values: dict[str, Any]) -> None:
        self.count += 1
        moment = START + timedelta(seconds=self.count)
        values = {key: json.dumps(v) if isinstance(v, dict | list) else v for key, v in values.items()}
        await self.world.add(
            table,
            id=fixed(name),
            **{"created_at": moment, "updated_at": moment, **values},
        )

    async def bill(self, name: str, project: str = "shared", /, **values: Any) -> None:
        row = {
            "project_id": self.world.projects[project],
            "name": name,
            "description": "",
            "status": "draft",
        }
        await self.add("oe_boq_boq", name, {**row, "is_locked": False, "metadata": {}, **values})

    async def line(self, name: str, of: str, /, **values: Any) -> None:
        row = {
            "boq_id": fixed(of),
            "ordinal": f"{self.count:04}",
            "description": name,
            "unit": "m2",
            "quantity": "2",
        }
        more = {
            "unit_rate": "10",
            "total": "20",
            "classification": {},
            "source": "manual",
            "cad_element_ids": [],
        }
        rest = {
            "validation_status": "pending",
            "metadata": {},
            "sort_order": self.count,
            "version": 1,
        }
        await self.add("oe_boq_position", name, {**row, **more, **rest, **values})

    async def markup(self, name: str, of: str, /, **values: Any) -> None:
        row = {
            "boq_id": fixed(of),
            "name": name,
            "markup_type": "percentage",
            "category": "overhead",
        }
        more = {
            "percentage": "0",
            "fixed_amount": "0",
            "apply_to": "direct_cost",
            "sort_order": self.count,
        }
        await self.add(
            "oe_boq_markup",
            name,
            {**row, **more, "is_active": True, "metadata": {}, **values},
        )

    async def entry(self, name: str, /, **values: Any) -> None:
        row = {
            "project_id": self.world.projects["shared"],
            "boq_id": fixed("base"),
            "action": "position.updated",
        }
        more = {
            "target_type": "position",
            "target_id": fixed("wall"),
            "description": "",
            "changes": {},
        }
        await self.add("oe_boq_activity_log", name, {**row, **more, "metadata": {}, **values})

    async def quantity(self, name: str, /, **values: Any) -> None:
        row = {
            "position_id": fixed("wall"),
            "boq_id": fixed("base"),
            "model_id": fixed("model"),
        }
        more = {
            "element_stable_ids": [],
            "quantity_field": "area",
            "target_field": "quantity",
            "aggregation": "sum",
        }
        rest = {
            "projection_mode": "field",
            "element_source": "own",
            "variable_overrides": {},
            "status": "active",
        }
        await self.add(
            "oe_boq_quantity_link",
            name,
            {**row, **more, **rest, "metadata": {}, **values},
        )


async def base_bill(add: Seed) -> None:
    """What an estimator has in front of them: sections, foreign prices, blank rows, markups."""
    await add.bill(
        "base",
        name="Main <b>estimate</b> &amp; annex",
        description="Shell  and core\n  phase 1",
        estimate_type="detailed",
        is_locked=True,
        approved_by=add.world.people["ann"],
        approved_at="2026-04-01T10:00:00",
        base_date="2026-01-01",
        tax_date="2026-02-01",
        created_by=add.world.people["ann"],
        metadata={
            "tax_included_in_prices": True,
            "factor": 0.1234567890123456,
            "custom_columns": [{"name": "zone", "type": "text", "options": [], "width": 1.5}],
            "variables": [
                {
                    "name": "HEIGHT",
                    "type": "number",
                    "value": 2.75,
                    "description": "Höhe",
                }
            ],
        },
    )
    header = {"unit": "section", "quantity": "0", "unit_rate": "0", "total": "0"}
    # A line that stands before its own section.
    await add.line("late", "base", sort_order=1, total="7.77")
    await add.line("walls", "base", ordinal="01", **header)
    await add.line(
        "walls.inner",
        "base",
        ordinal="01.01",
        parent_id=fixed("walls"),
        **{**header, "unit": ""},
    )
    await add.world.db.execute(
        "UPDATE oe_boq_position SET parent_id = $1 WHERE id = $2",
        fixed("walls"),
        fixed("late"),
    )
    await add.line(
        "wall",
        "base",
        parent_id=fixed("walls"),
        description="Wall <i>C30/37</i> &nbsp;24 cm",
        quantity="12.500",
        net_quantity="11.9",
        quantity_factor="1.05",
        quantity_factor_note="waste",
        unit_rate="107.50",
        total="1343.7500",
        net_cost_rate="0.0000001",
        target_rate="100.0",
        sale_rate="120",
        classification={"din276": "331", "nrm": ""},
        source="gaeb_import",
        confidence="high",
        risk_dispersion="0.15",
        price_basis="quote",
        cad_element_ids=["e1", "ë2"],
        reference_code="W-1",
        link_role="master",
        link_group_id=fixed("group"),
        version=7,
        metadata={
            "cost_item_id": fixed("cost").upper(),
            "resources": [
                {"code": "R-1", "name": "Concrete", "type": "material", "unit": "m3", "quantity": 1.05,
                 "unit_rate": "100", "total": 105, "currency": "EUR"},
                {"code": "r-2", "name": " ", "description": " Pump ", "unit": "h", "quantity": "0.1",
                 "unit_rate": 50, "currency": "usd"},
                {"code": 40, "unit_rate": -5, "quantity": 0, "total": "3", "currency": "AED"},
            ],
        },
    )  # fmt: skip
    await add.line(
        "wall.copy",
        "base",
        parent_id=fixed("walls.inner"),
        quantity="3",
        unit_rate="12",
        total="36",
        reference_code="W-1",
        link_role="instance",
        link_group_id=fixed("group"),
        confidence="0.42",
        metadata={
            "currency": "USD",
            "resource_quantity_basis": "per_position",
            "resources": [
                {
                    "name": "Steel",
                    "unit": "kg",
                    "quantity": 3.3333,
                    "quantity_for_position": 10,
                    "unit_rate": 3,
                },
                {
                    "name": "Tie",
                    "unit": "pcs",
                    "quantity": 1,
                    "unit_rate": 6,
                    "total": "",
                },
            ],
        },
    )
    await add.line(
        "follower",
        "base",
        reference_code=" W-1 ",
        unit=" KG ",
        source="",
        confidence="sure",
    )
    await add.line(
        "peer 1",
        "base",
        link_role="peer",
        link_group_id=fixed("peers"),
        unit_rate="0",
        total="0",
    )
    await add.line(
        "peer 2",
        "base",
        link_role="peer",
        link_group_id=fixed("peers"),
        metadata={"currency": "AED"},
    )
    await add.line("blank", "base", description=" ", quantity="0.00", unit_rate="5", total="0")
    await add.line("no total", "base", metadata={"gaeb_provis": "WithoutTotal"}, total="5000")
    await add.line(
        "gross",
        "base",
        metadata={"tax_inclusive": True},
        total="119.005",
        parent_id=fixed("wall"),
    )
    await add.markup("overhead", "base", percentage="12.50")
    await add.markup("levy", "base", markup_type="fixed", fixed_amount="250.00", category="levy")
    await add.markup("off", "base", markup_type="fixed", fixed_amount="999", is_active=False)
    await add.markup(
        "risk",
        "base",
        percentage="3",
        apply_to="cumulative",
        metadata={"not_compounded": True},
    )
    await add.markup("small", "base", percentage="1", metadata={"threshold_amount": 100000000})
    bands = [{"up_to": 1000, "percentage": "2.5"}, {"up_to": None, "percentage": 1.5}]
    await add.markup("bond", "base", markup_type="banded", category="bond", metadata={"bands": bands})
    await add.markup("tax", "base", percentage="19", apply_to="cumulative", category="tax")
    await add.world.db.execute(
        _LINES,
        fixed("base"),
        START + timedelta(hours=1),
        [fixed("walls"), fixed("walls.inner"), None],
        500,
    )


async def odd_bills(add: Seed) -> None:
    await add.bill("empty", status="final")
    await add.bill("priced yen", "company")
    await add.line("yen", "priced yen", quantity="3", unit_rate="333.5", total="1000.5")
    await add.line("yen in dollars", "priced yen", total="10", metadata={"project_currency": "USD"})
    await add.markup("yen tax", "priced yen", percentage="10", apply_to="subtotal", category="tax")
    await add.bill("foreign bill", "foreign")
    await add.line("foreign line", "foreign bill")
    await add.bill("own bill", "own")
    await add.line(
        "own line",
        "own bill",
        metadata={"resources": [{"code": "R-1", "name": "Hidden"}]},
    )
    for name in ("twin 1", "twin 2"):
        await add.line(name, "own bill", link_role="peer", link_group_id=fixed("twins"))
    await add.bill("archived bill", "archived")
    await add.line("archived line", "archived bill")
    await add.bill("variation", variation_request_id=fixed("request"))
    await add.bill("branch", branch_of_id=fixed("base"))
    # Python answers for these, and so for the whole register of the project they are in.
    await add.bill("other records", "mine", metadata={"variables": "none"})
    await add.bill("wrong records", metadata={"variables": [1]})
    await add.markup("indexed", "other records", markup_type="escalation")
    await add.bill("final price", "mine")
    await add.line("final line", "final price")
    await add.markup("commission", "final price", percentage="5", apply_to="final_price")
    await add.bill("scoped", "mine")
    await add.line("scoped line", "scoped")
    await add.markup(
        "scoped markup",
        "scoped",
        percentage="5",
        scope_position_id=fixed("scoped line"),
    )
    await add.bill("oddities", "mine")
    await add.line("script", "oddities", description="<script>alert(1)</script>door")
    await add.line("tiny", "oddities", metadata={"factor": 1e-7})
    await add.line(
        "long",
        "oddities",
        quantity="0.3333333333",
        unit_rate="1234567890123.45",
        total="411522630040.33",
    )
    await add.line("exponent", "oddities", unit_rate="1E+2")
    await add.line(
        "negative",
        "oddities",
        quantity="-2",
        unit_rate="10.005",
        total="-20.01",
        metadata={"resources": []},
    )
    await add.bill("large")
    for part in range(20):
        name = f"part {part}"
        await add.line(
            name,
            "large",
            unit="",
            quantity="0",
            unit_rate="0",
            total="0",
            sort_order=part,
        )
    parts = [fixed(f"part {part}") for part in range(20)]
    await add.world.db.execute(_LINES, fixed("large"), START + timedelta(days=1), parts, 5000)
    await add.markup("large overhead", "large", percentage="8")
    await add.markup("large tax", "large", percentage="19", apply_to="cumulative", category="tax")


async def layouts(world: World) -> None:
    columns = [
        {"name": "Gewerk", "column_type": "text", "sort_order": 0},
        {"name": "n", "column_type": "number"},
    ]
    for minute, who, name, shared, content in (
        (1, "ann", "b mine", False, columns),
        (2, "ben", "a shared", True, []),
        (3, "ben", "c theirs", False, columns),
    ):
        await world.add(
            "oe_boq_layout",
            owner_id=world.people[who],
            name=name,
            description="",
            shared=shared,
            columns=json.dumps(content),
            created_at=START + timedelta(minutes=minute),
            updated_at=START,
        )


async def seed(world: World) -> None:
    await layouts(world)
    rates = [
        {"code": "USD", "rate": "0.92"},
        {"code": "GBP", "rate": ""},
        {"code": "CHF", "rate": 1.04},
    ]
    projects = "UPDATE oe_projects_project SET currency = $2, fx_rates = $3 WHERE id = $1"
    await world.db.execute(projects, world.projects["shared"], "EUR", json.dumps(rates))
    await world.db.execute(
        projects,
        world.projects["company"],
        "JPY",
        json.dumps([{"code": "USD", "rate": "151.237"}]),
    )
    add = Seed(world)
    await base_bill(add)
    await odd_bills(add)
    ann = world.people["ann"]
    await add.entry("created", user_id=ann, action="boq_created", description=" Created BOQ 'base' ")
    await add.entry(
        "raw",
        user_id=ann,
        description="boq.position.updated",
        changes={"unit_rate": ["10", 12.5]},
    )
    await add.entry(
        "system",
        user_id=None,
        action="boq.markup.added",
        target_id=None,
        metadata={"source": "ai"},
    )
    await add.entry("read", action="cost_breakdown.computed")
    await add.entry(
        "of the project",
        boq_id=None,
        user_id=world.people["ben"],
        action="project.synced",
    )
    await add.quantity(
        "area",
        element_stable_ids=["e1", "e2"],
        formula="area * 2",
        variable_overrides={"h": 2.5, "name": "x", "on": True, "n": 3},
        source_model_version="4",
        last_applied_quantity="12.500",
        last_pulled_at="2026-04-02T09:00:00+00:00",
        last_applied_at="2026-04-02T09:01:00+00:00",
        metadata={
            "health": {
                "kept": 2,
                "missing_variables": ["w"],
                "checked_at": "2026-04-02T09:00:00Z",
            }
        },
    )
    await add.quantity("old", projection_mode=None, element_source="", metadata={"health": "?"})
    await add.quantity("of the copy", position_id=fixed("wall.copy"), status="stale")
    await panel_rows(add)
    await rows_to_write(add)
    await change_flags(add)
    await kept_versions(add)
    await odd_numbers(add)
    await two_alternatives(add)
    await suggestions(add)
    await cards_in_force(add)
    await priced_to_change(add)
    await revisions(add)
    await templates(add)
    await long_bills(add)
    await world.db.execute("ANALYZE oe_boq_position")


async def templates(add: Seed) -> None:
    """A template with content of every rule, and a bill with client details for the PDF."""
    ann = add.world.people["ann"]
    line = {
        "ordinal": "1",
        "description": "Slab",
        "unit": "m2",
        "quantity": "2.5",
        "rate": "10",
        "classification": {},
    }
    sections = [
        {
            "ordinal": "01",
            "description": "Shell",
            "classification": {"din276": "330"},
            "positions": [line, line],
        },
        {"ordinal": "02", "description": "", "classification": {}, "positions": []},
    ]
    markups = [{"name": "Risk", "percentage": "120", "fixed_amount": "0", "metadata": {}}]
    await add.world.fill(
        "oe_boq_template",
        id=fixed("kept template"),
        owner_id=ann,
        name="kept",
        classification_standard="din276",
        sections=json.dumps(sections),
        markups=json.dumps(markups),
    )


async def revisions(add: Seed) -> None:
    """A chain of revisions: numbered, legacy without a number, and a scenario that is no revision."""
    ann = add.world.people["ann"]
    root = fixed("issue 0")
    await add.bill("issue 0", "mine", created_by=ann)
    await add.line("issue 0 line", "issue 0", quantity="3", total="30.555")
    await add.markup("issue 0 overhead", "issue 0", percentage="7.5")
    await add.markup(
        "issue 0 lump",
        "issue 0",
        markup_type="fixed",
        fixed_amount="12.345",
        apply_to="cumulative",
    )
    one = {"number": 1, "root_id": root, "lines_linked": True}
    await add.bill(
        "issue 1",
        "mine",
        parent_estimate_id=root,
        metadata={"revision": one},
        is_locked=True,
    )
    await add.line(
        "issue 1 line",
        "issue 1",
        quantity="4",
        total="40.01",
        metadata={"gaeb_provis": "WithoutTotal"},
    )
    await add.line("issue 1 text total", "issue 1", total="abc")
    await add.bill(
        "issue 2",
        "mine",
        parent_estimate_id=fixed("issue 1"),
        created_by=add.world.people["ben"],
    )
    await add.bill(
        "issue what if",
        "mine",
        parent_estimate_id=root,
        metadata={"scenario": {"name": "cheaper"}},
    )


async def panel_rows(add: Seed) -> None:
    """The history and the copilot thread of one line, and one of each on a line of someone else."""
    ann = add.world.people["ann"]
    for of, bill_name, project in (
        ("wall", "base", "shared"),
        ("own line", "own bill", "own"),
    ):
        for step, (source, who) in enumerate((("manual", ann), ("measurement", None), ("drawing_group", ann))):
            values = {
                "position_id": fixed(of),
                "boq_id": fixed(bill_name),
                "old_quantity": str(step),
            }
            more = {
                "new_quantity": "12.500",
                "unit": "m2",
                "source": source,
                "source_ref": "",
                "note": "",
            }
            await add.add(
                "oe_boq_quantity_history",
                f"history {of} {step}",
                {**values, **more, "changed_by": who},
            )
        proposal = {
            "action_type": "set_quantity",
            "payload": {"quantity": 2.5},
            "confidence": 0.9,
        }
        cited = {
            "action_type": "set_unit_rate",
            "source": {"code": "Ü-1", "unit_rate": 185.0},
            "status": "applied",
        }
        for step, actions in enumerate((None, [proposal, cited], [])):
            values = {
                "position_id": fixed(of),
                "boq_id": fixed(bill_name),
                "project_id": add.world.projects[project],
            }
            more = {
                "role": "user" if actions is None else "assistant",
                "content": f"turn {step} Δ",
            }
            stored = None if actions is None else json.dumps(actions)
            await add.add(
                "oe_boq_position_copilot_message",
                f"turn {of} {step}",
                {
                    **values,
                    **more,
                    "actions": stored,
                    "created_by": None if step else ann,
                },
            )


async def change_flags(add: Seed) -> None:
    """A bill with two open flags and a reviewed one, and an open flag on another bill."""
    await add.bill("flagged", "mine")
    await add.line("flagged.a", "flagged", sort_order=2)
    await add.line("flagged.b", "flagged", sort_order=1)
    flags = (
        ("flag a", "flagged", "flagged.a", "takeoff", "open"),
        ("flag b", "flagged", "flagged.b", "bim", "open"),
        ("flag done", "flagged", "flagged.a", "bim", "reviewed"),
        ("flag elsewhere", "moving", "measured", "bim", "open"),
    )
    for at, (name, of, line, source, status) in enumerate(flags):
        seen = {
            "reviewed_at": START,
            "review_note": "seen",
            "reviewed_by": add.world.people["ann"],
        }
        await add.world.fill(
            "oe_boq_change_flag",
            id=fixed(name),
            project_id=add.world.projects["mine"],
            boq_id=fixed(of),
            position_id=fixed(line),
            source_type=source,
            source_key=name,
            reason="changed",
            details='{"old": "1", "new": 2.5}',
            detected_via="scan",
            status=status,
            **(seen if status == "reviewed" else {}),
        )


async def kept_versions(add: Seed) -> None:
    """Two versions and two exchange reports of the flagged bill."""
    for name, total, later in (("version a", "1250.50", 0), ("version b", None, 1)):
        await add.world.fill(
            "oe_boq_snapshot",
            id=fixed(name),
            boq_id=fixed("flagged"),
            name=name,
            total_value=total,
            position_count=2,
            snapshot_data='{"positions": [{"ordinal": "01", "quantity": "2.50"}]}',
            created_at=START + timedelta(minutes=later),
        )
    for name, direction, later in (
        ("report a", "import", 0),
        ("report b", "export", 1),
    ):
        await add.world.fill(
            "oe_boq_exchange_report",
            id=fixed(name),
            boq_id=fixed("flagged"),
            direction=direction,
            format_id="gaeb_x83",
            summary='{"errors": 1}',
            items='[{"severity": "error"}]',
            created_at=START + timedelta(minutes=later, seconds=name == "report b"),
        )


async def odd_numbers(add: Seed) -> None:
    """Numbers two servers could spell differently: trailing zeros, exponents, blanks, halves."""
    await add.bill("spelled", "mine")
    numbers = (
        ("10", "10.0", "100"),
        ("2.5000", "10.000", "25.00000"),
        ("0", "0.00", "0"),
        ("", "", ""),
        ("1E1", "+10", " 100 "),
        ("-0", "-0.0", "-0"),
        ("0.1", "0.000015", "0.0000015"),
        ("2.675", "2.675", "2.675"),
        ("x", "NaN", "Infinity"),
    )
    for at, (quantity, rate, total) in enumerate(numbers):
        meta = {
            "note": "n",
            "alternate": None,
            "custom_fields": {"a": 0},
            "resources": [],
            "other": 1,
        }
        await add.line(
            f"spelled.{at}",
            "spelled",
            quantity=quantity,
            unit_rate=rate,
            total=total,
            sort_order=at,
            metadata=meta,
        )
    # Twelve lines of one classification with one far out, beside a neighbour that jumps.
    for at in range(12):
        rate = "1000000" if at == 6 else "10.005"
        await add.line(
            f"spread.{at}",
            "spelled",
            quantity="1",
            unit_rate=rate,
            total=rate,
            sort_order=100 + at,
            classification={"din276": "330" if at % 2 else 330, "nrm": "2.1"},
        )


async def cards_in_force(add: Seed) -> None:
    """Two reviewed versions of one card with rates, the later one ending."""
    bands = '[{"up_to": "100000", "percentage": "2.5"}, {"up_to": null, "percentage": "0"}]'
    for version, start, end in (
        (1, START.date(), None),
        (2, date(2026, 6, 1), date(2026, 6, 30)),
    ):
        await add.world.fill(
            "oe_boq_rate_card",
            id=fixed(f"dated card {version}"),
            family_id=fixed("dated card"),
            version=version,
            name="a dated card",
            currency="EUR",
            status="reviewed",
            source="tariff",
            bands=bands,
            rounding_step="",
            minimum_amount="50.00",
            valid_from=start,
            valid_to=end,
            reviewed_at=START,
        )


async def two_alternatives(add: Seed) -> None:
    """Two bills that share some lines by lineage, and a third whose classification holds a number."""
    for name in ("left", "right", "numbered"):
        await add.bill(name, "foreign", name=name)
    header = {"unit": "Section", "quantity": "0", "unit_rate": "0", "total": "0"}
    for side in ("left", "right"):
        top = {"branch_lineage": "top"}
        await add.line(f"{side}.top", side, ordinal="01", sort_order=1, metadata=top, **header)
    both = {
        "parent_id": fixed("left.top"),
        "classification": {"nrm": "2.1", "din276": " 330 "},
    }
    await add.line(
        "left.wall",
        "left",
        sort_order=2,
        metadata={"branch_lineage": " wall "},
        quantity="10.0",
        total="100.00",
        **both,
    )
    both["parent_id"] = fixed("right.top")
    await add.line(
        "right.wall",
        "right",
        sort_order=2,
        metadata={"branch_lineage": "wall"},
        quantity="10",
        unit_rate="12.50",
        total="125.000",
        **both,
    )
    await add.line(
        "left.gone",
        "left",
        sort_order=3,
        total="0.0000001",
        classification={"masterformat": "03"},
    )
    await add.line("right.new", "right", sort_order=3, total="-3.3", unit_rate="", quantity="007")
    for side in ("left", "right"):
        twin = {"branch_lineage": "twin"}
        await add.line(
            f"{side}.twin",
            side,
            sort_order=4,
            metadata=twin,
            total="1",
            ordinal="T",
            description="t",
        )
        await add.line(
            f"{side}.twin2",
            side,
            sort_order=5,
            metadata=twin,
            total="2",
            ordinal="T",
            description="t",
        )
    await add.line("numbered.line", "numbered", classification={"din276": 330})


async def suggestions(add: Seed) -> None:
    """Positions that name suppliers, as the default and per material."""
    vendors = (("steel", "Stahl AG", "approved"), ("wood", "Holz GmbH", "suspended"))
    for name, title, status in vendors:
        await add.world.fill(
            "oe_supplier_catalogs_vendor",
            id=fixed(name),
            name=title,
            status=status,
            code=name,
        )
    await add.bill("sourced", "foreign")
    resources = [
        {
            "type": "Material",
            "name": " Rebar ",
            "code": "R-1",
            "unit": "kg",
            "suggested_vendor_id": fixed("wood"),
        },
        {"type": "labor", "name": "Fixer"},
        {"resource_type": "Baustoff", "id": "own-id", "description": "Ties"},
        {"kind": "materiali", "code": 17, "suggested_vendor_id": fixed("no vendor")},
        {"type": "", "kind": "material"},
        "not a resource",
    ]
    metadata = {"suggested_vendor_id": fixed("steel"), "resources": resources}
    await add.line("sourced.line", "sourced", metadata=metadata)
    await add.line(
        "sourced.bare",
        "sourced",
        metadata={"resources": [{"type": "material", "name": "Sand"}]},
    )
    await add.line(
        "sourced.odd",
        "sourced",
        metadata={"suggested_vendor_id": fixed("steel").upper()},
    )


async def rows_to_write(add: Seed) -> None:
    """What the writes change or remove. The reads above see none of it."""
    ann = add.world.people["ann"]
    await add.world.fill(
        "oe_boq_layout",
        id=fixed("unused layout"),
        owner_id=add.world.people["lead"],
        name="x",
    )
    await add.world.fill("oe_boq_template", id=fixed("own template"), owner_id=ann, name="mine")
    for name, status in (("draft card", "draft"), ("reviewed card", "reviewed")):
        card = {
            "family_id": fixed(name),
            "version": 1,
            "name": name,
            "currency": "EUR",
            "status": status,
        }
        await add.world.fill(
            "oe_boq_rate_card",
            id=fixed(name),
            bands="[]",
            valid_from=START.date(),
            **card,
        )
    await add.bill("moving", "mine")
    for name, parent in (("m", None), ("m1", "m"), ("m11", "m1"), ("n", None)):
        await add.line(name, "moving", parent_id=parent and fixed(parent))
    await add.line("measured", "moving", sort_order=900)
    link = {
        "position_id": fixed("measured"),
        "boq_id": fixed("moving"),
        "model_id": fixed("model"),
    }
    await add.world.fill("oe_boq_quantity_link", id=fixed("unused link"), element_stable_ids="[]", **link)
    for name in ("old state", "branched state"):
        await add.world.fill("oe_boq_snapshot", id=fixed(name), boq_id=fixed("moving"), name=name)
    branch = {
        "boq_id": fixed("moving"),
        "main_boq_id": fixed("moving"),
        "base_snapshot_id": fixed("branched state"),
        "status": "open",
    }
    await add.world.fill("oe_boq_branch", id=fixed("open branch"), **branch)


async def priced_to_change(add: Seed) -> None:
    """The bills and markup lines that the writes of bills and markups change."""
    ann = add.world.people["ann"]
    await add.bill("priced", "mine", metadata={"zz": 1, "a": {"k": True}})
    await add.line(
        "priced.head",
        "priced",
        ordinal="01",
        unit="section",
        quantity="0",
        unit_rate="0",
        total="0",
    )
    await add.line("priced.line", "priced", ordinal="01.001", parent_id=fixed("priced.head"))
    await add.markup("plain", "priced", percentage="10.0")
    await add.markup(
        "banded",
        "priced",
        markup_type="banded",
        metadata={"bands": [{"percentage": 1}]},
    )
    await add.markup("carded", "priced", metadata={"rate_card": {"id": "x"}, "note": "n"})
    await add.markup("scoped", "priced", scope_position_id=fixed("priced.head"))
    await add.markup("last", "priced", apply_to="final_price", percentage="2.0")
    await add.bill("authored", "mine", created_by=ann)
    await add.line("authored.line", "authored")
    await add.markup("authored.markup", "authored", percentage="3.0")


def refused(name: str, path: str, expect: int = 404, **how: Any) -> Case:
    """Python words these refusals in the reader's language, so it also answers them."""
    return Case(name, path, expect=expect, by="python", **how)


def access(view: str) -> list[Case]:
    """Who may open a bill, through each view of it."""
    # The list of markups does not look for the bill when an administrator asks.
    lenient = view == "/markups/"
    unknown = f"{ROOT}/boqs/{uuid.UUID(int=0)}{view}"
    return [
        Case("own bill", bill("own bill", view), who="lead"),
        Case("bill of the default company", bill("foreign bill", view), who="clerk"),
        Case("bill of the own company", bill("priced yen", view), who="lead"),
        Case("bill of an archived project", bill("archived bill", view), who="lead"),
        Case("administrator", bill("foreign bill", view), who="admin"),
        refused("bill of someone else", bill("own bill", view)),
        refused(
            "bill of someone else, German",
            bill("own bill", view),
            headers={"Accept-Language": "de"},
        ),
        refused("bill of another company", bill("priced yen", view), who="clerk"),
        refused("no access at all", bill("base", view), who="stranger"),
        refused("administrator by title", bill("foreign bill", view), who="superuser"),
        refused("unknown bill", unknown),
        refused("unknown bill, administrator", unknown, 200 if lenient else 404, who="admin"),
        refused("bill id in capitals", f"{ROOT}/boqs/{fixed('base').upper()}{view}", 0),
        refused("bill id that is none", f"{ROOT}/boqs/nothing{view}", 0),
    ]


def line_access(view: str) -> list[Case]:
    """The same through a line."""
    unknown = f"{ROOT}/positions/{uuid.UUID(int=0)}{view}"
    return [
        Case("own line", line("own line", view), who="lead"),
        Case("line of the default company", line("foreign line", view), who="clerk"),
        Case("line of an archived project", line("archived line", view), who="lead"),
        Case("administrator", line("foreign line", view), who="admin"),
        refused("line of someone else", line("own line", view)),
        refused("no access at all", line("wall", view), who="stranger"),
        refused("administrator by title", line("foreign line", view), who="superuser"),
        refused("unknown line", unknown),
        refused("unknown line, administrator", unknown, who="admin"),
        refused("line id that is none", f"{ROOT}/positions/nothing{view}", 0),
    ]


def pages(path: str) -> list[Case]:
    more = "&" if "?" in path else "?"
    return [
        Case("one row", f"{path}{more}limit=1"),
        Case("the second row", f"{path}{more}limit=1&offset=1"),
        Case("largest page", f"{path}{more}limit=100"),
        Case("beyond the end", f"{path}{more}offset=1000"),
        refused("no row", f"{path}{more}limit=0", 422),
        refused("page too large", f"{path}{more}limit=101", 422),
        refused("offset below zero", f"{path}{more}offset=-1", 422),
        refused("page that is no number", f"{path}{more}limit=ten", 422),
    ]


BILLS = f"{ROOT}/boqs/?project_id="
FEED = f"{ROOT}/projects/{{shared}}/activity/"
CODE = f"{ROOT}/projects/{{shared}}/resource-by-code/"
VIEWS = [
    "",
    "/structured/",
    "/statistics/",
    "/markups/",
    "/columns/",
    "/variables/",
    "/activity/",
    "/quantity-links/",
]
LINE_VIEWS = ["", "/composition/", "/links/", "/quantity-links/"]


def names(*expected: str):  # noqa: ANN201
    """The order of these bills. Other modules have bills of their own in the project."""
    return lambda body: [row["name"] for row in body if row["name"] in expected] == list(expected)


def code(value: str) -> str:
    return f"{CODE}?code={value}"


EMPTY = [
    Case("no bills", BILLS + "{shared}", check=lambda body: body == []),
    Case(
        "no activity",
        FEED,
        check=lambda body: body["items"] == [] and body["total"] == 0,
    ),
    Case("no resources", code("R-1"), check=lambda body: body["found"] is False),
]
CASES = [
    # The first case of each view is the bill, or the line, that the standard cases and the timing use.
    Case("layouts", LAYOUTS, check=lambda body: [r["name"] for r in body["items"]] == ["a shared", "b mine"]),
    Case("layouts page", LAYOUTS + "?offset=1&limit=1"),
    Case("layouts of another person", LAYOUTS, who="stranger", check=lambda body: body["total"] == 1),
    Case("layouts limit zero", LAYOUTS + "?limit=0", expect=422, by="python"),
    Case("limits", f"{ROOT}/limits/", check=lambda body: body == {"max_nesting_depth": 8}),
    Case("a full bill", bill("base"), check=lambda body: len(body["positions"]) == 511 and body["is_locked"]),
    Case("a bill by section", bill("base", "/structured/"), check=lambda body: [s["level"] for s in body["sections"]] == [0, 1]),
    Case("statistics", bill("base", "/statistics/"), check=lambda body: body["position_count"] == 508),
    Case("markups", bill("base", "/markups/"), check=lambda body: body["total"] == 7 and body["items"] == body["markups"]),
    Case("columns", bill("base", "/columns/"), check=names("zone")),
    Case("variables", bill("base", "/variables/"), check=names("HEIGHT")),
    Case("activity", bill("base", "/activity/"), check=lambda body: body["total"] == 3),
    Case("quantity links", bill("base", "/quantity-links/"), check=lambda body: len(body) == 3),
    Case("a line", line("wall"), check=lambda body: body["linked_instance_count"] == 1 and body["confidence"] == 0.9),
    Case("composition", line("wall", "/composition/"), check=lambda body: body["fx_missing"] == ["AED"]),
    Case("lines of a group", line("wall", "/links/"), check=lambda body: body["master_id"] == fixed("wall")),
    Case("links of a line", line("wall", "/quantity-links/"), check=lambda body: len(body) == 2),
    # Bills.
    Case(
        "register, newest first",
        BILLS + "{shared}",
        check=names("large", "wrong records", "empty", "Main estimate & annex"),
    ),  # fmt: skip
    Case("register in yen", BILLS + "{company}", who="lead", check=lambda body: "2764.0" in [row["grand_total"] for row in body]),
    refused("register with a bill for Python", BILLS + "{mine}", 200),
    *pages(BILLS + "{shared}"),
    refused("register of no project", f"{ROOT}/boqs/", 422),
    *(
        Case(f"{name}{view}", bill(name, view), by=by, expect=0)
        for view in VIEWS
        for name, by in [("empty", "rust"), ("variation", "rust"), ("branch", "rust"), ("large", "rust")]
    ),
    *(Case(f"yen{view}", bill("priced yen", view), who="lead") for view in ("", "/structured/", "/statistics/")),
    *(
        refused(f"{name}{view}", bill(name, view), 200)
        for view in ("", "/structured/", "/statistics/")
        for name in ("final price", "scoped")
    ),
    *(refused(f"odd texts and numbers{view}", bill("oddities", view), 200) for view in ("", "/structured/")),
    Case("a scoped markup", bill("scoped", "/markups/")),
    refused("a markup that follows an index", bill("other records", "/markups/"), 0),
    Case("variables that are no list", bill("other records", "/variables/"), check=lambda body: body == []),
    refused("variables that are no records", bill("wrong records", "/variables/"), 0),
    *(case for view in VIEWS for case in access(view)),
    # Lines.
    *(
        Case(f"{name}{view}", line(name, view))
        for view in LINE_VIEWS
        for name in ("wall.copy", "follower", "peer 1", "blank", "gross", "walls")
    ),
    *(Case(f"{name}{view}", line(name, view)) for view in LINE_VIEWS for name in ("long", "negative")),
    refused("a text with a script", line("script"), 200),
    refused("a very small number", line("tiny"), 200),
    refused("a rate with an exponent", line("exponent"), 200),
    *(case for view in LINE_VIEWS for case in line_access(view)),
    # Activity.
    *pages(bill("base", "/activity/")),
    *pages(FEED),
    Case("activity of the project names nobody", FEED, check=lambda body: body["total"] == 4 and body["items"][0]["user_name"] is None),
    # Resource codes.
    Case("code in other letters", code("%20r-1"), check=lambda body: body["match"]["name"] == "Concrete"),
    Case("name from the description", code("R-2"), check=lambda body: body["match"]["name"] == "Pump"),
    Case("code stored as a number", code("40"), check=lambda body: body["match"]["name"] == "40"),
    Case("unknown code", code("R-99"), check=lambda body: body == {"found": False, "code": "R-99", "match": None}),
    Case("code outside ASCII", code("%C3%9C1")),
    Case("blank code", code("%20"), check=lambda body: body["code"] == ""),
    Case("longest code", code("x" * 128)),
    refused("code too long", code("x" * 129), 422),
    refused("no code", CODE, 422),
]  # fmt: skip
CASES += shipped.cases("/api/v1/boq/price-analysis/presets/")

HISTORY = "/quantity-history/"
THREAD = "/copilot/"
TEMPLATES = f"{ROOT}/boqs/trade-templates/"
CASES += [
    Case(
        "history of a line",
        line("wall", HISTORY),
        check=lambda body: body["total"] == 3,
    ),
    Case(
        "history, one change",
        line("wall", HISTORY + "?limit=1&offset=1"),
        check=lambda body: len(body["items"]) == 1,
    ),
    Case(
        "history of a line without one",
        line("blank", HISTORY),
        check=lambda body: body["items"] == [],
    ),
    refused("history, page too large", line("wall", HISTORY + "?limit=501"), 422),
    Case(
        "copilot thread",
        line("wall", THREAD),
        check=lambda body: len(body[1]["actions"]) == 2,
    ),
    Case("copilot, no thread", line("blank", THREAD), check=lambda body: body == []),
    *line_access(HISTORY),
    *line_access(THREAD),
    Case(
        "trade templates",
        TEMPLATES,
        check=lambda body: body["total"] == len(body["items"]) > 0,
    ),
    Case("trade templates of a market", TEMPLATES + "?country=de"),
    Case("trade templates of no market", TEMPLATES + "?country=ZZ"),
    Case("trade templates, a page", TEMPLATES + "?limit=1&offset=1&country="),
    refused("trade templates, a long country", TEMPLATES + "?country=DEU", 422),
    refused("trade templates, page too large", TEMPLATES + "?limit=501", 422),
    Case("trade templates, no sign-in", TEMPLATES, who=None, expect=401),
]


def removal(name: str, path: str, expect: int = 204, who: str = "ann", **how: Any) -> Case:
    return Case(name, path, method="DELETE", who=who, expect=expect, **how)


def removals(of: str, path: str, table: str, who: str = "ann") -> list[Case]:
    once = {f"DELETE {table}": 1}
    return [
        removal(f"{of} removed", path, who=who, leaves=once),
        removal(f"{of} removed twice", path, who=who, again=404, leaves=once),
    ]


NOTHING = str(uuid.UUID(int=0))
LAYOUT = f"{LAYOUTS}{fixed('unused layout')}/"
TEMPLATE = f"{ROOT}/boqs/templates/{fixed('own template')}/"
CARDS = f"{ROOT}/rate-cards/"
SNAPSHOTS = bill("moving", "/snapshots/")
LINKS = line("measured", "/quantity-links/")
MOVE = bill("moving", "/positions/move/")
PDF = f"{ROOT}/projects/{{shared}}/pdf-details/"


def move(name: str, position: str, parent: str | None = None, index: int = 0, **how: Any) -> Case:
    body = {
        "position_id": fixed(position),
        "parent_id": parent and fixed(parent),
        "index": index,
    }
    return Case(name, how.pop("path", MOVE), method="POST", body=how.pop("body", body), **how)


def card(title: str, expect: int = 201, **changes: Any) -> Case:
    body = {
        "name": " Bond 2026 ",
        "currency": "eur",
        "valid_from": "2026-01-01",
        "bands": [{"percentage": "1.50"}],
    }
    how = {"by": changes.pop("by", "rust"), "who": changes.pop("who", "ann")}
    how["leaves"] = {"INSERT oe_boq_rate_card": 1} if expect == 201 else {}
    return Case(title, CARDS, method="POST", expect=expect, body=body | changes, **how)


MOVED = {"UPDATE oe_boq_position": 5}
TIERS = [
    {"up_to": "100000.00", "percentage": "02.50"},
    {"up_to": None, "percentage": 1},
]
CASES += [
    *removals("layout", LAYOUT, "oe_boq_layout", who="lead"),
    removal("layout of someone else", LAYOUT, 404, by="python", leaves={}),
    *removals("template", TEMPLATE, "oe_boq_template"),
    removal("template of someone else", TEMPLATE, 404, who="lead", leaves={}),
    removal("template of nobody", f"{ROOT}/boqs/templates/{NOTHING}/", 404, leaves={}),
    removal(
        "built-in template",
        f"{ROOT}/boqs/templates/residential/",
        403,
        by="python",
        leaves={},
    ),
    *removals("draft rate card", CARDS + fixed("draft card"), "oe_boq_rate_card"),
    removal(
        "reviewed rate card",
        CARDS + fixed("reviewed card"),
        409,
        by="python",
        leaves={},
    ),
    removal("rate card of nothing", CARDS + NOTHING, 404, by="python", leaves={}),
    removal(
        "rate card, viewer",
        CARDS + fixed("draft card"),
        403,
        who="viewer",
        by="python",
        leaves={},
    ),
    *removals("snapshot", SNAPSHOTS + fixed("old state"), "oe_boq_snapshot"),
    removal(
        "snapshot a branch starts at",
        SNAPSHOTS + fixed("branched state"),
        409,
        by="python",
        leaves={},
    ),
    removal("snapshot of nothing", SNAPSHOTS + NOTHING, 404, leaves={}),
    removal(
        "snapshot, stranger",
        SNAPSHOTS + fixed("old state"),
        404,
        who="stranger",
        by="python",
        leaves={},
    ),
    *removals("quantity link", LINKS + fixed("unused link"), "oe_boq_quantity_link"),
    removal(
        "quantity link of another line",
        line("n", "/quantity-links/") + fixed("unused link"),
        404,
        leaves={},
    ),
    removal(
        "quantity link, stranger",
        LINKS + fixed("unused link"),
        404,
        who="stranger",
        by="python",
        leaves={},
    ),
    move("moved to the top", "n", leaves=MOVED),
    move("moved past the end", "m", index=99, leaves=MOVED),
    move("moved under another line", "n", "m1", leaves={"UPDATE oe_boq_position": 6}),
    move(
        "moved under a line without lines",
        "m11",
        "n",
        leaves={"UPDATE oe_boq_position": 6},
    ),
    move("moved under itself", "m", "m", expect=422, by="python", leaves={}),
    move("moved under its own line", "m", "m11", expect=400, by="python", leaves={}),
    move(
        "moved under a line of another bill",
        "n",
        "wall",
        expect=422,
        by="python",
        leaves={},
    ),
    move("moved, unknown line", "wall", expect=404, by="python", leaves={}),
    move("moved below zero", "n", index=-1, expect=422, by="python", leaves={}),
    move(
        "moved in a locked bill",
        "wall",
        path=bill("base", "/positions/move/"),
        expect=409,
        by="python",
        leaves={},
    ),
    move("moved by a stranger", "n", who="stranger", expect=404, by="python", leaves={}),
    Case(
        "pdf details",
        PDF,
        method="PUT",
        leaves={"UPDATE oe_projects_project": 1},
        body={
            "client_name": "  Stadt\t Graben  ",
            "client_address": "Hauptstr. 1 \r\nGraben\n\n",
            "footer_note": "x" * 400,
            "payment_terms": None,
            "hidden_columns": ["rate", "rate", "total", 5],
            "unknown": 1,
        },
    ),
    Case(
        "pdf details, nothing sent",
        PDF,
        method="PUT",
        body={},
        leaves={"UPDATE oe_projects_project": 1},
    ),
    Case(
        "pdf details, columns that are no list",
        PDF,
        method="PUT",
        body={"hidden_columns": "rate"},
    ),
    Case(
        "pdf details, stranger",
        PDF,
        method="PUT",
        who="stranger",
        body={},
        expect=404,
        leaves={},
    ),
    card("rate card"),
    card(
        "rate card with tiers",
        bands=TIERS,
        rounding_step="0.050",
        minimum_amount=250,
        valid_to="2026-12-31",
        category="insurance",
        issuer=" Insurer ",
        source="letter",
        notes="n",
    ),
    card("rate card, tiers that fall", 422, by="python", bands=[TIERS[0], TIERS[0]]),
    card("rate card, open tier first", 422, by="python", bands=TIERS[::-1]),
    card(
        "rate card of a hundred percent",
        422,
        by="python",
        bands=[{"percentage": "100"}],
    ),
    card("rate card with a step of zero", 422, by="python", rounding_step="0"),
    card("rate card, ends before it starts", 422, by="python", valid_to="2025-12-31"),
    card("rate card, currency of digits", 422, by="python", currency="978"),
    card("rate card without a name", 422, by="python", name=" "),
    card("rate card by a viewer", 403, by="python", who="viewer"),
]


UNLOCK = bill("base", "/unlock/")
UNLOCKED = {"UPDATE oe_boq_boq": 1, "INSERT oe_activity_log": 1}


def post(name: str, path: str, expect: int = 200, who: str = "ann", **how: Any) -> Case:
    return Case(name, path, method="POST", expect=expect, who=who, **how)


def taken(name: str, of: str, **how: Any) -> Case:
    how.setdefault("leaves", {"INSERT oe_boq_snapshot": 1})
    how.setdefault("body", {})
    return post(name, bill(of, "/snapshots/"), 201, **how)


CASES += [
    post(
        "unlocked by a manager",
        UNLOCK,
        who="manager",
        leaves=UNLOCKED,
        check=lambda b: b["status"] == "draft" and not b["is_locked"] and b["created_by"] and b["approved_by"],
    ),
    post("unlocked by an administrator", UNLOCK, who="admin", leaves=UNLOCKED),
    post("unlocked twice", UNLOCK, who="manager", again=400, leaves=UNLOCKED),
    post("unlocked by an editor", UNLOCK, 403, by="python", leaves={}),
    post(
        "unlocked by a manager from outside",
        UNLOCK,
        404,
        who="stranger",
        by="python",
        leaves={},
    ),
    post(
        "unlock of an open bill",
        bill("moving", "/unlock/"),
        400,
        who="admin",
        by="python",
        leaves={},
    ),
    post(
        "unlock of nothing",
        f"{ROOT}/boqs/{NOTHING}/unlock/",
        404,
        who="admin",
        by="python",
        leaves={},
    ),
    taken(
        "snapshot of a full bill",
        "base",
        check=lambda b: b["position_count"] == 511 and b["name"].endswith("s)"),
    ),
    taken(
        "snapshot with links and a branch",
        "moving",
        body={"label": "before tender", "description": "d"},
        check=lambda b: b["name"] == "before tender" and b["position_count"] == 5,
    ),
    taken(
        "snapshot under its name",
        "moving",
        body={"name": "a", "label": "b"},
        check=lambda b: b["name"] == "a",
    ),
    taken("snapshot of an empty bill", "empty", check=lambda b: b["grand_total"] == "0"),
    taken("snapshot of a large bill", "large"),
    post(
        "snapshot with no name at all",
        bill("moving", "/snapshots/"),
        422,
        body={"name": None},
        by="python",
        leaves={},
    ),
    post(
        "snapshot name too long",
        bill("moving", "/snapshots/"),
        422,
        body={"name": "x" * 256},
        by="python",
        leaves={},
    ),
    post(
        "snapshot, stranger",
        bill("moving", "/snapshots/"),
        404,
        who="stranger",
        body={},
        by="python",
        leaves={},
    ),
]


COLUMNS = bill("base", "/columns/")
REORDER = bill("moving", "/positions/reorder/")
CHANGED = {"UPDATE oe_boq_boq": 1}


def column(title: str, expect: int = 201, **body: Any) -> Case:
    leaves = body.pop("leaves", CHANGED if expect == 201 else {})
    by = body.pop("by", "rust")
    of = body.pop("of", "moving")
    again = body.pop("again", 0)
    return post(
        title,
        bill(of, "/columns/"),
        expect,
        body=body,
        leaves=leaves,
        by=by,
        again=again,
    )


def order(title: str, *names: str, expect: int = 200, **how: Any) -> Case:
    ids = [fixed(name) for name in names]
    return post(title, how.pop("path", REORDER), expect, body={"position_ids": ids}, **how)


CASES += [
    column("column added", name=" Cost Group "),
    column(
        "column with a formula",
        name="margin",
        column_type="calculated",
        formula="unit_rate * 2",
        decimals=9,
    ),
    column(
        "column of roles",
        name="lohn",
        display_name="Lohn-EP",
        derived="resource_sum",
        resource_role=["labor"],
        options=["a"],
        sort_order=7,
    ),
    column("column added twice", name="x", again=400),
    column("column with a reserved name", 400, name="Unit Rate"),
    column("column with an odd name", 400, name="a-b", by="python"),
    column("column of an unknown type", 422, name="x", column_type="money", by="python"),
    column("column with an unknown field", 422, name="x", column_typ="text", by="python"),
    column("column in a locked bill", 409, of="base", name="x", by="python"),
    removal("column removed", COLUMNS + "zone", 409, by="python", leaves={}),
    removal(
        "column removed from an open bill",
        bill("moving", "/columns/nothing"),
        leaves=CHANGED,
    ),
    removal(
        "column, stranger",
        bill("moving", "/columns/zone"),
        404,
        who="stranger",
        by="python",
        leaves={},
    ),
    order(
        "lines in a new order",
        "n",
        "m",
        "m1",
        leaves={"UPDATE oe_boq_position": 3, "INSERT oe_boq_activity_log": 1},
    ),
    order(
        "lines of another bill are passed over",
        "wall",
        "n",
        leaves={"UPDATE oe_boq_position": 1, "INSERT oe_boq_activity_log": 1},
    ),
    order("no lines", leaves={"INSERT oe_boq_activity_log": 1}),
    order("a line named twice", "n", "n", by="python"),
    order(
        "lines of a locked bill",
        "wall",
        path=bill("base", "/positions/reorder/"),
        expect=409,
        by="python",
        leaves={},
    ),
    order("lines, stranger", "n", who="stranger", expect=404, by="python", leaves={}),
    post(
        "lines that are no ids",
        REORDER,
        422,
        body={"position_ids": ["first"]},
        by="python",
        leaves={},
    ),
]

FLAGS = bill("flagged", "/change-flags/")
REVIEW = FLAGS + "review/"


def review(name: str, rows: int, expect: int = 200, who: str = "ann", **how: Any) -> Case:
    how.setdefault("leaves", {"UPDATE oe_boq_change_flag": rows} if rows else {})
    return post(name, REVIEW, expect, who=who, **how)


ALL = {"all_open": True}

CASES += [
    Case(
        "flags",
        FLAGS,
        check=lambda body: (body["open_count"], body["reviewed_count"]) == (2, 1),
    ),
    Case("open flags", FLAGS + "?status=open", check=lambda body: len(body["flags"]) == 2),
    Case(
        "reviewed flags",
        FLAGS + "?status=reviewed",
        check=lambda body: len(body["flags"]) == 1,
    ),
    Case("flags of a bill without", bill("base", "/change-flags/"), who="ben"),
    Case("flags, unknown status", FLAGS + "?status=closed", expect=422, by="python"),
    Case("flags of a stranger", FLAGS, who="stranger", expect=404, by="python"),
    Case("flag summary", FLAGS + "summary/", check=lambda body: body["open_count"] == 2),
    Case(
        "flag summary of a bill without",
        bill("base", "/change-flags/summary/"),
        who="ben",
    ),
    Case(
        "flag summary of a stranger",
        FLAGS + "summary/",
        who="stranger",
        expect=404,
        by="python",
    ),
    review("all flags reviewed", 2, body={**ALL, "note": " checked "}),
    review("one flag reviewed", 1, body={"flag_ids": [fixed("flag a")]}),
    review(
        "all flags win over named ones",
        2,
        body={"flag_ids": [fixed("flag a")], "all_open": True, "note": ""},
    ),
    review("a flag reopened", 1, body={"flag_ids": [fixed("flag done")], "status": "open"}),
    review("flags reopened", 1, body={**ALL, "status": "open"}),
    review("a flag of another bill", 0, body={"flag_ids": [fixed("flag elsewhere")]}),
    review("a reviewed flag again", 0, body={"flag_ids": [fixed("flag done")]}),
    review("flags reviewed twice", 2, body=ALL, again=200),
    review("flags reviewed at once", 2, body=ALL, together=3, statuses=(200,)),
    review("review naming nothing", 0, 422, by="python", body={}),
    review(
        "review with an unknown status",
        0,
        422,
        by="python",
        body={**ALL, "status": "closed"},
    ),
    review("review with a long note", 0, 422, by="python", body={**ALL, "note": "n" * 2001}),
    review("review by a viewer", 0, 404, who="viewer", by="python", body=ALL),
    review("review without the permission", 0, 403, who="nobody", by="python", body=ALL),
    review("review by a stranger", 0, 404, who="stranger", by="python", body=ALL),
]

KEPT = bill("flagged", "/snapshots/")
REPORTS = bill("flagged", "/exchange-reports/")

CASES += [
    Case("versions", KEPT, check=lambda body: len(body) == 2),
    Case(
        "one version",
        KEPT + fixed("version a"),
        check=lambda body: body["grand_total"] == "1250.50",
    ),
    Case(
        "version of another bill",
        bill("base", "/snapshots/") + fixed("version a"),
        who="lead",
        expect=404,
        by="python",
    ),
    Case("versions of a stranger", KEPT, who="stranger", expect=404, by="python"),
    Case("exchange reports", REPORTS, check=lambda body: len(body["items"]) == 2),
    Case(
        "exchange reports, one direction",
        REPORTS + "?direction=import",
        check=lambda body: len(body["items"]) == 1,
    ),
    Case(
        "exchange reports, one only",
        REPORTS + "?limit=1",
        check=lambda body: len(body["items"]) == 1,
    ),
    Case(
        "exchange reports, unknown direction",
        REPORTS + "?direction=up",
        expect=422,
        by="python",
    ),
    Case(
        "exchange reports, page too long",
        REPORTS + "?limit=201",
        expect=422,
        by="python",
    ),
    Case("one exchange report", REPORTS + fixed("report a") + "/"),
    Case(
        "no such exchange report",
        REPORTS + fixed("report none") + "/",
        expect=404,
        by="python",
    ),
    Case(
        "exchange report of a stranger",
        REPORTS + fixed("report a") + "/",
        who="stranger",
        expect=404,
        by="python",
    ),
]

VIEWED = bill("spelled", "/client-view/")
LINES = f"{ROOT}/line-items/?project_id={{mine}}"
ODD = f"{ROOT}/anomalies/?project_id="


def in_force_on(*versions: int):  # noqa: ANN201
    wanted = [fixed(f"dated card {version}") for version in versions]
    return lambda body: (
        [card["id"] for card in body["items"] if card["in_force"] and card["name"] == "a dated card"] == wanted
    )


def card_write(name: str, of: str, action: str, expect: int, leaves: dict[str, int], **how: Any) -> Case:
    how.setdefault("method", "POST")
    return Case(name, CARDS + fixed(of) + action, expect=expect, leaves=leaves, **how)


VERSIONS = "/versions/"
WITHDRAW = "/withdraw/"
NEXT = {"valid_from": "2027-01-01"}
ADDED = {"INSERT oe_boq_rate_card": 1}
CARD_CHANGED = {"UPDATE oe_boq_rate_card": 1}
DRAFT = {
    "name": " Bond ",
    "currency": "eur",
    "valid_from": "2026-02-01",
    "bands": [{"up_to": "01000.500", "percentage": "2.500"}, {"percentage": 0}],
    "rounding_step": "0.10",
    "minimum_amount": None,
}

CASES += [
    Case(
        "client view of odd numbers",
        VIEWED,
        check=lambda body: len(body["positions"]) == 21,
    ),
    Case("client view", bill("base", "/client-view/"), who="ben"),
    Case("client view of a stranger", VIEWED, who="stranger", expect=404, by="python"),
    Case("largest lines", LINES),
    Case("largest lines, all", LINES + "&top_n=200"),
    Case(
        "largest lines of the shared project",
        f"{ROOT}/line-items/?project_id={{shared}}",
        who="viewer",
    ),
    Case("largest lines, one", LINES + "&top_n=1", check=lambda body: len(body) == 1),
    Case("largest lines, none wanted", LINES + "&top_n=0", expect=422, by="python"),
    Case("largest lines, other grouping", LINES + "&group=trade", expect=422, by="python"),
    Case("largest lines of a stranger", LINES, who="stranger", expect=404),
    Case("odd lines", ODD + "{mine}"),
    Case("odd lines of the shared project", ODD + "{shared}", who="viewer"),
    Case("odd lines of a stranger", ODD + "{mine}", who="stranger", expect=404),
    # The later version took the place of the first one and has ended since.
    Case("cards today", CARDS, check=in_force_on()),
    Case("cards on the first day", CARDS + "?on_date=2026-06-01", check=in_force_on(2)),
    Case("cards on the last day", CARDS + "?on_date=2026-06-30", check=in_force_on(2)),
    Case("cards after the last day", CARDS + "?on_date=2026-07-01", check=in_force_on()),
    Case("cards before any", CARDS + "?on_date=2020-01-01", check=in_force_on()),
    Case("cards as a viewer", CARDS, who="viewer"),
    Case("cards as a manager", CARDS, who="lead"),
    Case("cards as an administrator", CARDS, who="admin"),
    Case("cards on no day", CARDS + "?on_date=soon", expect=422, by="python"),
    card_write("draft changed", "draft card", "", 200, CARD_CHANGED, method="PUT", body=DRAFT),
    card_write(
        "draft changed twice",
        "draft card",
        "",
        200,
        {"UPDATE oe_boq_rate_card": 2},
        method="PUT",
        body=DRAFT,
        again=200,
    ),
    card_write(
        "draft changed at once",
        "draft card",
        "",
        200,
        CARD_CHANGED,
        method="PUT",
        body=DRAFT,
        together=3,
    ),
    card_write(
        "reviewed card changed",
        "reviewed card",
        "",
        409,
        {},
        method="PUT",
        body=DRAFT,
        by="python",
    ),
    card_write(
        "card of nothing changed",
        "no card",
        "",
        404,
        {},
        method="PUT",
        body=DRAFT,
        by="python",
    ),
    card_write(
        "card changed by a viewer",
        "draft card",
        "",
        403,
        {},
        method="PUT",
        body=DRAFT,
        who="viewer",
        by="python",
    ),
    card_write(
        "card changed to no tiers",
        "draft card",
        "",
        422,
        {},
        method="PUT",
        body={**DRAFT, "bands": []},
        by="python",
    ),
    card_write("new version", "dated card 1", VERSIONS, 201, ADDED, body=NEXT),
    card_write(
        "new version that ends",
        "dated card 1",
        VERSIONS,
        201,
        ADDED,
        body={**NEXT, "valid_to": "2027-01-01"},
    ),
    card_write(
        "new version twice",
        "dated card 2",
        VERSIONS,
        201,
        {"INSERT oe_boq_rate_card": 2},
        body=NEXT,
        again=201,
    ),
    card_write(
        "new versions at once",
        "dated card 2",
        VERSIONS,
        201,
        {"INSERT oe_boq_rate_card": 3},
        body=NEXT,
        together=3,
        statuses=(201,),
    ),
    card_write(
        "new version ends before it starts",
        "dated card 1",
        VERSIONS,
        422,
        {},
        body={**NEXT, "valid_to": "2026-12-31"},
        by="python",
    ),
    card_write("new version of nothing", "no card", VERSIONS, 404, {}, body=NEXT, by="python"),
    card_write(
        "new version by a viewer",
        "dated card 1",
        VERSIONS,
        403,
        {},
        body=NEXT,
        who="viewer",
        by="python",
    ),
    card_write("card withdrawn", "dated card 1", WITHDRAW, 200, CARD_CHANGED, who="lead"),
    card_write(
        "card withdrawn twice",
        "dated card 1",
        WITHDRAW,
        200,
        CARD_CHANGED,
        who="lead",
        again=409,
    ),
    card_write("draft withdrawn", "draft card", WITHDRAW, 409, {}, who="lead", by="python"),
    card_write(
        "card of nothing withdrawn",
        "no card",
        WITHDRAW,
        404,
        {},
        who="lead",
        by="python",
    ),
    card_write(
        "card withdrawn by a viewer",
        "dated card 1",
        WITHDRAW,
        403,
        {},
        who="viewer",
        by="python",
    ),
]


def against(left: str, right: str) -> str:
    return bill(left, f"/branches/compare/{fixed(right)}")


def supplier(of: str) -> str:
    return line(of, "/suggested-supplier")


CASES += [
    Case(
        "two bills compared",
        against("left", "right"),
        who="admin",
        check=lambda b: b["summary"]["added"] == 2 and b["summary"]["removed"] == 2 and b["summary"]["changed"] == 1,
    ),
    Case("two bills compared the other way", against("right", "left"), who="admin"),
    Case(
        "a bill against itself",
        against("left", "left"),
        who="admin",
        check=lambda b: b["summary"]["delta_percent"] == 0,
    ),
    Case(
        "a bill against nothing",
        bill("left", f"/branches/compare/{NOTHING}"),
        expect=404,
        who="admin",
        by="python",
    ),
    Case("bills of a foreign project", against("left", "right"), expect=404, by="python"),
    Case(
        "against a bill one may not open",
        against("base", "left"),
        expect=404,
        by="python",
    ),
    Case(
        "compared without the permission",
        against("left", "right"),
        expect=403,
        who="nobody",
    ),
    Case(
        "a classification that is a number",
        against("left", "numbered"),
        who="admin",
        by="python",
    ),
    Case(
        "suggested suppliers",
        supplier("sourced.line"),
        who="admin",
        check=lambda b: len(b["resources"]) == 4 and b["default_vendor_name"] == "Stahl AG",
    ),
    Case(
        "no supplier suggested",
        supplier("sourced.bare"),
        who="admin",
        check=lambda b: b["default_vendor_id"] is None,
    ),
    Case("a supplier id in capitals", supplier("sourced.odd"), who="admin", by="python"),
    Case(
        "suppliers of a foreign position",
        supplier("sourced.line"),
        expect=404,
        by="python",
    ),
    Case(
        "suppliers of no position",
        f"{ROOT}/positions/{NOTHING}/suggested-supplier",
        expect=404,
        who="admin",
        by="python",
    ),
    Case(
        "suppliers without the permission",
        supplier("sourced.line"),
        expect=403,
        who="nobody",
    ),
]


def saving(
    name: str,
    title: str = "site",
    expect: int = 201,
    who: str = "ann",
    of: str = "base",
    **how: Any,
) -> Case:
    how.setdefault("body", {"name": title, "boq_id": fixed(of)})
    how.setdefault("leaves", {"INSERT oe_boq_layout": 1} if expect == 201 else {})
    how.setdefault("by", "rust" if expect == 201 else "python")
    return Case(name, LAYOUTS, method="POST", expect=expect, who=who, **how)


REPLACED = {"UPDATE oe_boq_layout": 1}
CASES += [
    saving(
        "layout saved",
        check=lambda b: b["columns"][0]["name"] == "zone" and not b["shared"],
    ),
    saving(
        "layout saved and shared",
        body={"name": "  s  ", "boq_id": fixed("base"), "shared": True},
    ),
    saving("layout replaced", "b mine", leaves=REPLACED),
    saving("layout of another's name", "a shared"),
    saving("layout saved twice", again=201),
    # Python fails those that come second to insert.
    saving(
        "layout saved at once",
        expect=0,
        by="rust",
        leaves={"INSERT oe_boq_layout": 1},
        together=3,
        statuses=(201, 500),
        python_repeats=True,
    ),
    saving("layout of a bill without columns", of="empty", expect=422),
    saving("layout with no name", "  ", expect=422),
    saving("layout of no bill", body={"name": "x", "boq_id": NOTHING}, expect=404),
    saving("layout saved by a viewer", who="viewer"),
    saving("layout saved without the permission", who="nobody", expect=403),
    saving("layout of a foreign bill", who="stranger", expect=404),
]

# The record of the first case is in a project only the lead may open.
READERS = dict.fromkeys(
    (
        "GET /api/v1/boq/boqs/{boq_id}/branches/compare/{other_id}",
        "GET /api/v1/boq/positions/{position_id}/suggested-supplier",
    ),
    # These bills are in a project of ben without a team.
    Reader(("ben",), refused=404),
) | dict.fromkeys(
    # These records are in a project only ann may open.
    (
        "GET /api/v1/boq/boqs/{boq_id}/change-flags/",
        "GET /api/v1/boq/boqs/{boq_id}/change-flags/summary/",
        "GET /api/v1/boq/boqs/{boq_id}/client-view/",
        "GET /api/v1/boq/boqs/{boq_id}/exchange-reports/",
        "GET /api/v1/boq/boqs/{boq_id}/exchange-reports/{report_id}/",
        "GET /api/v1/boq/boqs/{boq_id}/snapshots/",
        "GET /api/v1/boq/boqs/{boq_id}/snapshots/{snapshot_id}",
        "POST /api/v1/boq/boqs/{boq_id}/change-flags/review/",
        "POST /api/v1/boq/boqs/{boq_id}/columns/",
        "DELETE /api/v1/boq/boqs/{boq_id}/columns/{column_name}",
        "POST /api/v1/boq/boqs/{boq_id}/positions/reorder/",
        "POST /api/v1/boq/boqs/{boq_id}/positions/move/",
        "PATCH /api/v1/boq/boqs/{boq_id}",
        "DELETE /api/v1/boq/boqs/{boq_id}",
        "POST /api/v1/boq/boqs/{boq_id}/create-revision/",
        "POST /api/v1/boq/boqs/{boq_id}/sections/",
        "POST /api/v1/boq/boqs/{boq_id}/markups/",
        "PATCH /api/v1/boq/boqs/{boq_id}/markups/{markup_id}",
        "DELETE /api/v1/boq/boqs/{boq_id}/markups/{markup_id}",
        "DELETE /api/v1/boq/positions/{position_id}",
        "DELETE /api/v1/boq/boqs/{boq_id}/snapshots/{snapshot_id}",
        "DELETE /api/v1/boq/positions/{position_id}/quantity-links/{link_id}",
    ),
    Reader(("ann",), refused=404),
)
READERS |= {
    # A layout and a template are removed by their author alone.
    "DELETE /api/v1/boq/boq-layouts/{layout_id}/": Reader(("lead",), refused=404, admin=False),
    "DELETE /api/v1/boq/boqs/templates/{template_id}/": Reader(("ann",), refused=404, admin=False, by="rust"),
    "POST /api/v1/boq/boqs/{boq_id}/unlock/": Reader(("manager",), refused=403),
}

NEW_BILL = f"{ROOT}/boqs/"
PRICED = bill("priced")
MARKUPS = bill("priced", "/markups/")
SECTIONS = bill("priced", "/sections/")


def markup_path(name: str, of: str = "priced") -> str:
    return bill(of, f"/markups/{fixed(name)}")


def change(
    name: str,
    path: str,
    expect: int,
    method: str = "POST",
    who: str = "ann",
    **how: Any,
) -> Case:
    """A write that Rust answers when it succeeds and Python words when it refuses."""
    how.setdefault("by", "rust" if expect < 300 else "python")
    if expect >= 300:
        how.setdefault("leaves", {})
    return Case(name, path, method=method, expect=expect, who=who, **how)


#: Python tells of a removal once for each request that still found the row.
AT_ONCE: dict[str, Any] = {
    "together": 3,
    "statuses": (204, 404),
    "python_repeats": True,
}


def new_bill(title: str, expect: int = 201, who: str = "ann", **body: Any) -> Case:
    how = {key: body.pop(key) for key in ("by", "again", "together", "statuses") if key in body}
    return change(
        title,
        NEW_BILL,
        expect,
        who=who,
        body={"project_id": "{mine}", "name": "Tender", **body},
        **how,
    )


BODY = {
    "POST " + NEW_BILL: {"project_id": "{project_id}", "name": "Tender"},
    # The register of this project holds no bill that Python answers for.
    "POST /api/v1/boq/boqs/by-projects/": {"project_ids": ["{shared}"]},
}
#: What everybody in the team may open, and a copy without linked occurrences, which get a new group each time.
BASE = {
    "GET /api/v1/boq/line-items/": f"{ROOT}/line-items/?project_id={{shared}}",
    "GET /api/v1/boq/anomalies/": f"{ODD}{{shared}}",
    "GET /api/v1/boq/boqs/{boq_id}/abc-report/": bill("base", "/abc-report/"),
    "GET /api/v1/boq/boqs/{boq_id}/branches/": bill("base", "/branches/"),
    "GET /api/v1/boq/boqs/{boq_id}/revisions/": bill("base", "/revisions/"),
    "POST /api/v1/boq/boqs/{boq_id}/duplicate/": bill("branch", "/duplicate/"),
}

CASES += [
    new_bill(
        "a bill started",
        name="  Tender & annex ",
        description=" Phase 1 ",
        estimate_type="detailed",
        base_date="2026-Q2",
        tax_date="2026-03-15",
        tax_rate=None,
    ),
    new_bill("a bill with nulls", estimate_type=None, base_date=None, tax_date="", unknown=1),
    new_bill("a bill started twice", again=201),
    new_bill("bills started at once", together=3, statuses=(201,)),
    new_bill("a bill with a tag", name="<b>x</b>", by="python"),
    new_bill("a bill with no name", 422, name="  "),
    new_bill("a bill with a tax rate", 422, tax_rate=19),
    new_bill("a bill with a tax date nobody reads", 422, tax_date="soon"),
    new_bill("a bill of no project", 404, project_id=NOTHING),
    new_bill("a bill by a stranger", 403, who="stranger"),
    change(
        "a bill changed",
        PRICED,
        200,
        "PATCH",
        body={
            "name": " New name ",
            "description": "",
            "status": "final",
            "metadata": {"b": 2, "a": 1},
            "tax_included_in_prices": True,
            "estimate_type": "budget",
            "base_date": "2026-03",
            "tax_date": None,
        },
    ),
    change(
        "only the tax flag",
        PRICED,
        200,
        "PATCH",
        body={"tax_included_in_prices": False},
    ),
    change("a bill not changed", PRICED, 200, "PATCH", body={}, leaves={}),
    change(
        "a bill changed to the same",
        PRICED,
        200,
        "PATCH",
        body={"name": "priced"},
        again=200,
    ),
    change(
        "a bill changed at once",
        PRICED,
        200,
        "PATCH",
        body={"name": "n"},
        together=3,
        statuses=(200,),
    ),
    change("the name of a locked bill", bill("base"), 200, "PATCH", body={"name": "n"}),
    change(
        "the state of a locked bill",
        bill("base"),
        409,
        "PATCH",
        body={"status": "final"},
    ),
    change("an unknown state", PRICED, 422, "PATCH", body={"status": "open"}),
    change("no such bill changed", f"{NEW_BILL}{NOTHING}", 404, "PATCH", body={"name": "n"}),
    change(
        "a bill changed by a stranger",
        PRICED,
        404,
        "PATCH",
        who="stranger",
        body={"name": "n"},
    ),
    change("a bill removed by its author", bill("authored"), 204, "DELETE"),
    change("a bill removed by an administrator", PRICED, 204, "DELETE", who="admin"),
    change("a bill removed twice", bill("authored"), 204, "DELETE", again=404),
    change("a bill removed at once", bill("authored"), 204, "DELETE", **AT_ONCE),
    change("a bill removed with the right", PRICED, 204, "DELETE", by="python"),
    change("a locked bill removed", bill("base"), 409, "DELETE", who="admin"),
    change("another's bill removed by a viewer", bill("empty"), 403, "DELETE", who="viewer"),
    change("a bill removed by a stranger", bill("authored"), 404, "DELETE", who="stranger"),
    change("no such bill removed", f"{NEW_BILL}{NOTHING}", 404, "DELETE", who="admin"),
    change(
        "a section added",
        SECTIONS,
        201,
        body={"ordinal": " 02 ", "description": "Roof", "metadata": {"zz": 1, "a": 2}},
    ),
    change(
        "a section below a section",
        SECTIONS,
        201,
        body={"ordinal": "01.02", "parent_id": fixed("priced.head")},
    ),
    change("a section twice", SECTIONS, 201, body={"ordinal": "03"}, again=409),
    change("a section with a taken place", SECTIONS, 409, body={"ordinal": "01"}, by="rust"),
    change(
        "a section below a line elsewhere",
        SECTIONS,
        422,
        body={"ordinal": "9", "parent_id": fixed("wall")},
    ),
    change("a section without a place", SECTIONS, 422, body={"description": "x"}),
    change(
        "a section in a locked bill",
        bill("base", "/sections/"),
        409,
        body={"ordinal": "9"},
    ),
    change("a section by a stranger", SECTIONS, 404, who="stranger", body={"ordinal": "9"}),
    change(
        "a section in no bill",
        f"{NEW_BILL}{NOTHING}/sections/",
        404,
        body={"ordinal": "9"},
    ),
    change(
        "a markup added",
        MARKUPS,
        201,
        body={
            "name": " Profit ",
            "category": "profit",
            "percentage": 7.5,
            "fixed_amount": "12.50",
            "apply_to": "cumulative",
            "sort_order": 40,
            "is_active": False,
            "metadata": {"zz": 1, "a": 2, "rate_card": {"id": "y"}},
        },
    ),
    change("a markup with defaults", MARKUPS, 201, body={"name": "Overhead"}),
    change(
        "a markup with whole numbers",
        MARKUPS,
        201,
        body={"name": "x", "percentage": 10, "fixed_amount": 5},
    ),
    change(
        "a discount on the offer",
        MARKUPS,
        201,
        body={"name": "Rebate", "category": "tender_adjustment", "percentage": -3},
    ),
    change(
        "a markup inside a section",
        MARKUPS,
        201,
        body={
            "name": "x",
            "scope_position_id": fixed("priced.head"),
            "overrides_id": fixed("plain"),
        },
    ),
    change(
        "a banded markup",
        MARKUPS,
        201,
        body={
            "name": "Bond",
            "markup_type": "banded",
            "metadata": {"bands": [{"up_to": 100, "percentage": 2}]},
        },
    ),
    change("a markup added twice", MARKUPS, 201, body={"name": "x"}, again=201),
    change(
        "a banded markup without bands",
        MARKUPS,
        422,
        body={"name": "x", "markup_type": "banded"},
    ),
    change("a negative markup", MARKUPS, 422, body={"name": "x", "percentage": -1}),
    change("a markup over the range", MARKUPS, 422, body={"name": "x", "percentage": 100.5}),
    change("a negative sum", MARKUPS, 422, body={"name": "x", "fixed_amount": -1}),
    change(
        "an override without a scope",
        MARKUPS,
        422,
        body={"name": "x", "overrides_id": fixed("plain")},
        by="rust",
    ),
    change(
        "a scope in another bill",
        MARKUPS,
        422,
        body={"name": "x", "scope_position_id": fixed("wall")},
        by="rust",
    ),
    change("a markup in a locked bill", bill("base", "/markups/"), 409, body={"name": "x"}),
    change("a markup by a stranger", MARKUPS, 404, who="stranger", body={"name": "x"}),
    change(
        "a markup changed",
        markup_path("plain"),
        200,
        "PATCH",
        body={
            "name": "Site overhead",
            "category": "insurance",
            "percentage": 12,
            "fixed_amount": "1.25",
            "apply_to": "subtotal",
            "sort_order": 3,
            "is_active": False,
            "metadata": {"b": 2, "a": 1},
        },
    ),
    change(
        "a markup moved into a section",
        markup_path("plain"),
        200,
        "PATCH",
        body={"scope_position_id": fixed("priced.head")},
    ),
    change(
        "a markup taken out of its section",
        markup_path("scoped"),
        200,
        "PATCH",
        body={"scope_position_id": None},
    ),
    change("a markup not changed", markup_path("plain"), 200, "PATCH", body={}, leaves={}),
    change(
        "a markup changed to the same",
        markup_path("plain"),
        200,
        "PATCH",
        body={"name": "plain"},
        again=200,
    ),
    change(
        "a markup changed at once",
        markup_path("plain"),
        200,
        "PATCH",
        body={"name": "n"},
        together=3,
        statuses=(200,),
    ),
    change(
        "a banded markup changed",
        markup_path("banded"),
        200,
        "PATCH",
        body={"metadata": {"note": "n"}},
    ),
    change(
        "tiers of a line with a card",
        markup_path("carded"),
        200,
        "PATCH",
        body={"metadata": {"bands": []}},
        by="python",
    ),
    change(
        "a markup overrides itself",
        markup_path("scoped"),
        422,
        "PATCH",
        body={"overrides_id": fixed("scoped")},
        by="rust",
    ),
    change(
        "a markup made negative",
        markup_path("plain"),
        422,
        "PATCH",
        body={"percentage": -1},
    ),
    change(
        "a markup of another bill changed",
        markup_path("plain", "moving"),
        404,
        "PATCH",
        body={"name": "n"},
        by="rust",
    ),
    change(
        "no such markup changed",
        markup_path("no markup"),
        404,
        "PATCH",
        body={"name": "n"},
        by="rust",
    ),
    change(
        "a markup changed by a stranger",
        markup_path("plain"),
        404,
        "PATCH",
        who="stranger",
        body={"name": "n"},
    ),
    change("a markup removed", markup_path("plain"), 204, "DELETE"),
    change("a markup removed twice", markup_path("plain"), 204, "DELETE", again=404),
    change("a markup removed at once", markup_path("plain"), 204, "DELETE", **AT_ONCE),
    change(
        "a markup of another bill removed",
        markup_path("plain", "moving"),
        404,
        "DELETE",
        by="rust",
    ),
    change(
        "a markup removed by a viewer",
        markup_path("plain"),
        403,
        "DELETE",
        who="viewer",
    ),
    change(
        "a markup removed by a stranger",
        markup_path("plain"),
        404,
        "DELETE",
        who="stranger",
    ),
]

#: The router and the event each leave a row in the activity of the bill.
LINE_GONE = {
    "DELETE oe_boq_position": 1,
    "INSERT oe_boq_activity_log": 2,
    "INSERT oe_activity_log": 1,
}
CASES += [
    change("a line removed", line("priced.line"), 204, "DELETE", leaves=LINE_GONE),
    change(
        "a line removed with its flag",
        line("priced.line") + "?cascade=true",
        204,
        "DELETE",
        leaves=LINE_GONE,
    ),
    change("a line removed twice", line("priced.line"), 204, "DELETE", again=404),
    change("a line removed at once", line("priced.line"), 204, "DELETE", **AT_ONCE),
    change("a section with a line removed", line("priced.head"), 409, "DELETE"),
    change(
        "a linked occurrence removed",
        line("twin 1"),
        204,
        "DELETE",
        by="python",
        who="admin",
    ),
    change("a line of a locked bill removed", line("late"), 409, "DELETE"),
    change("no such line removed", line("nothing at all"), 404, "DELETE"),
    change("a line removed by a viewer", line("priced.line"), 403, "DELETE", who="viewer"),
    change(
        "a line removed by a stranger",
        line("priced.line"),
        404,
        "DELETE",
        who="stranger",
    ),
]

ABC = "/abc-report/"
TREE = "/branches/"
ISSUES = "/revisions/"
ROLLUP = f"{ROOT}/cost-rollup/?project_id="
BY_PROJECTS = f"{ROOT}/boqs/by-projects/"


def registers(
    name: str,
    ids: list[str],
    expect: int = 200,
    who: str = "ann",
    query: str = "",
    **how: Any,
) -> Case:
    how.setdefault("leaves", {})
    return post(name, BY_PROJECTS + query, expect, who, body={"project_ids": ids}, **how)


CASES += [
    *[case for view in (ABC, TREE, ISSUES) for case in access(view)],
    Case("ranking of a full bill", bill("base", ABC)),
    Case("ranking of a priced bill", bill("priced", ABC)),
    Case("ranking of an empty bill", bill("empty", ABC)),
    Case(
        "ranking with a total that is no number",
        bill("issue 1", ABC),
        expect=500,
        by="python",
    ),
    Case("tree of a bill without branches", bill("base", TREE)),
    Case("tree asked at a branch", bill("branch", TREE)),
    Case("tree with simple markups", bill("issue 0", TREE)),
    Case("tree with a markup on the final price", bill("final price", TREE), by="python"),
    Case("lineage from the first bill", bill("issue 0", ISSUES)),
    Case("lineage from the middle", bill("issue 1", ISSUES)),
    Case("lineage from the last", bill("issue 2", ISSUES)),
    Case("lineage of a scenario", bill("issue what if", ISSUES)),
    Case("lineage of a bill alone", bill("base", ISSUES)),
    Case("roll up by cost group", ROLLUP + "{shared}"),
    Case("roll up by another standard", ROLLUP + "{shared}&group_by=nrm"),
    Case("roll up by cost code", ROLLUP + "{mine}&group_by=cost_code"),
    Case("roll up by an unknown key", ROLLUP + "{mine}&group_by=nothing"),
    Case(
        "roll up of a project of someone else",
        ROLLUP + "{shared}",
        expect=404,
        who="stranger",
    ),
    Case("roll up of an unknown project", ROLLUP + NOTHING, expect=404),
    registers("registers of two projects", ["{own}", "{company}", "{own}"], who="lead"),
    registers("registers of no project", []),
    registers("registers, one bill each", ["{shared}", "{mine}"], query="?limit=1"),
    registers("registers, the second page", ["{shared}", "{mine}"], query="?limit=2&offset=2"),
    registers("registers without what may not be read", ["{shared}", "{mine}"], who="stranger"),
    registers("registers of a project that is none", ["{mine}", NOTHING], 404, by="python"),
    registers("registers with an id that is none", ["x"], 422, by="python"),
    registers("registers, page too large", ["{mine}"], 422, query="?limit=101", by="python"),
]


# A copy publishes boq.boq.duplicated, whose subscribers are not listed here: leaves=None.
CASES += [
    post(
        "duplicate of a priced bill",
        bill("base", "/duplicate/"),
        201,
        body={},
        leaves=None,
    ),
    post(
        "duplicate with lines and markups",
        bill("issue 0", "/duplicate/"),
        201,
        body={},
        leaves=None,
    ),
    post(
        "duplicate twice",
        bill("issue 0", "/duplicate/"),
        201,
        body={},
        again=201,
        leaves=None,
    ),
    post(
        "duplicate of peers and odd lines",
        bill("issue 1", "/duplicate/"),
        201,
        body={},
        leaves=None,
    ),
    post(
        "duplicate from outside",
        bill("issue 0", "/duplicate/"),
        404,
        who="stranger",
        body={},
        by="python",
        leaves={},
    ),
    post(
        "duplicate of nothing",
        f"{ROOT}/boqs/{NOTHING}/duplicate/",
        404,
        body={},
        by="python",
        leaves={},
    ),
    post(
        "revision past a legacy member",
        bill("issue 0", "/create-revision/"),
        201,
        body={},
        leaves=None,
        check=lambda b: b["name"] == "issue 0 (R3)" and b["metadata"]["revision"]["number"] == 3,
    ),
    post(
        "revision of a revision",
        bill("issue 1", "/create-revision/"),
        201,
        body={},
        leaves=None,
    ),
    post(
        "revision of a scenario",
        bill("issue what if", "/create-revision/"),
        201,
        body={},
        leaves=None,
    ),
    post(
        "revision twice",
        bill("issue 0", "/create-revision/"),
        201,
        body={},
        again=201,
        leaves=None,
    ),
    post(
        "revision from outside",
        bill("issue 0", "/create-revision/"),
        404,
        who="stranger",
        body={},
        by="python",
        leaves={},
    ),
    post(
        "revision of nothing",
        f"{ROOT}/boqs/{NOTHING}/create-revision/",
        404,
        body={},
        by="python",
        leaves={},
    ),
]


KEPT_TEMPLATE = f"{ROOT}/boqs/templates/{fixed('kept template')}/"
NEW_TEMPLATE = f"{ROOT}/boqs/templates/"
FROM_BILL = f"{ROOT}/boqs/templates/from-boq/"
ADDED_TEMPLATE = {"INSERT oe_boq_template": 1}
DRAFT_BODY = {
    "name": "Fit-out",
    "classification_standard": "din276",
    "sections": [
        {
            "ordinal": "01",
            "description": "A",
            "positions": [{"ordinal": "1", "quantity": "007,50", "rate": 3}],
        },
        {"ordinal": "02", "positions": []},
    ],
    "markups": [
        {"name": "Overhead", "percentage": "12.50"},
        {"name": "Lump", "fixed_amount": None},
    ],
}


def issued(count: int):  # noqa: ANN201
    return lambda body: len(body if isinstance(body, list) else body["warnings"]) == count


def template(name: str, path: str, expect: int = 200, method: str = "POST", **how: Any) -> Case:
    how.setdefault("leaves", {})
    return change(name, path, expect, method, **how)


CASES += [
    Case(
        "a template of its author",
        KEPT_TEMPLATE,
        check=lambda b: b["name"] == "kept" and b["warnings"],
    ),
    Case("template of someone else", KEPT_TEMPLATE, who="lead", expect=404),
    Case("no such template", f"{ROOT}/boqs/templates/{NOTHING}/", expect=404),
    refused("a built-in template", f"{ROOT}/boqs/templates/no-such-builtin/"),
    Case("template without sign-in", KEPT_TEMPLATE, who=None, expect=401),
    template("checked template", NEW_TEMPLATE + "validate/", body=DRAFT_BODY, check=issued(5)),
    template("checked, nothing in it", NEW_TEMPLATE + "validate/", body={}, check=issued(2)),
    template(
        "checked, a markup without name",
        NEW_TEMPLATE + "validate/",
        422,
        body={"markups": [{}]},
    ),
    template(
        "checked, a rate that is none",
        NEW_TEMPLATE + "validate/",
        422,
        body={"sections": [{"positions": [{"rate": "ten"}]}]},
    ),
    template("template made", NEW_TEMPLATE, 201, body=DRAFT_BODY, leaves=ADDED_TEMPLATE),
    template(
        "template made without a name",
        NEW_TEMPLATE,
        201,
        body={},
        leaves=ADDED_TEMPLATE,
    ),
    template("template name too long", NEW_TEMPLATE, 422, body={"name": "x" * 256}),
    template("template by a viewer", NEW_TEMPLATE, 201, who="viewer", body={}, leaves=ADDED_TEMPLATE),
    template(
        "template rewritten",
        KEPT_TEMPLATE,
        method="PUT",
        body=DRAFT_BODY,
        leaves={"UPDATE oe_boq_template": 1},
    ),
    template(
        "template keeps its name",
        KEPT_TEMPLATE,
        method="PUT",
        body={"description": "d"},
        leaves={"UPDATE oe_boq_template": 1},
        check=lambda b: b["name"] == "kept",
    ),
    template(
        "rewrite of another's template",
        KEPT_TEMPLATE,
        404,
        "PUT",
        who="lead",
        body={},
        by="rust",
    ),
    template(
        "rewrite of no template",
        f"{ROOT}/boqs/templates/{NOTHING}/",
        404,
        "PUT",
        body={},
        by="rust",
    ),
    template("rewrite with a wrong body", KEPT_TEMPLATE, 422, "PUT", body={"sections": 1}),
    template("template copied", KEPT_TEMPLATE + "duplicate/", 201, leaves=ADDED_TEMPLATE),
    template(
        "template copied under a name",
        KEPT_TEMPLATE + "duplicate/?name=second",
        201,
        leaves=ADDED_TEMPLATE,
    ),
    template(
        "copy of another's template",
        KEPT_TEMPLATE + "duplicate/",
        404,
        who="lead",
        by="rust",
    ),
    template(
        "copy of no template",
        f"{ROOT}/boqs/templates/{NOTHING}/duplicate/",
        404,
        by="rust",
    ),
    template("copy, name too long", KEPT_TEMPLATE + f"duplicate/?name={'x' * 256}", 422),
    template(
        "template from a bill",
        FROM_BILL,
        201,
        body={"boq_id": fixed("base")},
        leaves=ADDED_TEMPLATE,
    ),
    template(
        "template from a bill with quantities",
        FROM_BILL,
        201,
        body={
            "boq_id": fixed("moving"),
            "keep_quantities": True,
            "renumber": False,
            "name": "m",
        },
        leaves=ADDED_TEMPLATE,
    ),
    template(
        "template from an empty bill",
        FROM_BILL,
        201,
        body={"boq_id": fixed("empty")},
        leaves=ADDED_TEMPLATE,
    ),
    template(
        "template from a bill with markups",
        FROM_BILL,
        201,
        body={"boq_id": fixed("issue 0"), "include_markups": True},
        leaves=ADDED_TEMPLATE,
    ),
    template("template from no bill", FROM_BILL, 404, body={"boq_id": NOTHING}),
    template(
        "template from a bill of someone else",
        FROM_BILL,
        404,
        who="stranger",
        body={"boq_id": fixed("base")},
    ),
    template("template from nothing named", FROM_BILL, 422, body={}),
    Case("pdf details of a project", PDF),
    Case("pdf details of an own project", f"{ROOT}/projects/{{mine}}/pdf-details/"),
    Case("pdf details, stranger", PDF, who="stranger", expect=404),
    Case("pdf details of no project", f"{ROOT}/projects/{NOTHING}/pdf-details/", expect=404),
]
READERS |= dict.fromkeys(
    (
        "GET /api/v1/boq/boqs/templates/{template_id}/",
        "PUT /api/v1/boq/boqs/templates/{template_id}/",
        "POST /api/v1/boq/boqs/templates/{template_id}/duplicate/",
    ),
    Reader(("ann",), refused=404, admin=False, by="rust"),
)


def _state(ordinal: str, quantity: str, total: str, **more: Any) -> dict[str, Any]:
    row = {"ordinal": ordinal, "description": f"Wall {ordinal}", "unit": "m2", "quantity": quantity}
    return {**row, "unit_rate": "10", "total": total, "metadata": {}, **more}


_EARLIER = [
    _state("01", "2", "20.00"),
    _state("02", "3", "30.0000"),
    _state("03", "1", "10"),
    _state("04", "1", "", metadata={"gaeb_provis": "WithoutTotal"}),
]
_LATER = [
    _state("01", "2", "20.00"),
    _state("02", "4", "40.0000"),
    _state("05", "1", "7.505"),
    _state("06", "1", "99", metadata={"gaeb_provis": " WithoutTotal "}),
]


async def long_bills(add: Seed) -> None:
    """A Canadian project, and a bill to compare with the priced one and to number again."""
    await add.world.db.execute(
        "UPDATE oe_projects_project SET country_code = 'CA' WHERE id = $1",
        add.world.projects["company"],
    )
    for name, source, day in (("card to review", "tariff", 1), ("card of no source", " ", 2)):
        await add.world.fill(
            "oe_boq_rate_card",
            id=fixed(name),
            family_id=fixed(name),
            version=1,
            name=name,
            currency="EUR",
            status="draft",
            source=source,
            bands="[]",
            valid_from=date(2026, 7, day),
        )
    await add.bill("ordinals", "mine")
    rows = (
        ("ordinals.b", None, "section", "0", 2, {}),
        ("ordinals.b.1", "ordinals.b", "m2", "2", 1, {}),
        ("ordinals.a", None, "", "0", 1, {}),
        ("ordinals.a.sub", "ordinals.a", "Section", "0", 1, {}),
        ("ordinals.a.sub.1", "ordinals.a.sub", "m3", "1", 1, {}),
        ("ordinals.a.1", "ordinals.a", "m", "1", 2, {}),
        ("ordinals.loose", None, "pcs", "1", 3, {}),
        (
            "ordinals.built",
            None,
            "m3",
            "3",
            4,
            {
                "resources": [
                    {"name": "Concrete", "type": "Material", "quantity": "1.05", "unit_rate": 100},
                    {"name": "Crew", "type": "lohn", "total": "12.5"},
                    {"name": "Pump", "type": None, "quantity": 0.1, "unit_rate": 7, "currency": "USD"},
                    "a note",
                ]
            },
        ),
    )
    for name, parent, unit, quantity, order, metadata in rows:
        await add.line(
            name,
            "ordinals",
            parent_id=fixed(parent) if parent else None,
            unit=unit,
            quantity=quantity,
            unit_rate="0" if quantity == "0" else "10",
            total="0" if quantity == "0" else str(int(quantity) * 10),
            sort_order=order,
            metadata=metadata,
        )
    for name, lines in (("earlier state", _EARLIER), ("later state", _LATER)):
        await add.world.fill(
            "oe_boq_snapshot",
            id=fixed(name),
            boq_id=fixed("ordinals"),
            name=name,
            total_value="100.00",
            position_count=len(lines),
            snapshot_data=json.dumps({"positions": lines}),
        )


NUMBER = bill("ordinals", "/renumber/")
SUMMARY = "/resource-summary/"
VARIABLES = bill("ordinals", "/variables/")
RENUMBERED = {"UPDATE oe_boq_position": 8}
GFA = {"name": "$GFA", "type": "number", "value": "1250.5", "description": "Gross floor area"}


def variables(name: str, sent: list[Any], expect: int = 200, **how: Any) -> Case:
    return change(name, how.pop("path", VARIABLES), expect, "PUT", body=sent, **how)


def renumber(name: str, sent: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    if expect < 300:
        how.setdefault("leaves", RENUMBERED)
    return change(name, how.pop("path", NUMBER), expect, body=sent, **how)


for view in ("/classification/", "/cost-breakdown/"):
    CASES += access(view)
    CASES += [
        Case(
            f"{view} of {name}",
            bill(name, view),
            who=who,
            # A markup line for a part of the bill is Python's to calculate.
            by="python" if (view, name) == ("/cost-breakdown/", "priced") else "rust",
        )
        for name, who in (
            ("base", "ann"),
            ("empty", "ann"),
            ("ordinals", "ann"),
            ("priced", "ann"),
            ("priced yen", "lead"),
            ("large", "ann"),
        )
    ]
CASES += [
    Case(
        "a Canadian estimate",
        bill("priced yen", "/classification/"),
        who="lead",
        check=lambda body: body["classification_system"] == "ca_cca" and body["estimate_class"] == "D",
    ),
    Case(
        "the cost of resources",
        bill("ordinals", "/cost-breakdown/"),
        check=lambda body: {row["type"] for row in body["categories"]} >= {"material", "labor"},
    ),
    Case(
        "a bill against another",
        bill("priced", f"/compare/{fixed('ordinals')}"),
        check=lambda body: body["summary"]["added"] > 0 and body["summary"]["removed"] > 0,
    ),
    Case("a bill against itself", bill("base", f"/compare/{fixed('base')}")),
    Case("a bill against an empty one", bill("base", f"/compare/{fixed('empty')}")),
    Case("an empty bill against one", bill("empty", f"/compare/{fixed('base')}")),
    Case("two currencies", bill("priced yen", f"/compare/{fixed('base')}"), who="admin"),
    refused("against an unknown bill", bill("base", f"/compare/{NOTHING}")),
    refused("an unknown bill against one", f"{ROOT}/boqs/{NOTHING}/compare/{fixed('base')}"),
    refused("against a bill of someone else", bill("base", f"/compare/{fixed('foreign bill')}")),
    refused("against no id", bill("base", "/compare/nothing"), 0),
    refused("compared by a stranger", bill("base", f"/compare/{fixed('base')}"), who="stranger"),
    variables(
        "variables set",
        [GFA, {"name": "ZONE", "type": "text", "value": 2.5}, {"name": "DUE", "type": "date", "value": ""}],
        leaves={"UPDATE oe_boq_boq": 1},
    ),
    variables("variables cleared", [], leaves={"UPDATE oe_boq_boq": 1}),
    variables("a variable twice", [GFA, {"name": "GFA", "type": "text"}], 400, by="rust"),
    variables("too many variables", [{"name": f"V{i}", "type": "text"} for i in range(51)], 400, by="rust"),
    variables("a variable with a small name", [{"name": "gfa", "type": "text"}], 422),
    variables("a variable of no type", [{"name": "GFA", "type": "flag"}], 422),
    variables("a number that is none", [{"name": "GFA", "type": "number", "value": "x"}], 400),
    variables("variables of a locked bill", [GFA], 409, path=bill("base", "/variables/")),
    variables("variables of no bill", [GFA], 404, path=f"{ROOT}/boqs/{NOTHING}/variables/"),
    variables("variables of a foreign bill", [GFA], 404, path=bill("foreign bill", "/variables/")),
    variables("variables by a stranger", [GFA], 404, who="stranger"),
    renumber("ordinals in tens", {}),
    renumber("ordinals in hundreds", {"scheme": "gap100"}),
    renumber("ordinals one by one", {"scheme": "sequential", "pad": False}),
    renumber("ordinals with dots", {"scheme": "dotted"}),
    renumber("ordinals from a hundred", {"scheme": "custom", "start": 100, "step": 5}),
    renumber("an unknown scheme", {"scheme": "roman"}, 422),
    renumber("a locked bill numbered", {}, 409, path=bill("base", "/renumber/")),
    renumber("no bill numbered", {}, 404, path=f"{ROOT}/boqs/{NOTHING}/renumber/"),
    renumber("a foreign bill numbered", {}, 404, path=bill("foreign bill", "/renumber/")),
    renumber("ordinals by a stranger", {}, 404, who="stranger"),
]
BASE |= {
    "GET /api/v1/boq/boqs/{boq_id}/classification/": bill("base", "/classification/"),
    "GET /api/v1/boq/boqs/{boq_id}/cost-breakdown/": bill("base", "/cost-breakdown/"),
    "GET /api/v1/boq/boqs/{boq_id}/compare/{other_id}": bill("base", f"/compare/{fixed('branch')}"),
}
BODY |= {
    "PUT /api/v1/boq/boqs/{boq_id}/variables/": [GFA],
    "POST /api/v1/boq/boqs/{boq_id}/renumber/": {"scheme": "dotted"},
}
READERS |= dict.fromkeys(
    (
        "PUT /api/v1/boq/boqs/{boq_id}/variables/",
        "POST /api/v1/boq/boqs/{boq_id}/renumber/",
    ),
    Reader(("ann",), refused=404),
)


COMPARE_STATES = bill("ordinals", "/snapshots/compare")


def states(name: str, first: str, second: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("body", {"snapshot_id_a": first, "snapshot_id_b": second})
    how.setdefault("leaves", {})
    return change(name, COMPARE_STATES, expect, **how)


CASES += [
    states(
        "two states compared",
        fixed("earlier state"),
        fixed("later state"),
        check=lambda b: b["summary"]["positions_added"] == 2 and b["summary"]["positions_changed"] == 1,
    ),
    states("two states the other way", fixed("later state"), fixed("earlier state")),
    states("a state with itself", fixed("earlier state"), fixed("earlier state")),
    states("a state of another bill", fixed("earlier state"), fixed("old state"), 404),
    states("no such state", NOTHING, fixed("later state"), 404),
    states("states by a stranger", fixed("earlier state"), fixed("later state"), 404, who="stranger"),
    states("one state to compare", "", "", 422, body={"snapshot_id_a": fixed("earlier state")}),
]
BASE["POST /api/v1/boq/boqs/{boq_id}/snapshots/compare"] = COMPARE_STATES
BODY["POST /api/v1/boq/boqs/{boq_id}/snapshots/compare"] = {
    "snapshot_id_a": fixed("earlier state"),
    "snapshot_id_b": fixed("later state"),
}
READERS["POST /api/v1/boq/boqs/{boq_id}/snapshots/compare"] = Reader(("ann",), refused=404)


def reviewed(name: str, card: str, expect: int = 200, **how: Any) -> Case:
    how.setdefault("leaves", {"UPDATE oe_boq_rate_card": 1} if expect == 200 else {})
    return change(name, f"{CARDS}{card}/review/", expect, **{"who": "lead", **how})


CASES += access(SUMMARY)
CASES += [
    Case(f"resources of {name}", bill(name, SUMMARY), who=who)
    for name, who in (
        ("base", "ann"),
        ("empty", "ann"),
        ("ordinals", "ann"),
        ("priced", "ann"),
        ("priced yen", "lead"),
        ("large", "ann"),
    )
]
CASES += [
    Case(
        "resources added up",
        bill("ordinals", SUMMARY),
        check=lambda body: body["total_resources"] > 3 and body["resources"][0]["abc_class"] == "A",
    ),
    reviewed("a card reviewed", fixed("card to review")),
    reviewed("a card reviewed twice", fixed("card to review"), again=409),
    reviewed("a card without a source reviewed", fixed("card of no source"), 422),
    reviewed("no card reviewed", NOTHING, 404),
    reviewed("a card reviewed by a viewer", fixed("card to review"), 403, who="viewer"),
]
BASE |= {
    "GET /api/v1/boq/boqs/{boq_id}/resource-summary/": bill("base", SUMMARY),
    "POST /api/v1/boq/rate-cards/{card_id}/review/": f"{CARDS}{fixed('card to review')}/review/",
}
