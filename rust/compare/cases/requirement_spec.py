"""Requirement specifications: profiles, sources, articles and verification records."""

import json
from datetime import UTC, datetime, timedelta

from kit import UNKNOWN, Case, World

TABLES = [
    "oe_reqspec_release",
    "oe_reqspec_verification",
    "oe_reqspec_source",
    "oe_reqspec_article",
    "oe_reqspec_profile",
]
API = "/api/v1/requirement-spec/projects/{shared}/"
VERIFICATIONS = API + "articles/{rs_article}/verifications"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


async def seed(world: World) -> None:
    project = world.projects["shared"]
    profile = ""
    for code, name, mapping in (
        ("Z-DOC", "Leistungsbeschreibung Türen", {"zeile": "Position", "a": [1, 2, None, True]}),
        ("A-MODEL", "", {}),
    ):
        profile = await world.add(
            "oe_reqspec_profile",
            project_id=project,
            code=code,
            name=name,
            source_kind="document",
            element_scheme="any",
            mapping=json.dumps(mapping),
            is_active=bool(name),
            created_at=at(0),
        )
    for ref, values in (
        ("c.ifc", {"status": "stale"}),
        ("d.ifc", {"status": "failed"}),
        ("e.ifc", {"status": "extracted"}),
        ("b/Türliste.xlsx", {}),
        (
            "a.pdf",
            {
                "source_hash": "0f" * 32,
                "status": "reviewed",
                "requirement_count": 7,
                "extracted_at": at(5, 120000),
                "reviewed_at": at(9),
                "note": "geprüft",
            },
        ),
    ):
        row = {"source_hash": "", "status": "registered", "requirement_count": 0, "note": ""}
        await world.add(
            "oe_reqspec_source", project_id=project, profile_id=profile, source_ref=ref, **{**row, **values}
        )
    article = ""
    for code, title in (("T-02", "Brandschutztür T30"), ("T-01", "")):
        article = await world.add(
            "oe_reqspec_article",
            project_id=project,
            code=code,
            title=title,
            description="",
            attributes="{}",
            version=1,
            article_kind="component",
            status="draft",
            released_version=0,
        )
    world.objects["rs_article"] = article
    world.objects["article_id_shared"] = article
    for name in ("own", "mine", "foreign", "company", "archived"):
        world.objects[f"article_id_{name}"] = await world.add(
            "oe_reqspec_article",
            project_id=world.projects[name],
            code="T-01",
            title="",
            description="",
            attributes="{}",
            version=1,
            article_kind="component",
            status="draft",
            released_version=0,
        )
    await world.add(
        "oe_reqspec_profile",
        project_id=world.projects["mine"],
        code="FRACTION",
        name="",
        source_kind="document",
        element_scheme="any",
        mapping=json.dumps({"tolerance": 2.5}),
        is_active=True,
    )
    requirement_set = await world.add(
        "oe_requirements_set",
        project_id=world.projects["foreign"],
        name="Set",
        description="",
        source_type="manual",
        source_filename="",
        status="draft",
        gate_status="{}",
        created_by="",
        metadata="{}",
    )
    requirement = await world.add(
        "oe_requirements_item",
        requirement_set_id=requirement_set,
        entity="door",
        attribute="width",
        constraint_type="equals",
        constraint_value="1.01",
        unit="m",
        category="general",
        priority="must",
        source_ref="",
        status="open",
        notes="",
        created_by="",
        metadata="{}",
    )
    for minute, note in ((3, "Maß i.O."), (1, "")):
        await world.add(
            "oe_reqspec_verification",
            project_id=project,
            article_id=article,
            requirement_id=requirement,
            method="measurement",
            outcome="passed",
            actual_value="1,01 m",
            evidence_ref="Foto 4",
            note=note,
            verified_at=at(minute, minute * 1000),
        )
    for name in ("shared", "own", "mine", "foreign", "company", "archived"):
        world.objects[f"release_id_{name}"] = await world.add(
            "oe_reqspec_release",
            project_id=world.projects[name],
            article_id=world.objects[f"article_id_{name}"],
            version_no=1,
            status="current",
            snapshot_hash="ab" * 32,
            line_count=1,
            snapshot=json.dumps({"lines": [{"attribute": "width", "value": "1,01", "n": 3}], "note": "Tür"}),
            released_at=at(40, 5000 if name == "shared" else 0),
            note="Freigabe",
        )


def release(label: str, release_id: str, expect: int = 200, **more) -> Case:
    return Case(f"release, {label}", API + f"releases/{release_id}", expect=expect, **more)


def of_project(path: str) -> list[Case]:
    def case(label: str, project: str, expect: int = 200, **more) -> Case:
        return Case(f"{path}, {label}", API.replace("{shared}", project) + path, expect=expect, **more)

    return [
        case("normal", "{shared}"),
        case("another project", "{mine}"),
        case("unknown project", UNKNOWN, 404),
        case("no id", "nothing", 0, by="python"),
    ]


def verifications(label: str, article: str, expect: int = 200, **more) -> Case:
    return Case(f"verifications, {label}", API + f"articles/{article}/verifications", expect=expect, **more)


EMPTY = [Case("no profiles", "/api/v1/requirement-spec/projects/{mine}/profiles")]
CASES = [
    *[case for case in of_project("profiles") if "another project" not in case.name],
    Case("profiles, a stored fraction", API.replace("{shared}", "{mine}") + "profiles", by="python"),
    *of_project("sources"),
    *of_project("articles"),
    release("normal", "{release_id_shared}"),
    release("of another project", "{release_id_mine}", 404, by="python"),
    release("unknown", UNKNOWN, 404, by="python"),
    release("no id", "nothing", 0, by="python"),
    verifications("normal", "{rs_article}"),
    verifications("unknown article", UNKNOWN, 404, by="python"),
    verifications("no id", "nothing", 0, by="python"),
    Case(
        "verifications, another project",
        VERIFICATIONS.replace("{shared}", "{mine}"),
        expect=404,
        by="python",
    ),
]
