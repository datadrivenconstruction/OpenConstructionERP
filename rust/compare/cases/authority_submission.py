"""Authority submissions: the generated rows, and the changes of a submission."""

import json
from dataclasses import replace

from generated.authority_submission import CASES as WRITTEN
from generated.authority_submission import ROWS
from kit import (
    UNKNOWN,
    Case,
    Reader,
    World,
    as_sent,
    put,
)

ROOT = "/api/v1/authority-submission/"
PROFILE = ROWS["oe_authority_submission_profile"][0]["id"]
SUBMISSIONS = ROOT + "submissions/?project_id={shared}"

TABLES = ["oe_authority_submission_submission", "oe_authority_submission_profile"]


SHAPED, LISTED, WRONG, FOREIGN = (f"5c1d0000-0000-4000-8000-00000000000{at}" for at in range(4))
RENDER = ROOT + "submissions/{}/render"
READERS = {RENDER.format("{submission_id}"): Reader(("ann",), refused=404, by="rust")}
SPEC = [
    {"name": "project_name", "type": "string", "xml_tag": "ProjectName"},
    {"name": "total", "type": "number", "label": "Gesamt"},
    {"name": "is_final", "type": "boolean"},
    {"name": "not_given"},
    {"type": "string"},
    {"name": "empty", "label": ""},
    {"name": "site", "type": "object", "fields": [{"name": "zip_code"}, {"name": "city", "label": "Ort"}]},
    {"name": "notes", "type": "array"},
    {"name": "nothing", "type": "array"},
    {
        "name": "positions",
        "type": "array",
        "fields": [{"name": "ordinal"}, {"name": "unit_rate", "type": "number"}, {"name": "optional"}],
    },
]
PAYLOAD = {
    "total": 1250.5,
    "project_name": "Brücke «Nord»",
    "is_final": True,
    "empty": None,
    "not_described": 1,
    "site": {"city": "Köln", "zip_code": 50667},
    "notes": ["erste", 2, None, False, ["a", "it's"], {"k": 'say "hi"'}],
    "nothing": None,
    "positions": [{"ordinal": "01.02", "unit_rate": 12.0, "optional": True}, {"ordinal": "it's\n2"}, "loose"],
}


async def seed(world: World) -> None:
    from app.modules.authority_submission.profiles import BUILTIN_PROFILES

    await put(world, ROWS)
    for shipped in BUILTIN_PROFILES:
        row = {"jurisdiction": None, "description": "", **shipped, "is_builtin": True}
        await world.fill(TABLES[1], **row | {"field_spec": json.dumps(row.get("field_spec", []))})
    profile = await world.fill(
        TABLES[1], name="shaped", format_key="custom", root_element="Vergabe", field_spec=json.dumps(SPEC)
    )
    for row, project, payload in (
        (SHAPED, "mine", PAYLOAD),
        (LISTED, "mine", {"positions": []}),
        (WRONG, "mine", {"notes": "a text"}),
        (FOREIGN, "foreign", PAYLOAD),
    ):
        await world.fill(
            TABLES[0],
            id=row,
            project_id=world.projects[project],
            profile_id=profile,
            title="Antrag",
            payload=json.dumps(payload),
            status="draft",
        )


def ours(case: Case) -> Case:
    """Rust refuses a foreign record itself, with the words Python uses."""
    return replace(case, by="rust") if case.name.endswith("a row of a foreign project") else case


EMPTY = [
    Case("submissions, no rows", SUBMISSIONS),
    Case("a profile, no rows", f"{ROOT}profiles/{PROFILE}/", expect=404, by="python"),
]

PROFILES = ROOT + "profiles"


async def without_a_shipped_profile(world: World) -> None:
    await world.db.execute(f"UPDATE {TABLES[1]} SET is_builtin = false WHERE is_builtin AND format_key = 'cobie'")


CASES = [
    Case("profiles", PROFILES, check=lambda b: b[0]["is_builtin"] and not b[-1]["is_builtin"]),
    Case("profiles of a family", PROFILES + "?format_key=cobie", check=lambda b: b[0]["format_key"] == "cobie"),
    Case("profiles of no family", PROFILES + "?format_key=", check=lambda b: b == []),
    Case("profiles, no sign-in", PROFILES, who=None, expect=401),
    Case("profiles, a role that is none", PROFILES, who="nobody", expect=403),
    *map(ours, WRITTEN),
    Case("of a profile", f"{SUBMISSIONS}&profile_id={PROFILE}"),
    Case("of a status nobody has", f"{SUBMISSIONS}&status=no_such", check=lambda b: b == []),
    Case("of an empty status", f"{SUBMISSIONS}&status=", check=lambda b: b == []),
    Case("words", ROOT + "meta", check=lambda b: b["format_keys"][5]["label"] == "Bauantrag Xml"),
    Case("words, no sign-in", ROOT + "meta", who=None, expect=401),
    Case("words, a role that is none", ROOT + "meta", who="nobody", expect=403),
    *(
        Case(f"words in {asked!r}", ROOT + "meta", headers={"Accept-Language": asked})
        for asked in ("de", "es-MX,de;q=0.5", "ru;q=0.9", "fr, de", "*", "DE_at")
    ),
    *(
        Case(f"words with {asked!r}", f"{ROOT}meta?locale={asked}", headers={"Accept-Language": "es"})
        for asked in ("de", "RU-ru", "fr", "", "%20", "deutsch")
    ),
    Case("shown", RENDER.format(SHAPED), check=lambda b: len(b["fields"]) == 8 and "Is Final: Yes" in b["text"]),
    Case("shown without entries", RENDER.format(LISTED), check=lambda b: b["fields"][0]["value"] == []),
    Case("shown with a text for a list", RENDER.format(WRONG), by="python"),
    Case("shown, administrator", RENDER.format(FOREIGN), who="admin"),
    Case("shown, of a foreign project", RENDER.format(FOREIGN), expect=404),
    Case("shown, by a stranger", RENDER.format(SHAPED), who="stranger", expect=404),
    Case("shown, unknown", RENDER.format(UNKNOWN), expect=404, by="python"),
    Case("shown, an id that is none", RENDER.format("nothing"), expect=0, by="python"),
    # Python is asked first and stores it, so Rust finds it there.
    Case(
        "profiles, one of them not stored",
        PROFILES,
        before=without_a_shipped_profile,
        check=lambda body: any(row["is_builtin"] and row["format_key"] == "cobie" for row in body),
    ),
]

