"""Requirement specifications: profiles, sources, articles and verification records."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from kit import UNKNOWN, Case, World

TABLES = [
    "oe_reqspec_release",
    "oe_reqspec_verification",
    "oe_reqspec_source",
    "oe_reqspec_article",
    "oe_reqspec_profile",
    "oe_reqspec_target",
]
API = "/api/v1/requirement-spec/projects/{shared}/"
VERIFICATIONS = API + "articles/{rs_article}/verifications"
START = datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC)
EVERYWHERE = ("shared", "own", "mine", "foreign", "company", "archived")


def at(minutes: int, microsecond: int = 0) -> datetime:
    return START + timedelta(minutes=minutes, microseconds=microsecond)


async def targets(world: World, requirement: str) -> None:
    """One requirement addressed to the article twice, one of them already confirmed."""
    project, article = world.projects["shared"], world.objects["rs_article"]
    for name, confirmed in (("open", None), ("done", world.people["ann"])):
        world.objects[f"target_{name}"] = await world.fill(
            "oe_reqspec_target",
            project_id=project,
            article_id=article,
            requirement_id=requirement,
            selector_kind="any",
            selector_ref=name,
            link_source="ai",
            confidence=Decimal("0.875") if confirmed is None else None,
            confirmed_by=str(confirmed) if confirmed else None,
        )
    for ref in ("e.ifc", "a.pdf"):
        world.objects[f"source_{ref[0]}"] = str(
            await world.db.fetchval("SELECT id FROM oe_reqspec_source WHERE source_ref = $1 AND project_id = $2", ref, project)
        )
    world.objects["source_id_shared"] = world.objects["source_e"]
    world.objects["profile_on"] = str(await world.db.fetchval("SELECT id FROM oe_reqspec_profile WHERE code = 'Z-DOC'"))


async def linkable(world: World) -> None:
    """A requirement of every project that the writes link."""
    for name in EVERYWHERE:
        of = await world.add(
            "oe_requirements_set",
            project_id=world.projects[name],
            name="Links",
            description="",
            source_type="manual",
            source_filename="",
            status="draft",
            gate_status="{}",
            created_by="",
            metadata="{}",
        )
        world.objects[f"linkable_{name}"] = await world.add(
            "oe_requirements_item",
            requirement_set_id=of,
            entity="wall",
            attribute="width",
            constraint_type="equals",
            constraint_value="1",
            unit="m",
            category="general",
            priority="must",
            source_ref="",
            status="open",
            notes="",
            created_by="",
            metadata="{}",
        )


async def seed(world: World) -> None:
    await linkable(world)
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
    # The source that the standard cases check, once in every project they open.
    for name in ("own", "company", "foreign", "archived"):
        there = {"project_id": world.projects[name]}
        kind = {"source_kind": "document", "element_scheme": "any"}
        of = await world.fill("oe_reqspec_profile", code="A-MODEL", is_active=True, **kind, **there)
        await world.fill("oe_reqspec_source", profile_id=of, source_ref="a.pdf", status="reviewed", **there)
        world.objects[f"source_id_{name}"] = await world.fill(
            "oe_reqspec_source", profile_id=of, source_ref="r.pdf", status="extracted", **there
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
    await targets(world, requirement)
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
    world.objects["requirement_id"] = requirement
    # The project cases name the requirement by their project.
    for name in EVERYWHERE:
        world.objects[f"requirement_id_{name}"] = world.objects[f"linkable_{name}"]
    for name in EVERYWHERE:
        world.objects[f"release_id_{name}"] = await world.add(
            "oe_reqspec_release",
            project_id=world.projects[name],
            article_id=world.objects[f"article_id_{name}"],
            version_no=1,
            status="current",
            snapshot_hash="ab" * 32,
            line_count=1,
            snapshot=json.dumps(
                {"lines": [{"attribute": "width", "value": "1,01", "n": 3, "requirement_id": requirement}], "note": "Tür"}
            ),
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

_, _, SOURCE, _, PROFILE, TARGET = TABLES
ACTIVITY = "oe_activity_log"
SWITCH = API + "profiles/{profile_on}"
CHECK = API + "sources/check"
REVIEW = API + "sources/{source_e}/review"
CONFIRM = API + "targets/{target_open}/confirm"
REMOVE = API + "targets/{target_open}"
HELD = {"profile_code": "A-MODEL", "source_ref": "a.pdf", "source_hash": "new"}


def logged(table: str, verb: str = "UPDATE", times: int = 1) -> dict[str, int]:
    return {f"{verb} {table}": 1, f"INSERT {ACTIVITY}": times}


def write(method: str, name: str, path: str, body: object = None, expect: int = 200, **how) -> Case:
    how = {"who": "ann", "leaves": {}} | how
    return Case(name, path, method=method, body=body, expect=expect, **how)


def refused(method: str, name: str, path: str, body: object, expect: int, **how) -> Case:
    return write(method, name, path, body, expect, **({"by": "python"} | how))


def foreign(path: str) -> str:
    return path.replace("{shared}", "{foreign}")


CASES += [
    write("PATCH", "switch a profile off", SWITCH, {"is_active": False}, leaves=logged(PROFILE)),
    write("PATCH", "switch on what is on", SWITCH, {"is_active": True}, leaves={f"INSERT {ACTIVITY}": 1}),
    write("PATCH", "switch off at once", SWITCH, {"is_active": False}, together=3, leaves=logged(PROFILE, times=3)),
    refused("PATCH", "switch no profile", API + "profiles/" + UNKNOWN, {"is_active": True}, 404),
    refused("PATCH", "switch as viewer", SWITCH, {"is_active": True}, 403, who="viewer"),
    refused("PATCH", "switch from outside", foreign(SWITCH), {"is_active": True}, 404, who="stranger"),
    write("POST", "a source that changed", CHECK, HELD, leaves={f"UPDATE {SOURCE}": 1}),
    write("POST", "a source as it was", CHECK, HELD | {"source_hash": "0f" * 32}),
    write("POST", "a change seen twice", CHECK, HELD, again=200, leaves={f"UPDATE {SOURCE}": 1}),
    refused("POST", "a source nobody has", CHECK, HELD | {"source_ref": "z"}, 404),
    refused("POST", "check as viewer", CHECK, HELD, 403, who="viewer"),
    refused("POST", "check from outside", foreign(CHECK), HELD, 404, who="stranger"),
    write("POST", "review a source", REVIEW, again=409, leaves=logged(SOURCE)),
    refused("POST", "review a reviewed source", API + "sources/{source_a}/review", None, 409),
    refused("POST", "review no source", API + f"sources/{UNKNOWN}/review", None, 404),
    refused("POST", "review as viewer", REVIEW, None, 403, who="viewer"),
    refused("POST", "review from outside", foreign(REVIEW), None, 404, who="stranger"),
    write("POST", "confirm a target", CONFIRM, leaves=logged(TARGET)),
    write("POST", "confirm a target at once", CONFIRM, together=3, python_repeats=True, leaves=logged(TARGET)),
    write("POST", "confirm a confirmed target", API + "targets/{target_done}/confirm"),
    refused("POST", "confirm no target", API + f"targets/{UNKNOWN}/confirm", None, 404),
    refused("POST", "confirm as viewer", CONFIRM, None, 403, who="viewer"),
    refused("POST", "confirm from outside", foreign(CONFIRM), None, 404, who="stranger"),
    write("DELETE", "remove a target", REMOVE, expect=204, again=404, leaves=logged(TARGET, "DELETE")),
    refused("DELETE", "remove no target", API + "targets/" + UNKNOWN, None, 404),
    refused("DELETE", "remove as viewer", REMOVE, None, 403, who="viewer"),
    refused("DELETE", "remove from outside", foreign(REMOVE), None, 404, who="stranger"),
]


# A new source profile and a new link of a requirement.
PROFILES = API + "profiles"
LINKS = API.replace("{shared}", "{mine}") + "articles/{article_id_mine}/targets"
NEW_PROFILE, NEW_LINK = "oe_reqspec_profile", "oe_reqspec_target"
TRAIL = "oe_activity_log"
LINK = {"requirement_id": "{linkable_mine}"}
# Both the article and the requirement are those of the project that is asked for.
LINK_PATH = "POST /api/v1/requirement-spec/projects/{project_id}/articles/{article_id}/targets"
BASE = {LINK_PATH: API + "articles/{article_id_shared}/targets"}
BODY = {LINK_PATH: {"requirement_id": "{linkable}"}}
RECORDS = {LINK_PATH: True}


def added(name: str, path: str, table: str, body: object, expect: int = 201, **how) -> Case:
    rows = {f"INSERT {table}": 1, f"INSERT {TRAIL}": 1} if expect == 201 else {}
    how = {"who": "ann", "leaves": rows} | ({} if expect == 201 else {"by": "python"}) | how
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def profile_case(name: str, body: object, expect: int = 201, **how) -> Case:
    return added(name, how.pop("path", PROFILES), NEW_PROFILE, body, expect, **how)


def link_case(name: str, body: object, expect: int = 201, **how) -> Case:
    return added(name, how.pop("path", LINKS), NEW_LINK, body, expect, **how)


CASES += [
    profile_case(
        "new profile",
        {
            "code": " N-1 ",
            "name": "Ausschreibung Ü",
            "source_kind": "boq",
            "element_scheme": "ifc",
            "mapping": {"columns": {"entity": "Bauteil", "unit": "ME"}, "sheet": 1},
        },
    ),
    profile_case("new profile, only a code", {"code": "N-2"}),
    profile_case("new profile, empty columns", {"code": "N-3", "mapping": {"columns": []}}),
    profile_case("new profile, a code taken", {"code": "Z-DOC"}, 409),
    profile_case("new profile twice", {"code": "N-4"}, again=409),
    profile_case("new profile without a code", {"code": ""}, 422),
    profile_case("new profile of no kind", {"code": "N", "source_kind": "mail"}, 422),
    profile_case("new profile of no scheme", {"code": "N", "element_scheme": "x"}, 422),
    profile_case("new profile, an unknown field", {"code": "N", "mapping": {"columns": {"colour": "a"}}}, 422),
    profile_case("new profile as viewer", {"code": "N"}, 403, who="viewer"),
    profile_case("new profile from outside", {"code": "N"}, 404, path=PROFILES.replace("{shared}", "{foreign}")),
    link_case("new link", LINK),
    link_case(
        "new link of a class",
        LINK | {"selector_kind": "ifc_class", "selector_ref": " IfcWall ", "link_source": "ai", "confidence": 0.875},
    ),
    link_case("new link, any with a ref", LINK | {"selector_ref": "x", "confidence": 0.5}),
    link_case("new link, extracted", LINK | {"link_source": "extracted", "confidence": None}),
    link_case("new link twice", LINK, again=409),
    link_case("new link without a ref", LINK | {"selector_kind": "ifc_guid", "selector_ref": " "}, 422),
    link_case("new link of no kind", LINK | {"selector_kind": "room"}, 422),
    link_case("new link of no source", LINK | {"link_source": "guess"}, 422),
    link_case("new link too sure", LINK | {"confidence": 1.5}, 422),
    link_case("new link to a foreign requirement", {"requirement_id": "{linkable_foreign}"}, 404),
    link_case("new link on a foreign article", LINK, 404, path=API + "articles/{article_id_foreign}/targets"),
    link_case("new link as viewer", LINK, 403, who="viewer"),
]

# ── Bill items, the change feed and the resolution queue ─────────────────────

_MINE = API.replace("{shared}", "{mine}")
_RESOLVE = _MINE + "requirements/{linkable_mine}/resolution"
CASES += [
    Case("bill items", API + "boq-items"),
    Case("bill items by a word", API + "boq-items?q=%20a%20"),
    Case("bill items, a percent sign", API + "boq-items?q=%25", check=lambda body: body["truncated"] is False),
    Case("changes", API + "changes"),
    Case("changes, one at a time", API + "changes?limit=1"),
    Case(
        "changes after a moment",
        API + "changes?cursor=2026-05-06T07%3A09%3A09.001000%2B00%3A00%7C00000000-0000-4000-8000-000000000000",
    ),
    Case("changes of one kind", API + "changes?kind=release"),
    Case("changes of no kind known", API + "changes?kind=other", check=lambda body: body["items"] == []),
    Case("changes with a bad cursor", API + "changes?cursor=x", expect=422, by="python"),
    Case("resolution queue", API + "resolution"),
    Case("resolution queue, another project", API.replace("{shared}", "{foreign}") + "resolution", expect=404),
    Case("set aside", _RESOLVE, method="POST", body={"action": "not_applicable", "note": "Ü"}, expect=200),
    Case("reopen with nothing to undo", _RESOLVE, method="POST", body={"action": "reopen"}, expect=200),
    Case("confirm without targets", _RESOLVE, method="POST", body={"action": "confirm"}, expect=422, by="python"),
    Case("decide nothing known", _RESOLVE, method="POST", body={"action": "forget"}, expect=422, by="python"),
    Case(
        "decide as a viewer",
        _RESOLVE,
        method="POST",
        body={"action": "reopen"},
        expect=403,
        who="viewer",
        by="python",
    ),
]

PROVE = API + "articles/{article_id_shared}/verifications"
PROOF = {"requirement_id": "{requirement_id}", "method": "test", "outcome": "pass"}


def proved(name: str, body: dict, expect: int = 201, path: str = PROVE, **how) -> Case:
    # leaves=None: subscribers.
    how.setdefault("leaves", None if expect < 300 else {})
    return write("POST", "verification" + name, path, body, expect, **how)


CASES += [
    proved("", PROOF | {"actual_value": "ü" * 501, "evidence_ref": "Foto 1", "note": " ok "}),
    proved(": least", PROOF),
    proved(": at once", PROOF, together=2),
    proved(": an unknown method", PROOF | {"method": "guess"}, 422, by="python"),
    proved(": an unknown outcome", PROOF | {"outcome": "passed"}, 422, by="python"),
    proved(": outside the release", PROOF | {"requirement_id": UNKNOWN}, 404, by="python"),
    proved(": no article", PROOF, 404, path=API + "articles/" + UNKNOWN + "/verifications", by="python"),
    proved(": no requirement", {"method": "test", "outcome": "pass"}, 422, by="python"),
    proved(": as viewer", PROOF, 403, who="viewer", by="python"),
    proved(": foreign project", PROOF, 404, path=foreign(PROVE), by="python"),
]

# Rust words these refusals itself, in the words of Python.
BY_RUST = {
    "switch from outside", "check from outside", "review from outside", "confirm from outside",
    "remove from outside", "new profile from outside", "verification: foreign project",
}  # fmt: skip
CASES = [replace(case, by="rust") if case.name in BY_RUST else case for case in CASES]

