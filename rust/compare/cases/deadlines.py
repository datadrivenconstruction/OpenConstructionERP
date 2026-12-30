"""Cases for the deadlines of a project, over every register that keeps some."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from kit import Case, World

ID = "8a6f0000-0000-4000-8000-{:012}"
APART, RUN, WARRANTY, NOTICE, REPORT, CONTRACT = (ID.format(at) for at in range(900, 906))
LIST = "/api/v1/deadlines/?project_id={shared}"
LETTER, PUNCH = "oe_correspondence_correspondence", "oe_punchlist_item"

#: The registers belong to the cases of their own modules, so the rows are put into a project apart.
TABLES: list[str] = []

#: The answer says when it was made.
MOMENTS = {"/api/v1/deadlines/": "generated_at"}


def day(ahead: int) -> date:
    return datetime.now(UTC).date() + timedelta(days=ahead)


def moment(ahead: int, *clock: int) -> datetime:
    return datetime.combine(day(ahead), time(*clock), UTC)


async def seed(world: World) -> None:
    """Nothing: the rows are only there while these cases run."""


async def letter(world: World, at: int, due: str | None, **values: Any) -> None:
    row = {"reference_number": f"L-{at}", "subject": f"letter {at}", "status": "open", **values}
    await world.fill(LETTER, id=ID.format(at), project_id=APART, response_required_by=due, **row)


async def arrive(world: World) -> None:
    await world.project_apart(APART)
    ann, ben = world.people["ann"], world.people["ben"]
    late, over = day(-1), day(-1).isoformat()

    async def row(table: str, at: int, **values: Any) -> None:
        await world.fill(table, id=ID.format(at), **{"project_id": APART, **values})

    async def below(table: str, at: int, **values: Any) -> None:
        await world.fill(table, id=ID.format(at), **values)

    # One of every register, a day late.
    await letter(world, 1, over, subject='Mängel "A"\nПисьмо', created_by=ann)
    await row("oe_qms_ncr", 904, title="report", status="open")
    await below(
        "oe_qms_ncr_action", 2, ncr_id=REPORT, description=" ", status="open", due_date=over, responsible_user_id=ben
    )
    await row(PUNCH, 3, title="door", status="open", due_date=moment(-1), assigned_to="Ada ")
    await row("oe_openings_request", 4, number="OP-1", title="core", status="submitted", due_date=late, reviewer_id=ben)
    await row("oe_site_notices_notice", 903, subject="n", status="issued", issued_by=ann)
    await below(
        "oe_site_notices_remark", 5, notice_id=NOTICE, project_id=APART, ordinal=2, description="ü" * 130,
        status="open", due_date=late,
    )  # fmt: skip
    await row(
        "oe_rfi_rfi", 6, rfi_number="RFI-1", subject="which", raised_by=ann, status="open", response_due_date=over,
        assigned_to="the architect", ball_in_court=ben,
    )  # fmt: skip
    await row(
        "oe_submittals_submittal", 7, submittal_number="S-1", title="steel", status="submitted", date_required=over,
        reviewer_id=ann,
    )  # fmt: skip
    await row("oe_variations_request", 8, code="VR-1", title="", status="draft", response_due_date=over)
    await row("oe_temp_works_item", 9, title="props", reference="TW-1", status="design_pending", design_due_date=late)
    await row(
        "oe_temp_works_permit", 10, item_id=ID.format(9), permit_number="P-1", permit_type="load", status="issued",
        valid_to=late,
    )  # fmt: skip
    await row("oe_dlp_warranty", 902, reference="W-1", title="roof")
    await row(
        "oe_dlp_defect", 11, warranty_id=WARRANTY, reference="D-1", description="\n", status="open", due_date=late
    )
    await row(
        "oe_inspections_inspection", 12, title="rebar", status="scheduled", inspection_date=over, inspector_id=ben
    )
    await row("oe_ncr_ncr", 13, title="crack", ncr_number="N-1", status="open", due_date=late, created_by="")
    await row("oe_clash_run", 901, name="run", created_by=ann)
    await row(
        "oe_clash_issue", 14, signature_hash="0123456789abcdef", first_seen_run_id=RUN, last_seen_run_id=RUN,
        status="new", due_date=late, assignee_id="Bo",
    )  # fmt: skip
    await row("oe_bcf_topic", 15, guid=ID.format(15), title="", topic_status="Active", due_date=moment(-1, 23, 59, 59))
    await row(
        "oe_tasks_task", 16, task_type="issue", title="hidden", status="open", is_private=True, due_date=over,
        created_by=ann,
    )  # fmt: skip
    await row("oe_compliance_docs_doc", 17, name="insurance", status="active", expires_at=late, created_by=ann)
    await row("oe_bid_management_package", 18, code="cmp-8a6f", title="", status="open", submission_deadline=over)
    # A copy of a package of another register is no package of this one.
    await row(
        "oe_bid_management_package", 45, code="cmp-8a6f-c", title="copy", status="open", submission_deadline=over,
        legacy_source="tendering",
    )  # fmt: skip
    await row("oe_signing_session", 19, document_ref=" plan " + "x" * 210, status="pending", expires_at=moment(-1, 12))
    # A milestone is due twice: the claim seven days after it was reached, and the payment.
    await row("oe_contracts_contract", 905, code="cmp-8a6f-1", status="active", currency="EUR")
    await below(
        "oe_contracts_milestone", 20, contract_id=CONTRACT, code="M1", name=" slab ", status="reached",
        reached_at=day(-8).isoformat(), forecast_due_date=over,
    )  # fmt: skip

    # The borders, and what is over.
    await letter(world, 31, day(0).isoformat())
    await letter(world, 32, day(3).isoformat())
    await letter(world, 33, day(4).isoformat())
    await letter(world, 34, over, status="responded")
    await letter(world, 35, "soon")
    await letter(world, 36, f"{day(-100)}T23:59:59Z")
    await letter(world, 37, "")
    await row("oe_bcf_topic", 38, guid=ID.format(38), title="done", topic_status="CLOSED", due_date=moment(-1))
    await row("oe_ncr_ncr", 39, title="over", ncr_number="N-2", status="Closed", due_date=late)
    await row("oe_tasks_task", 40, task_type="task", title="no issue", status="open", due_date=over)
    # Today: five days of lag and ten to claim. Another one is claimed already.
    terms = json.dumps({"payment_plan": {"claim_within_days": "10"}})
    await row("oe_contracts_contract", 41, code="cmp-8a6f-2", status="active", currency="EUR", terms=terms)
    for at in (42, 43):
        await below(
            "oe_contracts_milestone", at, contract_id=ID.format(41), code=f"M{at}", name="", status="reached",
            reached_at=day(-15).isoformat(), lag_days=5,
        )  # fmt: skip
    await below(
        "oe_contracts_progress_claim", 44, contract_id=ID.format(41), milestone_id=ID.format(43), status="draft"
    )


async def leave(world: World) -> None:
    await world.db.execute("DROP TABLE IF EXISTS oe_case_built")
    await world.clear_apart(
        APART, LETTER, PUNCH, "oe_qms_ncr", "oe_openings_request", "oe_site_notices_notice", "oe_rfi_rfi",
        "oe_submittals_submittal", "oe_variations_request", "oe_temp_works_permit", "oe_temp_works_item",
        "oe_dlp_defect", "oe_dlp_warranty", "oe_inspections_inspection", "oe_ncr_ncr", "oe_clash_issue",
        "oe_clash_run", "oe_bcf_topic", "oe_tasks_task", "oe_compliance_docs_doc", "oe_bid_management_package",
        "oe_signing_session", "oe_contracts_contract",
    )  # fmt: skip


def counts(overdue: int, approaching: int, items: int) -> Callable[[Any], bool]:
    return lambda body: (
        (body["overdue_count"], body["approaching_count"], len(body["items"])) == (overdue, approaching, items)
    )


def every_register(body: Any) -> bool:
    return counts(22, 3, 25)(body) and len({item["module"] for item in body["items"]}) == 21


def due(text: str) -> Callable[[World], Awaitable[None]]:
    """The first letter is due then."""

    async def change(world: World) -> None:
        await world.db.execute(f"UPDATE {LETTER} SET response_required_by = $2 WHERE id = $1", ID.format(1), text)

    return change


async def punch_at_noon(world: World) -> None:
    await due(day(-1).isoformat())(world)
    await world.db.execute(f"UPDATE {PUNCH} SET due_date = $2 WHERE id = $1", ID.format(3), moment(-1, 12))


async def built(world: World) -> None:
    """A table with the two indexes that the module builder gives one of a project."""
    await world.db.execute(f"UPDATE {PUNCH} SET due_date = $2 WHERE id = $1", ID.format(3), moment(-1))
    await world.db.execute(
        "CREATE TABLE oe_case_built (id varchar(36), created_at timestamptz, project_id varchar(36))"
    )
    for name, column in (("created", "created_at"), ("project", "project_id")):
        await world.db.execute(f"CREATE INDEX ix_oe_case_built_{name} ON oe_case_built ({column})")


async def not_built(world: World) -> None:
    await world.db.execute("DROP TABLE oe_case_built")


EMPTY = [Case("no deadlines", LIST, check=counts(0, 0, 0))]

CASES = [
    Case("every register", LIST, check=every_register),
    Case("overdue", f"{LIST}&status=overdue", check=counts(22, 3, 22)),
    Case("approaching", f"{LIST}&status=approaching", check=counts(22, 3, 3)),
    Case("a day more", f"{LIST}&approaching_days=4", check=counts(22, 4, 26)),
    Case("up to today", f"{LIST}&approaching_days=0", check=counts(22, 2, 24)),
    Case(
        "the first two",
        f"{LIST}&limit=2",
        check=lambda body: counts(22, 3, 2)(body) and body["items"][0]["days_overdue"] == 100,
    ),
    Case("one register", f"{LIST}&module=correspondence", check=counts(2, 2, 4)),
    Case(
        "claims of a contract",
        f"{LIST}&module=contracts_payment_plan_claim",
        check=lambda body: [item["title"] for item in body["items"]] == ["cmp-8a6f-1 - slab", "cmp-8a6f-2 - M42"],
    ),
    Case(
        "bid packages without the copies",
        f"{LIST}&module=bid_management",
        check=lambda body: [item["title"] for item in body["items"]] == ["cmp-8a6f"],
    ),
    Case("a private task", f"{LIST}&module=issue_tasks", check=lambda body: "hidden" not in json.dumps(body)),
    Case("an unknown register", f"{LIST}&module=none", check=counts(0, 0, 0)),
    Case("the modules of the builder, none of them there", f"{LIST}&module=built_modules", check=counts(0, 0, 0)),
    Case("an unknown status", f"{LIST}&status=late", expect=422, by="python"),
    Case("more days than allowed", f"{LIST}&approaching_days=31", expect=422, by="python"),
    Case("no items", f"{LIST}&limit=0", expect=422, by="python"),
    Case("without a project", "/api/v1/deadlines/", expect=422, by="python"),
    Case("a day in another form", LIST, by="python", before=due("20260110")),
    Case("a day with a clock", LIST, before=due(f"{day(-1)} 08:30"), check=every_register),
    Case("a punch item at noon", LIST, by="python", before=punch_at_noon),
    Case("a module of the builder", LIST, by="python", before=built),
    Case("another register beside it", f"{LIST}&module=punchlist", check=counts(1, 0, 1)),
    Case("without the module again", LIST, before=not_built, check=every_register),
]
