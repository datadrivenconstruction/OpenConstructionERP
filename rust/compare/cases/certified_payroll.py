"""Certified payroll registers: determinations with their classifications, assignments, weeks."""

from datetime import UTC, datetime

from kit import Case, World

TABLES = [
    "oe_certpay_week",
    "oe_certpay_assignment",
    "oe_certpay_classification",
    "oe_certpay_determination",
]
ROOT = "/api/v1/certified-payroll/projects/"
TIMED_AS = "manager"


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
        await world.add(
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
]
