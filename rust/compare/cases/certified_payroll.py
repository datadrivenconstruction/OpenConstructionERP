"""Certified payroll registers: determinations with their classifications, assignments, weeks."""

from datetime import UTC, datetime

from kit import Case, World

TABLES = [
    "oe_certpay_line",
    "oe_certpay_week",
    "oe_certpay_assignment",
    "oe_certpay_classification",
    "oe_certpay_determination",
]
ROOT = "/api/v1/certified-payroll/projects/"
WEEK = "/api/v1/certified-payroll/weeks/"
DETERMINATION = "/api/v1/certified-payroll/determinations/"
NOBODY = "00000000-0000-4000-8000-000000000000"
BASE = {
    WEEK + "{week_id}": WEEK + "{certpay_week}",
    DETERMINATION + "{determination_id}": DETERMINATION + "{certpay_determination}",
}


def at(day: int) -> datetime:
    return datetime(2026, 5, day, 8, 0, 0, 120 if day % 2 else 0, tzinfo=UTC)


async def seed(world: World) -> None:
    project = world.projects["shared"]
    classes = []
    for day, authority, identifier in ((1, "state", "CA-7"), (2, "federal", "TX-20"), (3, "federal", "TX-10")):
        determination = await world.add(
            "oe_certpay_determination",
            project_id=project,
            authority=authority,
            identifier=identifier,
            title=f"Löhne {day}",
            determination_method="published_schedule" if day == 1 else None,
            effective_date="2026-01-01" if day == 1 else None,
            currency="USD",
            locked=day == 2,
            created_at=at(day),
            metadata='{"b": 1, "a": [1.5, null]}' if day == 1 else "{}",
        )
        # The newest has a single classification: their order is nowhere said.
        world.objects["certpay_determination"] = determination
        for ordinal, code in enumerate(("ELEC", "CARP")[: 3 - day]):
            classes.append(
                await world.add(
                    "oe_certpay_classification",
                    determination_id=determination,
                    code=code,
                    title=code.title(),
                    basic_hourly_rate="41.50",
                    fringe_rate="0",
                    ordinal=ordinal,
                    created_at=at(day),
                )
            )
    for day, worker in ((4, "Zoe"), (5, "Adam")):
        await world.add(
            "oe_certpay_assignment",
            project_id=project,
            worker_name=worker,
            worker_identifier="1234",
            classification_id=classes[0],
            valid_from="2026-02-01" if day == 4 else None,
            paid_basic_rate="42.00" if day == 4 else None,
            fringe_election="cash" if day == 4 else None,
            created_at=at(day),
        )
    for day, ending in ((6, "2026-05-02"), (7, "2026-05-09"), (8, "2026-05-02")):
        week = await world.add(
            "oe_certpay_week",
            project_id=project,
            week_ending=ending,
            payroll_number=str(day),
            covered_authorities='["federal", "state"]' if day == 6 else "[]",
            status="certified" if day == 6 else "draft",
            signed_at=at(day) if day == 6 else None,
            signed_by=world.people["ann"] if day == 6 else None,
            created_at=at(day),
            metadata="{}",
        )
        world.objects["certpay_draft" if day != 6 else "certpay_week"] = week
    for ordinal, worker in ((2, "Adam"), (1, "Zoë")):
        await world.add(
            "oe_certpay_line",
            week_id=world.objects["certpay_week"],
            worker_name=worker,
            worker_identifier="1234",
            classification_id=classes[0] if ordinal == 1 else None,
            classification_code="ELEC",
            classification_title="Electrician",
            hours_by_day='{"2026-04-30": {"st": "8", "ot": "1.5"}, "2026-04-27": {"st": "8"}}'
            if ordinal == 1
            else "{}",
            straight_hours="16.00",
            overtime_hours="1.5",
            required_basic_rate="41.50",
            required_fringe_rate="0",
            paid_basic_rate="42.00",
            paid_fringe_rate="0",
            fringe_election="cash",
            overtime_multiplier="1.5",
            overtime_base_rate="42.00",
            gross_amount="766.50",
            total_deductions="100",
            net_amount="666.50",
            deductions_detail='[{"type": "tax", "label": "Fed", "amount": "100"}]' if ordinal == 1 else "[]",
            currency="USD",
            ordinal=ordinal,
            note="",
        )


def of(tail: str) -> str:
    return ROOT + "{shared}/" + tail


# Reading payroll needs a manager.
EMPTY = [Case("no weeks yet", of("weeks/"), who="manager", check=lambda body: body == [])]
CASES = [
    Case("determinations", of("determinations/"), who="manager", check=lambda body: len(body) == 3),
    Case("determinations from the second", of("determinations/?offset=1&limit=1"), who="manager"),
    Case("assignments", of("assignments/"), who="manager", check=lambda body: len(body) == 2),
    Case("weeks", of("weeks/"), who="manager", check=lambda body: len(body) == 3),
    Case("one week of the list", of("weeks/?limit=1"), who="manager"),
    Case("too many weeks", of("weeks/?limit=501"), who="manager", expect=422, by="python"),
    Case(
        "a certified week",
        WEEK + "{certpay_week}",
        who="manager",
        check=lambda body: [line["ordinal"] for line in body["lines"]] == [1, 2],
    ),
    Case("a draft week", WEEK + "{certpay_draft}", who="manager", by="python"),
    Case("a week, stranger", WEEK + "{certpay_week}", who="stranger", expect=404),
    Case("no such week", WEEK + NOBODY, who="manager", expect=404, by="python"),
    Case(
        "a determination",
        DETERMINATION + "{certpay_determination}",
        who="manager",
        check=lambda body: len(body["classifications"]) == 0,
    ),
    Case("a determination, stranger", DETERMINATION + "{certpay_determination}", who="stranger", expect=404),
    Case("no such determination", DETERMINATION + NOBODY, who="manager", expect=404, by="python"),
]
