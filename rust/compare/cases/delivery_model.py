"""The packages of a delivery model with the state of what they are linked to, its decisions and catalogue."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import catalogues
from kit import Case, World

TABLES = ["oe_delivery_model_decision", "oe_delivery_model_package", "oe_delivery_model_model"]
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
        fields = {"catalogue_source": "shipped", "catalogue_id": "neutral", "catalogue_version": 1, "status": "binding"}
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

    async def contract(code: str, status: str) -> str:
        return await world.add(
            "oe_contracts_contract",
            project_id=world.projects["mine"],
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
