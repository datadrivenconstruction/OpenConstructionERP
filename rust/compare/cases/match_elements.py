"""Matching elements: stored templates, prompts and the models of a project."""

import json
from datetime import UTC, datetime, timedelta

from kit import UNKNOWN, Case, Reader, World

ROOT = "/api/v1/match-elements/"
TEMPLATE, PROMPT, MODEL = "oe_match_elements_template", "oe_match_elements_prompt_template", "oe_bim_model"
SESSION = "oe_match_elements_session"
TABLES = [SESSION, TEMPLATE, PROMPT, MODEL, "oe_costs_item"]
SESSIONS = [f"7c5e0000-0000-4000-800d-0000000002{at:02d}" for at in range(5)]
MADE = "7c5e0000-0000-4000-800d-0000000000{:02d}"
START = datetime(2026, 5, 6, 7, 8, 9, 1200, tzinfo=UTC)
PROMPTS = [MADE.format(at) for at in range(3)]


async def seed(world: World) -> None:
    await _system_prompts(world)
    for at, owner in enumerate(("ann", "ann", "ben")):
        await world.add(
            "oe_costs_item",
            id=MADE.format(30 + at),
            code=f"MATCH {at}",
            description="wall",
            descriptions="{}",
            unit="m2",
            rate="1.50",
            currency="EUR",
            source="compare",
            region="DE_BERLIN",
            classification="{}",
            components="[]",
            tags="[]",
            metadata="{}",
            is_active=True,
        )
        await world.add(
            TEMPLATE,
            id=MADE.format(40 + at),
            tenant_id=None,
            signature=f"sig-{at}",
            label=None if at == 1 else f"Wand {at} ü",
            cwicr_position_id=MADE.format(30 + at),
            source_fields=json.dumps(["type", "Ø"] if at else []),
            use_count=at * 3,
            last_used_at=START if at % 2 else None,
            created_by=world.people[owner],
            metadata=json.dumps({}),
            created_at=START + timedelta(minutes=at),
        )
    for at, (system, owner) in enumerate(((True, None), (False, "ann"), (False, "ben"))):
        await world.add(
            PROMPT,
            id=PROMPTS[at],
            key=f"prompt-{at}",
            name=f"Prompt {at}",
            description=None if at else "ü",
            system_prompt="",
            user_template="{element}",
            allowed_providers=None,
            version=at + 1,
            is_system=system,
            created_by=None if owner is None else world.people[owner],
            forked_from_id=PROMPTS[0] if at == 1 else None,
            created_at=START + timedelta(minutes=at),
        )
    for at, place in enumerate(("shared", "shared", "foreign")):
        await world.add(
            MODEL,
            project_id=world.projects[place],
            name=f"Model {at}",
            model_format=None if at else "ifc",
            version="1",
            status="ready" if at else "",
            element_count=at * 100,
            storey_count=at,
            metadata=json.dumps({}),
            created_at=START + timedelta(minutes=at),
        )
    await sessions(world)
    await world.add(
        PROMPT,
        id=VERSIONED,
        key="match.cost_agent",
        name="Cost agent",
        system_prompt="s",
        user_template="u",
        version=4,
        is_system=False,
        created_by=world.people["ann"],
        created_at=START - timedelta(minutes=1),
    )


async def sessions(world: World) -> None:
    for at, place in enumerate(("shared", "shared", "shared", "foreign", "shared")):
        await world.add(
            SESSION,
            id=SESSIONS[at],
            project_id=world.projects[place],
            source="bim" if at else "design",
            name=None if at == 2 else f"Run {at} ü",
            group_by=json.dumps(["ifc_class", "material"] if at == 0 else []),
            filters=json.dumps({"level": ["EG", 1]} if at == 0 else {}),
            excluded_categories=json.dumps(["Openings"] if at == 0 else []),
            auto_confirm_threshold=("0.95", "0.5", "1", "0.88", "0")[at],
            use_net_quantities=at % 2 == 0,
            catalogue_id=MADE_CATALOGUE if at == 1 else None,
            metadata=json.dumps({"catalogue_region": (" DE_BERLIN " if at < 2 else "  ")} if at < 3 else {}),
            is_archived=at == 4,
            construction_stage="06_Superstructure" if at == 0 else None,
            last_active_at=datetime(2026, 5, 6, 7, 8, 9, tzinfo=UTC) if at % 2 == 0 else None,
        )


