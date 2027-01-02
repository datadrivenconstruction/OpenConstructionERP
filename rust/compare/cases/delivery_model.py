"""The packages of a delivery model with the state of what they are linked to, its decisions and catalogue."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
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
]
API = "/api/v1/delivery-model/projects/"
SHARED = API + "{shared}/"
MINE = API + "{mine}/"
COMPANY = API + "{company}/"
NOBODY = "00000000-0000-4000-8000-000000000000"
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
        await model(project, current_decision_id=await decision(project, 1, status="approved"))
        await package(project, "P1")
    # Reopened without a change request, so that nothing is waited for.
    await model("archived", status="under_evaluation", current_decision_id=await decision("archived", 1))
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
        world.objects[f"held_{name}"] = await world.fill(
            "oe_delivery_model_ofi", project_id=project, code="O2", plant_item_id=NOBODY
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


RECORDS = {declared(write): filled(write, P, "_shared") for write in ROWS}
BASE = {declared(write): filled(write, SHARED, "_shared") for write in ROWS}
READERS = {declared(write): _MANAGERS for write in [*ROWS, "POST packages"]}
BODY = {
    "POST " + P + "packages": {"code": "N1", "title": "Neu", "kind": "design"},
    "PATCH " + P + "packages/{package_id}": {"title": "Umbenannt"},
    "POST " + P + "packages/{package_id}/status": {"status": "planned"},
    "PUT " + P + "packages/{package_id}/link": {"link_kind": "contract", "link_id": "{contract_shared}"},
}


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
    write("remove an item a plant item may hold", "DELETE", "ofi/{held_shared}", expect=204, by="python"),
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
