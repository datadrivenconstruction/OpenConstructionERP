"""Commitment release: who fills each project role, the stored record of an item and what comes off it."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import catalogues
from kit import Case, Reader, World

TABLES = [
    "oe_commitment_assignment",
    "oe_commitment_release",
    "oe_commitment_abort_terms",
    "oe_commitment_scenario",
    "oe_commitment_precondition",
    "oe_commitment_link",
    "oe_commitment_item",
    "oe_commitment_matrix",
    *catalogues.TABLES,
]
SCHEDULES = "/api/v1/commitment-release/authority-schedules"
CHANGES = SCHEDULES + "/{}/diff"
OWN = "ca7a0001-0000-4000-8000-00000000000{}"
BASES = "/api/v1/commitment-release/abort-bases"
BASE = {SCHEDULES + "/{catalogue_id}/diff": SCHEDULES}
ROOT = "/api/v1/commitment-release/projects"
START = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)
PATH = f"{ROOT}/{{shared}}/assignments"

ITEM = "7c5e0000-0000-4000-800f-000000000001"
BARE = "7c5e0000-0000-4000-800f-000000000002"
FOREIGN_ITEM = "7c5e0000-0000-4000-800f-000000000003"


async def item(world: World, project: str, code: str, **more: str) -> str:
    return await world.add(
        "oe_commitment_item",
        project_id=world.projects[project],
        code=code,
        commitment_type="works",
        title="",
        status="planned",
        attempt_no=1,
        flags="[]",
        deferred=False,
        deferred_reason="",
        planned_source="manual",
        currency="EUR",
        **more,
    )


async def seed_items(world: World) -> None:
    for project in ("shared", "foreign"):
        await world.add(
            "oe_commitment_matrix",
            project_id=world.projects[project],
            schedule_id="neutral",
            schedule_version=1,
            schedule_source="shipped",
            enforcement="warn",
            require_link=False,
            fx_policy="fx_service_rate_set",
            tier_routes="{}",
            generated_routes="{}",
        )
    for made, project, code in ((ITEM, "shared", "C-1"), (BARE, "shared", "C-2"), (FOREIGN_ITEM, "foreign", "C-1")):
        await item(world, project, code, id=made)
    # A document holds this item to its project.
    await world.add(
        "oe_commitment_link",
        project_id=world.projects["shared"],
        item_id=ITEM,
        kind="contract",
        target_id="7c5e0000-0000-4000-800f-0000000000aa",
    )
    for project, of_item in (("shared", ITEM), ("foreign", FOREIGN_ITEM)):
        of = {"project_id": world.projects[project], "item_id": of_item}
        for attempt, amount, decided in ((2, "1250000.5", True), (1, "0", False)):
            await world.add(
                "oe_commitment_release",
                attempt=attempt,
                purpose="release",
                fx_rate_used="1",
                fx_source="same_currency",
                escalate_outside=False,
                external_approval_ref="",
                tranche_note="",
                conditions="",
                rationale="Grund" if decided else "",
                requested_amount=Decimal(amount),
                currency="EUR",
                schedule_currency="EUR",
                amount_in_schedule_currency=Decimal(amount),
                evaluated_amount=Decimal(amount),
                cumulative_after=Decimal("99999999999999.9999"),
                fx_rate_date="2026-03-04" if decided else None,
                required_tier="board" if decided else None,
                schedule_source="shipped",
                schedule_id="neutral",
                schedule_version=1,
                outcome="approved" if decided else "pending",
                decided_by=world.people["ben"] if decided else None,
                decided_at=START if decided else None,
                snapshot=json.dumps({"Zeile": [attempt, "ä"]} if decided else {}),
                created_at=START + timedelta(minutes=attempt),
                **of,
            )
        for scope, amount in (("item", "10.5"), ("link:1", None)):
            await world.add(
                "oe_commitment_abort_terms",
                scope=scope,
                basis_source="shipped",
                transferable="no",
                source_note="",
                basis_code="stepped" if amount else None,
                cancellation_schedule=json.dumps([{"until": "2026-06-01", "percent": "10"}] if amount else []),
                parameters=json.dumps({"notice": 30} if amount else {}),
                transfer_value_estimate=Decimal(amount) if amount else None,
                progress_pct=Decimal("0.25") if amount else None,
                notice_days=30 if amount else None,
                entered_at=START if amount else None,
                **of,
            )
        for at, label in enumerate(("first", "Stopp heute")):
            await world.add(
                "oe_commitment_scenario",
                project_id=of["project_id"],
                as_of="2026-03-04",
                label=label,
                payload=json.dumps({"total": "12.50", "rows": [None, at]}),
                created_at=START + timedelta(minutes=at),
            )


#: The general project cases ask for an item of each project.
PLACES = {"item_id_shared": ITEM, "item_id_foreign": FOREIGN_ITEM}


async def seed_places(world: World) -> None:
    for place in ("own", "company", "archived"):
        PLACES[f"item_id_{place}"] = await item(world, place, "C-1")


#: An item of each project with a link and a precondition that can be taken off it.
HELD: dict[str, str] = {}
#: What `arrive` has added for the forms, and the models of other modules it has set aside.
ADDED: list[tuple[str, str]] = []
ASIDE: list = []
SET_ASIDE: list = []


async def held(world: World, project: str, code: str, status: str = "planned") -> tuple[str, str, str]:
    """An item of ann with one link and one precondition: the ids of the three."""
    made = await item(world, project, code, owner_user_id=world.people["ann"])
    if status != "planned":
        await world.db.execute("UPDATE oe_commitment_item SET status = $2 WHERE id = $1", made, status)
    of = {"project_id": world.projects[project], "item_id": made}
    link = await world.add("oe_commitment_link", kind="contract", target_id=str(uuid.uuid4()), **of)
    precondition = await world.add(
        "oe_commitment_precondition",
        kind="manual",
        ref_id=None,
        text="Bürgschaft liegt vor",
        state="open",
        evidence_ref="",
        **of,
    )
    return made, link, precondition


async def seed_held(world: World) -> None:
    for place in ("shared", "own", "company", "foreign", "archived"):
        names = (f"held_id_{place}", f"link_id_{place}", f"precondition_id_{place}")
        HELD.update(zip(names, await held(world, place, "R-1"), strict=True))
    for status, name in (("aborted", "ended"), ("release_requested", "asked"), ("committed", "bound")):
        names = (f"{name}_item", f"{name}_link", f"{name}_precondition")
        HELD.update(zip(names, await held(world, "shared", f"R-{name}", status), strict=True))


async def add(world: World, table: str, **values: object) -> str:
    made = await world.add(table, **values)
    ADDED.append((table, made))
    return made


async def arrive(world: World) -> None:
    """Another module has records under the same names, so these are named while its cases run.

    The gates, areas, documents and money a form may pick from are there only for these cases.
    """
    world.objects.update(PLACES | HELD)
    # Another module publishes an abort basis without a method, which this list cannot read.
    others = await world.db.fetch(
        "SELECT id FROM oe_governance_catalogue WHERE kind = 'abort_basis' AND id::text NOT LIKE $1", OWN.format("%")
    )
    for row in others:
        await world.db.execute("UPDATE oe_governance_catalogue SET kind = 'set_aside' WHERE id = $1", row["id"])
        SET_ASIDE.append(row["id"])
    project = world.projects["shared"]
    ASIDE.extend(await world.db.fetch("SELECT * FROM oe_governance_model WHERE project_id = $1", project))
    await world.db.execute("DELETE FROM oe_governance_model WHERE project_id = $1", project)
    of = {"project_id": project}
    # Whoever may open one of these finds its matrix; `without_matrix` takes the shared one away.
    for place in ("own", "company", "archived"):
        await add(
            world,
            "oe_commitment_matrix",
            project_id=world.projects[place],
            schedule_id="neutral",
            schedule_version=1,
            schedule_source="shipped",
            enforcement="warn",
            require_link=False,
            fx_policy="fx_service_rate_set",
            tier_routes="{}",
            generated_routes="{}",
        )
    await add(
        world,
        "oe_governance_model",
        catalogue_source="shipped",
        catalogue_id="elf_module_framework",
        catalogue_version=1,
        current_phase="development",
        four_eyes=False,
        stopped=False,
        **of,
    )
    for order, code, status, outcome, historic in (
        (902, "development_to_execution", "go", "go", False),
        (901, "not_of_the_model", "on_hold", "", False),
        (900, "left_behind", "go", "go", True),
    ):
        row = {"code": code, "sort_order": order, "status": status, "last_outcome": outcome, "historic": historic}
        made = await world.fill(
            "oe_governance_gate", catalogue_id="elf_module_framework", from_phase="a", to_phase="b", **row, **of
        )
        ADDED.append(("oe_governance_gate", made))
    areas = []
    for order, code, override, retired in ((902, "m02", "Bau", False), (901, "m01", "", False), (900, "m03", "", True)):
        row = {"code": code, "sort_order": order, "name_override": override, "retired": retired}
        made = await world.fill("oe_governance_area", applicable=True, **row, **of)
        ADDED.append(("oe_governance_area", made))
        areas.append(made)
    for area, code in ((areas[0], "zz_unknown"), (areas[1], "aa_unknown"), (areas[2], "of_a_retired_area")):
        row = {"doc_type": code, "status": "draft", "required_at_gates": "[]"}
        made = await world.fill("oe_governance_document", area_id=area, **row, **of)
        ADDED.append(("oe_governance_document", made))
    programme = await world.fill("oe_funding_programme")
    ADDED.append(("oe_funding_programme", programme))
    money = await world.fill("oe_funding_application", programme_id=programme, code="F-1", title="Förderung", **of)
    ADDED.append(("oe_funding_application", money))


async def leave(world: World) -> None:
    while SET_ASIDE:
        await world.db.execute("UPDATE oe_governance_catalogue SET kind = 'abort_basis' WHERE id = $1", SET_ASIDE.pop())
    while ADDED:
        table, made = ADDED.pop()
        await world.db.execute(f"DELETE FROM {table} WHERE id = $1", made)
    while ASIDE:
        row = ASIDE.pop()
        columns = ", ".join(f'"{name}"' for name in row.keys())
        marks = ", ".join(f"${number}" for number in range(1, len(row) + 1))
        await world.db.execute(f"INSERT INTO oe_governance_model ({columns}) VALUES ({marks})", *row.values())


async def seed(world: World) -> None:
    await seed_items(world)
    await seed_places(world)
    await seed_held(world)
    await catalogues.seed(world, "authority_schedule", OWN)
    await catalogues.add(world, OWN.format(6), "manager", "abort_basis", "b_own", name="Übung")
    await catalogues.add(world, OWN.format(7), "manager", "abort_basis", "a_own")
    await catalogues.add(world, OWN.format(8), "ben", "abort_basis", "a_own")
    rows = [
        ("shared", "site_manager", "ann", None, None, None),
        ("shared", "Project director", "ben", "ann", "2026-01-01", "2026-12-31"),
        ("shared", "site_manager", "ben", None, "2026-06-01", None),
        ("foreign", "site_manager", "clerk", None, None, None),
    ]
    for at, (project, role, user, deputy, begins, ends) in enumerate(rows):
        await world.add(
            "oe_commitment_assignment",
            project_id=world.projects[project],
            project_role=role,
            user_id=world.people[user],
            deputy_user_id=world.people[deputy] if deputy else None,
            valid_from=begins,
            valid_to=ends,
            created_at=START + timedelta(minutes=at),
        )


ITEMS = f"{ROOT}/{{shared}}/items"
SCENARIOS = f"{ROOT}/{{shared}}/scenarios"
CAPABILITIES = f"{ROOT}/{{shared}}/capabilities"
BASE |= {
    f"{ROOT}/{{project_id}}/items/{{item_id}}/{name}": f"{ITEMS}/{ITEM}/{name}" for name in ("releases", "abort-terms")
}

CASES = [
    Case("releases", f"{ITEMS}/{ITEM}/releases", check=lambda body: [r["attempt"] for r in body["items"]] == [1, 2]),
    Case("releases of an item without any", f"{ITEMS}/{BARE}/releases", check=lambda body: body["total"] == 0),
    Case("releases of another project's item", f"{ITEMS}/{FOREIGN_ITEM}/releases", expect=404, by="python"),
    Case("abort terms", f"{ITEMS}/{ITEM}/abort-terms", check=lambda body: body["total"] == 2),
    Case("abort terms of an item without any", f"{ITEMS}/{BARE}/abort-terms"),
    Case("abort terms of another project's item", f"{ITEMS}/{FOREIGN_ITEM}/abort-terms", expect=404, by="python"),
    Case("scenarios", SCENARIOS, check=lambda body: body["items"][0]["label"] == "Stopp heute"),
    Case("scenarios of a foreign project", f"{ROOT}/{{foreign}}/scenarios", who="lead", expect=404),
    Case("capabilities", CAPABILITIES, check=lambda body: body["matrix_exists"] is True),
    Case(
        "capabilities of a viewer",
        CAPABILITIES,
        who="viewer",
        check=lambda body: not body["can"]["add_item"]["allowed"],
    ),
    Case("capabilities of a manager", CAPABILITIES, who="manager"),
    Case("capabilities without a matrix", CAPABILITIES, before=lambda world: without_matrix(world), borrowed=True),
    Case("assignments", PATH, check=lambda body: body["total"] == 3 and len(body["items"]) == 3),
    Case("assignments of an own project", f"{ROOT}/{{own}}/assignments", who="lead"),
    Case("assignments of another company", f"{ROOT}/{{foreign}}/assignments", who="lead", expect=404),
    *catalogues.listed(SCHEDULES, 4),
    Case("abort bases", BASES, check=lambda body: body["total"] == 7 and all(b["method"] for b in body["items"])),
    Case("abort bases, German", BASES, headers={"Accept-Language": "de"}),
    Case(
        "abort bases with own drafts",
        BASES,
        who="manager",
        check=lambda body: (
            [(b["method"], b["parameters"], b["parameter_fields"]) for b in body["items"][7:]] == [(None, {}, [])] * 2
        ),
    ),
    Case("abort bases, a role without the permission", BASES, who="nobody", expect=403),
    *catalogues.changed(CHANGES, OWN, "commitment_types", "tiers", "bands", "novelty_flags"),
    catalogues.another_kind(CHANGES, OWN),
]
EMPTY = [
    Case("no scenarios", SCENARIOS, check=lambda body: body["total"] == 0),
    Case("capabilities with nothing", CAPABILITIES),
    Case("no assignments", PATH, check=lambda body: body == {"items": [], "total": 0, "offset": 0, "limit": 0}),
]

TARGETS = f"{ROOT}/{{shared}}/items/{BARE}/transfer-targets"
CASES += [
    Case("where an item may go", TARGETS, who="manager", check=lambda body: body["items"][0]["same_project"]),
    # Every project with a matrix, those of `arrive` among them.
    Case("where an item may go, administrator", TARGETS, who="admin", check=lambda body: body["total"] == 5),
    Case("where a linked item may go", f"{ITEMS}/{ITEM}/transfer-targets", who="admin",
         check=lambda body: body["items"][1]["can"]["reason"] == "transfer_links_stay_in_project"),
    Case("targets, editor", TARGETS, expect=403),
    Case("targets, no sign-in", TARGETS, who=None, expect=401),
    Case("targets of no item", f"{ROOT}/{{shared}}/items/{{nowhere}}/transfer-targets", who="manager", expect=404,
         by="python"),
    Case("targets, someone else's project", f"{ROOT}/{{foreign}}/items/{FOREIGN_ITEM}/transfer-targets",
         who="lead", expect=404),
]  # fmt: skip

MATRIX = f"{ROOT}/{{shared}}/matrix"
REFERENCES = f"{ROOT}/{{shared}}/references"
LINK = f"{ITEMS}/{{held_id_shared}}/links/{{link_id_shared}}"
PRECONDITION = f"{ITEMS}/{{held_id_shared}}/preconditions/{{precondition_id_shared}}"
BY_ID = f"{ROOT}/{{project_id}}/items/{{item_id}}"
RECORDS = {
    f"DELETE {BY_ID}/links/{{link_id}}": f"{ITEMS}/{{held_id}}/links/{{link_id}}",
    f"DELETE {BY_ID}/preconditions/{{precondition_id}}": f"{ITEMS}/{{held_id}}/preconditions/{{precondition_id}}",
}
#: A link comes off for the owner of the item and for a manager.
READERS = {
    f"DELETE {BY_ID}/links/{{link_id}}": Reader(
        ("ann", "manager", "lead", "clerk", "stranger", "superuser"), refused=403, by="rust"
    )
}
QUERY = {f"DELETE {BY_ID}/preconditions/{{precondition_id}}": "?reason=entered+twice"}
LOG = "INSERT oe_activity_log"
UNLINKED = {"DELETE oe_commitment_link": 1, LOG: 1}
REMOVED = {"DELETE oe_commitment_precondition": 1, LOG: 1}
GERMAN = {"Accept-Language": "de"}


def off(name: str, path: str, expect: int, who: str = "ann", **how: object) -> Case:
    how.setdefault("leaves", {})
    return Case(name, path, method="DELETE", who=who, expect=expect, **how)


async def without_matrix(world: World) -> None:
    await world.db.execute("DELETE FROM oe_commitment_matrix WHERE project_id = $1", world.projects["shared"])


def bound(item_name: str, kind: str, name: str) -> str:
    return f"{ITEMS}/{{{item_name}}}/{kind}/{{{name}}}"


CASES += [
    Case("matrix", MATRIX, check=lambda body: body["tiers"][0]["route_state"] == "none" and body["commitment_types"]),
    Case("matrix, German", MATRIX, headers=GERMAN, check=lambda body: body["tiers"][0]["name"]["text"]["de"]),
    Case("matrix of a viewer", MATRIX, who="viewer"),
    Case("matrix that was not started", MATRIX, expect=404, before=without_matrix, borrowed=True),
    Case(
        "matrix that was not started, German",
        MATRIX,
        expect=404,
        headers=GERMAN,
        before=without_matrix,
        borrowed=True,
    ),
    Case("matrix of another company", f"{ROOT}/{{foreign}}/matrix", who="lead", expect=404),
    Case("matrix with a pinned phase model", MATRIX, who="manager"),
    Case(
        "what a form picks from",
        REFERENCES,
        check=lambda body: (
            body["has_model"]
            and [area["code"] for area in body["areas"] if area["code"] in ("m01", "m02", "m03")] == ["m01", "m02"]
            and [d["doc_type"] for d in body["frame_documents"] if d["doc_type"].endswith("unknown")]
            == ["aa_unknown", "zz_unknown"]
            and "left_behind" not in [gate["code"] for gate in body["gates"]]
            and body["funding_applications"]
        ),
    ),
    Case("what a form picks from, German", REFERENCES, who="viewer", headers=GERMAN),
    Case(
        "what a form picks from without a model",
        f"{ROOT}/{{own}}/references",
        who="lead",
        check=lambda body: not body["has_model"] and body["gates"] == [] and body["areas"] == [],
    ),
    Case("references of another company", f"{ROOT}/{{foreign}}/references", who="lead", expect=404),
    off("link taken off by its owner", LINK, 204, leaves=UNLINKED),
    off("link taken off by a manager", LINK, 204, who="manager", leaves=UNLINKED),
    off("link, another editor", LINK, 403, who="ben"),
    off("link, another editor, German", LINK, 403, who="ben", headers=GERMAN),
    off("link, viewer", LINK, 403, who="viewer"),
    off("link of an ended item", bound("ended_item", "links", "ended_link"), 409),
    off("link of another item", bound("held_id_shared", "links", "ended_link"), 404),
    off("link that is not there", f"{ITEMS}/{{held_id_shared}}/links/{{nowhere}}", 404),
    off("link of no item", f"{ITEMS}/{{nowhere}}/links/{{link_id_shared}}", 404),
    off("link of another project's item", f"{ITEMS}/{{held_id_foreign}}/links/{{link_id_foreign}}", 404),
    off("link of a bound item", bound("bound_item", "links", "bound_link"), 0, by="python", leaves=None),
    off("precondition removed", PRECONDITION + "?reason=+twice+", 204, who="manager", leaves=REMOVED),
    off("precondition, no reason", PRECONDITION, 422, who="manager"),
    off("precondition, blank reason", PRECONDITION + "?reason=+++", 422, who="manager", headers=GERMAN),
    off("precondition, editor", PRECONDITION + "?reason=x", 403),
    off(
        "precondition of an ended item",
        bound("ended_item", "preconditions", "ended_precondition") + "?reason=x",
        409,
        who="manager",
    ),
    off(
        "precondition while a release is asked",
        bound("asked_item", "preconditions", "asked_precondition") + "?reason=x",
        409,
        who="manager",
        headers=GERMAN,
    ),
    off(
        "precondition of another item",
        bound("held_id_shared", "preconditions", "ended_precondition") + "?reason=x",
        404,
        who="manager",
    ),
    off("precondition that is not there", f"{ITEMS}/{{held_id_shared}}/preconditions/{{nowhere}}?reason=x", 404,
        who="manager"),
]  # fmt: skip

EVALUATE = f"{SCHEDULES}/evaluate"


def ask(
    name: str,
    amount: object,
    kind: str = "works",
    schedule: str = "neutral",
    tier: str | None = None,
    expect: int = 200,
    **how: object,
) -> Case:
    body = {"schedule_id": schedule, "commitment_type": kind, "amount": amount} | how.pop("more", {})
    how.setdefault("leaves", {})
    if expect == 200:
        how.setdefault("check", lambda answer: answer["required_tier"] == tier)
    return Case(name, EVALUATE, method="POST", body=body, expect=expect, **how)


CASES += [
    ask("tier of a small amount", "100", tier="project_manager"),
    ask("tier at the edge of a band", "50000.00", tier="project_manager"),
    ask("tier just above a band", "50000.01", tier="sponsor"),
    ask("tier of a negative amount", "-5", tier="project_manager", who="viewer"),
    ask("above every band", "5000000.5", tier=None),
    ask("raised by a flag", "10", tier="board", more={"flags": ["novel_contentious", "nothing"]}),
    ask("raised by its type", "10", "claim_settlement", tier="sponsor"),
    ask("a flag below the band", "900000", "claim_settlement", tier="board"),
    ask("bands of the type", "40000", schedule="de_public_owner", tier="project_lead"),
    ask("bands of any type", "40000", "services", "de_public_owner", tier="department_head"),
    ask("a version", "1", tier="project_manager", more={"schedule_version": 1, "schedule_source": "shipped"}),
    ask("an unknown version", "1", expect=404, by="python", more={"schedule_version": 9}),
    ask("an unknown schedule", "1", schedule="nothing", expect=404, by="python"),
    ask("an unknown type", "1", "nothing", expect=422, by="python"),
    ask("no amount", None, expect=422, by="python"),
    ask("an amount that is none", "much", expect=422, by="python"),
    ask("an amount as a number", 7, by="python", tier="project_manager"),
    ask("tier without sign-in", "1", expect=401, who=None),
]  # fmt: skip
