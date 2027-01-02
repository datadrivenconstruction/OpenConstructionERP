"""The main contract tender: packages, their lists and the bid analysis of a project."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from kit import Case, Reader, World

TABLES = [
    "oe_boq_position",
    "oe_boq_boq",
    "oe_contacts_party_review",
    *(
        f"oe_tendering_{name}"
        for name in (
            "award_terms",
            "negotiation_round",
            "package_document",
            "bid_invitation",
            "clarification",
            "sealing",
            "bid",
            "package",
        )
    ),
    "oe_documents_document",
    "oe_contacts_contact",
    "oe_tendering_bid_file",
    "oe_tendering_package_document",
    "oe_documents_document",
    *(f"oe_tendering_{name}" for name in ("clarification", "sealing", "bid", "package")),
]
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

    await files(world)


async def files(world: World) -> None:
    """On the package of the lead's own project; one link points into another project."""
    for number, (project, revision) in enumerate((("own", "B"), ("own", None), ("foreign", "A")), start=1):
        document = await world.fill(
            "oe_documents_document", id=ID.format(700 + number), project_id=world.projects[project],
            name=f"Plan {number} Ü", category="drawing", file_size=1000 * number, mime_type="application/pdf",
            revision_code=revision, metadata="{}",
        )  # fmt: skip
        await world.fill(
            "oe_tendering_package_document", id=ID.format(800 + number), package_id=ODD, document_id=document,
            created_at=START + timedelta(days=number),
        )  # fmt: skip
    for number, kind in ((1, "x84"), (2, "attachment")):
        await world.fill(
            "oe_tendering_bid_file", id=ID.format(850 + number), package_id=ODD, kind=kind,
            file_name=f"offer {number}.pdf", file_size=number, sha256="ab" * 32, company_name="Alpha",
            recipient_id="r1", uploaded_at=START + timedelta(days=number),
        )  # fmt: skip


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


# Writes. Their records are in a project of lead, so that the reads above do not see them.
W, ZONED, DECIDED, UNSEALED = (ID.format(i) for i in range(11, 15))
BIDS, INVITED, DOCS, LINKS, ROUNDS, QUESTIONS, PEOPLE = (
    [ID.format(base + i) for i in range(1, 6)] for base in (100, 200, 300, 400, 500, 600, 700)
)
rows_of_the_reads = seed


async def seed(world: World) -> None:
    await rows_of_the_reads(world)
    own, lead, ann = world.projects["own"], world.people["lead"], world.people["ann"]
    metadata = {"recipients": [{"id": "r1", "status": "sent"}, {"id": "r2", "note": "Süd"}, 7], "kept": 1.5}
    for ident, state, deadline in (
        (W, "issued", "2026-06-30"),
        (ZONED, "issued", "2026-06-30T12:00:00+02:00"),
        (DECIDED, "awarded", "2026-06-30"),
        (UNSEALED, "evaluating", "2026-06-30"),
    ):
        await world.add(
            "oe_tendering_package",
            id=ident,
            project_id=own,
            name=f"writes {state}",
            description="",
            status=state,
            deadline=deadline,
            metadata=json.dumps(metadata),
        )
    await world.fill("oe_tendering_sealing", package_id=ZONED, dual_opening=False)
    await world.fill("oe_tendering_sealing", package_id=UNSEALED, dual_opening=False, opened_at=START, opened_by=lead)

    for ident, name, project in (
        (DOCS[0], "Plan Süd.pdf", own),
        (DOCS[1], "LV.pdf", own),
        (DOCS[2], "of another project.pdf", world.projects["foreign"]),
    ):
        await world.fill("oe_documents_document", id=ident, project_id=project, name=name, tags="[]", file_size=7)
    await world.fill("oe_tendering_package_document", id=LINKS[0], package_id=W, document_id=DOCS[0], created_at=START)

    for ident, firm, owner, active in (
        (PEOPLE[0], "Eigen", lead, True),
        (PEOPLE[1], "Ruhend", lead, False),
        (PEOPLE[2], "Fremd", ann, True),
    ):
        await world.fill(
            "oe_contacts_contact",
            id=ident,
            contact_type="subcontractor",
            company_name=firm,
            created_by=owner,
            is_active=active,
        )

    linked = {"contact_id": PEOPLE[0], "contact_match_method": "manual", "contact_match_confidence": 1.0}
    for ident, package, values in (
        (BIDS[0], W, {}),
        (BIDS[1], W, linked),
    ):
        await world.add(
            "oe_tendering_bid",
            id=ident,
            package_id=package,
            company_name="Bieter",
            total_amount="10.00",
            currency="EUR",
            contact_email="",
            notes="",
            status="submitted",
            line_items="[]",
            metadata="{}",
            **values,
        )
    for number, package, recipient, values in (
        (0, W, "r1", {}),
        (1, W, "r2", {"revoked_at": START}),
        (2, ZONED, "r1", {}),
        (3, W, "r3", linked),
        (4, ODD, "r1", {}),
    ):
        await world.fill(
            "oe_tendering_bid_invitation",
            id=INVITED[number],
            package_id=package,
            recipient_id=recipient,
            company_name="Bieter",
            email="bid@bid.test",
            token_hash=f"{number:064d}",
            expires_at=START,
            created_at=START,
            draft="{}",
            **values,
        )

    for number, package, values in (
        (0, W, {"status": "open"}),
        (1, W, {"status": "published", "answer": "yes", "answered_at": START, "published_at": START}),
    ):
        await world.fill(
            "oe_tendering_clarification",
            id=QUESTIONS[number],
            package_id=package,
            number=number + 1,
            question="Frage",
            asked_at=START,
            **values,
        )

    for number, package in ((0, W), (1, ZONED), (2, UNSEALED), (3, DECIDED)):
        await world.fill(
            "oe_tendering_negotiation_round",
            id=ROUNDS[number],
            package_id=package,
            bid_id=BIDS[0],
            round_no=number + 1,
            pricing_mode="unit_price",
            note="",
            approval_verdict="{}",
        )
    await world.fill("oe_tendering_award_terms", package_id=W, bid_id=BIDS[0], round_id=ROUNDS[0], note="")


T = "oe_tendering_"
PACKAGE = PACKAGES + "{}"
B = "oe_bid_management_"


def copied(bids: int = 0, invitations: int = 0, questions: int = 0, times: int = 1) -> dict[str, int]:
    """What is left by copying a tender among the bid packages for the first time and then anew.

    No invitation of these tenders names its bid, so every bid also gets an invitation of its own.
    """
    rows = {"submission": bids, "qa": questions, "invitation": bids + invitations, "bidder": bids}
    mapped, again = 3 * bids + invitations + questions, times - 1
    left = {
        f"INSERT {B}package": 1,
        f"UPDATE {B}package": again,
        **{f"INSERT {B}{name}": count * times for name, count in rows.items()},
        **{f"DELETE {B}{name}": count * again for name, count in rows.items()},
        "INSERT oe_tender_legacy_map": mapped + times,
        "UPDATE oe_tender_legacy_map": mapped * again,
        "DELETE oe_tender_legacy_map": again,
    }
    return {kind: count for kind, count in left.items() if count}


COPY, COPIES = copied(2, 3, 2), copied(2, 3, 2, times=2)


def write(
    method: str, name: str, path: str, who: str = "lead", expect: int = 200, body: Any = None, **how: Any
) -> Case:
    if expect not in (0, 200, 204):
        how.setdefault("leaves", {})
    return Case(name, path, who=who, expect=expect, method=method, body=body, **how)


def guarded(method: str, name: str, path: str, body: Any = None) -> list[Case]:
    """Who may not: no right, not a member of the project."""
    return [
        write(method, f"{name}, a viewer", path, "viewer", 403, body),
        write(method, f"{name} of somebody else", path, "stranger", 404, body),
    ]


DOCUMENTS = PACKAGE.format(W) + "/documents/"
ATTACH = {"document_ids": [DOCS[0], DOCS[1], DOCS[1]]}
LINKED = {f"INSERT {T}package_document": 1}
DETACH = DOCUMENTS + LINKS[0] + "/"
DETACHED = {f"DELETE {T}package_document": 1}
RECIPIENT = PACKAGE.format(W) + "/recipients/r1"
REMOVED = {f"UPDATE {T}package": 1, f"UPDATE {T}bid_invitation": 1, **COPY}