KIND, ONE = "oe_authority_submission_profile", "oe_authority_submission_submission"
WRITTEN_SPEC = [
    {"name": "title", "type": "string", "required": True, "xml_tag": "Titel"},
    {"name": "area", "type": "number"},
    {"name": "floors", "type": "integer"},
    {"name": "listed", "type": "boolean"},
    {"name": "parts", "type": "array", "item_tag": "part", "fields": [{"name": "code", "required": True}]},
    {"name": "owner", "type": "object", "fields": [{"name": "name", "required": True}]},
]
GOOD = {
    "title": 'Halle <Süd> & "Nord"',
    "area": 12.5,
    "floors": 3,
    "listed": True,
    "parts": [{"code": "a"}, {"code": ""}, "loose"],
    "owner": {"name": "o"},
}
PASSING = {"title": "Halle", "parts": [{"code": "a"}], "owner": {"name": "o"}}


async def arrive(world: World) -> None:
    """What only the writes need: a profile and submissions in each state."""
    world.objects["own_profile"] = await world.fill(
        KIND,
        name="own profile",
        format_key="generic_xml",
        schema_version="1.0",
        root_element="Antrag",
        field_spec=json.dumps(WRITTEN_SPEC),
        is_builtin=False,
    )
    world.objects["draft"] = await _held(world, "draft", GOOD, None)
    world.objects["passed"] = await _held(world, "validated", PASSING, {"status": "passed"})


async def _held(world: World, status: str, payload: dict, report: dict | None) -> str:
    values = {} if report is None else {"validation_report": json.dumps(report)}
    return await world.fill(
        ONE,
        project_id=world.projects["shared"],
        profile_id=world.objects["own_profile"],
        title=status,
        payload=json.dumps(payload),
        status=status,
        metadata=json.dumps({"a": 1}),
        **values,
    )


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {ONE} WHERE profile_id = $1", world.objects["own_profile"])
    await world.db.execute(f"DELETE FROM {KIND} WHERE id = $1", world.objects["own_profile"])


NEW = ROOT + "submissions/"
DRAFT, PASSED = ROOT + "submissions/{draft}/", ROOT + "submissions/{passed}/"
NOWHERE = f"{ROOT}submissions/{UNKNOWN}/"
BODY = {
    "POST /api/v1/authority-submission/submissions/": {
        "project_id": "{shared}",
        "profile_id": "{own_profile}",
        "title": " New ",
    },
    "PATCH /api/v1/authority-submission/submissions/{submission_id}/": {"title": "Renamed"},
}
FIRST = BODY["POST /api/v1/authority-submission/submissions/"]


def post(name: str, path: str, body=None, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def patch(name: str, path: str, body, expect: int = 200, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


def delete(name: str, path: str, expect: int = 204, **how) -> Case:  # noqa: ANN001, ANN003
    return Case(name, path, method="DELETE", expect=expect, **how)


CASES += [
    post("a new submission", NEW, FIRST, 201),
    post("a new one with data", NEW, {**FIRST, "payload": GOOD, "metadata": {"k": "ü"}}, 201),
    post("of no profile", NEW, {**FIRST, "profile_id": UNKNOWN}, 404, by="python"),
    post("without a title", NEW, {**FIRST, "title": " "}, 422, by="python"),
    patch("rename", DRAFT, {"title": " Renamed "}),
    patch("change nothing", DRAFT, {}),
    patch("the same data keeps the report", PASSED, {"payload": PASSING}),
    patch("other data drops the report", PASSED, {"payload": {"title": "x"}}),
    patch("add to the metadata", DRAFT, {"metadata": {"a": 2, "b": [1.5]}}),
    patch("back to draft", PASSED, {"status": "draft"}),
    patch("accept a draft", DRAFT, {"status": "accepted"}, 400, by="python"),
    patch("a status nobody sets", DRAFT, {"status": "submitted"}, 422, by="python"),
    patch("an unknown one", NOWHERE, {"title": "x"}, 404, by="python"),
    post("validate a draft", DRAFT + "validate"),
    post("validate what passes", PASSED + "validate"),
    post("validate twice", DRAFT + "validate", again=200),
    post("xml of a draft", DRAFT + "generate-xml"),
    post("xml of the little one", PASSED + "generate-xml"),
    post("xml twice", PASSED + "generate-xml", again=200),
    post("submit what passed", PASSED + "submit", again=400),
    post("submit a draft", DRAFT + "submit", None, 400, by="python"),
    post("validate an unknown one", NOWHERE + "validate", None, 404, by="python"),
    delete("delete a submission", DRAFT, leaves={f"DELETE {ONE}": 1}),
    delete("delete twice", DRAFT, again=404),
    delete("delete an unknown one", NOWHERE, 404, by="python"),
    post("validate, an outsider", DRAFT + "validate", None, 404, who="stranger", leaves={}),
]


# A create answers its objects as they were written, not in the order jsonb keeps.
CASES += [
    as_sent(CASES, "a new submission", "metadata", "payload"),
]
