"""The packages of a delivery model with the state of what they are linked to, its decisions and catalogue."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import catalogues
from kit import Case, Reader, World

TABLES = [
    "oe_delivery_model_decision",
    "oe_delivery_model_package",
    "oe_delivery_model_model",
    "oe_delivery_model_option",
    "oe_delivery_model_criterion",
    "oe_delivery_model_score",
    "oe_delivery_model_ofi",
    "oe_delivery_model_contract_item",
    "oe_delivery_model_allocation",
]
API = "/api/v1/delivery-model/projects/"
SHARED = API + "{shared}/"
MINE = API + "{mine}/"
COMPANY = API + "{company}/"
NOBODY = "00000000-0000-4000-8000-000000000000"
HELD = "d2a7c1e4-6b3f-4a8d-9c15-7e40b2f8a651"
LARGE = [MINE + "packages", MINE + "decision", MINE + "decisions"]


def at(minute: int) -> datetime:
    return datetime(2026, 1, 5, 8, 0, 0, 120 if minute % 2 else 0, tzinfo=UTC) + timedelta(minutes=minute)


async def seed(world: World) -> None:
    ann, ben = world.people["ann"], world.people["ben"]

    async def model(project: str, **values: Any) -> None:
        fields = {"catalogue_source": "shipped", "catalogue_id": "neutral", "catalogue_version": 1, "status": "draft"}
        fields |= {"underground_risk_sharing": False, "owner_capability": "{}", "version": 1, **values}
        await world.add("oe_delivery_model_model", project_id=world.projects[project], **fields)

    async def decision(project: str, minute: int, **values: Any) -> str:
        fields = {"form_code": "design_build", "status": "proposed", "rationale": "", "snapshot": "{}"}
        fields |= {"owner_capability": "{}", "dispositions": "{}", "approval_source": "", "approval_blocked_reason": ""}
        fields |= {"created_at": at(minute), **values}
        return await world.add("oe_delivery_model_decision", project_id=world.projects[project], **fields)

    async def package(project: str, code: str, **values: Any) -> str:
        fields = {"title": f"Los „{code}“", "kind": "works", "designs": False, "builds": True, "supplies": False}
        fields |= {"manages": False, "party": "contractor", "contracting_party": "owner", "standard_form": ""}
        fields |= {"scope": "", "wbs_ref": "", "boq_ref": "", "status": "planned", "sort_order": 0, **values}
        return await world.add("oe_delivery_model_package", project_id=world.projects[project], code=code, **fields)

    async def contract(code: str, status: str, project: str = "mine") -> str:
        return await world.add(
            "oe_contracts_contract",
            project_id=world.projects[project],
            code=code,
            title="Vertrag",
            contract_type="gmp",
            counterparty_type="client",
            retention_release_event="handover",
            currency="EUR",
            retention_percent="0.00",
            total_value="0.00",
            terms="{}",
            status=status,
            metadata="{}",
        )

    await decision("shared", 1, status="superseded", form_code="traditional", snapshot="null")
    now = await decision(
        "shared",
        2,
        option_id=NOBODY,
        status="approved",
        rationale="Früher Beginn\n„Nord“",
        snapshot='{"weights": {"z": "1.50", "a": 2}, "scores": [1, 2.5], "b": null}',
        owner_capability='{"public_client": true, "funding_source": ""}',
        dispositions='{"P1": "keep"}',
        proposed_by=ann,
        proposed_at=at(3),
        approved_by=ann,
        approved_at=at(4),
        approval_source="governance",
        governance_ref_id=NOBODY,
        bound_revision_id=NOBODY,
        bound_content_hash="a" * 64,
        snapshot_hash="a" * 64,
        four_eyes=True,
        approval_blocked_reason="four_eyes",
    )
    await decision("shared", 5, supersedes_id=now, snapshot_hash="b" * 64, bound_content_hash="a" * 64, four_eyes=False)
    await decision("shared", 6, snapshot_hash="", bound_content_hash="a" * 64, four_eyes=True, proposed_by=ann)
    await decision("shared", 7, approved_by=ben, proposed_by=ann, four_eyes=True)
    await model("shared", current_decision_id=now)
    head = await package(
        "shared",
        "P2",
        sort_order=1,
        designs=True,
        manages=True,
        price_basis="gmp",
        standard_form="FIDIC Yellow",
        scope="Rohbau",
        wbs_ref="1.2",
        boq_ref="02",
        need_date="2026-05-01",
    )
    await package("shared", "P1", sort_order=2, parent_id=head, supplies=True, builds=False)
    await package("shared", "P0", sort_order=2, status="cancelled")
    await package("shared", "P3", sort_order=2, status="closed", link_kind="contract", link_id=NOBODY)
    await package("shared", "P4", sort_order=3, link_kind="rfq")
    await package("shared", "P5", sort_order=3, link_kind="odd", link_id=NOBODY)
    await package("shared", "P6", sort_order=3, link_kind="", link_id=NOBODY)
    for number, status in enumerate(["draft", "active", "under_negotiation"]):
        linked = await contract(f"DM-{number}", status)
        await package("shared", f"P7-{number}", sort_order=4, link_kind="contract", link_id=linked)
    for number, source in enumerate([None, "tendering"]):
        bids = await world.fill(
            "oe_bid_management_package",
            project_id=world.projects["foreign"],
            code=f"DM-{number}",
            title="Rohbau",
            status="awarded",
            legacy_source=source,
        )
        await package("shared", f"P8-{number}", sort_order=5, link_kind="bid_package", link_id=bids)
    for project in ("own", "company", "foreign"):
        approved = await decision(project, 1, status="approved")
        await model(project, current_decision_id=approved, selected_form_code="design_build")
        await package(project, "P1")
    # Reopened without a change request, so that nothing is waited for.
    await model(
        "archived",
        status="under_evaluation",
        current_decision_id=await decision("archived", 1),
        selected_form_code="design_build",
    )
    chosen = None
    for number in range(min(world.scale, 5000)):
        chosen = await decision("mine", number, snapshot='{"rows": [' + ", ".join(['{"a": "1.00"}'] * 5) + "]}")
        await package("mine", f"M{number:05}", designs=number % 2 == 0, sort_order=number % 3)
    await model("mine", current_decision_id=chosen)
    world.objects["chosen"] = chosen

    world.objects["head_shared"] = head

    # One row of every kind a write names, in each project the general cases open. The packages are
    # cancelled, so that the plan the reads show stays as it is.
    for name in ("shared", "own", "company", "foreign", "archived"):
        target = await package(name, "W1", status="cancelled")
        world.objects[f"package_{name}"] = target
        if name == "own":
            # The copy of a package that tendering still writes: nothing can be linked to it.
            world.objects["copy_own"] = await world.fill(
                "oe_bid_management_package",
                project_id=world.projects[name],
                code="DM-W-COPY",
                title="Rohbau",
                status="draft",
                legacy_source="tendering",
            )
        linked = await contract(f"DM-W-{name}", "draft", name)
        world.objects[f"contract_{name}"] = linked
        world.objects[f"linked_{name}"] = await package(
            name, "W2", status="cancelled", link_kind="contract", link_id=linked
        )
        project = world.projects[name]
        option = await world.fill(
            "oe_delivery_model_option", project_id=project, form_code="traditional", overrides="{}", notes=""
        )
        world.objects[f"option_{name}"] = option
        criterion = await world.fill("oe_delivery_model_criterion", project_id=project, code="speed")
        await world.fill(
            "oe_delivery_model_score", project_id=project, option_id=option, criterion_id=criterion, score=3
        )
        world.objects[f"ofi_{name}"] = await world.fill("oe_delivery_model_ofi", project_id=project, code="O1")
        world.objects[f"routed_{name}"] = await world.fill(
            "oe_delivery_model_ofi", project_id=project, code="O3", procurement_route="rfq", status="route_set"
        )
        for kind, status in (("item", "draft"), ("signed", "signed")):
            world.objects[f"{kind}_{name}"] = await world.fill(
                "oe_delivery_model_contract_item",
                project_id=project,
                code=f"C-{kind}",
                group_code="a",
                kind_code="b",
                status=status,
            )

    await supplied(world, head)
    await agreed(world, head)
    await weighed(world)
    await allocated(world)


async def supplied(world: World, head: str) -> None:
    """Items of the shared project with a link of each kind, and every finding of rules 10 and 11."""
    project = world.projects["shared"]

    async def item(code: str, **values: Any) -> str:
        return await world.fill("oe_delivery_model_ofi", project_id=project, code=code, package_id=head, **values)

    # The records behind the links sit in the foreign project: the lists of their own modules count
    # the rows of "shared", and the list here reads a link wherever it is.
    elsewhere = world.projects["foreign"]

    async def order(code: str, **values: Any) -> str:
        return await world.fill("oe_procurement_po", project_id=elsewhere, po_number=code, **values)

    rfq = await world.fill("oe_rfq_rfq", project_id=elsewhere, status="issued", rfq_number="DM-RFQ-1")
    world.objects["rfq_company"] = await world.fill(
        "oe_rfq_rfq", project_id=world.projects["company"], status="issued", rfq_number="DM-RFQ-2"
    )
    late = await order("DM-PO-1", status="issued", delivery_date="2026-06-01")
    bare = await order("DM-PO-2", status="draft")
    asked = await world.fill(
        "oe_procurement_requisition", project_id=elsewhere, status="approved", estimated_delivery_date="2026-04-30"
    )
    await item("S1", description="Aufzug „Nord“", procurement_route="rfq", link_kind="rfq", link_id=rfq)
    await item(
        "S2",
        item_kind="material",
        procurement_route="purchase_order",
        link_kind="purchase_order",
        link_id=late,
        status="ordered",
        expected_delivery_date="2026-04-01",
        need_by_date="2026-04-15",
        enquiry_date="2026-01-10",
        lead_time_days=60,
        schedule_activity_id=NOBODY,
    )
    await item(
        "S3",
        procurement_route="purchase_order",
        link_kind="purchase_order",
        link_id=bare,
        expected_delivery_date="2026-07-01",
    )
    await item("S4", procurement_route="requisition", link_kind="requisition", link_id=asked, install_by="owner")
    await item("S5", procurement_route="requisition", link_kind="requisition", link_id=NOBODY)
    await item("S6", status="delivered", expected_delivery_date="2027-01-01")


async def agreed(world: World, head: str) -> None:
    """Agreements of the shared project that break each rule, on a chosen form with two price bases."""
    project = world.projects["shared"]
    await world.db.execute(
        "UPDATE oe_delivery_model_model SET selected_form_code = 'design_build' WHERE project_id = $1", project
    )

    async def agreement(code: str, group: str, kind: str, **values: Any) -> None:
        await world.fill(
            "oe_delivery_model_contract_item",
            project_id=project,
            code=code,
            group_code=group,
            kind_code=kind,
            **values,
        )

    await agreement(
        "A1",
        "contract_form",
        "construction_contract",
        title="Werkvertrag „Rohbau“",
        counterparty="Bau AG",
        package_id=head,
        status="agreed",
        reference="V-7",
        start_date="2026-03-01",
        end_date="2026-02-01",
        price_basis="remeasure",
        notes="Zeile 1\nZeile 2",
    )
    await agreement("A2", "contract_form", "design_build_contract", price_basis="gmp", counterparty=" ")
    await agreement("partner_structure", "partner_structure", "joint_venture", share_percent="55.50")
    await agreement("J2", "partner_structure", "consortium", share_percent="30", status="signed")
    await agreement("J3", "partner_structure", "consortium", share_percent="40", status="terminated")


async def weighed(world: World) -> None:
    """Two forms of the catalogue in the shared project, one scored on every criterion and one not."""
    project = world.projects["shared"]

    async def criterion(code: str, weight: str, order: int) -> str:
        return await world.fill(
            "oe_delivery_model_criterion", project_id=project, code=code, weight=Decimal(weight), sort_order=order
        )

    async def option(form: str, order: int, **values: Any) -> str:
        fields = {"overrides": "{}", "notes": "", "sort_order": order, **values}
        return await world.fill("oe_delivery_model_option", project_id=project, form_code=form, **fields)

    async def score(option_id: str, criterion_id: str, value: int, minute: int) -> None:
        await world.fill(
            "oe_delivery_model_score",
            project_id=project,
            option_id=option_id,
            criterion_id=criterion_id,
            score=value,
            rationale="Weil „so“" if value == 4 else "",
            created_at=at(minute),
        )

    cost = await criterion("cost_certainty_at_award", "60", 1)
    time = await criterion("time_to_start", "39.5", 2)
    built = await option(
        "design_build", 1, notes="Erste Wahl", overrides='{"self_performs": true, "allowed_price_bases": ["gmp"]}'
    )
    managed = await option("cm_at_risk", 2)
    speed = await world.db.fetchval(
        "SELECT id FROM oe_delivery_model_criterion WHERE project_id = $1 AND code = 'speed'", project
    )
    await world.db.execute("UPDATE oe_delivery_model_criterion SET weight = 0.5 WHERE id = $1", speed)
    for minute, (chosen, criterion_id, value) in enumerate(
        [(built, cost, 4), (built, time, 3), (built, speed, 3), (managed, cost, 2), (managed, speed, 5)]
    ):
        await score(chosen, criterion_id, value, minute)
    world.objects["built"], world.objects["managed"] = built, managed


async def allocated(world: World) -> None:
    """Allocations of the shared project that break each rule of the matrix, and one of no category."""

    async def allocation(category: str, **values: Any) -> None:
        fields = {"party": "owner", "basis": "contract", "shares": "{}", "rationale": "", "risk_item_ids": "[]"}
        await world.fill(
            "oe_delivery_model_allocation",
            project_id=world.projects["shared"],
            category_code=category,
            **fields | values,
        )

    await allocation("design_errors")
    await allocation(
        "ground_conditions", party="shared", shares='{"owner": "60", "contractor": "40"}', rationale="Baugrund"
    )
    await allocation("price_escalation", party=None, not_applicable=True)
    await allocation(
        "schedule_delay", party="contractor", status="confirmed", confirmed_by=world.people["ann"], confirmed_at=at(1)
    )
    await allocation("permits_approval", party="nobody")
    await allocation("old_category", risk_item_ids=f'["{NOBODY}"]', status="link_missing")


def state(status: str, change_request: str | None = None) -> Callable[[World], Awaitable[None]]:
    async def change(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_delivery_model_model SET status = $1, change_request_id = $2 WHERE project_id = $3",
            status,
            change_request,
            world.projects["company"],
        )

    return change


EMPTY = [
    Case("no model, packages", SHARED + "packages", expect=404, by="python"),
    Case("no decisions", SHARED + "decisions", check=lambda body: body["items"] == [] and body["limit"] == 0),
    Case("no current decision", SHARED + "decision", expect=404, by="python"),
]
CASES = [
    Case(
        "packages",
        SHARED + "packages",
        check=lambda body: (
            [row["effective_status"] for row in body["items"]]
            == ["planned", "planned", "closed", "planned", "planned", "planned", "planned", "awarded", "in_procurement"]
            + ["awarded", "planned"]
        ),
    ),
    Case("who designs", SHARED + "packages?designs=true", check=lambda body: body["total"] == 1),
    Case(
        "who supplies without building",
        SHARED + "packages?supplies=1&builds=false&designs=0",
        check=lambda body: body["total"] == 1,
    ),
    Case("packages by a word that is no flag", SHARED + "packages?designs=maybe", expect=422, by="python"),
    Case("packages, stranger", SHARED + "packages", who="stranger", expect=404),
    Case("packages of nothing", API + NOBODY + "/packages", expect=404),
    Case(
        "decisions",
        SHARED + "decisions",
        check=lambda body: (
            [row["record_matches_bound_revision"] for row in body["items"]] == [None, None, False, True, None]
            and [row["four_eyes_violated"] for row in body["items"]] == [False, False, False, True, False]
        ),
    ),
    Case("decisions, viewer", SHARED + "decisions", who="viewer"),
    Case("decisions, stranger", SHARED + "decisions", who="stranger", expect=404),
    Case("decisions while one waits", COMPANY + "decisions", who="ben", by="python", before=state("proposed")),
    Case("packages while a decision waits", COMPANY + "packages", who="ben", check=lambda body: body["total"] == 1),
    Case(
        "decisions while a change request waits",
        COMPANY + "decisions",
        who="ben",
        by="python",
        before=state("reopened", NOBODY),
    ),
    Case("decisions when nothing is waited for", COMPANY + "decisions", who="ben", before=state("binding")),
    Case("decisions under evaluation", API + "{archived}/decisions", who="lead", check=lambda body: body["total"] == 1),
    Case("current decision", SHARED + "decision", check=lambda body: body["is_current"] and body["four_eyes_violated"]),
    Case("current decision, stranger", SHARED + "decision", who="stranger", expect=404),
]
PINNED = API + "{}/catalogue"


def worded(language: str) -> Callable[[Any], bool]:
    return lambda body: all(list(entry["labels"]) == [language] for entry in (body, *body["forms"]))


CASES += [
    Case("catalogue", SHARED + "catalogue", check=worded("en")),
    Case("catalogue, German", SHARED + "catalogue", headers={"Accept-Language": "de"}, check=worded("de")),
    Case("catalogue, Arabic", SHARED + "catalogue", headers={"Accept-Language": "ar"}),
    Case("catalogue, stranger", SHARED + "catalogue", who="stranger", expect=404),
    *catalogues.pinned("oe_delivery_model_model", PINNED, 404),
]

# ── writes ────────────────────────────────────────────────────────────────

P = API + "{project_id}/"
ROWS = {
    "PATCH packages/{package_id}": "package",
    "DELETE packages/{package_id}": "package",
    "POST packages/{package_id}/status": "package",
    "PUT packages/{package_id}/link": "package",
    "DELETE packages/{package_id}/link": "package",
    "DELETE options/{option_id}": "option",
    "DELETE ofi/{ofi_id}": "ofi",
    "DELETE contract-items/{item_id}": "item",
    "PATCH ofi/{ofi_id}": "ofi",
    "PUT ofi/{ofi_id}/route": "ofi",
    "POST ofi/{ofi_id}/status": "routed",
    "PATCH contract-items/{item_id}": "item",
    "PATCH options/{option_id}": "option",
}
_MANAGERS = Reader(("manager", "lead", "clerk", "stranger", "superuser"), refused=403)


def declared(write: str) -> str:
    method, tail = write.split(" ")
    return f"{method} {P}{tail}"


def filled(write: str, prefix: str, suffix: str) -> str:
    """The path of a row write with the row of one project in it."""
    tail = write.split(" ")[1]
    start, rest = tail.split("{", 1)
    return prefix + start + "{" + ROWS[write] + suffix + "}" + rest.split("}", 1)[1]


_OPTIONS = ["POST options", "PATCH criteria", "PUT scores", "POST scores/prefill"]
_ALLOCATIONS = ["PUT allocations/{category_code}", "POST allocations/confirm"]
_MODEL = ["PUT model", "PATCH model", "POST decision/withdraw", "POST model/reopen", "POST model/reopen/close"]
RECORDS = {declared(write): filled(write, P, "_shared") for write in ROWS}
BASE = {declared(write): filled(write, SHARED, "_shared") for write in ROWS}
_ADDED = ["POST packages", "POST ofi", "POST contract-items"]
READERS = {declared(write): _MANAGERS for write in [*ROWS, *_ADDED, *_OPTIONS, *_ALLOCATIONS, *_MODEL]}
BODY = {
    "POST " + P + "packages": {"code": "N1", "title": "Neu", "kind": "design"},
    "PATCH " + P + "packages/{package_id}": {"title": "Umbenannt"},
    "POST " + P + "packages/{package_id}/status": {"status": "planned"},
    "PUT " + P + "packages/{package_id}/link": {"link_kind": "contract", "link_id": "{contract_shared}"},
    "POST " + P + "ofi": {"code": "N1", "description": "Pumpe"},
    "PATCH " + P + "ofi/{ofi_id}": {"description": "Umbenannt"},
    "PUT " + P + "ofi/{ofi_id}/route": {"procurement_route": "framework"},
    "POST " + P + "ofi/{ofi_id}/status": {"status": "ordered"},
    "POST " + P + "contract-items": {"code": "N1", "group_code": "land_tenure", "kind_code": "purchase"},
    "PATCH " + P + "contract-items/{item_id}": {"title": "Umbenannt"},
    "POST " + P + "options": {"form_code": "turnkey_epc"},
    "PATCH " + P + "options/{option_id}": {"notes": "Neu"},
    "PATCH " + P + "criteria": {"weights": {"speed": "10"}},
    "PUT " + P + "scores": {"scores": []},
    "PUT " + P + "allocations/{category_code}": {"party": "contractor"},
    "POST " + P + "allocations/confirm": {},
    "PUT " + P + "model": {},
    "PATCH " + P + "model": {},
    "POST " + P + "model/reopen": {"reason": "x"},
}
RECORDS["PUT " + P + "allocations/{category_code}"] = P + "allocations/design_errors"
BASE["PUT " + P + "allocations/{category_code}"] = SHARED + "allocations/design_errors"


# What is there to move differs by project, so the general cases are refused and the named ones answer.
READERS |= {declared(write): Reader((), refused=409, admin=False) for write in ("PUT model", "POST decision/withdraw")}
READERS |= {declared(write): Reader((), refused=409, admin=False) for write in _MODEL[3:]}
READERS[declared("POST packages/derive")] = Reader(_MANAGERS.who, refused=403, owner=True)


def write(name: str, method: str, tail: str, body=None, expect: int = 200, who: str = "manager", **how) -> Case:
    how.setdefault("by", "rust" if expect < 300 else "python")
    if expect >= 300:
        how.setdefault("leaves", {})
    return Case(name, SHARED + tail, method=method, body=body, expect=expect, who=who, **how)


PACKAGE, LOG = "oe_delivery_model_package", "oe_activity_log"


def changed(kind: str, table: str = PACKAGE) -> dict[str, int]:
    return {f"{kind} {table}": 1, f"INSERT {LOG}": 1}


NEW = {"code": "N1", "title": "Neu", "kind": "design"}
ONE, LINKED = "packages/{package_shared}", "packages/{linked_shared}"
FULL = {
    "code": " N.2-a ",
    "title": "Planung „Süd“",
    "kind": "design_and_construction",
    "designs": True,
    "builds": True,
    "manages": False,
    "party": "designer",
    "contracting_party": "manager",
    "price_basis": "lump_sum",
    "standard_form": "NEC4",
    "parent_id": "{package_shared}",
    "scope": "Alles\nund mehr",
    "wbs_ref": "1.1",
    "boq_ref": "01",
    "need_date": "2026-09-30",
}

CASES += [
    Case("catalogues", "/api/v1/delivery-model/catalogues", check=lambda body: body["total"] >= 1),
    Case("catalogues, viewer", "/api/v1/delivery-model/catalogues", who="viewer"),
    write(
        "add a package",
        "POST",
        "packages",
        NEW,
        201,
        leaves=changed("INSERT"),
        check=lambda body: body["status"] == "planned" and body["link"] is None and body["party"] == "contractor",
    ),
    write(
        "add a package with everything",
        "POST",
        "packages",
        FULL,
        201,
        leaves=changed("INSERT"),
        check=lambda body: body["code"] == "N.2-a" and body["need_date"] == "2026-09-30",
    ),
    write("add a package with a code twice", "POST", "packages", {**NEW, "code": "P1"}, 409),
    write("add a package, code with a space", "POST", "packages", {**NEW, "code": "N 1"}, 422),
    write("add a package, unknown party", "POST", "packages", {**NEW, "party": "nobody"}, 422),
    write("add a package, unknown kind", "POST", "packages", {**NEW, "kind": "magic"}, 422),
    write("add a package, unknown field", "POST", "packages", {**NEW, "status": "closed"}, 422),
    write("add a package under one of another project", "POST", "packages", {**NEW, "parent_id": "{package_own}"}, 422),
    write("add a package as editor", "POST", "packages", NEW, 403, "ann"),
    write(
        "change a package",
        "PATCH",
        ONE,
        {"title": "Neu", "designs": True, "party": "supplier", "price_basis": "gmp", "sort_order": 9},
        leaves=changed("UPDATE"),
    ),
    write(
        "change a package to what it is",
        "PATCH",
        ONE,
        {"builds": True, "price_basis": None, "sort_order": 0},
        leaves={f"INSERT {LOG}": 1},
    ),
    write("change a package, nothing sent", "PATCH", ONE, {}, leaves={f"INSERT {LOG}": 1}),
    write("change a package, null title", "PATCH", ONE, {"title": None}, 422),
    write("change a package, its own parent", "PATCH", ONE, {"parent_id": "{package_shared}"}, 422),
    write("change a package, unknown party", "PATCH", ONE, {"party": "nobody"}, 422),
    write("change a package of another project", "PATCH", "packages/{package_own}", {"title": "X"}, 404),
    write("remove a package", "DELETE", ONE, expect=204, leaves=changed("DELETE")),
    write("remove a linked package", "DELETE", LINKED, expect=409),
    write("remove a package with children", "DELETE", "packages/{head_shared}", expect=409),
    write("remove a package of another project", "DELETE", "packages/{package_own}", expect=404),
    write("reinstate a package", "POST", ONE + "/status", {"status": "planned"}, leaves=changed("UPDATE")),
    write("close a cancelled package", "POST", ONE + "/status", {"status": "closed"}, 409),
    write("cancel a cancelled package", "POST", ONE + "/status", {"status": "cancelled"}, 409),
    write("package state unknown", "POST", ONE + "/status", {"status": "awarded"}, 422),
    write("state of a package of another project", "POST", "packages/{package_own}/status", {"status": "planned"}, 404),
    write(
        "link a package",
        "PUT",
        ONE + "/link",
        {"link_kind": "contract", "link_id": "{contract_shared}"},
        leaves=changed("UPDATE"),
        check=lambda body: body["link"]["status"] == "draft" and body["link"]["missing"] is False,
    ),
    write(
        "link to what is linked",
        "PUT",
        LINKED + "/link",
        {"link_kind": "contract", "link_id": "{contract_shared}"},
        leaves={f"INSERT {LOG}": 1},
    ),
    write(
        "link to another project",
        "PUT",
        ONE + "/link",
        {"link_kind": "contract", "link_id": "{contract_own}"},
        404,
    ),
    write("link of unknown kind", "PUT", ONE + "/link", {"link_kind": "letter", "link_id": "{contract_shared}"}, 422),
    Case(
        "link to the copy of a package",
        API + "{own}/packages/{package_own}/link",
        who="admin",
        method="PUT",
        body={"link_kind": "bid_package", "link_id": "{copy_own}"},
        expect=404,
        by="python",
        leaves={},
    ),
    write("unlink a package", "DELETE", LINKED + "/link", leaves=changed("UPDATE")),
    write("unlink a package without a link", "DELETE", ONE + "/link", leaves={f"INSERT {LOG}": 1}),
    write("unlink a package of another project", "DELETE", "packages/{linked_own}/link", expect=404),
    write(
        "remove an option",
        "DELETE",
        "options/{option_shared}",
        expect=204,
        leaves={**changed("DELETE", "oe_delivery_model_option"), "DELETE oe_delivery_model_score": 1},
    ),
    write("remove an option of another project", "DELETE", "options/{option_own}", expect=404),
    write(
        "remove an item of supply",
        "DELETE",
        "ofi/{ofi_shared}",
        expect=204,
        leaves=changed("DELETE", "oe_delivery_model_ofi"),
    ),
    write("remove an item of supply of another project", "DELETE", "ofi/{ofi_own}", expect=404),
    write(
        "remove an agreement",
        "DELETE",
        "contract-items/{item_shared}",
        expect=204,
        leaves=changed("DELETE", "oe_delivery_model_contract_item"),
    ),
    write("remove a signed agreement", "DELETE", "contract-items/{signed_shared}", expect=409),
    write("remove an agreement of another project", "DELETE", "contract-items/{item_own}", expect=404),
]


def findings(body: Any) -> dict[str, list[str]]:
    return {row["code"]: [finding["code"] for finding in row["findings"]] for row in body["items"]}


OFI, AGREEMENT = "oe_delivery_model_ofi", "oe_delivery_model_contract_item"
SUPPLY = {
    "code": " N.1 ",
    "description": "Pumpe „West“\nzwei",
    "item_kind": "service",
    "install_by": "package",
    "package_id": "{head_shared}",
    "need_by_date": "2026-03-01",
    "expected_delivery_date": "2026-06-30",
    "enquiry_date": "2026-01-01",
    "lead_time_days": 45,
    "schedule_activity_id": NOBODY,
    "plant_item_id": None,
}
AGREED = {
    "code": "N.2",
    "group_code": "contract_form",
    "kind_code": "consultant_agreement",
    "title": " Planervertrag ",
    "counterparty": "Büro",
    "package_id": "{head_shared}",
    "status": "signed",
    "reference": "R-1",
    "start_date": "2026-02-01",
    "end_date": "2026-12-31",
    "price_basis": "target_cost",
    "notes": "Eins",
}
MOVED = "ofi/{routed_shared}"

CASES += [
    Case(
        "items of supply",
        SHARED + "ofi",
        check=lambda body: (
            findings(body)["S2"] == ["ofi_late_for_installer"]
            and findings(body)["S4"] == []
            and findings(body)["O1"] == ["ofi_without_route"]
        ),
    ),
    Case("items of supply, viewer", SHARED + "ofi", who="viewer"),
    Case("items of supply, stranger", SHARED + "ofi", who="stranger", expect=404),
    Case("items of supply with one of the register", API + "{own}/ofi", who="admin"),
    write(
        "add an item of supply",
        "POST",
        "ofi",
        SUPPLY,
        201,
        leaves=changed("INSERT", OFI),
        check=lambda body: body["code"] == "N.1" and body["status"] == "identified" and body["link"] is None,
    ),
    write("add an item of supply, code twice", "POST", "ofi", {"code": "S1", "description": "x"}, 409),
    write(
        "add an item for a package of another project",
        "POST",
        "ofi",
        {"code": "N1", "description": "x", "package_id": "{package_own}"},
        404,
    ),
    write("add an item without a description", "POST", "ofi", {"code": "N1"}, 422),
    write("add an item, unknown kind", "POST", "ofi", {"code": "N1", "description": "x", "item_kind": "luck"}, 422),
    write("add an item of supply as editor", "POST", "ofi", {"code": "N1", "description": "x"}, 403, "ann"),
    write(
        "change an item of supply",
        "PATCH",
        "ofi/{ofi_shared}",
        {"description": "Neu", "install_by": "owner", "package_id": "{head_shared}", "lead_time_days": 3},
        leaves=changed("UPDATE", OFI),
    ),
    write(
        "change an item of supply to what it is",
        "PATCH",
        "ofi/{ofi_shared}",
        {"install_by": "package", "package_id": None, "need_by_date": None},
        leaves={f"INSERT {LOG}": 1},
    ),
    write("change an item of supply, null kind", "PATCH", "ofi/{ofi_shared}", {"item_kind": None}, 422),
    write("change an item of supply of another project", "PATCH", "ofi/{ofi_own}", {"description": "x"}, 404),
    Case(
        "route an item to an enquiry",
        API + "{company}/ofi/{ofi_company}/route",
        who="admin",
        method="PUT",
        body={"procurement_route": "rfq", "link_kind": "rfq", "link_id": "{rfq_company}"},
        leaves={f"UPDATE {OFI}": 1, f"INSERT {LOG}": 2},
        check=lambda body: body["status"] == "route_set" and body["link"]["status"] == "issued",
    ),
    write(
        "take the route away",
        "PUT",
        MOVED + "/route",
        {"procurement_route": "none_yet"},
        leaves={f"UPDATE {OFI}": 1, f"INSERT {LOG}": 2},
        check=lambda body: body["status"] == "identified",
    ),
    write(
        "route to the route it has",
        "PUT",
        MOVED + "/route",
        {"procurement_route": "rfq"},
        leaves={f"INSERT {LOG}": 1},
    ),
    write(
        "route with half a link",
        "PUT",
        MOVED + "/route",
        {"procurement_route": "rfq", "link_kind": "rfq"},
        422,
    ),
    write(
        "route to an enquiry of another project",
        "PUT",
        MOVED + "/route",
        {"procurement_route": "rfq", "link_kind": "rfq", "link_id": "{rfq_company}"},
        404,
    ),
    write("unknown route", "PUT", MOVED + "/route", {"procurement_route": "magic"}, 422),
    write(
        "order an item",
        "POST",
        MOVED + "/status",
        {"status": "ordered"},
        leaves=changed("UPDATE", OFI),
        check=lambda body: body["status"] == "ordered",
    ),
    write("order an item without a route", "POST", "ofi/{ofi_shared}/status", {"status": "ordered"}, 422),
    write("deliver what is not ordered", "POST", MOVED + "/status", {"status": "delivered"}, 409),
    write("item state as it is", "POST", MOVED + "/status", {"status": "route_set"}, 409),
    write("item state of another project", "POST", "ofi/{routed_own}/status", {"status": "ordered"}, 404),
    Case(
        "agreements",
        SHARED + "contract-items",
        check=lambda body: (
            findings(body)["A1"] == ["contract_item_dates_invalid", "contract_form_price_basis_inconsistent"]
            and findings(body)["partner_structure"] == ["partner_shares_not_100"]
            and findings(body)["C-signed"] == ["contract_item_kind_unknown", "contract_item_without_counterparty"]
        ),
    ),
    Case("agreements, viewer", SHARED + "contract-items", who="viewer"),
    Case("agreements, stranger", SHARED + "contract-items", who="stranger", expect=404),
    write(
        "add an agreement",
        "POST",
        "contract-items",
        AGREED,
        201,
        leaves=changed("INSERT", AGREEMENT),
        check=lambda body: body["kind_known"] and body["title"] == "Planervertrag",
    ),
    write(
        "add a partner with a share",
        "POST",
        "contract-items",
        {"code": "N3", "group_code": "partner_structure", "kind_code": "consortium", "share_percent": "14.5"},
        201,
        leaves=changed("INSERT", AGREEMENT),
    ),
    write("add an agreement, code twice", "POST", "contract-items", {**AGREED, "code": "A1"}, 409),
    write("add an agreement, unknown kind", "POST", "contract-items", {**AGREED, "kind_code": "purchase"}, 422),
    write("add a share to a land deal", "POST", "contract-items", {**AGREED, "share_percent": "10"}, 422),
    write("add a share as a number", "POST", "contract-items", {**AGREED, "share_percent": 10.5}, 422),
    write(
        "add an agreement for a package of another project",
        "POST",
        "contract-items",
        {**AGREED, "package_id": "{package_own}"},
        404,
    ),
    write(
        "change an agreement",
        "PATCH",
        "contract-items/{item_shared}",
        {"title": "Neu", "status": "negotiating", "end_date": "2026-10-10", "counterparty": " Amt "},
        leaves=changed("UPDATE", AGREEMENT),
    ),
    write(
        "change a signed agreement",
        "PATCH",
        "contract-items/{signed_shared}",
        {"notes": "Nachtrag"},
        leaves=changed("UPDATE", AGREEMENT),
    ),
    write(
        "change an agreement to what it is",
        "PATCH",
        "contract-items/{item_shared}",
        {"status": "draft", "price_basis": None},
        leaves={f"INSERT {LOG}": 1},
    ),
    write("change an agreement, unknown kind", "PATCH", "contract-items/{item_shared}", {"kind_code": "zz"}, 422),
    write("give a price basis to another group", "PATCH", "contract-items/{item_shared}", {"price_basis": "gmp"}, 422),
    write("change an agreement, null title", "PATCH", "contract-items/{item_shared}", {"title": None}, 422),
    write("change an agreement of another project", "PATCH", "contract-items/{item_own}", {"title": "x"}, 404),
]


OPTION, SCORE = "oe_delivery_model_option", "oe_delivery_model_score"
CRITERION, MODEL = "oe_delivery_model_criterion", "oe_delivery_model_model"


def totals(body: Any) -> dict[str, str | None]:
    return {row["form_code"]: row["weighted_total"] for row in body["options"]}


def cell(option: str, criterion: str, score: Any, **more: Any) -> dict[str, Any]:
    return {"option_id": option, "criterion_code": criterion, "score": score, **more}


CASES += [
    Case(
        "comparison",
        SHARED + "comparison",
        check=lambda body: (
            totals(body) == {"traditional": None, "design_build": "3.60", "cm_at_risk": None}
            and body["weights_total"] == "100.0000"
            and body["options"][1]["form"]["self_performs"] is True
            and body["options"][1]["customised"] == ["allowed_price_bases", "self_performs"]
        ),
    ),
    Case("comparison, German", SHARED + "comparison", headers={"Accept-Language": "de"}),
    Case("comparison, stranger", SHARED + "comparison", who="stranger", expect=404),
    Case("options", SHARED + "options", check=lambda body: body["total"] == 3 and body["items"][0]["form"] is None),
    Case("options, viewer", SHARED + "options", who="viewer"),
    Case("criteria", SHARED + "criteria", check=lambda body: body["weights_total"] == "100.0000"),
    Case("criteria, stranger", SHARED + "criteria", who="stranger", expect=404),
    write(
        "add an option",
        "POST",
        "options",
        {"form_code": "alliance_ipd", "notes": " Gemeinsam ", "overrides": {}},
        201,
        leaves={f"INSERT {OPTION}": 1, f"UPDATE {MODEL}": 1, f"INSERT {LOG}": 2},
        check=lambda body: body["notes"] == "Gemeinsam",
    ),
    write("add an option twice", "POST", "options", {"form_code": "design_build"}, 409),
    write("add an option of no known form", "POST", "options", {"form_code": "magic"}, 422),
    write(
        "add an option with a change of the form",
        "POST",
        "options",
        {"form_code": "alliance_ipd", "overrides": {"self_performs": False}},
        201,
        by="python",
    ),
    write("add an option as editor", "POST", "options", {"form_code": "alliance_ipd"}, 403, "ann"),
    write(
        "change an option",
        "PATCH",
        "options/{built}",
        {"notes": "Neu", "sort_order": 7},
        leaves=changed("UPDATE", OPTION),
        check=lambda body: body["overrides"]["self_performs"] is True,
    ),
    write(
        "change an option to what it is",
        "PATCH",
        "options/{built}",
        {"notes": "Erste Wahl"},
        leaves={f"INSERT {LOG}": 1},
    ),
    write("change an option, null notes", "PATCH", "options/{built}", {"notes": None}, 422),
    write("change an option of another project", "PATCH", "options/{option_own}", {"notes": "x"}, 404),
    write(
        "change weights",
        "PATCH",
        "criteria",
        {"weights": {"time_to_start": "39", "speed": "1.00"}},
        leaves={f"UPDATE {CRITERION}": 2, f"INSERT {LOG}": 1},
        check=lambda body: (
            [float(row["weight"]) for row in body["items"]] == [1, 60, 39] and float(body["weights_total"]) == 100
        ),
    ),
    write(
        "change weights to what they are",
        "PATCH",
        "criteria",
        {"weights": {"cost_certainty_at_award": "60"}},
        leaves={f"INSERT {LOG}": 1},
    ),
    write("weigh an unknown criterion", "PATCH", "criteria", {"weights": {"luck": "1"}}, 422),
    write("weight above a hundred", "PATCH", "criteria", {"weights": {"speed": "101"}}, 422),
    write("weight with five places", "PATCH", "criteria", {"weights": {"speed": "1.00001"}}, 422),
    write("weight as a number", "PATCH", "criteria", {"weights": {"speed": 1.5}}, 422),
    write(
        "score the options",
        "PUT",
        "scores",
        {
            "scores": [
                cell("{managed}", "time_to_start", 4, rationale=" Schnell "),
                cell("{built}", "cost_certainty_at_award", 5),
            ]
        },
        leaves={f"INSERT {SCORE}": 1, f"UPDATE {SCORE}": 1, f"INSERT {LOG}": 1},
        check=lambda body: totals(body)["cm_at_risk"] is not None,
    ),
    write("score of six", "PUT", "scores", {"scores": [cell("{built}", "speed", 6)]}, 422),
    write("score an unknown criterion", "PUT", "scores", {"scores": [cell("{built}", "luck", 1)]}, 422),
    write("score an option of another project", "PUT", "scores", {"scores": [cell("{option_own}", "speed", 1)]}, 404),
    write(
        "fill the empty scores",
        "POST",
        "scores/prefill",
        leaves={f"INSERT {SCORE}": 1, f"INSERT {LOG}": 1},
        check=lambda body: totals(body)["cm_at_risk"] is not None,
    ),
]


ALLOCATION = "oe_delivery_model_allocation"


def cells(body: Any) -> dict[str, list[str]]:
    return {row["category_code"]: [finding["code"] for finding in row["findings"]] for row in body["items"]}


def held(body: Any, category: str) -> Any:
    return next(row["allocation"] for row in body["items"] if row["category_code"] == category)


async def no_chosen_form(world: World) -> None:
    await world.db.execute(
        "UPDATE oe_delivery_model_model SET selected_form_code = NULL WHERE project_id = $1", world.projects["shared"]
    )


CASES += [
    Case(
        "allocations",
        SHARED + "allocations",
        check=lambda body: (
            body["form_code"] == "design_build"
            and cells(body)["design_errors"] == ["deviation_needs_rationale", "allocation_inconsistent_with_form"]
            and cells(body)["ground_conditions"] == ["shared_needs_basis", "allocation_deviates_from_default"]
            and cells(body)["price_escalation"] == ["not_applicable_needs_rationale"]
            and cells(body)["permits_approval"] == ["party_unknown"]
            and cells(body)["insurance"] == ["risk_unallocated"]
            and [row["category_code"] for row in body["orphans"]] == ["old_category"]
        ),
    ),
    Case("allocations, viewer", SHARED + "allocations", who="viewer"),
    Case("allocations, stranger", SHARED + "allocations", who="stranger", expect=404),
    write(
        "allocate a risk",
        "PUT",
        "allocations/insurance",
        {"party": "insurer", "basis": "insurance"},
        leaves={**changed("INSERT", ALLOCATION), f"UPDATE {ALLOCATION}": 1},
        check=lambda body: held(body, "insurance")["source"] == "catalogue_default",
    ),
    write(
        "share a risk",
        "PUT",
        "allocations/schedule_delay",
        {
            "party": "shared",
            "basis": "shared_pain_gain",
            "shares": {"owner": " 50 ", "contractor": "50"},
            "rationale": " Gemeinsam ",
        },
        leaves=changed("UPDATE", ALLOCATION),
        check=lambda body: held(body, "schedule_delay")["confirmed_by"] is None,
    ),
    write("allocate a category the catalogue lacks", "PUT", "allocations/old_category", {"party": "owner"}, 404),
    write("allocate to an unknown party", "PUT", "allocations/insurance", {"party": "nobody"}, 422),
    write("shares without a shared holder", "PUT", "allocations/insurance", {"shares": {"owner": "1"}}, 422),
    write(
        "shares that miss a hundred",
        "PUT",
        "allocations/insurance",
        {"party": "shared", "shares": {"owner": "50", "contractor": "49"}},
        422,
    ),
    write("not applicable without a reason", "PUT", "allocations/insurance", {"not_applicable": True}, 422),
    write("unknown basis", "PUT", "allocations/insurance", {"party": "owner", "basis": "luck"}, 422),
    write("allocate as editor", "PUT", "allocations/insurance", {"party": "owner"}, 403, "ann"),
    write(
        "confirm two",
        "POST",
        "allocations/confirm",
        {"categories": ["change_in_law", "design_errors"]},
        leaves={f"INSERT {ALLOCATION}": 1, f"UPDATE {ALLOCATION}": 1, f"INSERT {LOG}": 1},
        check=lambda body: held(body, "change_in_law")["status"] == "confirmed",
    ),
    write(
        "confirm all",
        "POST",
        "allocations/confirm",
        {},
        leaves={f"INSERT {ALLOCATION}": 19, f"UPDATE {ALLOCATION}": 5, f"INSERT {LOG}": 1},
    ),
    write("confirm an unknown category", "POST", "allocations/confirm", {"categories": ["luck"]}, 404),
    Case(
        "allocations before a form is chosen",
        SHARED + "allocations",
        before=no_chosen_form,
        check=lambda body: body["form_code"] == "design_build",
    ),
]

MODEL, DECISION = "oe_delivery_model_model", "oe_delivery_model_decision"
CRITERION = "oe_delivery_model_criterion"
OURS = COMPANY + "model"


async def unmodelled(world: World) -> None:
    project = world.projects["company"]
    await world.db.execute(f"DELETE FROM {MODEL} WHERE project_id = $1", project)
    await world.db.execute(f"DELETE FROM {CRITERION} WHERE project_id = $1", project)


async def remodelled(world: World) -> None:
    await world.fill(
        MODEL,
        project_id=world.projects["company"],
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
        status="draft",
        owner_capability="{}",
        version=1,
    )


async def awaiting(world: World) -> None:
    """A proposal waits in the company project, beside the decision that was approved before it."""
    project = world.projects["company"]
    waiting = await world.fill(
        DECISION,
        project_id=project,
        form_code="cm_at_risk",
        status="proposed",
        rationale="",
        snapshot="{}",
        owner_capability="{}",
        dispositions="{}",
        approval_source="",
        approval_blocked_reason="four_eyes",
        created_at=at(9),
    )
    await world.db.execute(
        f"UPDATE {MODEL} SET status = 'proposed', current_decision_id = $1, change_request_id = NULL, "
        "selected_form_code = 'cm_at_risk' WHERE project_id = $2",
        waiting,
        project,
    )


async def binding(world: World) -> None:
    """The approved decision is in force."""
    await world.db.execute(
        f"UPDATE {MODEL} SET status = 'binding', change_request_id = NULL, selected_form_code = 'design_build', "
        f"current_decision_id = (SELECT id FROM {DECISION} WHERE project_id = $1 AND status = 'approved' LIMIT 1) "
        "WHERE project_id = $1",
        world.projects["company"],
    )


async def edited_since(world: World) -> None:
    """Reopened: one allocation was changed since the approval and one was added."""
    project = world.projects["company"]
    frozen = (
        '{"allocations": [{"category_code": "design_errors", "party": "owner", "basis": "contract", '
        '"shares": {}, "rationale": "Alt", "not_applicable": false, "status": "confirmed"}]}'
    )
    await world.db.execute(
        f"UPDATE {DECISION} SET snapshot = $1::text::json WHERE project_id = $2 AND status = 'approved'",
        frozen,
        project,
    )
    for category in ("design_errors", "insurance"):
        await world.fill(
            ALLOCATION,
            project_id=project,
            category_code=category,
            party="contractor",
            basis="contract",
            shares="{}",
            rationale="",
            risk_item_ids="[]",
        )
    await world.db.execute(f"UPDATE {MODEL} SET status = 'reopened' WHERE project_id = $1", project)


def formed(code: str) -> Callable[[World], Awaitable[None]]:
    async def hook(world: World) -> None:
        await world.db.execute(
            f"UPDATE {MODEL} SET selected_form_code = $2 WHERE project_id = $1", world.projects["shared"], code
        )

    return hook


def ours(name: str, method: str, tail: str, body=None, expect: int = 200, **how) -> Case:
    how.setdefault("by", "rust" if expect < 300 else "python")
    if expect >= 300:
        how.setdefault("leaves", {})
    return Case(name, COMPANY + tail, method=method, body=body, expect=expect, who="lead", **how)


def offered(body: Any) -> list[str]:
    return [action for action, can in body["can"].items() if can["allowed"]]


MOVE = {f"UPDATE {MODEL}": 1, f"INSERT {LOG}": 2}
CASES += [
    Case(
        "model",
        SHARED + "model",
        who="manager",
        before=formed("design_build"),
        check=lambda body: offered(body) == ["edit"] and body["selected_form"]["self_performs"] is True,
    ),
    Case(
        "model, editor",
        SHARED + "model",
        check=lambda body: body["can"]["edit"]["reason"] == "not_area_owner" and offered(body) == [],
    ),
    Case("model, viewer", SHARED + "model", who="viewer"),
    Case("model, German", SHARED + "model", headers={"Accept-Language": "de"}),
    Case("model, stranger", SHARED + "model", who="stranger", expect=404),
    Case("model of nothing", API + NOBODY + "/model", expect=404),
    ours(
        "change the model",
        "PATCH",
        "model",
        {"underground_risk_sharing": True, "owner_capability": {"public_client": True, "funding_source": " Bund "}},
        before=state("under_evaluation"),
        leaves={f"UPDATE {MODEL}": 1, f"INSERT {LOG}": 1},
        check=lambda body: body["owner_capability"]["funding_source"] == "Bund" and body["version"] == 2,
    ),
    ours("change nothing", "PATCH", "model", {}, leaves={f"INSERT {LOG}": 1}),
    ours("change to null", "PATCH", "model", {"underground_risk_sharing": None}, 422),
    ours("change with an unknown field", "PATCH", "model", {"colour": "red"}, 422),
    ours("capability of an unknown field", "PATCH", "model", {"owner_capability": {"colour": 1}}, 422),
    write("change the model as editor", "PATCH", "model", {"underground_risk_sharing": True}, 403, "ann"),
    ours("set a model that is there", "PUT", "model", {}, 409),
    ours("withdraw nothing", "POST", "decision/withdraw", None, 409),
    ours("reopen what is not binding", "POST", "model/reopen", {"reason": "x"}, 409),
    ours("close what is not open", "POST", "model/reopen/close", None, 409, before=state("under_evaluation")),
    Case("model while a proposal waits", OURS, who="lead", by="python", before=awaiting),
    ours(
        "withdraw the proposal",
        "POST",
        "decision/withdraw",
        leaves={f"UPDATE {DECISION}": 1, f"UPDATE {MODEL}": 1, f"INSERT {LOG}": 2},
        check=lambda body: body["status"] == "under_evaluation" and body["selected_form_code"] == "design_build",
    ),
    write("withdraw as editor", "POST", "decision/withdraw", None, 403, "ann"),
    Case(
        "binding model",
        OURS,
        who="lead",
        before=binding,
        check=lambda body: offered(body) == ["reopen"],
    ),
    ours("change a binding model", "PATCH", "model", {"underground_risk_sharing": True}, 409),
    ours("reopen without a reason", "POST", "model/reopen", {"reason": "  "}, 422),
    ours("reopen without a body", "POST", "model/reopen", None, 422),
    ours(
        "reopen",
        "POST",
        "model/reopen",
        {"reason": " Neuer Baugrund "},
        leaves=MOVE,
        check=lambda body: body["status"] == "reopened" and offered(body) == ["edit", "propose", "close_reopening"],
    ),
    ours(
        "close the reopening",
        "POST",
        "model/reopen/close",
        before=edited_since,
        leaves={f"UPDATE {ALLOCATION}": 1, f"DELETE {ALLOCATION}": 1, **MOVE},
        check=lambda body: body["status"] == "binding",
    ),
    ours(
        "set a model",
        "PUT",
        "model",
        {},
        201,
        before=unmodelled,
        leaves={f"INSERT {MODEL}": 1, f"INSERT {CRITERION}": 11, f"INSERT {LOG}": 1},
        check=lambda body: body["status"] == "draft" and body["catalogue_id"] == "neutral",
    ),
    ours(
        "set a named catalogue",
        "PUT",
        "model",
        {"catalogue_source": "shipped", "catalogue_id": "neutral", "catalogue_version": 1},
        201,
        leaves={f"INSERT {MODEL}": 1, f"INSERT {CRITERION}": 11, f"INSERT {LOG}": 1},
    ),
    ours("set a catalogue nobody knows", "PUT", "model", {"catalogue_id": "nothing"}, 404),
    ours("set a version that is gone", "PUT", "model", {"catalogue_id": "neutral", "catalogue_version": 9}, 404),
    ours("read what is not set", "GET", "model", None, 404),
    write("set as editor", "PUT", "model", {}, 403, "ann"),
    Case("model back", OURS, who="lead", before=remodelled),
]


async def pinned_again(world: World) -> None:
    """The catalogue cases took the model of "mine" away, and the long answers are timed there."""
    await world.fill(
        "oe_delivery_model_model",
        project_id=world.projects["mine"],
        catalogue_source="shipped",
        catalogue_id="neutral",
        catalogue_version=1,
        status="draft",
        owner_capability="{}",
        version=1,
        current_decision_id=world.objects["chosen"],
    )


CASES.append(Case("packages with the model back", MINE + "packages", before=pinned_again))


async def shaped(world: World) -> None:
    """Packages that break the shape of most forms: a trade outside the price cap, a lost parent, a cycle."""
    project = world.projects["shared"]

    async def add(code: str, kind: str, **values: Any) -> str:
        fields = {"title": code, "party": "contractor", "contracting_party": "owner", "status": "planned", **values}
        return await world.fill(PACKAGE, project_id=project, code=code, kind=kind, **fields)

    head = await add("G1", "design_and_construction", designs=True, builds=True, price_basis="gmp", sort_order=7)
    await add("T1", "construction", parent_id=head, price_basis="lump_sum", builds=True, sort_order=8)
    await add("T2", "supply_and_install", contracting_party="manager", price_basis="cost_plus", sort_order=9)
    first = await add("C1", "design", sort_order=10)
    second = await add("C2", "design", parent_id=first, sort_order=11)
    await world.db.execute(f"UPDATE {PACKAGE} SET parent_id = $2 WHERE id = $1", first, second)
    await add("T3", "construction", parent_id=NOBODY, sort_order=12)


CONSISTENCY, DERIVE = SHARED + "packages/consistency", "packages/derive"


def derived(count: int) -> dict[str, int]:
    return {f"INSERT {PACKAGE}": count, f"INSERT {LOG}": 1}


def nested(count: int) -> dict[str, int]:
    """Derived packages, two of which are hung under the head."""
    return {**derived(count), f"UPDATE {PACKAGE}": 2}


CASES += [
    Case("consistency", CONSISTENCY),
    write("derive the packages of the leading form", "POST", DERIVE, leaves=derived(2)),
    write("derive the packages as editor", "POST", DERIVE, expect=403, who="ann"),
    Case("consistency, owner designs", CONSISTENCY, before=formed("design_bid_build_single")),
    Case("consistency, design and build", CONSISTENCY, before=formed("design_build")),
    Case("consistency, construction manager at risk", CONSISTENCY, before=shaped),
    Case("consistency, manager at risk chosen", CONSISTENCY, before=formed("cm_at_risk")),
    write("derive the packages under a price cap", "POST", DERIVE, leaves=nested(5)),
    write(
        "derive the packages, German",
        "POST",
        DERIVE,
        leaves=nested(5),
        headers={"Accept-Language": "de"},
    ),
    Case("consistency, agency manager", CONSISTENCY, before=formed("cm_agency")),
    Case("consistency, management contracting", CONSISTENCY, before=formed("management_contracting")),
    Case("consistency, alliance", CONSISTENCY, before=formed("alliance_ipd")),
    Case("consistency, partnership", CONSISTENCY, before=formed("ppp_dbfom")),
    Case("consistency, viewer", CONSISTENCY, who="viewer"),
    Case("consistency, stranger", CONSISTENCY, who="stranger", expect=404),
    Case("consistency of the large plan", MINE + "packages/consistency", who="admin"),
]


async def repinnable(world: World) -> None:
    """A plan drafted on codes the catalogue does not have: one option, one risk, no criteria."""
    project = world.projects["shared"]
    for table in ("oe_delivery_model_score", "oe_delivery_model_option", "oe_delivery_model_allocation", CRITERION):
        await world.db.execute(f"DELETE FROM {table} WHERE project_id = $1", project)
    await world.db.execute(
        f"UPDATE {MODEL} SET selected_form_code = 'traditional', status = 'draft' WHERE project_id = $1", project
    )
    await world.fill("oe_delivery_model_option", project_id=project, form_code="traditional", overrides="{}", notes="")
    await world.fill(
        "oe_delivery_model_allocation",
        project_id=project,
        category_code="old_risk",
        status="confirmed",
        shares="{}",
        risk_item_ids="[]",
    )


REPIN = "model/catalogue"
PIN = {"catalogue_source": "shipped", "catalogue_id": "neutral", "form_mapping": {"traditional": "design_build"}}


def repinned(criteria: int) -> dict[str, int]:
    rows = {"oe_delivery_model_option": 1, "oe_delivery_model_allocation": 1, MODEL: 1}
    return {**{f"UPDATE {table}": n for table, n in rows.items()}, f"INSERT {CRITERION}": criteria, f"INSERT {LOG}": 1}


CASES += [
    write(
        "change the catalogue, a form left unmapped",
        "POST",
        REPIN,
        {**PIN, "form_mapping": {}},
        422,
        before=repinnable,
    ),
    write(
        "change the catalogue to a form that is none", "POST", REPIN, {**PIN, "form_mapping": {"traditional": "x"}}, 422
    ),
    write(
        "change the catalogue, unknown risk target", "POST", REPIN, {**PIN, "category_mapping": {"old_risk": "x"}}, 422
    ),
    write("change the catalogue without naming one", "POST", REPIN, {"catalogue_source": "shipped"}, 422),
    write("change the catalogue as editor", "POST", REPIN, PIN, 403, "ann"),
    write("change the catalogue", "POST", REPIN, PIN, leaves=repinned(11), before=repinnable),
    write(
        "change the catalogue and move a risk",
        "POST",
        REPIN,
        {**PIN, "catalogue_version": 1, "category_mapping": {"old_risk": "design_errors"}},
        leaves=repinned(11),
        before=repinnable,
    ),
]


# The plant register holds this one, and the lists of its project are Python's from here on.
async def held_by_plant(world: World) -> None:
    await world.fill(
        "oe_delivery_model_ofi", id=HELD, project_id=world.projects["own"], code="O2", plant_item_id=NOBODY
    )


CASES.append(
    Case(
        "remove an item a plant item may hold",
        API + "{own}/ofi/" + HELD,
        who="admin",
        method="DELETE",
        expect=204,
        by="python",
        before=held_by_plant,
    )
)