def invitation(package: str, number: int, tail: str) -> str:
    return PACKAGE.format(package) + f"/bid-invitations/{INVITED[number]}/{tail}/"


INVITATION = {f"UPDATE {T}bid_invitation": 1}
REVOKED = {**INVITATION, **COPY}
PARTY = invitation(W, 0, "party")
MINE_CONTACT, ASLEEP, THEIRS = ({"contact_id": PEOPLE[i]} for i in range(3))
REVIEWED = {"INSERT oe_contacts_party_review": 1}
UNLINKED = {**REVOKED, **REVIEWED}
BID_PARTY = API + "bids/{}/party/"
QUESTION = PACKAGE.format(W) + "/clarifications/{}/answer/"
ANSWERED = {f"UPDATE {T}clarification": 1, **COPY}
ROUND = PACKAGES + "{}/rounds/{}/"
DROPPED = {f"DELETE {T}negotiation_round": 1, f"UPDATE {T}award_terms": 1}
SAID = {"answer": "  Ja, Süd.  "}

CASES += [
    write("POST", "attach documents", DOCUMENTS, body=ATTACH, leaves=LINKED, check=count(2)),
    write("POST", "attach what is attached", DOCUMENTS, body={"document_ids": [DOCS[0]]}, leaves={}),
    write("POST", "attach, twice", DOCUMENTS, body=ATTACH, again=200, leaves=LINKED),
    write(
        "POST",
        "attach, at once",
        DOCUMENTS,
        expect=0,
        body=ATTACH,
        together=4,
        statuses=(200, 409, 500),
        python_repeats=True,
        leaves=LINKED,
    ),
    write("POST", "attach a document of another project", DOCUMENTS, expect=404, body={"document_ids": [DOCS[2]]}),
    write("POST", "attach no document there is", DOCUMENTS, expect=404, body={"document_ids": [NONE]}),
    write("POST", "attach nothing", DOCUMENTS, expect=422, body={"document_ids": []}, by="python"),
    *guarded("POST", "attach", DOCUMENTS, ATTACH),
    write("DELETE", "detach a document", DETACH, expect=204, leaves=DETACHED),
    write("DELETE", "detach, twice", DETACH, expect=204, again=404, leaves=DETACHED),
    write(
        "DELETE",
        "detach, at once",
        DETACH,
        expect=0,
        together=4,
        statuses=(204, 404),
        python_repeats=True,
        leaves=DETACHED,
    ),
    write("DELETE", "detach no link", DOCUMENTS + NONE + "/", expect=404),
    write("DELETE", "detach a link of another package", PACKAGE.format(ZONED) + f"/documents/{LINKS[0]}/", expect=404),
    *guarded("DELETE", "detach", DETACH),
    write("DELETE", "remove a recipient", RECIPIENT, expect=204, leaves=REMOVED),
    write("DELETE", "remove a recipient, twice", RECIPIENT, expect=204, again=404, leaves=REMOVED),
    write(
        "DELETE",
        "remove a recipient, at once",
        RECIPIENT,
        expect=0,
        together=4,
        statuses=(204, 404),
        python_repeats=True,
        leaves=REMOVED,
    ),
    write("DELETE", "remove no recipient there is", PACKAGE.format(W) + "/recipients/r9", expect=404),
    write(
        "DELETE", "remove a recipient of no package", PACKAGE.format(NONE) + "/recipients/r1", expect=404, by="python"
    ),
    *guarded("DELETE", "remove a recipient", RECIPIENT),
    write("POST", "revoke a link", invitation(W, 0, "revoke"), leaves=REVOKED),
    write(
        "POST",
        "revoke a link, a deadline with a zone",
        invitation(ZONED, 2, "revoke"),
        leaves={**INVITATION, **copied(invitations=1)},
    ),
    write("POST", "revoke a revoked link", invitation(W, 1, "revoke"), leaves={}),
    write(
        "POST",
        "revoke, a deadline in words",
        invitation(ODD, 4, "revoke"),
        by="python",
        leaves={**INVITATION, **copied(invitations=1)},
    ),
    write("POST", "revoke a link of another package", invitation(ZONED, 0, "revoke"), expect=404, by="python"),
    write("POST", "revoke, at once", invitation(W, 0, "revoke"), together=4, python_repeats=True, leaves=REVOKED),
    *guarded("POST", "revoke", invitation(W, 0, "revoke")),
    write("PUT", "link a bidder", PARTY, body=MINE_CONTACT, leaves=REVOKED),
    write("PUT", "link a bidder, twice", PARTY, body=MINE_CONTACT, again=200, leaves={**INVITATION, **COPIES}),
    write("PUT", "link a bidder, at once", PARTY, body=MINE_CONTACT, together=4, leaves=REVOKED),
    write("PUT", "link any contact, administrator", PARTY, "admin", body=THEIRS, leaves=REVOKED),
    write("PUT", "link a contact of somebody else", PARTY, expect=404, body=THEIRS),
    write("PUT", "link no contact there is", PARTY, expect=404, body={"contact_id": NONE}),
    write("PUT", "link a resting contact", PARTY, expect=422, body=ASLEEP),
    write("PUT", "link without a contact", PARTY, expect=422, body={}, by="python"),
    write("PUT", "link in another package", invitation(ZONED, 0, "party"), expect=404, body=MINE_CONTACT, by="python"),
    *guarded("PUT", "link", PARTY, MINE_CONTACT),
    write("DELETE", "unlink a bidder", invitation(W, 3, "party"), leaves=UNLINKED),
    write("DELETE", "unlink nobody", PARTY, leaves=COPY),
    write(
        "DELETE",
        "unlink, twice",
        invitation(W, 3, "party"),
        again=200,
        leaves={**INVITATION, **REVIEWED, **COPIES},
    ),
    *guarded("DELETE", "unlink", invitation(W, 3, "party")),
    write(
        "PUT",
        "link a bid",
        BID_PARTY.format(BIDS[0]),
        body=MINE_CONTACT,
        leaves={f"UPDATE {T}bid": 1, **COPY},
    ),
    write("PUT", "link a bid, somebody else's contact", BID_PARTY.format(BIDS[0]), expect=404, body=THEIRS),
    write("PUT", "link no bid there is", BID_PARTY.format(NONE), expect=404, body=MINE_CONTACT, by="python"),
    *guarded("PUT", "link a bid", BID_PARTY.format(BIDS[0]), MINE_CONTACT),
    write(
        "DELETE",
        "unlink a bid",
        BID_PARTY.format(BIDS[1]),
        leaves={f"UPDATE {T}bid": 1, **REVIEWED, **COPY},
    ),
    write("DELETE", "unlink a bid without a link", BID_PARTY.format(BIDS[0]), leaves=COPY),
    *guarded("DELETE", "unlink a bid", BID_PARTY.format(BIDS[1])),
    write("POST", "answer a question", QUESTION.format(QUESTIONS[0]), body=SAID, leaves=ANSWERED),
    write("POST", "answer, at once", QUESTION.format(QUESTIONS[0]), body=SAID, together=4, leaves=ANSWERED),
    write("POST", "answer a published question", QUESTION.format(QUESTIONS[1]), expect=409, body=SAID),
    write("POST", "answer with blanks", QUESTION.format(QUESTIONS[0]), expect=422, body={"answer": "  "}, by="python"),
    write("POST", "answer no question", QUESTION.format(NONE), expect=404, body=SAID, by="python"),
    *guarded("POST", "answer", QUESTION.format(QUESTIONS[0]), SAID),
    write("DELETE", "delete a round", ROUND.format(W, ROUNDS[0]), expect=204, leaves=DROPPED),
    write("DELETE", "delete a round, twice", ROUND.format(W, ROUNDS[0]), expect=204, again=404, leaves=DROPPED),
    write(
        "DELETE",
        "delete a round, at once",
        ROUND.format(W, ROUNDS[0]),
        expect=0,
        together=4,
        statuses=(204, 404),
        python_repeats=True,
        leaves=DROPPED,
    ),
    write("DELETE", "delete a round before the opening", ROUND.format(ZONED, ROUNDS[1]), expect=409),
    write("DELETE", "delete a round after the opening", ROUND.format(UNSEALED, ROUNDS[2]), expect=204, by="python"),
    write("DELETE", "delete a round of a decided package", ROUND.format(DECIDED, ROUNDS[3]), expect=409, by="python"),
    write("DELETE", "delete a round of another package", ROUND.format(W, ROUNDS[3]), expect=404),
    write("DELETE", "delete no round", ROUND.format(W, NONE), expect=404),
    write("DELETE", "delete a round, an editor", ROUND.format(W, ROUNDS[0]), "ann", 403),
    *guarded("DELETE", "delete a round", ROUND.format(W, ROUNDS[0])),
]
ONE = PACKAGES + PLAIN
OWN = PACKAGES + ODD
CASES += [
    Case(
        "one package with its bids", ONE, unordered=True, check=lambda body: len(body["bids"]) == body["bid_count"] == 9
    ),
    Case("bids of a package", ONE + "/bids/", check=count(9)),
    Case("one sealed package", PACKAGES + SEALED, by="python"),
    Case("bids of an opened package", PACKAGES + OPENED + "/bids/", by="python"),
    Case("one package of somebody else", ONE, who="stranger", expect=404),
    Case("bids, somebody else's project", ONE + "/bids/", who="stranger", expect=404),
    Case("documents of a package", OWN + "/documents/", who="lead", check=lambda body: body["total"] == 2),
    Case("no documents", ONE + "/documents/", check=lambda body: (body["total"], body["limit"]) == (0, 1)),
    Case("documents, somebody else's project", OWN + "/documents/", who="stranger", expect=404),
    Case("files of the bidders", OWN + "/bid-files/", who="lead", check=lambda body: body["total"] == 2),
    Case("no files", ONE + "/bid-files/", check=lambda body: body["items"] == []),
    Case("files, somebody else's project", OWN + "/bid-files/", who="stranger", expect=404),
    Case("an unknown package by id", PACKAGES + NONE, expect=404, by="python"),
]


