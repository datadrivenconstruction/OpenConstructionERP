"""Norms registry: documents, clauses, citations and import drafts."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kit import UNKNOWN, Case, World

ROOT = "/api/v1/norms-registry/"
DOCUMENT, CLAUSE = "oe_norms_registry_document", "oe_norms_registry_clause"
LINK, DRAFT = "oe_norms_registry_clause_link", "oe_norms_registry_import_draft"
SELECTION = "oe_norms_registry_project_selection"
TABLES = [LINK, SELECTION, CLAUSE, DOCUMENT, DRAFT]
TARGET = "7c5e0000-0000-4000-800b-000000000090"
MADE = "7c5e0000-0000-4000-800b-0000000000{:02d}"
START = datetime(2026, 5, 6, 7, 8, 9, 1200, tzinfo=UTC)
DOCUMENTS = [MADE.format(at) for at in range(6)]
CLAUSES = [MADE.format(20 + at) for at in range(4)]
DRAFTS = [MADE.format(40 + at) for at in range(4)]
#: Country, code, title, edition, status, disciplines, tenant.
LISTED = (
    ("DE", "DIN 1045", "Tragwerke aus Beton", "2023-08", "current", ["structural"], None),
    ("DE", "DIN 276", "Kosten im Bauwesen", "", "superseded", ["cost"], None),
    ("RU", "СП 63.13330.2018", "Бетонные конструкции", "2018", "current", ["structural", "civil"], None),
    ("US", "ACI 318", "Building Code", "19", "withdrawn", [], None),
    ("ZZ", "X-1", "100% {title}", "1", "draft", ["cost"], None),
    ("DE", "DIN 999", "of a tenant", "1", "current", [], "another-company"),
)


async def seed(world: World) -> None:
    for at, (country, code, title, edition, status, disciplines, tenant) in enumerate(LISTED):
        await world.add(
            DOCUMENT,
            id=DOCUMENTS[at],
            tenant_id=tenant,
            country=country,
            code=code,
            title=title,
            edition=edition,
            status=status,
            disciplines=json.dumps(disciplines),
            effective_from=date(2023, 8, 1) if at % 2 else None,
            effective_to=date(2020, 1, 1) if at == 3 else None,
            superseded_by_id=DOCUMENTS[0] if at == 1 else None,
            preset_key="de" if at < 2 else None,
            jurisdiction="",
            issuing_body="ü" if at else "",
            language="de",
            licence_mode="reference",
            licence_note="",
            source_url="",
            verification="to_verify" if at == 1 else "verified",
            created_at=START + timedelta(minutes=at),
        )
    for at, (document, number) in enumerate(((0, "5.2"), (0, "5.1"), (1, "1"), (5, "9"))):
        await world.add(
            CLAUSE,
            id=CLAUSES[at],
            document_id=DOCUMENTS[document],
            parent_id=CLAUSES[0] if at == 1 else None,
            number=number,
            language="de",
            discipline="",
            sort_key=f"{document}.{number}",
            depth=1 + (at == 1),
            title="" if at == 2 else f"Abschnitt {number}",
            body=None if at % 2 else "Beton C30/37 {code}",
            summary="kurz" if at == 0 else None,
            tags=json.dumps(["b", "ä"] if at == 0 else []),
            tables_refs=json.dumps(["T1"] if at == 0 else []),
            figures_refs=json.dumps([]),
        )
    selected = (("country", "DE", None), ("country", "RU", None), ("document", "", 3), ("document", "", 2))
    for at, (kind, country, document) in enumerate(selected):
        await world.add(
            SELECTION,
            project_id=world.projects["shared"],
            kind=kind,
            country=country,
            jurisdiction="",
            document_id=None if document is None else DOCUMENTS[document],
            mode="exclude" if at == 3 else "include",
        )
    for project in ("foreign", "archived"):
        row = {"project_id": world.projects[project], "kind": "document", "country": "", "jurisdiction": ""}
        await world.add(SELECTION, **row, document_id=DOCUMENTS[3], mode="include")
    #: Clause, project; the last clause belongs to another company.
    for at, (clause, project) in enumerate(((0, "shared"), (0, None), (2, "foreign"), (3, None), (1, "archived"))):
        await world.add(
            LINK,
            clause_id=CLAUSES[clause],
            target_kind="rfi.request" if at == 1 else "boq.position",
            target_id=TARGET,
            project_id=None if project is None else world.projects[project],
            relation="refers",
            note="ü" if at else "",
            created_at=START + timedelta(minutes=at),
        )
    for at, tenant in enumerate((None, None, None, "another-company")):
        await world.add(
            DRAFT,
            id=DRAFTS[at],
            tenant_id=tenant,
            source_filename=f"norm {at}.pdf",
            payload=json.dumps({"code": "X", "clauses": [{"number": "1"}]} if at else {}),
            confidence=(0.0, 0.85, 1.0, 0.5)[at],
            engine="heuristic",
            status="applied" if at == 2 else "pending",
            reviewed_at="2026-05-06T07:08:09+00:00" if at == 2 else None,
            review_note="ü" if at == 2 else None,
            created_at=START + timedelta(minutes=at),
        )


def listed(count: int, total: int):
    return lambda body: len(body["items"]) == count and body["total"] == total


DOCS, DOC = ROOT + "documents", ROOT + "documents/{}"
CLAUSE_AT, DRAFT_AT = ROOT + "clauses/{}", ROOT + "drafts/{}"
CASES = [
    Case("stats", ROOT + "stats", check=lambda body: body["documents"] == 5 and body["clauses"] == 3),
    Case("stats, a role that is none", ROOT + "stats", who="nobody", expect=403),
    Case("stats, no sign-in", ROOT + "stats", who=None, expect=401),
    Case("documents", DOCS, check=listed(5, 5)),
    Case("documents of two countries", DOCS + "?country=de,%20ru", check=listed(3, 3)),
    Case("documents of no country", DOCS + "?country=,", check=listed(0, 0)),
    Case("documents, an empty country", DOCS + "?country=", check=listed(5, 5)),
    Case("documents by state", DOCS + "?status=current", check=listed(2, 2)),
    Case("documents by discipline", DOCS + "?discipline=cost", check=listed(2, 2)),
    Case("documents by code", DOCS + "?q=din", check=listed(3, 3)),
    Case("documents by a Cyrillic title", DOCS + "?q=%D0%91%D0%B5%D1%82%D0%BE%D0%BD", check=listed(1, 1)),
    Case("documents, a wildcard", DOCS + "?q=%25", check=listed(5, 5)),
    Case("documents, nothing found", DOCS + "?q=zzz", check=listed(0, 0)),
    Case("documents, a page", DOCS + "?limit=2&offset=1", check=listed(2, 5)),
    Case("documents behind the last", DOCS + "?offset=50", check=listed(0, 5)),
    Case("documents, too many", DOCS + "?limit=1001", expect=422, by="python"),
    Case("documents, a state too long", DOCS + "?status=" + "x" * 21, expect=422, by="python"),
    Case("documents, a role that is none", DOCS, who="nobody", expect=403),
    *(Case(f"document {at}", DOC.format(DOCUMENTS[at])) for at in range(5)),
    Case("document of a tenant", DOC.format(DOCUMENTS[5]), expect=404, by="python"),
    Case("unknown document", DOC.format(UNKNOWN), expect=404, by="python"),
    Case("clauses of a document", DOC.format(DOCUMENTS[0]) + "/clauses", check=lambda body: len(body) == 2),
    Case("clauses of a document without any", DOC.format(DOCUMENTS[3]) + "/clauses", check=lambda body: body == []),
    Case("clauses of a tenant's document", DOC.format(DOCUMENTS[5]) + "/clauses", expect=404, by="python"),
    *(Case(f"clause {at}", CLAUSE_AT.format(CLAUSES[at])) for at in range(3)),
    *(Case(f"citation {at}", CLAUSE_AT.format(CLAUSES[at]) + "/cite") for at in range(3)),
    Case("clause of a tenant", CLAUSE_AT.format(CLAUSES[3]), expect=404, by="python"),
    Case("unknown clause", CLAUSE_AT.format(UNKNOWN) + "/cite", expect=404, by="python"),
    Case("drafts", ROOT + "drafts", check=listed(3, 3)),
    Case("drafts by state", ROOT + "drafts?status=pending", check=listed(2, 2)),
    Case("drafts, a page", ROOT + "drafts?limit=1&offset=1", check=listed(1, 3)),
    Case("drafts, too many", ROOT + "drafts?limit=201", expect=422, by="python"),
    Case("drafts, a role that is none", ROOT + "drafts", who="nobody", expect=403),
    *(Case(f"draft {at}", DRAFT_AT.format(DRAFTS[at])) for at in range(3)),
    Case("draft of a tenant", DRAFT_AT.format(DRAFTS[3]), expect=404, by="python"),
]
SEARCH, LINKS = ROOT + "search", ROOT + "links"
APPLIES = ROOT + "projects/{{{}}}/applicability"


SEARCHED = {
    "a word": "q=Beton",
    "a word with a stemmer": "q=Betons&language=de",
    "another language": "q=Beton&language=EN",
    "a folded word": "q=abschnitt",
    "a number": "q=5.2",
    "a number with its sign": "q=%C2%A7%205.2.",
    "a chapter": "q=5",
    "a code and a number": "q=DIN%201045%205.1",
    "nothing": "q=zzz",
    "only blanks": "q=%20%20",
    "current only": "q=Abschnitt&current_only=true",
    "a country": "q=Abschnitt&country=de,ru",
    "a discipline": "q=Abschnitt&discipline=cost",
    "one": "q=Abschnitt&k=1",
    "of a project": "q=Abschnitt&project_id={shared}",
    "of a project that names none": "q=Abschnitt&project_id={own}",
}
CASES += [
    *(
        Case(f"search, {name}", f"{SEARCH}?{query}", who="lead" if "{own}" in query else "ann")
        for name, query in SEARCHED.items()
    ),
    Case("search finds", SEARCH + "?q=Beton", check=lambda body: body["total"] > 0),
    Case("search without words", SEARCH, expect=422, by="python"),
    Case("search, too many", SEARCH + "?q=a&k=101", expect=422, by="python"),
    Case("search of a foreign project", SEARCH + "?q=a&project_id={foreign}", who="stranger", expect=404),
    Case("search, a role that is none", SEARCH + "?q=a", who="nobody", expect=403),
    Case("links of a member", LINKS),
    Case("links of an admin", LINKS, who="admin", check=lambda body: body["total"] == 4),
    Case("links of a stranger", LINKS, who="stranger"),
    Case("links of a kind", LINKS + "?target_kind=rfi.request", check=lambda body: body["total"] == 1),
    Case("links of a record", LINKS + f"?target_id={TARGET}"),
    Case("links of a clause", LINKS + f"?clause_id={CLAUSES[0]}", check=lambda body: body["total"] == 2),
    Case("links of a project", LINKS + "?project_id={shared}", check=lambda body: body["total"] == 1),
    Case("links, a page", LINKS + "?limit=1&offset=1", who="admin", check=lambda body: len(body["items"]) == 1),
    Case("links behind the last", LINKS + "?offset=9", who="admin", check=lambda body: body["items"] == []),
    Case("links, too many", LINKS + "?limit=501", expect=422, by="python"),
    Case("links of a foreign project", LINKS + "?project_id={foreign}", who="stranger", expect=404),
    Case("links, a role that is none", LINKS, who="nobody", expect=403),
    Case("presets", ROOT + "presets", check=lambda body: len(body) == 9),
    Case("presets, a role that is none", ROOT + "presets", who="nobody", expect=403),
    Case("what applies", APPLIES.format("shared"), check=lambda body: len(body["selections"]) == 4),
    Case("what applies to a project that names none", APPLIES.format("own"), who="lead"),
    Case("what applies to a foreign project", APPLIES.format("foreign"), who="stranger", expect=404),
    Case("what applies, no sign-in", APPLIES.format("shared"), who=None, expect=401),
]
EMPTY = [Case("no documents", DOCS, check=listed(0, 0)), Case("no drafts", ROOT + "drafts", check=listed(0, 0))]
BASE = {
    "/api/v1/norms-registry/projects/{project_id}/applicability": APPLIES.format("shared"),
    "/api/v1/norms-registry/documents/{document_id}": DOC.format(DOCUMENTS[0]),
    "/api/v1/norms-registry/documents/{document_id}/clauses": DOC.format(DOCUMENTS[0]) + "/clauses",
    "/api/v1/norms-registry/clauses/{clause_id}": CLAUSE_AT.format(CLAUSES[0]),
    "/api/v1/norms-registry/clauses/{clause_id}/cite": CLAUSE_AT.format(CLAUSES[0]) + "/cite",
    "/api/v1/norms-registry/drafts/{draft_id}": DRAFT_AT.format(DRAFTS[0]),
}
BASE["DELETE /api/v1/norms-registry/documents/{document_id}"] = DOC.format(DOCUMENTS[4])


def removed(name: str, at: str, expect: int, rows: dict[str, int], **how: Any) -> Case:
    """A removal that leaves `rows`, and nothing when it is refused."""
    how.setdefault("who", "manager")
    return Case(name, DOC.format(at), method="DELETE", expect=expect, leaves=rows, **how)


CASES += [
    removed("remove a document alone", DOCUMENTS[4], 204, {f"DELETE {DOCUMENT}": 1}),
    removed(
        "remove a document with a clause and its link",
        DOCUMENTS[1],
        204,
        {f"DELETE {DOCUMENT}": 1, f"DELETE {CLAUSE}": 1, f"DELETE {LINK}": 1},
    ),
    removed("remove the document of a tenant", DOCUMENTS[5], 404, {}),
    removed("remove no document", UNKNOWN, 404, {}),
]


def changed(name: str, path: str, body: dict, method: str = "PATCH", expect: int = 200, **how: Any) -> Case:
    how.setdefault("who", "manager")
    return Case(name, path, method=method, body=body, expect=expect, **how)


EDITED = DOC.format(DOCUMENTS[0])
NEW_LINK = {"clause_id": CLAUSES[0], "target_kind": "rfi.request", "target_id": MADE.format(91)}
PICKED = {"selections": [{"kind": "country", "country": "de"}, {"kind": "document", "document_id": DOCUMENTS[3]}]}
CASES += [
    changed("retitle a document", EDITED, {"title": "Neu", "effective_from": "2024-01-02", "disciplines": ["cost"]}),
    changed("withdraw a document", EDITED, {"status": "withdrawn", "superseded_by_id": DOCUMENTS[2]}),
    changed("a document for itself only", EDITED, {"licence_mode": "summary"}),
    changed("superseded by itself", EDITED, {"superseded_by_id": DOCUMENTS[0]}, expect=400, by="python"),
    changed("a title of nothing", EDITED, {"title": None}, expect=500, by="python"),
    changed("link a clause", LINKS, {**NEW_LINK, "project_id": "{shared}"}, "POST", 201),
    changed(
        "link a clause again", LINKS, {**NEW_LINK, "target_kind": "boq.position", "target_id": TARGET}, "POST", 201
    ),
    changed("link a clause that is not there", LINKS, {**NEW_LINK, "clause_id": UNKNOWN}, "POST", 404, by="python"),
    changed("choose what applies", APPLIES.format("shared"), PICKED, "PUT"),
    changed(
        "choose a country without one",
        APPLIES.format("shared"),
        {"selections": [{"kind": "country"}]},
        "PUT",
        400,
        by="python",
    ),
]
MOMENTS = {EDITED: ("updated_at",), LINKS: ("created_at", "updated_at")}

CHECKS = ROOT + "projects/{{{}}}/validation"
BASE[CHECKS.replace("{{{}}}", "{project_id}")] = CHECKS.format("shared")


def broken(status: str, *rules: str) -> Any:
    def check(body: dict) -> bool:
        return body["status"] == status and [one["rule_id"].split(".")[1] for one in body["findings"]] == list(rules)

    return check


EVERY_RULE = ("superseded_selected", "superseded_reference", "unverified_reference", "effective_dates")
CASES += [
    Case("rules", CHECKS.format("shared")),
    Case("rules, all of them", CHECKS.format("foreign"), who="ben", check=broken("errors", *EVERY_RULE)),
    Case("rules, all of them, German", CHECKS.format("foreign"), who="ben", headers={"Accept-Language": "de"}),
    Case(
        "rules of a project that is over",
        CHECKS.format("archived"),
        who="lead",
        check=broken("errors", "effective_dates"),
    ),
    Case("rules of a project that names none", CHECKS.format("own"), who="lead", check=broken("passed")),
    Case("rules of a foreign project", CHECKS.format("foreign"), who="stranger", expect=404),
    Case("rules, a role that is none", CHECKS.format("shared"), who="nobody", expect=403),
]
