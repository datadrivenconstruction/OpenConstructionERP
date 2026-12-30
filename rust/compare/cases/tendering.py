"""The main contract tender: packages, their lists and the bid analysis of a project."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from kit import Case, World

TABLES = [f"oe_tendering_{name}" for name in ("clarification", "sealing", "bid", "package")]
API = "/api/v1/bid-management/tenders/main-contract/"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
ID = "6a2c0000-0000-4000-8000-{:012d}"
PLAIN, SEALED, AWAITING, OPENED, FOREIGN, ODD = (ID.format(i) for i in range(1, 7))
NONE = ID.format(999)


async def seed(world: World) -> None:
    at = [START]

    async def add(table: str, **values: Any) -> str:
        at[0] += timedelta(seconds=61, microseconds=1200)
        return await world.add(f"oe_tendering_{table}", **{"created_at": at[0], **values})

    async def package(ident: str, name: str, project: str = "shared", **values: Any) -> None:
        row = {
            "project_id": world.projects[project],
            "name": name,
            "description": "",
            "status": "issued",
            "metadata": "{}",
            **values,
        }
        await add("package", id=ident, **row)

    recipients = [
        {"id": "r1", "company_name": "Müller Bau", "email": "a@bid.test", "status": "sent", "sent_at": "2026-04-01"},
        {"id": "r2", "email": "b@bid.test", "contact_id": None, "subcontractor_id": ID.format(901)},
        "no recipient",
    ]
    excerpts = [{"document_id": ID.format(902), "page": 2, "note": "Grundriss"}, {"document_id": ""}, 7]
    await package(
        PLAIN,
        "Rohbau Süd \u2013 Los 1",
        description='Смета «Б» "quoted"\n',
        deadline="2026-06-30",
        boq_id=ID.format(903),
        legal_entity_id=ID.format(904),
        trade="concrete",
        metadata=json.dumps({"recipients": recipients, "drawing_excerpts": excerpts, "b": {"z": None}}),
    )
    await package(SEALED, "sealed", deadline="2026-06-30T12:00:00+02:00")
    await package(AWAITING, "awaiting the second", deadline="2026-06-30")
    await package(OPENED, "opened", deadline="2026-06-30T12:00:00.000Z")
    await package(FOREIGN, "of somebody else", project="foreign")
    await package(ODD, "a deadline in words", project="own", deadline="end of June")
    for i in range(min(world.scale, 90)):
        await package(ID.format(1000 + i), f"many {i}", project="mine")

    async def sealing(in_package: str, **values: Any) -> None:
        await add("sealing", package_id=in_package, dual_opening=False, **values)

    await sealing(SEALED, created_by=world.people["ann"])
    await sealing(AWAITING, first_approver_id=world.people["ann"], first_approved_at=START)
    await sealing(OPENED, opened_at=START, opened_by=world.people["ben"])

    async def bid(in_package: str, company: str, total: str, currency: str = "EUR") -> None:
        row = {"company_name": company, "total_amount": total, "currency": currency, "contact_email": "", "notes": ""}
        await add("bid", package_id=in_package, status="submitted", line_items="[]", metadata="{}", **row)

    for company, total in (
        ("Alpha", "100.00"),
        ("Beta ", "101.25"),
        ("Gamma", "102.50"),
        ("Delta", "103.75"),
        ("Far Off", "900.00"),
        ("Alpha", "0"),
        ("", "99.99"),
    ):
        await bid(PLAIN, company, total)
    await bid(PLAIN, "Alpha", "50.00", "chf ")
    await bid(PLAIN, "Franc Only", "70", "CHF")
    await bid(OPENED, "Beta", "104.00")
    # Nothing of these may show before the opening.
    await bid(SEALED, "Hidden One", "1.00")
    await bid(SEALED, "Alpha", "5000000.00")
    await bid(AWAITING, "Hidden Two", "2.00", "USD")
    await bid(FOREIGN, "Elsewhere", "12.00")

    async def question(number: int, **values: Any) -> None:
        row = {
            "package_id": PLAIN,
            "number": number,
            "question": f"question {number}",
            "answer": "",
            "status": "open",
            "asked_by_email": "",
            "asked_at": START,
            **values,
        }
        await add("clarification", **row)

    answered = {"answer": "yes", "status": "published", "answered_at": START, "published_at": START}
    await question(2, recipient_id="r1", asked_by_email="a@bid.test")
    await question(1, answered_by=world.people["ann"], addendum_id="ad-1", **answered)


def count(wanted: int):  # noqa: ANN201
    return lambda body: len(body) == wanted


def unopened_stays_out(body: Any) -> bool:
    firms = [vendor["company_name"] for vendor in body["vendors"]]
    return (
        firms[0] == "Far Off"
        and not any(name.startswith("Hidden") for name in firms)
        and body["spread"]["max"] == 900.0
        and body["spread"]["sample_size"] == 7
        and [entry["company_name"] for entry in body["outliers"]] == ["Far Off"]
    )


PACKAGES = API + "packages/"
SHARED = PACKAGES + "?project_id={shared}"
MINE = PACKAGES + "?project_id={mine}"
ANALYSIS = API + "bid-analysis/"


def of_package(name: str, tail: str, **how: Any) -> list[Case]:
    return [
        Case(f"{name} of the package", PACKAGES + PLAIN + tail, **how),
        Case(f"{name} of a sealed package", PACKAGES + SEALED + tail),
        Case(f"{name} of an opened package", PACKAGES + OPENED + tail),
        Case(f"{name} of an unknown package", PACKAGES + NONE + tail, expect=404, by="python"),
        Case(f"{name}, somebody else's project", PACKAGES + PLAIN + tail, who="stranger", expect=404),
        Case(f"{name}, default company", PACKAGES + FOREIGN + tail, who="clerk"),
        Case(f"{name}, foreign package, administrator", PACKAGES + FOREIGN + tail, who="admin"),
        Case(f"{name} of an id that is none", PACKAGES + "nothing" + tail, expect=400, by="python"),
    ]


EMPTY = [
    Case("no packages", SHARED, check=count(0)),
    Case("no bids", ANALYSIS + "?project_id={shared}", check=lambda body: body["spread"]["sample_size"] == 0),
]
CASES = [
    Case(
        "packages, newest first",
        SHARED,
        check=lambda body: (
            [item["sealed"] and item["sealed"]["state"] for item in body]
            == ["opened", "awaiting_second", "sealed", None]
            and [item["bid_count"] for item in body] == [1, 1, 2, 9]
            and body[2]["sealed"]["deadline_utc"] == "2026-06-30T10:00:00Z"
            and body[1]["sealed"]["deadline_utc"] is None
        ),
    ),
    Case("a page", MINE + "&limit=3&offset=2", check=count(3)),
    Case("the largest page", MINE + "&limit=100"),
    Case("a page after the end", MINE + "&offset=1000000", check=count(0)),
    Case("German", SHARED, headers={"Accept-Language": "de"}),
    *(
        Case(f"packages with {query}", f"{SHARED}&{query}", expect=422, by="python")
        for query in ("limit=0", "limit=101", "offset=-1", "limit=x")
    ),
    Case("no project", PACKAGES, expect=422, by="python"),
    Case("root of a project", API + "?project_id={shared}", check=count(4)),
    Case("root without a project", API, check=count(0)),
    Case("root, somebody else's project", API + "?project_id={foreign}", who="stranger", expect=404),
    Case("root, default company", API + "?project_id={foreign}", who="clerk", check=count(1)),
    Case("root, unknown project", API + "?project_id={unknown}", expect=404),
    Case("root, project id that is none", API + "?project_id=nothing", expect=422, by="python"),
    *of_package("recipients", "/recipients/"),
    *of_package("excerpts", "/excerpts/"),
    *of_package("clarifications", "/clarifications/"),
    Case(
        "a page of clarifications",
        PACKAGES + PLAIN + "/clarifications/?offset=1&limit=1",
        check=lambda body: body["total"] == 2 and [item["number"] for item in body["items"]] == [2],
    ),
    Case("clarifications after the end", PACKAGES + PLAIN + "/clarifications/?offset=9"),
    Case("clarifications, bad limit", PACKAGES + PLAIN + "/clarifications/?limit=101", expect=422, by="python"),
    Case("analysis", ANALYSIS + "?project_id={shared}", check=unopened_stays_out),
    Case("analysis of a project without bids", ANALYSIS + "?project_id={mine}"),
    Case("analysis, default company", ANALYSIS + "?project_id={foreign}", who="clerk"),
    Case("analysis, somebody else's project", ANALYSIS + "?project_id={foreign}", who="stranger", expect=404),
    Case("analysis without a project", ANALYSIS, expect=422, by="python"),
]
LARGE = [MINE + "&limit=100"]