# Addenda, questions and the removal of a package. Whatever is sent by mail is answered by Python.
NEW, QUIET, BUSY, GONE = (ID.format(i) for i in range(21, 25))
ASKED = [ID.format(i) for i in range(610, 613)]
DRAFTS = [ID.format(i) for i in range(800, 804)]
rows_of_the_writes = seed


def stored_addendum(number: int, **values: Any) -> dict[str, Any]:
    return {
        "id": DRAFTS[number],
        "revision_no": number + 1,
        "title": f"Nachtrag {number}",
        "body": None,
        "published_at": None,
        "published_by_user_id": None,
        "acknowledged_by": [],
        "created_at": START.isoformat(),
        "updated_at": START.isoformat(),
        "document_changes": [],
        "boq_changes": [],
        "new_deadline": None,
        "source_clarification_id": None,
        **values,
    }


async def seed(world: World) -> None:
    await rows_of_the_writes(world)
    changed = [
        {"op": "add", "position_id": "p3", "ordinal": "1.3"},
        {"op": "delete", "position_id": "p1", "ordinal": "1.1"},
    ]
    addenda = [
        stored_addendum(0, published_at=START.isoformat(), published_by_user_id=world.people["ann"]),
        stored_addendum(1),
        stored_addendum(2, boq_changes=changed, new_deadline="2026-08-15"),
    ]
    quiet = {"addenda": addenda, "scope_position_ids": ["p1", "p2"], "recipients": [{"id": "r1", "status": "pending"}]}
    busy = {
        "addenda": [stored_addendum(3)],
        "recipients": [{"id": "r1", "status": "sent", "email": "a@bid.test", "company_name": "Bau"}],
    }
    for ident, status, metadata in (
        (NEW, "draft", {}),
        (QUIET, "issued", quiet),
        (BUSY, "draft", busy),
        (GONE, "awarded", {}),
    ):
        await world.add(
            "oe_tendering_package",
            id=ident,
            project_id=world.projects["own"],
            name="Rohbau Süd",
            description="",
            status=status,
            deadline="2026-07-31",
            metadata=json.dumps(metadata),
        )
    for number, package, answer in ((0, QUIET, " Ja. "), (1, QUIET, ""), (2, BUSY, "Ja.")):
        await world.fill(
            "oe_tendering_clarification",
            id=ASKED[number],
            package_id=package,
            number=number + 1,
            question="Welcher Beton?",
            asked_at=START,
            answer=answer,
            status="answered" if answer else "open",
            answered_at=START if answer else None,
        )


def heard(events: int) -> dict[str, int]:
    """The deliveries of the webhook that the events of a change leave."""
    return {"INSERT oe_integrations_delivery": events, "UPDATE oe_integrations_delivery": events}


LOG = {"INSERT oe_activity_log": 1}
TOLD = {"INSERT oe_notifications_notification": 1}
ADDENDA = PACKAGE.format(NEW) + "/addenda/"
DRAFTED = {f"UPDATE {T}package": 1, **heard(1), **copied()}
#: The tender with the earlier addenda and two questions.
AMONG_OTHERS = {**DRAFTED, **copied(questions=2)}
#: An addendum has no row: its new id is in the metadata of the package and in what tells of it.
NEW_ID = r'(?:(?<="id":")|(?<="id": ")|(?<="addendum_id": "))(?!6a2c)[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
ASK = PACKAGE.format(QUIET) + "/clarifications/"
RAISED = {f"INSERT {T}clarification": 1, **LOG, **heard(1), **copied(questions=3)}
CHANGED = {
    "title": " Nachtrag Süd ",
    "body": "",
    "document_changes": [{"title": " Plan ", "revision": "B"}, {"document_id": NONE, "note": "neu"}],
    "boq_changes": [{"op": "change", "position_id": "p1", "quantity_before": "1", "quantity_after": "2.50"}],
    "new_deadline": "2026-08-01T12:00:00Z",
    "source_clarification_id": ASKED[0],
}


def publish(number: int | str) -> str:
    return API + f"addenda/{number if isinstance(number, str) else DRAFTS[number]}/publish/"


CASES += [
    write("POST", "an addendum", ADDENDA, expect=201, body={"title": "Neu"}, leaves=DRAFTED, random=NEW_ID),
    write("POST", "an addendum with all of it", ADDENDA, expect=201, body=CHANGED, leaves=DRAFTED, random=NEW_ID),
    write("POST", "an addendum after others", PACKAGE.format(QUIET) + "/addenda/", expect=201, body={"title": "Neu"},
          leaves=AMONG_OTHERS, random=NEW_ID, check=lambda body: body["revision_no"] == 4),
    write("POST", "an addendum, no date", ADDENDA, expect=422, body={"title": "Neu", "new_deadline": "soon"}),
    write("POST", "an addendum, no title", ADDENDA, expect=422, body={"title": " "}, by="python"),
    write("POST", "an addendum, no operation", ADDENDA, expect=422, by="python",
          body={"title": "Neu", "boq_changes": [{"op": "move"}]}),
    write("POST", "an addendum, no package", PACKAGE.format(NONE) + "/addenda/", expect=404, body={"title": "x"},
          by="python"),
    *guarded("POST", "an addendum", ADDENDA, {"title": "Neu"}),
    write("POST", "publish an addendum", publish(1),
          leaves={f"UPDATE {T}package": 2, **LOG, **TOLD, **heard(2), **copied(questions=2, times=2)}),
    write("POST", "publish a new deadline and lines", publish(2),
          leaves={f"UPDATE {T}package": 2, **LOG, **TOLD, **heard(4), **copied(questions=2, times=2)},
          check=lambda body: (body["boq_revision_no"], body["previous_deadline"]) == (1, "2026-07-31")),
    write("POST", "publish an addendum by mail", publish(3), by="python", leaves=None),
    write("POST", "publish a published addendum", publish(0), expect=409),
    write("POST", "publish, twice", publish(1), again=409, leaves=None),
    write("POST", "publish no addendum there is", publish(NONE), expect=404),
    write("POST", "publish what is no id", publish("x"), expect=404),
    *guarded("POST", "publish an addendum", publish(1)),
    write("POST", "ask a question", ASK, expect=201, body={"question": " Welcher Stahl? "}, leaves=RAISED,
          check=lambda body: body["number"] == 3),
    write("POST", "ask for a bidder", ASK, expect=201, leaves=RAISED,
          body={"question": "Süd?", "recipient_id": "r1", "asked_by_email": " a@bid.test "}),
    write("POST", "ask a decided tender", PACKAGE.format(GONE) + "/clarifications/", expect=409,
          body={"question": "Wann?"}),
    write("POST", "ask too little", ASK, expect=422, body={"question": " a "}, by="python"),
    *guarded("POST", "ask", ASK, {"question": "Wann?"}),
    write("POST", "promote an answer", ASK + ASKED[0] + "/promote/", expect=201,
          leaves={f"UPDATE {T}clarification": 1, **AMONG_OTHERS}),
    write("POST", "promote, twice", ASK + ASKED[0] + "/promote/", expect=201, again=409, leaves=None),
    write("POST", "promote a question", ASK + ASKED[1] + "/promote/", expect=409),
    write("POST", "promote no question there is", ASK + NONE + "/promote/", expect=404, by="python"),
    *guarded("POST", "promote", ASK + ASKED[0] + "/promote/"),
    write("POST", "publish an answer", ASK + ASKED[0] + "/publish/",
          leaves={f"UPDATE {T}clarification": 1, **LOG, **heard(1), **copied(questions=2)}),
    write("POST", "publish an answer, twice", ASK + ASKED[0] + "/publish/", again=409, leaves=None),
    write("POST", "publish no answer", ASK + ASKED[1] + "/publish/", expect=409),
    write("POST", "publish an answer by mail", PACKAGE.format(BUSY) + f"/clarifications/{ASKED[2]}/publish/",
          by="python", leaves=None),
    *guarded("POST", "publish an answer", ASK + ASKED[0] + "/publish/"),
    write("DELETE", "delete a package", PACKAGE.format(NEW), expect=204,
          leaves={f"DELETE {T}package": 1, **heard(1)}),
    write("DELETE", "delete a package that was sent", PACKAGE.format(BUSY), expect=409),
    write("DELETE", "delete an issued package", PACKAGE.format(W), expect=409),
    write("DELETE", "delete no package there is", PACKAGE.format(NONE), expect=404, by="python"),
    *guarded("DELETE", "delete a package", PACKAGE.format(NEW)),
]  # fmt: skip