MADE_CATALOGUE = "7c5e0000-0000-4000-800d-000000000300"
VERSIONED = MADE.format(50)


def size(count: int):
    return lambda body: len(body) == count


PROMPT_AT = ROOT + "prompt-templates/{}"
MODELS = ROOT + "projects/{}/bim-models"
CASES = [
    Case("own templates", ROOT + "templates", check=size(2)),
    Case("templates of another person", ROOT + "templates", who="ben", check=size(1)),
    Case("every template", ROOT + "templates", who="admin", check=size(3)),
    Case("templates, no sign-in", ROOT + "templates", who=None, expect=401),
    Case("system prompt", PROMPT_AT.format(PROMPTS[0])),
    Case("own prompt", PROMPT_AT.format(PROMPTS[1])),
    Case("prompt of another person", PROMPT_AT.format(PROMPTS[2]), expect=404, by="python"),
    Case("unknown prompt", PROMPT_AT.format(UNKNOWN), expect=404, by="python"),
    Case("prompt, no sign-in", PROMPT_AT.format(PROMPTS[0]), who=None, expect=401),
    Case("models", MODELS.format("{shared}"), check=size(2)),
    Case("models of a foreign project", MODELS.format("{foreign}"), who="stranger", expect=404),
    Case("models, no sign-in", MODELS.format("{shared}"), who=None, expect=401),
]
SESSION_AT = "/api/v1/match-elements/sessions/{}"
CASES += [
    *(Case(f"session {at}", SESSION_AT.format(SESSIONS[at])) for at in (0, 1, 2, 4)),
    Case("session of a foreign project", SESSION_AT.format(SESSIONS[3]), who="stranger", expect=404),
    Case("session, no sign-in", SESSION_AT.format(SESSIONS[0]), who=None, expect=401),
    Case("unknown session", SESSION_AT.format("00000000-0000-4000-8000-000000000000"), expect=404, by="python"),
]
EMPTY = [Case("no models", MODELS.format("{shared}"), check=size(0))]
BASE = {
    "/api/v1/match-elements/sessions/{session_id}": SESSION_AT.format(SESSIONS[0]),
    "/api/v1/match-elements/prompt-templates/{template_id}": PROMPT_AT.format(PROMPTS[0]),
}

# The writes.

PROMPTS_PATH = ROOT + "prompt-templates"
ONE_PROMPT = ROOT + "prompt-templates/{template_id}"
ONE_TEMPLATE = ROOT + "templates/{template_id}"
LOOKUP = ROOT + "templates/lookup"
TOUCH_PATH = "/api/v1/match-elements/sessions/{session_id}/touch"
_NEW = {"key": "match.cost_agent", "name": "Mine", "user_template": "{element}"}
BODY = {
    f"POST {PROMPTS_PATH}": _NEW,
    f"PATCH {ONE_PROMPT}": {"name": "neu"},
    f"POST {LOOKUP}": {"signatures": ["sig-0"]},
}
_OWN = PROMPT_AT.format(PROMPTS[1])
_SYSTEM, _BENS = PROMPT_AT.format(PROMPTS[0]), PROMPT_AT.format(PROMPTS[2])
_MINE, _THEIRS = ROOT + "templates/" + MADE.format(40), ROOT + "templates/" + MADE.format(42)
BASE |= {
    f"PATCH {ONE_PROMPT}": _OWN,
    f"DELETE {ONE_PROMPT}": _OWN,
    f"DELETE {ONE_TEMPLATE}": _MINE,
    f"POST {TOUCH_PATH}": SESSION_AT.format(SESSIONS[0]) + "/touch",
}
_AUTHOR = Reader(("ann",), refused=404, admin=False)
READERS = {f"PATCH {ONE_PROMPT}": _AUTHOR, f"DELETE {ONE_PROMPT}": _AUTHOR}
GERMAN = {"Accept-Language": "de"}
WRITTEN, SEEN = f"UPDATE {PROMPT}", f"UPDATE {SESSION}"


