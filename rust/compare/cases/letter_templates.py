"""Cases for the letters a company may word itself."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from kit import Case, World

ID = "6d4e0000-0000-4000-8000-{:012}"
LIST = "/api/v1/letter-templates/"
AWARD, REJECTION, INVITATION = (
    f"{LIST}tendering.{name}" for name in ("award_letter", "rejection_letter", "invitation_email")
)

TABLES = ["oe_letter_templates_override"]


async def override(world: World, at: int, key: str, language: str, project: str | None = None, **text: str) -> None:
    await world.add(
        "oe_letter_templates_override",
        id=ID.format(at),
        template_key=f"tendering.{key}",
        language=language,
        project_id=world.projects[project] if project else None,
        **{"subject": f"subject {at}", "heading": "", "body": "{package} {amount}", "closing": "", **text},
        updated_at=datetime(2026, 1, 1, at // 60, at % 60, tzinfo=UTC),
    )


async def seed(world: World) -> None:
    await override(world, 1, "award_letter", "de", body="Älteres")
    await override(
        world, 2, "award_letter", "de", heading="Zuschlag {package}", body="«{amount}» {unbekannt} {unbekannt}"
    )
    await override(world, 3, "award_letter", "de", "shared", body=" \n", closing="{company} {nobody}")
    await override(world, 4, "award_letter", "cs", "foreign")
    await override(world, 5, "rejection_letter", "fr")
    await world.db.execute("UPDATE oe_projects_project SET locale = 'de-AT' WHERE id = $1", world.projects["shared"])
    await world.db.execute("UPDATE oe_projects_project SET locale = 'xx' WHERE id = $1", world.projects["mine"])


def is_so(source: str, language: str, **more: Any) -> Callable[[Any], bool]:
    return lambda body: {**body, "source": source, "language": language, **more} == body


def issues(*wanted: str) -> Callable[[Any], bool]:
    return lambda body: [f"{row['code']} {row['field']} {row['placeholder']}" for row in body["issues"]] == list(wanted)


async def two_of_one_moment(world: World) -> None:
    await world.db.execute("UPDATE oe_letter_templates_override SET updated_at = now() WHERE project_id IS NULL")


def published(kind: str | None) -> Callable[[World], Awaitable[None]]:
    """A published document template of this kind, or none again."""

    async def change(world: World) -> None:
        for table in ("oe_doc_templates_version", "oe_doc_templates_template"):
            await world.db.execute(f"DELETE FROM {table} WHERE id LIKE $1", f"{ID[:8]}%")
        if kind:
            await world.fill(
                "oe_doc_templates_template", id=ID.format(50), kind=kind, channel="pdf", scope="workspace",
                locale="de", published_version_id=ID.format(51),
            )  # fmt: skip
            await world.fill(
                "oe_doc_templates_version", id=ID.format(51), template_id=ID.format(50), number=1,
                blocks='{"body": "Published"}', action="publish",
            )  # fmt: skip

    return change


EMPTY = [
    Case("nothing changed", LIST, check=lambda body: all(row["customised_languages"] == [] for row in body["items"])),
    Case("as shipped", AWARD, check=is_so("default", "en", issues=[])),
]

CASES = [
    Case(
        "the letters",
        LIST,
        check=lambda body: [row["customised_languages"] for row in body["items"]] == [["de", "de", "it"], [], ["fr"]],
    ),
    Case("without a language", AWARD, check=is_so("default", "en")),
    Case("of the company", f"{AWARD}?language=de", check=is_so("company", "de")),
    Case("a region", f"{AWARD}?language=DE_at", check=is_so("company", "de")),
    Case("its placeholders", f"{AWARD}?language=de-CH", check=issues("unknown_placeholder body unbekannt")),
    Case("of the project", f"{AWARD}?project_id={{shared}}", check=is_so("project", "de")),
    Case(
        "its findings",
        f"{AWARD}?project_id={{shared}}&language=de",
        check=issues(
            "empty_body body ",
            "unknown_placeholder closing nobody",
            "missing_required body package",
            "missing_required body amount",
        ),
    ),
    Case("an empty language", f"{AWARD}?language=&project_id={{shared}}", check=is_so("default", "en")),
    Case("a language of another project", f"{AWARD}?project_id={{shared}}&language=cs", check=is_so("default", "cs")),
    Case("a language it does not have", f"{AWARD}?project_id={{mine}}", check=is_so("default", "en")),
    Case("an invitation", f"{INVITATION}?language=ar", check=is_so("default", "ar")),
    Case("a rejection", f"{REJECTION}?language=fr", check=is_so("company", "fr")),
    Case("for a project of someone else", f"{AWARD}?project_id={{foreign}}", who="stranger", expect=404),
    Case("for no project", f"{AWARD}?project_id=x", expect=422, by="python"),
    Case("a language that is too long", f"{AWARD}?language=abcdefghijk", expect=422, by="python"),
    Case("an unknown letter", f"{LIST}tendering.none", expect=404, by="python"),
    Case("two of one moment", f"{AWARD}?language=de", by="python", before=two_of_one_moment, borrowed=True),
    Case("a published one", f"{AWARD}?language=de", by="python", before=published("tendering.award_letter")),
    Case("a published one of another kind", REJECTION, before=published("tendering.award_letter")),
    Case("no longer published", AWARD, before=published(None), check=is_so("default", "en")),
]

RESET = "/api/v1/letter-templates/tendering.award_letter"
OVERRIDE = TABLES[0]


#: What a letter has in braces and has to keep, where the names in a case are replaced by ids.
IN_BRACES = ("package", "no_such")


async def arrive(world: World) -> None:
    """An override that only the reset removes."""
    await override(world, 90, "award_letter", "it")
    world.objects |= {name: f"{{{name}}}" for name in IN_BRACES}


async def leave(world: World) -> None:
    for name in IN_BRACES:
        world.objects.pop(name, None)
    await world.db.execute(f"DELETE FROM {OVERRIDE} WHERE id = $1", ID.format(90))


CASES += [
    Case("reset", RESET + "?language=it", method="DELETE", expect=204, leaves={f"DELETE {OVERRIDE}": 1}),
    Case("reset what is not there", RESET + "?language=es", method="DELETE", expect=204, by="python"),
    Case("reset without a language", RESET, method="DELETE", expect=422, by="python"),
]


GOOD = {"subject": "Zuschlag {package}", "heading": "", "body": "Text", "closing": "MfG"}


def saved(name: str, expect: int = 200, by: str = "rust", who: str = "manager", path: str = RESET, **more: Any) -> Case:
    body = {**GOOD, "language": "de-AT", **more}
    kept = None if expect == 200 else {}
    again = 200 if expect == 200 else 0
    return Case(name, path, method="PUT", body=body, who=who, expect=expect, by=by, leaves=kept, again=again)


def checked(name: str, expect: int = 200, by: str = "rust", path: str = RESET, **more: Any) -> Case:
    return Case(name, path + "/validate", method="POST", body={**GOOD, **more}, expect=expect, by=by, leaves={})


CASES += [
    saved("a company letter saved"),
    saved("a project letter saved", project_id="{shared}"),
    saved("a letter with errors", 422, "python", body="{no_such}"),
    saved("an empty letter", 422, "python", body=" "),
    saved("a language the letter has not", 422, "python", language="xx"),
    saved("a letter of somebody else's project", 404, who="stranger", project_id="{shared}"),
    saved("an unknown letter saved", 404, "python", path=LIST + "tendering.nothing"),
    saved("too long a subject", 422, "python", subject="x" * 501),
    checked("a good text"),
    checked("a text with findings", body="", subject="{no_such} {no_such}"),
    checked("nothing sent but the defaults", subject="", closing=""),
    checked("an unknown letter checked", 404, "python", path=LIST + "tendering.nothing"),
]