# Raising, changing and sealing a package, and what the buyer reads beside it.
FRESH, OPEN, AWARDED, AHEAD, DUAL, DUE, CHASED, ZONE = (ID.format(i) for i in range(31, 39))
rows_before_the_lifecycle = seed


async def seed(world: World) -> None:
    await rows_before_the_lifecycle(world)
    sent = {"id": "r1", "status": "sent", "email": "a@bid.test", "company_name": "Bau S\u00fcd"}
    chased = {"recipients": [sent, {"id": "r2", "status": "pending", "email": ""}], "reminders_sent": {"7": "x"}}
    told = {"rejection_notice": {"state": "sent", "sent_at": START.isoformat()}}
    for ident, status, deadline, metadata in (
        (FRESH, "draft", "2026-07-31", {}),
        (OPEN, "collecting", "2026-07-31", {"kept": "S\u00fcd"}),
        (AWARDED, "awarded", "2026-07-31", {"awarded_bid_id": NONE}),
        (AHEAD, "issued", "2099-01-01T12:00:00Z", {}),
        (DUAL, "issued", "2026-01-01T12:00:00Z", {}),
        (DUE, "issued", "2026-01-01T12:00:00Z", {}),
        (CHASED, "issued", "2099-06-30", chased),
        (ZONE, "issued", "2099-01-01T12:00:00Z", {}),
    ):
        await world.add(
            "oe_tendering_package",
            id=ident,
            project_id=world.projects["own"],
            name="Ausbau",
            description="",
            status=status,
            deadline=deadline,
            metadata=json.dumps(metadata),
        )
    for ident, dual in ((AHEAD, False), (DUAL, True), (DUE, False)):
        await world.fill("oe_tendering_sealing", package_id=ident, dual_opening=dual)
    for company, state, metadata in (("Zweite", "rejected", {}), ("Erste", "rejected", told), ("W", "accepted", {})):
        await world.add(
            "oe_tendering_bid",
            package_id=AWARDED,
            company_name=company,
            total_amount="5.00",
            currency="EUR",
            contact_email="x@bid.test",
            notes="",
            status=state,
            line_items="[]",
            metadata=json.dumps(metadata),
        )


AUDITED = {"INSERT oe_core_audit_log": 1, "INSERT oe_activity_log": 1}
# The time the server says it is.
MOMENTS = {PACKAGE.format(package) + "/sealed/": "server_now" for package in (AHEAD, FRESH)}
CHANGE = {f"UPDATE {T}package": 1, **heard(1), **copied()}
NEW_PACKAGE = {"name": " Fenster ", "project_id": "{own}", "deadline": "2026-09-30", "metadata": {"a": "S\u00fcd"}}
RAISE = {f"INSERT {T}package": 1, **heard(1), **copied()}
BIDDING = {"company_name": " Bieter S\u00fcd ", "total_amount": "1200.50", "contact_email": "a@bid.test"}
FIRST_BID = {f"INSERT {T}bid": 1, f"UPDATE {T}package": 1, **heard(1), **copied(bids=1)}
SEAL = {"mode": "sealed"}


def at(package: str, tail: str = "") -> str:
    return PACKAGE.format(package) + tail


def reads(name: str, package: str, tail: str, check: Any = None, **how: Any) -> list[Case]:
    """The read itself, somebody else's project and no such package."""
    return [
        Case(name, at(package, tail), who="lead", check=check, **how),
        Case(f"{name}, somebody else's project", at(package, tail), who="stranger", expect=404),
        Case(f"{name}, no package", at(NONE, tail), who="lead", expect=404, by="python"),
    ]


CASES += [
    *reads("addenda", QUIET, "/addenda/", lambda body: [entry["revision_no"] for entry in body] == [1, 2, 3]),
    Case("no addenda", at(FRESH, "/addenda/"), who="lead", check=count(0)),
    *reads("the state of a sealed tender", AHEAD, "/sealed/", lambda body: body["state"] == "sealed"),
    Case("the state of an informal tender", at(FRESH, "/sealed/"), who="lead"),
    *reads("bidder links", W, "/bid-invitations/", lambda body: body["total"] == 3, unordered=True),
    Case("no bidder links", at(FRESH, "/bid-invitations/"), who="lead", check=lambda body: body["items"] == []),
    *reads("reminders", CHASED, "/reminders/", lambda body: [r["id"] for r in body["recipients"]] == ["r1"]),
    Case("reminders with nobody to remind", at(FRESH, "/reminders/"), who="lead"),
    *reads("rejections", AWARDED, "/rejections/", lambda body: (len(body["rows"]), body["pending"]) == (2, 1)),
    Case("rejections before an award", at(OPEN, "/rejections/"), who="lead", check=lambda body: body["rows"] == []),
    write("POST", "raise a package", PACKAGES, expect=201, body=NEW_PACKAGE, leaves=RAISE),
    write("POST", "raise a package, no name", PACKAGES, expect=422, body={"project_id": "{own}"}, by="python"),
    write("POST", "raise a package in no project", PACKAGES, expect=404, body={"name": "x", "project_id": NONE}),
    *guarded("POST", "raise a package", PACKAGES, NEW_PACKAGE),
    write("PATCH", "rename a package", at(FRESH), body={"name": "Neu S\u00fcd"}, leaves=CHANGE),
    write("PATCH", "issue a package", at(FRESH), body={"status": "issued", "metadata": {"b": 1}}, leaves=CHANGE),
    write("PATCH", "change nothing", at(FRESH), body={"status": "draft"}, leaves={}),
    write("PATCH", "clear the deadline", at(FRESH), body={"deadline": None}, leaves=CHANGE),
    write("PATCH", "skip a state", at(FRESH), expect=409, body={"status": "evaluating"}),
    write("PATCH", "award by hand", at(UNSEALED), expect=409, body={"status": "awarded"}),
    write("PATCH", "an unknown state", at(FRESH), expect=422, body={"status": "done"}, by="python"),
    write("PATCH", "change no package", at(NONE), expect=404, body={"name": "x"}, by="python"),
    *guarded("PATCH", "change a package", at(FRESH), {"name": "x"}),
    write("POST", "cancel a package", at(OPEN, "/cancel/"), body={"reason": " Zu teuer "}, leaves=CHANGE),
    write("POST", "cancel a decided package", at(AWARDED, "/cancel/"), expect=409, body={}),
    write("POST", "cancel, a reason that is none", at(OPEN, "/cancel/"), expect=422, body={"reason": 1}, by="python"),
    write("POST", "cancel no package", at(NONE, "/cancel/"), expect=404, body={}, by="python"),
    *guarded("POST", "cancel a package", at(OPEN, "/cancel/"), {}),
    write(
        "POST",
        "enter the first bid",
        at(FRESH, "/bids/"),
        expect=201,
        body={**BIDDING, "metadata": {"source": "post", "a": 1}},
        leaves=FIRST_BID,
    ),
    write(
        "POST",
        "enter a bid while collecting",
        at(OPEN, "/bids/"),
        expect=201,
        body={**BIDDING, "currency": " chf "},
        leaves={f"INSERT {T}bid": 1, **heard(1), **copied(bids=1)},
    ),
    write("POST", "enter a bid on a sealed tender", at(AHEAD, "/bids/"), expect=409, body=BIDDING),
    write("POST", "enter a bid on a decided tender", at(AWARDED, "/bids/"), expect=409, body=BIDDING),
    write("POST", "enter a bid without a firm", at(FRESH, "/bids/"), expect=422, body={}, by="python"),
    write("POST", "enter a bid on no package", at(NONE, "/bids/"), expect=404, body=BIDDING, by="python"),
    *guarded("POST", "enter a bid", at(FRESH, "/bids/"), BIDDING),
    write(
        "PUT",
        "seal a tender",
        at(ZONE, "/submission-mode/"),
        body={**SEAL, "dual_opening": True},
        leaves={f"INSERT {T}sealing": 1, **AUDITED},
    ),
    write(
        "PUT",
        "unseal a tender",
        at(AHEAD, "/submission-mode/"),
        body={"mode": "informal"},
        leaves={f"DELETE {T}sealing": 1, **AUDITED},
    ),
    write("PUT", "seal without a time", at(FRESH, "/submission-mode/"), expect=422, body=SEAL),
    write("PUT", "seal a sealed tender again", at(AHEAD, "/submission-mode/"), body=SEAL, leaves=AUDITED),
    write("PUT", "seal past the deadline", at(DUE, "/submission-mode/"), expect=422, body=SEAL),
    write("PUT", "seal a decided tender", at(AWARDED, "/submission-mode/"), expect=409, body=SEAL),
    write("PUT", "seal, no such mode", at(ZONE, "/submission-mode/"), expect=422, body={"mode": "open"}, by="python"),
    write("PUT", "seal no package", at(NONE, "/submission-mode/"), expect=404, body=SEAL, by="python"),
    *guarded("PUT", "seal", at(ZONE, "/submission-mode/"), SEAL),
    write(
        "POST",
        "open a sealed tender",
        at(DUE, "/sealed/open/"),
        leaves={f"UPDATE {T}sealing": 1, **AUDITED, **heard(1)},
    ),
    write("POST", "the first of two opens", at(DUAL, "/sealed/open/"), leaves={f"UPDATE {T}sealing": 1, **AUDITED}),
    write("POST", "open before the deadline", at(AHEAD, "/sealed/open/"), expect=409),
    write("POST", "open an informal tender", at(FRESH, "/sealed/open/"), expect=409),
    write("POST", "open no package", at(NONE, "/sealed/open/"), expect=404, by="python"),
    *guarded("POST", "open", at(DUE, "/sealed/open/")),
]