def make(name: str, body: dict, expect: int = 201, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {f"INSERT {PROMPT}": 1} if expect == 201 else {})
    return Case(name, PROMPTS_PATH, method="POST", body=body, expect=expect, **how)


def change(name: str, path: str, body: dict, expect: int = 200, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {WRITTEN: 1} if expect == 200 else {})
    return Case(name, path, method="PATCH", body=body, expect=expect, **how)


def drop(name: str, path: str, table: str, expect: int = 204, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {f"DELETE {table}": 1} if expect == 204 else {})
    return Case(name, path, method="DELETE", expect=expect, **how)


def look(name: str, signatures: list, **how) -> Case:  # noqa: ANN003
    how.setdefault("expect", 200)
    how.setdefault("leaves", {})
    return Case(name, LOOKUP, method="POST", body={"signatures": signatures}, **how)


def touch(name: str, session: str, expect: int = 204, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {SEEN: 1} if expect == 204 else {})
    return Case(name, SESSION_AT.format(session) + "/touch", method="POST", expect=expect, **how)


CASES += [
    make(
        "prompt: every field",
        {
            **_NEW,
            "key": "group.key_picker",
            "name": " Ü ",
            "description": "d",
            "system_prompt": "s",
            "allowed_providers": "a,b",
            "forked_from_id": PROMPTS[0],
        },
    ),
    make("prompt: the next version", _NEW, check=lambda body: body["version"] == 5),
    make("prompt: a first version", _NEW, who="ben", check=lambda body: body["version"] == 1),
    make("prompt: two names", _NEW, again=409, leaves={f"INSERT {PROMPT}": 1}),
    make("prompt: a key nobody asks for", {**_NEW, "key": "x"}, 400, by="python"),
    make("prompt: a name too long", {**_NEW, "name": "n" * 300}, 0, by="python", leaves=None),
    make("prompt: no text", {"key": "match.cost_agent", "name": "x"}, 422, by="python"),
    change(
        "prompt change: every field",
        _OWN,
        {
            "name": "neu",
            "description": "d",
            "system_prompt": "s",
            "user_template": "u",
            "allowed_providers": "p",
        },
    ),
    change("prompt change: nothing sent", _OWN, {}),
    change("prompt change: nulls", _OWN, {"description": None, "allowed_providers": None}),
    change("prompt change: twice", _OWN, {"name": "neu"}, again=200, leaves={WRITTEN: 2}),
    change("prompt change: no name", _OWN, {"name": None}, 0, by="python", leaves=None),
    change("prompt change: a system prompt", _SYSTEM, {"name": "x"}, 403),
    change("prompt change: a system prompt, German", _SYSTEM, {"name": "x"}, 403, headers=GERMAN),
    change("prompt change: of another person", _BENS, {"name": "x"}, 404, by="python"),
    change("prompt change: unknown", PROMPT_AT.format(UNKNOWN), {"name": "x"}, 404, by="python"),
    drop("prompt delete: own", _OWN, PROMPT),
    drop("prompt delete: twice", _OWN, PROMPT, again=204),
    drop("prompt delete: at once", _OWN, PROMPT, together=3, statuses=(204,), leaves=None),
    drop("prompt delete: unknown", PROMPT_AT.format(UNKNOWN), PROMPT, leaves={}),
    drop("prompt delete: a system prompt", _SYSTEM, PROMPT, 403),
    drop("prompt delete: a system prompt, German", _SYSTEM, PROMPT, 403, headers=GERMAN),
    drop("prompt delete: of another person", _BENS, PROMPT, 404, by="python"),
    drop("template delete: own", _MINE, TEMPLATE),
    drop("template delete: of another person", _THEIRS, TEMPLATE, leaves={}),
    drop("template delete: by an administrator", _THEIRS, TEMPLATE, who="admin"),
    drop("template delete: unknown", ROOT + "templates/" + UNKNOWN, TEMPLATE, leaves={}),
    drop("template delete: twice", _MINE, TEMPLATE, again=204),
    drop("template delete: at once", _MINE, TEMPLATE, together=3, statuses=(204,), leaves=None),
    look("lookup: own", ["sig-0", "sig-2", "none"], check=lambda body: list(body["matches"]) == ["sig-0"]),
    look(
        "lookup: of another person",
        ["sig-0", "sig-2"],
        who="ben",
        check=lambda body: list(body["matches"]) == ["sig-2"],
    ),
    look("lookup: an administrator", ["sig-1"], who="admin", check=lambda body: list(body["matches"]) == ["sig-1"]),
    look("lookup: nothing asked", []),
    look("lookup: twice", ["sig-0"], again=200),
    look("lookup: at once", ["sig-0"], together=3),
    look("lookup: not a text", [1], expect=422, by="python"),
    touch("touch: a session", SESSIONS[0]),
    touch("touch: never seen", SESSIONS[1]),
    touch("touch: twice", SESSIONS[0], again=204, leaves={SEEN: 2}),
    touch("touch: at once", SESSIONS[0], together=3),
    touch("touch: unknown", UNKNOWN, 404),
    touch("touch: unknown, German", UNKNOWN, 404, headers=GERMAN),
    touch("touch: of a foreign project", SESSIONS[3], 404, who="stranger"),
    touch("touch: by someone outside", SESSIONS[0], 404, who="stranger"),
]

