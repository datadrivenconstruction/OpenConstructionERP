"""Norms registry: documents, clauses, citations and import drafts."""

import json
from datetime import UTC, date, datetime, timedelta

from kit import UNKNOWN, Case, World

ROOT = "/api/v1/norms-registry/"
DOCUMENT, CLAUSE = "oe_norms_registry_document", "oe_norms_registry_clause"
LINK, DRAFT = "oe_norms_registry_clause_link", "oe_norms_registry_import_draft"
TABLES = [LINK, CLAUSE, DOCUMENT, DRAFT]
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
            superseded_by_id=DOCUMENTS[0] if at == 1 else None,
            preset_key="din" if at < 2 else None,
            jurisdiction="",
            issuing_body="ü" if at else "",
            language="de",
            licence_mode="reference",
            licence_note="",
            source_url="",
            verification="verified",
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
    Case("documents by code", DOCS + "?q=din", check=listed(2, 2)),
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
EMPTY = [Case("no documents", DOCS, check=listed(0, 0)), Case("no drafts", ROOT + "drafts", check=listed(0, 0))]
BASE = {
    "/api/v1/norms-registry/documents/{document_id}": DOC.format(DOCUMENTS[0]),
    "/api/v1/norms-registry/documents/{document_id}/clauses": DOC.format(DOCUMENTS[0]) + "/clauses",
    "/api/v1/norms-registry/clauses/{clause_id}": CLAUSE_AT.format(CLAUSES[0]),
    "/api/v1/norms-registry/clauses/{clause_id}/cite": CLAUSE_AT.format(CLAUSES[0]) + "/cite",
    "/api/v1/norms-registry/drafts/{draft_id}": DRAFT_AT.format(DRAFTS[0]),
}