# The bill a package is raised over, and what is read off it.
COMPARED, ENTERED, UNBILLED, SCOPED = (ID.format(i) for i in range(41, 45))
BILL, PART, ASIDE, SQUARE, CUBE, PIECE, RUN, BLANK = (ID.format(i) for i in range(50, 58))
rows_before_the_bill = seed


async def seed(world: World) -> None:
    await rows_before_the_bill(world)
    own = world.projects["own"]
    await world.fill("oe_boq_boq", id=BILL, project_id=own, name="LV Rohbau")
    for order, (ident, parent, ordinal, unit, quantity, rate, total, metadata) in enumerate(
        (
            (PART, None, "01", "section", "0", "0", "0", {}),
            (SQUARE, PART, "01.01", "m2", "3.5", "10.005", "35.02", {}),
            (CUBE, PART, "01.02", " M3 ", "2", "100.00", "0", {"currency": "EUR"}),
            (ASIDE, None, "02", "", "0", "0", "0", {}),
            (PIECE, ASIDE, "02.01", "pcs", "1", "7", "7.00", {"gaeb_provis": "WithoutTotal"}),
            (RUN, None, "02.02", "lm", "4", "2.5", "10", {}),
            (BLANK, ASIDE, "02.03", "m2", "0", "0", "0", {}),
        )
    ):
        await world.fill(
            "oe_boq_position",
            id=ident,
            boq_id=BILL,
            parent_id=parent,
            ordinal=ordinal,
            description="" if ident == BLANK else f"Los {ordinal} S\u00fcd",
            unit=unit,
            quantity=quantity,
            unit_rate=rate,
            total=total,
            sort_order=order,
            metadata=json.dumps(metadata),
            classification="{}",
            cad_element_ids="[]",
        )
    published = {"id": "a1", "revision_no": 1, "published_at": START.isoformat(), "acknowledged_by": []}
    awards = {PART: {"bid_id": "b1", "company_name": "Alpha"}}
    for ident, boq, metadata in (
        (
            COMPARED,
            BILL,
            {
                "source_section_ids": [PART],
                "scope_position_ids": [SQUARE, CUBE, PIECE],
                "section_awards": awards,
                "addenda": [published, {"id": "a2", "revision_no": 2}],
                "boq_revision_no": 1,
            },
        ),
        (ENTERED, BILL, {"budget_override": "999.5", "line_item_template": [{"position_id": RUN}]}),
        (UNBILLED, None, {}),
        (SCOPED, BILL, {"resource_scope": {"kinds": ["labor"]}}),
    ):
        await world.add(
            "oe_tendering_package",
            id=ident,
            project_id=own,
            boq_id=boq,
            name="Rohbau",
            description="",
            status="collecting",
            metadata=json.dumps(metadata),
        )

    def line(position: str, rate: Any, total: Any) -> dict[str, Any]:
        return {"position_id": position, "unit_rate": rate, "total": total}

    for company, total, currency, lines, metadata in (
        ("Alpha", "250.10", "EUR", [line(SQUARE, "11.115", "38.90"), line(CUBE, 90, 180.5)], {"boq_revision_no": 1}),
        ("Beta", "0", "EUR", [line(SQUARE, "", "0"), line(PIECE, "8", "8")], {"recipient_id": "r9"}),
        ("Gamma", "300", "CHF", [line(SQUARE, "12", "42")], {}),
        ("Delta", "", "", [], {}),
    ):
        await world.add(
            "oe_tendering_bid",
            package_id=COMPARED,
            company_name=company,
            total_amount=total,
            currency=currency,
            contact_email="x@bid.test",
            notes="",
            status="submitted",
            line_items=json.dumps(lines),
            metadata=json.dumps(metadata),
        )


def count_of_events(body: Any) -> bool:
    return [event["kind"] for event in body["events"]] == ["issued", "questions_closed", "closing"]


def names(body: Any) -> list[str]:
    return [section["description"] for section in body["sections"]]


CASES += [
    *reads("the scope of a package", COMPARED, "/scope", lambda body: body["included_position_count"] == 3),
    Case("the scope by its lines", at(ENTERED, "/scope"), who="lead", check=lambda body: not body["sections_recorded"]),
    Case("the scope without a bill", at(UNBILLED, "/scope"), who="lead", check=lambda body: names(body) == []),
    *reads("awards by section", COMPARED, "/section-awards/", lambda body: body["open_sections"] == [ASIDE]),
    Case("sections still open", at(ENTERED, "/section-awards/"), who="lead"),
    Case("no sections without a bill", at(UNBILLED, "/section-awards/"), who="lead"),
    Case("awards by section, sealed", at(AHEAD, "/section-awards/"), who="lead", expect=409, by="python"),
    *reads("the comparison", COMPARED, "/comparison/", lambda body: (body["bid_count"], len(body["rows"])) == (4, 3)),
    Case("the comparison with an entered budget", at(ENTERED, "/comparison/"), who="lead"),
    Case("the comparison without a bill", at(UNBILLED, "/comparison/"), who="lead", check=lambda b: b["rows"] == []),
    Case("the comparison of a resource scope", at(SCOPED, "/comparison/"), who="lead", by="python"),
    *reads("the price mirror", COMPARED, "/price-mirror/", lambda body: body["totals"]["line_count"] == 3),
    Case("the price mirror with an entered budget", at(ENTERED, "/price-mirror/"), who="lead"),
    Case(
        "the price mirror without a bill", at(UNBILLED, "/price-mirror/"), who="lead", check=lambda b: b["rows"] == []
    ),
    Case("the price mirror with its rules", at(COMPARED, "/price-mirror/?validate=true"), who="lead", by="python"),
    Case(
        "the price mirror, no flag", at(COMPARED, "/price-mirror/?validate=maybe"), who="lead", expect=422, by="python"
    ),
    Case("the price mirror, sealed", at(AHEAD, "/price-mirror/"), who="lead", expect=409, by="python"),
    Case("the comparison, sealed", at(AHEAD, "/comparison/"), who="lead", expect=409, by="python"),
]