# ── The list of prompts ──────────────────────────────────────────────────────

_LIST = ROOT + "prompt-templates"
_SYSTEM = (
    ("schema.header_aggregation", "Header aggregation (sum / mean / first)"),
    ("filter.building_classifier", "Building vs non-building filter"),
    ("group.key_picker", "Group-by key picker"),
    ("match.cost_agent", "AI cost agent"),
)


async def _system_prompts(world: World) -> None:
    for at, (key, name) in enumerate(_SYSTEM):
        await world.add(
            PROMPT, id=MADE.format(90 + at), key=key, name=name, system_prompt="s", user_template="t", is_system=True
        )


CASES += [
    Case("prompts", _LIST),
    Case("prompts of one stage", _LIST + "?key=prompt-1"),
]

# ── Suggested symbols ────────────────────────────────────────────────────────

_SYMBOLS = ROOT + "suggest-symbols"


def _symbols(name: str, body: dict, expect: int = 200, **how) -> Case:  # noqa: ANN003
    return Case(name, _SYMBOLS, method="POST", body=body, expect=expect, leaves={}, **how)


CASES += [
    _symbols(
        "symbols of a door",
        {"category": "Door", "quantities": {"height_m": 2.1, "width": "0.9 m"}, "properties": {"ifc_class": "IfcDoor"}},
    ),
    _symbols(
        "symbols of a wall",
        {
            "category": "IfcWallStd",
            "quantities": {"length": 12, "height": 3, "area_m2": 36, "volume_m3": 8.64},
            "properties": {"is_loadbearing": True, "material": "Concrete  C30/37"},
        },
    ),
    _symbols("symbols of a pipe", {"quantities": {"nominal_size_mm": 100, "height": 3}, "top_k": 2}),
    _symbols("symbols above a floor", {"category": "beam", "min_confidence": 0.3}),
    _symbols("symbols of nothing", {}),
    _symbols("symbols, too many asked", {"top_k": 21}, 422, by="python"),
    _symbols("symbols of a letter beyond ASCII", {"category": "Stütze"}, by="python"),
    _symbols("symbols, no sign-in", {}, 401, who=None),
]
