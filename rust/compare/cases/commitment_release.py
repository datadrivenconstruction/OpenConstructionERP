"""Commitment release: who fills each project role, and the stored record of an item."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import catalogues
from kit import Case, World

TABLES = [
    "oe_commitment_assignment",
    "oe_commitment_release",
    "oe_commitment_abort_terms",
    "oe_commitment_scenario",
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


async def arrive(world: World) -> None:
    """Another module has records under the same names, so these are named while its cases run."""
    world.objects.update(PLACES)


async def seed(world: World) -> None:
    await seed_items(world)
    await seed_places(world)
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
    Case("capabilities without a matrix", f"{ROOT}/{{own}}/capabilities", who="lead"),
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
    Case("where an item may go, administrator", TARGETS, who="admin", check=lambda body: body["total"] == 2),
    Case("where a linked item may go", f"{ITEMS}/{ITEM}/transfer-targets", who="admin",
         check=lambda body: body["items"][1]["can"]["reason"] == "transfer_links_stay_in_project"),
    Case("targets, editor", TARGETS, expect=403),
    Case("targets, no sign-in", TARGETS, who=None, expect=401),
    Case("targets of no item", f"{ROOT}/{{shared}}/items/{{nowhere}}/transfer-targets", who="manager", expect=404,
         by="python"),
    Case("targets, someone else's project", f"{ROOT}/{{foreign}}/items/{FOREIGN_ITEM}/transfer-targets",
         who="lead", expect=404),
]  # fmt: skip