def bid(ident: str) -> str:
    return "/api/v1/bid-management/tenders/main-contract/bids/" + ident


# One bid of an open package, one of an awarded one and one of a sealed one.
LOOSE, WON, HIDDEN, AWARDED_PACKAGE = (ID.format(i) for i in range(45, 49))
SHUT = ID.format(59)
rows_before_the_change = seed


async def seed(world: World) -> None:
    await rows_before_the_change(world)
    await world.add(
        "oe_tendering_package",
        id=AWARDED_PACKAGE,
        project_id=world.projects["own"],
        name="Vergeben",
        description="",
        status="awarded",
        metadata=json.dumps({}),
    )
    await world.add(
        "oe_tendering_package",
        id=SHUT,
        project_id=world.projects["own"],
        name="Versiegelt",
        description="",
        status="collecting",
        metadata=json.dumps({}),
    )
    await world.fill("oe_tendering_sealing", package_id=SHUT, dual_opening=False)
    for ident, package in ((LOOSE, UNBILLED), (WON, AWARDED_PACKAGE), (HIDDEN, SHUT)):
        await world.add(
            "oe_tendering_bid",
            id=ident,
            package_id=package,
            company_name="Epsilon",
            total_amount="100",
            currency="EUR",
            contact_email="",
            notes="",
            status="submitted",
            line_items=json.dumps([]),
            metadata=json.dumps({"recipient_id": "r1"}),
        )


def patch(name: str, ident: str, body: dict[str, Any], expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "lead")
    return Case(name, bid(ident), method="PATCH", body=body, expect=expect, **how)


CASES += [
    patch(
        "a bid, changed",
        LOOSE,
        {
            "company_name": " Zeta GmbH ",
            "contact_email": "a@zeta.test",
            "total_amount": "120.50",
            "currency": "eur",
            "submitted_at": "2026-01-02",
            "notes": "n",
            "metadata": {"round": 2},
        },
        check=lambda body: body["metadata"] == {"recipient_id": "r1", "round": 2},
    ),
    patch("a bid, its date taken back", LOOSE, {"submitted_at": None}),
    patch("a bid, nothing sent", LOOSE, {}),
    patch("a decided bid, its note", WON, {"notes": "later", "total_amount": "100"}),
    patch("a decided bid, its money", WON, {"total_amount": "90"}, 409),
    patch("a bid, somebody else's project", LOOSE, {"notes": "x"}, 404, who="stranger"),
    patch("no such bid", NONE, {"notes": "x"}, 404, by="python"),
    patch("a bid, no company", LOOSE, {"company_name": " "}, 422, by="python"),
    patch("a bid, no such status", LOOSE, {"status": "won"}, 422, by="python"),
    patch("a bid, accepted", LOOSE, {"status": "accepted"}, by="python"),
    patch("a sealed bid", HIDDEN, {"notes": "x"}, 409, by="python"),
]


# Negotiated offers on the bids of the open package.
OFFER, OTHER_OFFER = ID.format(49), ID.format(58)
rows_before_the_rounds = seed


async def seed(world: World) -> None:
    await rows_before_the_rounds(world)
    for ident, company, lines in (
        (OFFER, "Eta", [{"position_id": SQUARE, "quantity": "3.5", "unit_rate": "10", "total": "35"}]),
        (OTHER_OFFER, "Theta", []),
    ):
        await world.add(
            "oe_tendering_bid",
            id=ident,
            package_id=ENTERED,
            company_name=company,
            total_amount="1000.5",
            currency="JPY" if not lines else "EUR",
            contact_email="",
            notes="",
            status="submitted",
            line_items=json.dumps(lines),
            metadata=json.dumps({}),
        )
    for number, (bid_id, mode, lump, final) in enumerate(
        ((OFFER, "unit_price", None, True), (OFFER, "lump_sum", "30", False), (OTHER_OFFER, "unit_price", None, False))
    ):
        await world.fill(
            "oe_tendering_negotiation_round",
            id=ID.format(60 + number),
            package_id=ENTERED,
            bid_id=bid_id,
            round_no=number + 1,
            pricing_mode=mode,
            lines_total="35",
            lump_sum=lump,
            discount_percent="2.5",
            note="",
            is_final=final,
            approval_verdict="{}",
        )


def offered(name: str, body: dict[str, Any], expect: int = 201, ident: str = OFFER, **how: Any) -> Case:
    how.setdefault("who", "lead")
    return Case(name, at(ENTERED, f"/bids/{ident}/rounds/"), method="POST", body=body, expect=expect, **how)


def final(name: str, number: int, query: str = "", expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "lead")
    path = at(ENTERED, f"/rounds/{ID.format(60 + number)}/final/{query}")
    return Case(name, path, method="POST", expect=expect, **how)


CASES += [
    *reads("the leveled bids", COMPARED, "/leveling-matrix/", lambda body: len(body["rows"]) == 3),
    Case("leveled bids, one of them in yen", at(ENTERED, "/leveling-matrix/"), who="lead"),
    Case("leveled bids without a bill", at(UNBILLED, "/leveling-matrix/"), who="lead", check=lambda b: b["rows"] == []),
    Case("leveled bids of a resource scope", at(SCOPED, "/leveling-matrix/"), who="lead", by="python"),
    Case("leveled bids, sealed", at(AHEAD, "/leveling-matrix/"), who="lead", expect=409, by="python"),
    *reads("the negotiation rounds", ENTERED, "/rounds/", lambda body: body["total"] == 3),
    Case("no rounds yet", at(COMPARED, "/rounds/"), who="lead", check=lambda body: body["limit"] == 1),
    offered("a further offer", {"discount_percent": "1.25", "note": " n "}),
    offered("a lump sum offer", {"pricing_mode": "lump_sum", "lump_sum": 990}),
    offered("an offer of a bid without lines", {}, ident=OTHER_OFFER),
    offered("a lump sum without its amount", {"pricing_mode": "lump_sum"}, 422, by="python"),
    offered("an offer over 100 percent off", {"discount_percent": 101}, 422, by="python"),
    offered("an offer, no such bid", {}, 404, ident=NONE, by="python"),
    offered("an offer, somebody else's project", {}, 404, who="stranger"),
    final("the second offer is final", 1),
    final("the final offer stays final", 0),
    final("the mark taken off", 0, "?final=false"),
    final("no such mark", 0, "?final=maybe", 422, by="python"),
    final("no such round", 9, expect=404),
    final("a final offer, somebody else's project", 0, expect=404, who="stranger"),
]


# The header of a package, its timeline, acknowledgements, recipients and drawing excerpts.
HOLDING, HOUSE, SHUT, LINE, OTHER_LINE, KNOWN, FIRM = (ID.format(i) for i in range(1500, 1507))
DIRECTORY = ID.format(1507)
rows_before_the_header = seed


async def seed(world: World) -> None:
    await rows_before_the_header(world)
    own = world.projects["own"]
    for ident, name, active in ((HOUSE, "Bau S\u00fcd GmbH", True), (SHUT, "", False)):
        await world.fill(
            "oe_legal_entities_entity", id=ident, code=f"E{ident[-4:]}", legal_name=name, name="Bau", is_active=active
        )
    for ident, project in ((LINE, own), (OTHER_LINE, world.projects["foreign"])):
        await world.fill(
            "oe_costmodel_cost_line",
            id=ident,
            project_id=project,
            code=f"C{ident[-4:]}",
            description="Rohbau",
            estimate_amount="1200.50",
        )
    await world.add(
        "oe_tendering_package",
        id=HOLDING,
        project_id=own,
        name="Rohbau",
        description="",
        status="issued",
        deadline="2026-07-31T12:00:00+02:00",
        metadata=json.dumps(
            {
                "issued_at": START.isoformat(),
                "tender_rules": {"questions_close_days_before_closing": 10},
                "recipients": [{"id": "r1", "email": " Da@Bid.Test ", "company_name": "Da", "status": "sent"}],
            }
        ),
    )
    lead = world.people["lead"]
    for ident, email in ((KNOWN, "Known@Bid.Test"), (FIRM, "firm@bid.test")):
        await world.fill(
            "oe_contacts_contact",
            id=ident,
            contact_type="subcontractor",
            primary_email=email,
            tenant_id=lead,
            created_by=lead,
            is_active=True,
        )
    await world.fill("oe_subcontractors_subcontractor", id=DIRECTORY, contact_id=FIRM, is_active=True)


