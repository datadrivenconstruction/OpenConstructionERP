"""Product specs: the history of a spec, its derived lines, the cost still open and the settings."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from typing import Any

from kit import UNKNOWN, Case, Reader, World

TABLES = [
    "oe_product_specs_evidence",
    "oe_product_specs_candidate",
    "oe_product_specs_event",
    "oe_product_specs_position_link",
    "oe_product_specs_spec",
    "oe_allowances_drawdown",
    "oe_allowances_allowance",
]
API = "/api/v1/product-specs/"
POSITIONS = API + "positions/specs?project_id={shared}"
BASE = {API + path: POSITIONS for path in ("specs/{spec_id}", "specs/{spec_id}/events", "specs/{spec_id}/derived")}
#: These records are in the project of ann, which nobody else may open.
READERS = {
    API + path: Reader(("ann",), refused=404, by="rust")
    for path in (
        "specs/{spec_id}/candidates/{candidate_id}/evidence",
        "elements/{element_id}/derived-items",
        "positions/{position_id}/elements",
        "components/{component_id}/elements",
    )
}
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


async def bill_position(world: World, bill: str, ordinal: str, **values) -> str:
    return await world.add(
        "oe_boq_position",
        boq_id=bill,
        ordinal=ordinal,
        description=ordinal,
        unit=values.pop("unit", "m2"),
        quantity=values.pop("quantity", "2"),
        unit_rate="10",
        total="20",
        classification="{}",
        source="manual",
        cad_element_ids="[]",
        validation_status="pending",
        metadata="{}",
        sort_order=0,
        version=1,
        **values,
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
        "required",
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


RULES = [
    {"derived_code": "SCR", "factor": "2.6", "waste_pct": "5", "source": "Datenblatt Ü", "unit": "pcs"},
    {"derived_code": "GLU", "factor": "0,25", "source": "sheet", "basis": "per_m2", "description": "Kleber"},
    {"derived_code": "OPEN", "factor": "2.6", "source": " "},
    {"derived_code": "BARE", "source": "sheet"},
    "not a rule",
]


async def closed_project(world: World, name: str) -> str:
    """An archived project of the administrator, which the default company shares with clerk."""
    ident = str(uuid.uuid5(uuid.NAMESPACE_URL, name))
    await world.db.execute(
        "INSERT INTO oe_projects_project SELECT (json_populate_record(p, json_build_object('id', $1::text, "
        "'name', $2::text, 'owner_id', $3::text, 'status', 'archived'))).* FROM oe_projects_project p WHERE p.id = $4",
        ident,
        name,
        world.people["admin"],
        world.projects["foreign"],
    )
    world.projects[name] = ident
    return ident


async def costs(world: World, bill: str) -> None:
    """A project with specs in every state."""
    ident = await closed_project(world, "spec_case")
    held = await world.add(
        "oe_allowances_allowance",
        project_id=ident,
        label="specs",
        allowance_type="pc_sum",
        currency="EUR",
        held_amount=D("1000.5"),
    )
    for kind, amount in (("drawdown", "300.25"), ("release", "50")):
        await world.add("oe_allowances_drawdown", allowance_id=held, amount=D(amount), kind=kind)
    metres = await bill_position(world, bill, "10", quantity="10.5")
    comma = await bill_position(world, bill, "11", unit="M²", quantity=" 2,5 ")
    pieces = await bill_position(world, bill, "12", unit="pcs", quantity="7")
    blank = await bill_position(world, bill, "13", quantity="")
    for code, status, currency, benchmark, approved, linked in (
        ("A", "placeholder", "EUR", "12.5", None, (metres, comma, pieces, blank)),
        ("B", "candidates", "eur", None, None, (metres,)),
        ("C", "approved", "EUR", "10", "11.25", (metres,)),
        ("D", "procured", "USD", None, "3.3333", (comma,)),
        ("E", "approved", "USD", "1", None, (comma,)),
        ("F", "withdrawn", "", None, None, ()),
    ):
        made = await spec(
            world,
            ident,
            code,
            unit="m2",
            status=status,
            currency=currency,
            benchmark_unit_rate=D(benchmark) if benchmark else None,
            approved_unit_rate=D(approved) if approved else None,
            allowance_id=held if code in "AC" else None,
            derived_rules=json.dumps(RULES if code == "A" else []),
        )
        world.objects[f"ps_{code}"] = made
        for position in linked:
            await world.add("oe_product_specs_position_link", spec_id=made, boq_position_id=position)
    for of, action, payload in (
        ("C", "supplier_changed", {"variance": "-12.50"}),
        ("C", "rate_changed", {"variance": 3}),
        ("D", "rate_changed", {"variance": None}),
        ("D", "created", {"variance": "1000"}),
    ):
        await world.add(
            "oe_product_specs_event", spec_id=world.objects[f"ps_{of}"], action=action, payload=json.dumps(payload)
        )
    odd = await spec(world, await closed_project(world, "spec_tonne"), "TONNE", unit="t", status="placeholder")
    await world.add("oe_product_specs_position_link", spec_id=odd, boq_position_id=metres)


async def proofs(world: World) -> None:
    """Specs of "mine" and "foreign" that take evidence, outside every list read above."""
    for name in ("mine", "foreign"):
        of = await spec(world, world.projects[name], f"PR-{name}")
        item = str(uuid.uuid4())
        await world.add(
            "oe_supplier_catalogs_catalog_item",
            id=item,
            sku=f"PR-{name}",
            name="Fenster",
            spec_json="{}",
            unit_of_measure="pcs",
            reorder_point=D("0"),
            active=True,
        )
        world.objects[f"pr_spec_{name}"] = of
        world.objects[f"pr_cand_{name}"] = await world.add(
            "oe_product_specs_candidate",
            spec_id=of,
            catalog_item_id=item,
            item_sku=f"PR-{name}",
            item_name="Fenster",
            currency="EUR",
            compliance="{}",
            decision="pending",
        )
        world.objects[f"pr_file_{name}"] = await world.add(
            "oe_supplier_catalogs_item_attachment",
            catalog_item_id=item,
            document_id=str(uuid.uuid4()),
            project_id=world.projects[name],
            title="Datenblatt",
            kind="datasheet",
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
    await costs(world, bill)
    world.objects.update(ps_spec=first, ps_bare=bare)
    await proofs(world)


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
    case(
        "derived lines",
        "specs/{ps_A}/derived",
        who="clerk",
        check=lambda body: [row["quantity"] for row in body["lines"]] == ["35.490", "3.250", None, None],
    ),
    case("derived lines, other unit", "specs/{ps_spec}/derived"),
    case("derived lines, none", "specs/{ps_bare}/derived"),
    case("derived lines, administrator", "specs/{ps_A}/derived", who="admin"),
    case("derived lines, someone else", "specs/{ps_A}/derived", 404, who="stranger"),
    case("derived lines, unknown", f"specs/{UNKNOWN}/derived", 404, by="python"),
    case("derived lines, no token", "specs/{ps_A}/derived", 401, who=None),
    case(
        "open cost",
        "exposure?project_id={spec_case}",
        who="clerk",
        check=lambda body: [row["currency"] for row in body["by_currency"]] == ["", "EUR", "USD"],
    ),
    case("open cost, nothing linked", "exposure?project_id={shared}"),
    case("open cost, units Python weighs", "exposure?project_id={spec_tonne}", who="clerk", by="python"),
    case("open cost, administrator", "exposure?project_id={spec_case}", who="admin"),
    case("open cost, member of another company", "exposure?project_id={spec_case}", 404, who="ann"),
    case("open cost, someone else", "exposure?project_id={spec_case}", 404, who="stranger"),
    case("open cost, no project", "exposure", 422, by="python"),
    case("events", EVENTS),
    case("events, administrator", EVENTS, who="admin"),
    case("events, someone else", EVENTS, 404, who="stranger"),
    case("events, none", "specs/{ps_bare}/events"),
    case("events, unknown", f"specs/{UNKNOWN}/events", 404, by="python"),
    case("events, no id", "specs/nothing/events", 0, by="python"),
    case("events, no token", EVENTS, 401, who=None),
]


SPEC, CAND, EVID = "oe_product_specs_spec", "oe_product_specs_candidate", "oe_product_specs_evidence"
ONE = API + "specs/{}"
REJECT = ONE + "/candidates/{}/reject"
PROOF = ONE + "/candidates/{}/evidence/{}"
SIGN = ONE + "/client-approval"
BODY = {
    REJECT.format("{spec_id}", "{candidate_id}"): {"reason": "zu teuer"},
    SIGN.format("{spec_id}"): {"reference": "Mail 4"},
}
BASE |= {
    "DELETE " + ONE.format("{spec_id}"): ONE.format("{ps_bare}"),
    "POST " + REJECT.format("{spec_id}", "{candidate_id}"): REJECT.format("{ps_spec}", "{ps_cand}"),
    "DELETE " + PROOF.format("{spec_id}", "{candidate_id}", "{evidence_id}"): PROOF.format(
        "{ps_spec}", "{ps_cand}", "{ps_proof}"
    ),
    "POST " + SIGN.format("{spec_id}"): SIGN.format("{ps_spec}"),
}

rows_first = seed


async def seed(world: World) -> None:  # noqa: F811
    await rows_first(world)
    world.objects["ps_cand"] = str(
        await world.db.fetchval(
            "SELECT id FROM oe_product_specs_candidate WHERE spec_id = $1 AND item_sku = 'A-1'",
            world.objects["ps_spec"],
        )
    )
    world.objects["ps_proof"] = str(
        await world.db.fetchval(
            "SELECT id FROM oe_product_specs_evidence WHERE candidate_id = $1 AND ref = 'Nr. 1'",
            world.objects["ps_cand"],
        )
    )


def write(name: str, path: str, method: str, expect: int = 200, who: str = "ann", **how: Any) -> Case:
    how.setdefault("leaves", {})
    return Case(name, path, method=method, expect=expect, who=who, **how)


ALL_OF_IT = {f"DELETE {SPEC}": 1, f"DELETE {CAND}": 2, f"DELETE {EVID}": 2}
ALL_OF_IT |= {"DELETE oe_product_specs_event": 3, "DELETE oe_product_specs_position_link": 1}
WHY, REF = {"reason": " zu teuer "}, {"reference": "Mail «4»"}
REJECTED = REJECT.format("{ps_spec}", "{ps_cand}")
PROVED = PROOF.format("{ps_spec}", "{ps_cand}", "{ps_proof}")
SIGNED = SIGN.format("{ps_spec}")

CASES += [
    write("delete a bare spec", ONE.format("{ps_bare}"), "DELETE", 204, leaves={f"DELETE {SPEC}": 1}),
    write("delete a spec with all", ONE.format("{ps_spec}"), "DELETE", 204, leaves=ALL_OF_IT),
    write("an outsider deletes", ONE.format("{ps_bare}"), "DELETE", 404, who="stranger"),
    write("delete an unknown spec", ONE.format(UNKNOWN), "DELETE", 404),
    write("deleted twice", ONE.format("{ps_bare}"), "DELETE", 204, again=404, leaves={f"DELETE {SPEC}": 1}),
    write("reject", REJECTED, "POST", body=WHY, leaves={f"UPDATE {CAND}": 1}),
    write("an outsider rejects", REJECTED, "POST", 404, who="stranger", body=WHY),
    write("reject an unknown candidate", REJECT.format("{ps_spec}", UNKNOWN), "POST", 404, body=WHY),
    write("reject under another spec", REJECT.format("{ps_bare}", "{ps_cand}"), "POST", 404, body=WHY),
    write("reject without a reason", REJECTED, "POST", 422, body={"reason": ""}, by="python"),
    write("rejected twice", REJECTED, "POST", body=WHY, again=200, leaves={f"UPDATE {CAND}": 2}),
    write("remove evidence", PROVED, "DELETE", leaves={f"DELETE {EVID}": 1}),
    write("an outsider removes evidence", PROVED, "DELETE", 404, who="stranger"),
    write("remove unknown evidence", PROOF.format("{ps_spec}", "{ps_cand}", UNKNOWN), "DELETE", 404),
    write("evidence removed twice", PROVED, "DELETE", again=404, leaves={f"DELETE {EVID}": 1}),
    write(
        "the client signs",
        SIGNED,
        "POST",
        who="manager",
        body=REF,
        leaves={f"UPDATE {SPEC}": 1, "INSERT oe_product_specs_event": 1},
    ),
    write("nothing to sign", SIGN.format("{ps_bare}"), "POST", 409, who="manager", body=REF),
    write("an outsider signs", SIGNED, "POST", 404, who="stranger", body=REF),
    write("an editor may not sign", SIGNED, "POST", 403, body=REF),
    write(
        "signed twice",
        SIGNED,
        "POST",
        who="manager",
        body=REF,
        again=409,
        leaves={f"UPDATE {SPEC}": 1, "INSERT oe_product_specs_event": 1},
    ),
]

# Evidence on a candidate and the settings of a project.
PROOFS = API + "specs/{pr_spec_mine}/candidates/{pr_cand_mine}/evidence"
FAR_PROOFS = API + "specs/{pr_spec_foreign}/candidates/{pr_cand_foreign}/evidence"
NEW_PROOF = "oe_product_specs_evidence"
SHARED_SETTINGS = API + "settings?project_id={shared}"
SHEET = {"evidence_type": " DataSheet ", "ref": " DS-1 ", "issuer": "ift Ü", "valid_until": "2027-05-01"}


def proof(name: str, body: object, path: str = PROOFS, expect: int = 200, **how) -> Case:
    rows = {f"INSERT {NEW_PROOF}": 1} if expect == 200 else {}
    how = {"who": "ann", "leaves": rows} | ({} if expect == 200 else {"by": "python"}) | how
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def kept(name: str, body: object, path: str = SHARED_SETTINGS, expect: int = 200, **how) -> Case:
    rows = {"UPDATE oe_projects_project": 1} if expect == 200 else {}
    how = {"who": "ann", "leaves": rows} | ({} if expect == 200 else {"by": "python"}) | how
    return Case(name, path, method="PUT", body=body, expect=expect, **how)


CASES += [
    proof("evidence", SHEET),
    proof("evidence, only its kind", {"evidence_type": "certificate"}),
    proof("evidence, nulls", {"evidence_type": "x", "issuer": None, "valid_until": None, "attachment_id": None}),
    proof("evidence with a file", {"evidence_type": "x", "attachment_id": "{pr_file_mine}"}),
    proof("evidence twice", {"evidence_type": "x"}, again=200, leaves={f"INSERT {NEW_PROOF}": 2}),
    proof("evidence at once", {"evidence_type": "x"}, together=3, statuses=(200,), leaves={f"INSERT {NEW_PROOF}": 3}),
    proof(
        "evidence with a file of another item", {"evidence_type": "x", "attachment_id": "{pr_file_foreign}"}, expect=400
    ),
    proof("evidence without a kind", {"evidence_type": "  "}, expect=422),
    proof("evidence with a bad day", {"evidence_type": "x", "valid_until": "soon"}, expect=422),
    proof(
        "evidence on a candidate of another spec",
        {"evidence_type": "x"},
        API + "specs/{pr_spec_mine}/candidates/{pr_cand_foreign}/evidence",
        404,
    ),
    proof("evidence on a foreign spec", {"evidence_type": "x"}, FAR_PROOFS, 404, by="rust"),
    proof("evidence as viewer", {"evidence_type": "x"}, expect=403, who="viewer"),
    kept(
        "save settings",
        {
            "price_unconfirmed_at_benchmark": False,
            "cutoff_stage": "design",
            "client_approval_threshold_pct": "3.50",
            "public_procurement": True,
        },
    ),
    kept("save settings, defaults", {}),
    kept("save a whole share", {"client_approval_threshold_pct": 100}),
    kept("save a third place", {"client_approval_threshold_pct": "2.005"}),
    kept("save settings twice", {}, again=200),
    kept("save settings of a project of ann", {}, API + "settings?project_id={mine}", who="admin"),
    kept("save a share above all", {"client_approval_threshold_pct": "100.01"}, expect=422),
    kept("save an unknown stage", {"cutoff_stage": "later"}, expect=422),
    kept("save settings as viewer", {}, SHARED_SETTINGS, 403, who="viewer"),
    kept("save settings from outside", {}, API + "settings?project_id={foreign}", 404, by="rust"),
]


BUILT = "9d5e0000-0000-4000-8000-0000000000{:02d}"
MODEL, ELEMENT, BILL_OF_MODEL, FROM_ASSEMBLY, BY_HAND, ASSEMBLY, LINE = (BUILT.format(i) for i in range(1, 8))


async def arrive(world: World) -> None:
    """A model element priced through an assembly and through a line typed by hand."""
    await leave(world)
    project = world.projects["mine"]
    await world.fill("oe_bim_model", id=MODEL, project_id=project, name="Spec model")
    await world.fill("oe_bim_element", id=ELEMENT, model_id=MODEL, stable_id="wall-1")
    await world.fill("oe_assemblies_assembly", id=ASSEMBLY, code="PS-ASM", name="Wall", unit="m2")
    await world.fill(
        "oe_assemblies_component", id=LINE, assembly_id=ASSEMBLY, description="Brick", unit="pcs", quantity="12.5"
    )
    await world.fill("oe_boq_boq", id=BILL_OF_MODEL, project_id=project, name="Spec bill")
    resources = [{"name": "Mortar", "type": "material", "unit": "kg", "quantity": 2.5}, {"name": None, "quantity": 0}]
    for row, ordinal, metadata in (
        (FROM_ASSEMBLY, "01", {"assembly_id": ASSEMBLY}),
        (BY_HAND, "02", {"resources": resources}),
    ):
        await world.fill(
            "oe_boq_position", id=row, boq_id=BILL_OF_MODEL, ordinal=ordinal, unit="m2", metadata=json.dumps(metadata)
        )
        await world.fill("oe_bim_boq_link", boq_position_id=row, bim_element_id=ELEMENT)


async def leave(world: World) -> None:
    await world.db.execute("DELETE FROM oe_boq_boq WHERE id = $1", BILL_OF_MODEL)
    await world.db.execute("DELETE FROM oe_bim_model WHERE id = $1", MODEL)
    await world.db.execute("DELETE FROM oe_assemblies_assembly WHERE id = $1", ASSEMBLY)


OF_PART = f"components/{LINE}/elements?project_id={{mine}}"
CASES += [
    case(
        "what an element is priced through",
        f"elements/{ELEMENT}/derived-items",
        check=lambda b: len(b["positions"]) == 2,
    ),
    case("an element of somebody else", f"elements/{ELEMENT}/derived-items", 404, who="stranger"),
    case("the elements of a position", f"positions/{BY_HAND}/elements", check=lambda b: b["stable_ids"] == ["wall-1"]),
    case("the elements of a component", OF_PART, check=lambda b: b["element_ids"] == [ELEMENT]),
    case("a component without a project", f"components/{LINE}/elements", 422, by="python"),
    case("a component that is not there", f"components/{MODEL}/elements?project_id={{mine}}", 404, by="python"),
]
