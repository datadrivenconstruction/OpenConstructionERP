"""Cases for the tax profile of a project, stored and proposed."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from typing import Any

from kit import Case, World

ID = "9c1a0000-0000-4000-8000-{:012}"
PROFILE = "/api/v1/project-tax/projects/{}/profile/"
SHARED, MINE = PROFILE.format("{shared}"), PROFILE.format("{mine}")

TABLES = ["oe_project_tax_profile"]

STORED = {
    "tax_method": "simplified", "election_date": date(2024, 1, 31), "lock_months": 1, "grandfathered": True,
    "simplified_basis": "labour", "employer_supplied": True, "taxpayer_size": "small",
    "permit_start_date": date(2023, 12, 1), "contract_date": date(2024, 1, 2), "tender_date": None,
    "standard_edition": "gb50500@2013", "site_subdivision": "CN-SH", "site_city": " Zürich ",
    "home_subdivision": "CN-BJ", "home_city": "ZÜRICH", "notes": 'Vergabe "A" – 市政\n', "updated_by": None,
    "method_history": json.dumps([{"method": "general", "election_date": None, "changed_on": "2024-01-31"}]),
}  # fmt: skip


async def seed(world: World) -> None:
    await world.add("oe_project_tax_profile", id=ID.format(1), project_id=world.projects["shared"], **STORED)


def having(**values: Any) -> Callable[[World], Awaitable[None]]:
    """The stored profile with these values."""

    async def change(world: World) -> None:
        row = {**STORED, **values}
        sets = ", ".join(f"{name} = ${at}" for at, name in enumerate(row, 2))
        await world.db.execute(f"UPDATE oe_project_tax_profile SET {sets} WHERE id = $1", ID.format(1), *row.values())

    return change


def project(country: str | None, created: datetime, standard: str = "din276") -> Callable[[World], Awaitable[None]]:
    """A project without a profile, of this country and age."""

    async def change(world: World) -> None:
        await world.db.execute(
            "UPDATE oe_projects_project SET country_code = $2, created_at = $3, classification_standard = $4 "
            "WHERE id = $1",
            world.projects["mine"], country, created, standard,
        )  # fmt: skip

    return change


def is_so(**fields: Any) -> Callable[[Any], bool]:
    return lambda body: all(body[name] == value for name, value in fields.items())


OLD, LAST = datetime(2010, 1, 1, tzinfo=UTC), datetime(2025, 8, 31, 23, 59, 59, tzinfo=UTC)
FIRST = datetime(2025, 9, 1, tzinfo=UTC)

EMPTY = [Case("nothing stored", SHARED, check=is_so(stored=False, tax_method="general"))]

CASES = [
    Case("stored", SHARED, check=is_so(stored=True, lock_ends_on="2024-02-29", cross_region=False)),
    Case("no lock", SHARED, before=having(lock_months=0), check=is_so(lock_ends_on=None)),
    Case("no months", SHARED, before=having(lock_months=None), check=is_so(lock_ends_on=None)),
    Case("no election", SHARED, before=having(election_date=None), check=is_so(lock_ends_on=None)),
    Case("three years", SHARED, before=having(lock_months=36), check=is_so(lock_ends_on="2027-01-31")),
    Case("other city", SHARED, before=having(home_city="Bern"), check=is_so(cross_region=True)),
    Case("other province", SHARED, before=having(home_city=" "), check=is_so(cross_region=True)),
    Case(
        "the same province",
        SHARED,
        before=having(home_city=None, home_subdivision="cn-sh "),
        check=is_so(cross_region=None),
    ),
    Case("no edition", SHARED, before=having(standard_edition=None), check=is_so(edition_source="none")),
    Case("a blank edition", SHARED, before=having(standard_edition=""), check=is_so(edition_source="none")),
    Case("no history", SHARED, before=having(method_history="null"), check=is_so(method_history=[])),
    Case("the longest lock", SHARED, before=having(lock_months=240), check=is_so(lock_ends_on="2044-01-31")),
    Case(
        "a new project in China",
        MINE,
        before=project("cn", FIRST),
        check=is_so(standard_edition="gb50500@2024", edition_source="derived"),
    ),
    Case("one day older", MINE, before=project("CN", LAST), check=is_so(standard_edition="gb50500@2013")),
    Case("before every edition", MINE, before=project("CN", OLD), check=is_so(standard_edition="gb50500@2013")),
    Case(
        "by its own standard",
        MINE,
        before=project("DE", FIRST, "GB50500"),
        check=lambda body: [row["key"] for row in body["editions"]] == ["gb50500@2013", "gb50500@2024"],
    ),
    Case(
        "a country without editions", MINE, before=project("DE", FIRST), check=is_so(editions=[], standard_edition=None)
    ),
    Case("no country", MINE, before=project(None, FIRST), check=is_so(edition_source="none")),
]