def header(name: str, body: Any, expect: int = 200, package: str = HOLDING, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", {f"UPDATE {T}package": 1, **copied()})
    return write("PUT", name, at(package, "/header/"), expect=expect, body=body, **how)


def recipient(name: str, body: dict[str, Any], expect: int = 201, **how: Any) -> Case:
    if expect == 201:
        how.setdefault("leaves", {f"UPDATE {T}package": 1, **copied()})
        how.setdefault("random", NEW_ID)
    firm = {"company_name": " Neu ", "email": "neu@bid.test", **body}
    return write("POST", name, at(HOLDING, "/recipients/"), expect=expect, body=firm, **how)


def excerpts(name: str, items: Any, expect: int = 200, package: str = NEW, **how: Any) -> Case:
    return write("PUT", name, at(package, "/excerpts/"), expect=expect, body={"items": items}, **how)


def acknowledge(number: int) -> str:
    return API + f"addenda/{DRAFTS[number]}/acknowledge/"


ALL_FIELDS = {
    "legal_entity_id": HOUSE,
    "cost_line_id": LINE,
    "trade": "  Rohbau S\u00fcd ",
    "issue_date": "2026-03-01",
    "questions_until": "2026-05-01",
    "bids_due": "2026-04-01",
    "award_planned": "2026-06-01",
    "buyer_id": "someone",
    "estimator_id": "",
}
SHEET = {"document_id": DOCS[0], "page": 2, "label": " Wand ", "position_ids": [SQUARE]}
BIDDER = {"bidder_id": " firm-1 "}
FILED = {f"INSERT {T}package_document": 2, f"UPDATE {T}package": 1, **copied()}
ACKNOWLEDGED = {f"UPDATE {T}package": 1, **LOG, **copied(questions=2)}


CASES += [
    *reads("a header", HOLDING, "/header/", lambda body: body["active_entity_count"] >= 1),
    Case("a header over a bill", at(COMPARED, "/header/"), who="lead"),
    Case(
        "a header with an entered budget", at(ENTERED, "/header/"), who="lead", check=lambda b: b["budget"] == "999.5"
    ),
    Case("a header without a bill", at(UNBILLED, "/header/"), who="lead", check=lambda body: body["budget"] == "0"),
    Case("a header of a resource scope", at(SCOPED, "/header/"), who="lead", by="python"),
    header("the whole header", ALL_FIELDS, check=lambda body: body["warnings"] == ["questions_until_after_bids_due"]),
    header("the header cleared", {"trade": " ", "cost_line_id": None}, leaves=copied()),
    header("the header with nothing sent", {}, leaves={}),
    header("the header, company switched off", {"legal_entity_id": SHUT}, 422),
    header("the header, no such company", {"legal_entity_id": NONE}, 422),
    header("the header, line of another project", {"cost_line_id": OTHER_LINE}, 422),
    header("the header, no date", {"bids_due": "soon"}, 422, by="python"),
    header("the header, trade too long", {"trade": "x" * 121}, 422, by="python"),
    header("the company of a decided package", {"legal_entity_id": HOUSE}, 409, package=DECIDED),
    header("the trade of a decided package", {"trade": "Dach"}, package=DECIDED, leaves=None),
    header("the header, no package", {}, 404, package=NONE, by="python"),
    header("the header sent twice", {"trade": "Dach"}, again=200, leaves=None),
    *guarded("PUT", "the header", at(HOLDING, "/header/"), {"trade": "Dach"}),
    *reads("a timeline", QUIET, "/timeline/", lambda body: body["events"][-1]["kind"] == "closing"),
    Case("a timeline with its own rules", at(HOLDING, "/timeline/"), who="lead", check=count_of_events),
    Case("a timeline with nothing on it", at(UNBILLED, "/timeline/"), who="lead", check=lambda b: b["events"] == []),
    write("POST", "an acknowledgement", acknowledge(0), body=BIDDER, leaves=ACKNOWLEDGED),
    write("POST", "an acknowledgement twice", acknowledge(0), body=BIDDER, again=200, leaves=None),
    write("POST", "an acknowledgement of a draft", acknowledge(1), expect=409, body=BIDDER),
    write("POST", "an acknowledgement by nobody", acknowledge(0), expect=422, body={"bidder_id": " "}, by="python"),
    write("POST", "an acknowledgement, no addendum", API + f"addenda/{NONE}/acknowledge/", expect=404, body=BIDDER),
    *guarded("POST", "an acknowledgement", acknowledge(0), BIDDER),
    # First of its route: the general cases borrow it, and it makes no new id.
    recipient("a recipient already listed", {"email": "DA@bid.test"}, leaves={}),
    recipient("a recipient", {}),
    recipient("a recipient from the contacts", {"email": "known@bid.test"}),
    recipient("a recipient by contact", {"contact_id": KNOWN, "subcontractor_id": ""}),
    recipient("a recipient twice", {}, again=201, leaves=None),
    recipient("a recipient, no such contact", {"contact_id": NONE}, 404),
    recipient("a recipient of the directory", {"email": "firm@bid.test"}, by="python", leaves=None),
    recipient("a recipient, no address", {"email": "nobody"}, 422, by="python"),
    recipient("a recipient without a name", {"company_name": " "}, 422, by="python"),
    *guarded("POST", "a recipient", at(HOLDING, "/recipients/"), {"company_name": "N", "email": "n@bid.test"}),
    excerpts("excerpts", [SHEET, {**SHEET, "position_ids": [CUBE, SQUARE]}, {"document_id": DOCS[1]}], leaves=FILED),
    excerpts("no excerpts", [], leaves={f"UPDATE {T}package": 1, **copied()}),
    excerpts("excerpts of an unknown document", [{"document_id": NONE}], 404),
    excerpts("excerpts on page zero", [{**SHEET, "page": 0}], 422, by="python"),
    excerpts("excerpts of lines out of scope", [SHEET], 422, package=QUIET, by="python"),
    excerpts("excerpts, no package", [], 404, package=NONE, by="python"),
    *guarded("PUT", "excerpts", at(NEW, "/excerpts/"), {"items": []}),
]


# The award terms of a package and the award they make.
TALKS, SETTLED, SHUT_TALKS = (ID.format(i) for i in range(1600, 1603))
PRICED, ALL_IN, HAGGLED, LISTED_FIRM, DINAR = (ID.format(i) for i in range(1610, 1615))
OPEN_ROUND, FINAL_ROUND, OTHER_ROUND = (ID.format(i) for i in range(1620, 1623))
FIRM_CONTACT, ITS_FIRM = ID.format(1630), ID.format(1631)
rows_before_the_award = seed


async def seed(world: World) -> None:
    await rows_before_the_award(world)
    own = world.projects["own"]
    for ident, state in ((TALKS, "evaluating"), (SETTLED, "awarded"), (SHUT_TALKS, "issued")):
        await world.add(
            "oe_tendering_package",
            id=ident,
            project_id=own,
            name="Vergabe",
            description="",
            status=state,
            metadata=json.dumps({"recipients": []}),
        )
    await world.fill("oe_tendering_sealing", package_id=SHUT_TALKS, dual_opening=False)
    await world.fill(
        "oe_contacts_contact",
        id=FIRM_CONTACT,
        contact_type="subcontractor",
        created_by=world.people["lead"],
        is_active=True,
    )
    await world.fill("oe_subcontractors_subcontractor", id=ITS_FIRM, contact_id=FIRM_CONTACT, is_active=True)
    lines = [
        {"description": "Beton S\u00fcd", "unit": "m3", "quantity": "3.5", "unit_rate": 10.005},
        {"quantity": 2, "unit_rate": "100.00"},
        {"description": "Stahl", "quantity": 1, "unit_rate": 33.33},
        7,
    ]
    for ident, package, currency, total, items, metadata, more in (
        (PRICED, TALKS, "EUR", "268.35", lines, {"revisions": [{}]}, {}),
        (ALL_IN, TALKS, "", "5000", [], {"pricing_mode": "lump_sum"}, {}),
        (HAGGLED, TALKS, "jpy", "900", lines, {}, {}),
        (LISTED_FIRM, TALKS, "EUR", "10", [], {}, {"contact_id": FIRM_CONTACT}),
        (DINAR, SETTLED, "KWD", "0", lines, {}, {}),
    ):
        await world.add(
            "oe_tendering_bid",
            id=ident,
            package_id=package,
            company_name="Bau",
            currency=currency,
            total_amount=total,
            contact_email="",
            notes="",
            status="submitted",
            line_items=json.dumps(items),
            metadata=json.dumps(metadata),
            **more,
        )
    for ident, number, final, lump, mode in (
        (OPEN_ROUND, 1, False, None, "unit_price"),
        (FINAL_ROUND, 2, True, Decimal("850"), "lump_sum"),
    ):
        await world.fill(
            "oe_tendering_negotiation_round",
            id=ident,
            package_id=TALKS,
            bid_id=HAGGLED,
            round_no=number,
            pricing_mode=mode,
            lump_sum=lump,
            discount_percent=Decimal("2.5"),
            is_final=final,
            note="",
            approval_verdict="{}",
        )
    await world.fill(
        "oe_tendering_award_terms",
        package_id=TALKS,
        bid_id=PRICED,
        discount_percent=Decimal("3"),
        retention_percent=Decimal("5"),
        retention_cap_percent=Decimal("10"),
        payment_discount_days=14,
        note="",
    )
    await world.fill("oe_tendering_award_terms", package_id=SETTLED, bid_id=DINAR, note="")


def terms(name: str, body: dict[str, Any], expect: int = 200, package: str = TALKS, **how: Any) -> Case:
    if expect == 200:
        how.setdefault("leaves", {f"UPDATE {T}award_terms": 1})
    return write("PUT", name, at(package, "/award-terms/"), expect=expect, body=body, **how)


def trial(name: str, body: dict[str, Any], expect: int = 200, package: str = TALKS, **how: Any) -> Case:
    how.setdefault("leaves", {})
    return write("POST", name, at(package, "/award-terms/preview/"), expect=expect, body=body, **how)


def bid_award(name: str, bid: str, package: str = TALKS, **how: Any) -> Case:
    return Case(name, at(package, f"/award-preview/?bid_id={bid}"), **{"who": "lead", **how})


DEAL = {"bid_id": PRICED, "discount_percent": "2.5", "lump_sum": 250, "payment_discount_percent": 2, "note": " ok "}


CASES += [
    *reads("award terms", TALKS, "/award-terms/", lambda body: body["preview"]["bid_id"] == PRICED),
    Case("no award terms", at(UNBILLED, "/award-terms/"), who="lead", check=lambda body: body["terms"] is None),
    Case("award terms of an awarded package", at(SETTLED, "/award-terms/"), who="lead", by="python"),
    Case("award terms under seal", at(SHUT_TALKS, "/award-terms/"), who="lead", expect=409, by="python"),
    bid_award("the award of priced lines", PRICED, check=lambda body: body["contract_type"] == "unit_price"),
    bid_award("the award of a lump sum", ALL_IN, check=lambda body: body["contract_sum"] == "5000.00"),
    bid_award("the award of a final offer", HAGGLED, check=lambda body: body["round_no"] == 2),
    bid_award("the award in dinar", DINAR, package=SETTLED, check=lambda body: not body["can_award"]),
    bid_award("the award of a directory firm", LISTED_FIRM, by="python"),
    bid_award("the award of no bid", NONE, expect=404),
    bid_award("the award of a bid elsewhere", DINAR, expect=404),
    bid_award("the award, somebody else's project", PRICED, who="stranger", expect=404),
    trial("an award tried out", DEAL, check=lambda body: body["contract_sum"] == "243.75"),
    trial("a discount on priced lines", {"bid_id": PRICED, "discount_percent": 7.5, "retention_cap_percent": "5"}),
    trial("an award on an earlier round", {"bid_id": HAGGLED, "round_id": OPEN_ROUND}),
    trial("an award tried out, no bid", {"bid_id": NONE}, 404),
    trial("an award over 100 percent off", {"bid_id": PRICED, "discount_percent": 101}, 422, by="python"),
    trial("an award tried out by somebody else", {"bid_id": PRICED}, 404, who="stranger"),
    terms("the terms saved", DEAL, check=lambda body: body["terms"]["discount_percent"] == "2.5"),
    terms("the terms of another bid", {"bid_id": HAGGLED, "round_id": FINAL_ROUND}),
    terms("the terms saved twice at once", DEAL, together=2, python_repeats=True),
    terms("the terms of no bid", {"bid_id": NONE}, 404),
    terms("the terms on no round", {"bid_id": PRICED, "round_id": NONE}, 404),
    terms("the terms on another bid's round", {"bid_id": PRICED, "round_id": FINAL_ROUND}, 422),
    terms("the terms of a decided package", {"bid_id": DINAR}, 409, package=SETTLED),
    terms("the terms without a bid", {}, 422, by="python"),
    terms("the terms, a negative sum", {"bid_id": PRICED, "lump_sum": -1}, 422, by="python"),
    terms("the terms, no package", {"bid_id": PRICED}, 404, package=NONE, by="python"),
    *guarded("PUT", "the terms", at(TALKS, "/award-terms/"), {"bid_id": PRICED}),
]


# The record of the first case is in a project only the lead may open.
READERS = dict.fromkeys(
    (
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/documents/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/bid-files/",
        "DELETE /api/v1/bid-management/tenders/main-contract/packages/{package_id}/documents/{link_id}/",
        "DELETE /api/v1/bid-management/tenders/main-contract/packages/{package_id}/recipients/{recipient_id}",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/bid-invitations/{invitation_id}/revoke/",
        "PUT /api/v1/bid-management/tenders/main-contract/packages/{package_id}/bid-invitations/{invitation_id}/party/",
        "DELETE /api/v1/bid-management/tenders/main-contract/packages/{package_id}/bid-invitations/{invitation_id}/party/",
        "PUT /api/v1/bid-management/tenders/main-contract/bids/{bid_id}/party/",
        "DELETE /api/v1/bid-management/tenders/main-contract/bids/{bid_id}/party/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/clarifications/{clarification_id}/answer/",
        "DELETE /api/v1/bid-management/tenders/main-contract/packages/{package_id}/rounds/{round_id}/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/addenda/",
        "POST /api/v1/bid-management/tenders/main-contract/addenda/{addendum_id}/publish/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/clarifications/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/clarifications/{clarification_id}/promote/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/clarifications/{clarification_id}/publish/",
        "DELETE /api/v1/bid-management/tenders/main-contract/packages/{package_id}",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/leveling-matrix/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/rounds/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/bids/{bid_id}/rounds/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/rounds/{round_id}/final/",
        "PATCH /api/v1/bid-management/tenders/main-contract/bids/{bid_id}",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/price-mirror/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/scope",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/section-awards/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/comparison/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/",
        "PATCH /api/v1/bid-management/tenders/main-contract/packages/{package_id}",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/cancel/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/bids/",
        "PUT /api/v1/bid-management/tenders/main-contract/packages/{package_id}/submission-mode/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/sealed/open/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/addenda/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/sealed/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/bid-invitations/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/reminders/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/rejections/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/header/",
        "PUT /api/v1/bid-management/tenders/main-contract/packages/{package_id}/header/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/timeline/",
        "POST /api/v1/bid-management/tenders/main-contract/addenda/{addendum_id}/acknowledge/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/recipients/",
        "PUT /api/v1/bid-management/tenders/main-contract/packages/{package_id}/excerpts/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/award-terms/",
        "PUT /api/v1/bid-management/tenders/main-contract/packages/{package_id}/award-terms/",
        "POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/award-terms/preview/",
        "GET /api/v1/bid-management/tenders/main-contract/packages/{package_id}/award-preview/",
    ),
    Reader(("lead",), refused=404, by="rust"),
)
# A viewer, who may not write, is turned away before anybody looks at the project.
READERS["POST /api/v1/bid-management/tenders/main-contract/packages/{package_id}/documents/"] = Reader(
    ("lead", "viewer"), refused=404, by="rust"
)
