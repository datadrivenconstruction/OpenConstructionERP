"""Authority submissions: the generated rows."""

import json
from dataclasses import replace

from generated.authority_submission import CASES as WRITTEN
from generated.authority_submission import ROWS
from kit import UNKNOWN, Case, World, put

ROOT = "/api/v1/authority-submission/"
PROFILE = ROWS["oe_authority_submission_profile"][0]["id"]
SUBMISSIONS = ROOT + "submissions/?project_id={shared}"

TABLES = ["oe_authority_submission_submission", "oe_authority_submission_profile"]


SHAPED, LISTED, WRONG, FOREIGN = (f"5c1d0000-0000-4000-8000-00000000000{at}" for at in range(4))
RENDER = ROOT + "submissions/{}/render"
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
    await put(world, ROWS)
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

CASES = [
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
]
