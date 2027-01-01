"""Matching elements: stored templates, prompts and the models of a project."""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from kit import UNKNOWN, Case, Reader, World

ROOT = "/api/v1/match-elements/"
TEMPLATE, PROMPT, MODEL = "oe_match_elements_template", "oe_match_elements_prompt_template", "oe_bim_model"
SESSION, GROUP = "oe_match_elements_session", "oe_match_elements_group"
DRAWN = "oe_takeoff_cad_session"
TABLES = [SESSION, GROUP, TEMPLATE, PROMPT, MODEL, "oe_costs_item"]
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
    await sources(world)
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
            created_at=START + timedelta(minutes=at),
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

# ── What a session matches, its groups and its settings ──────────────────────

TEXTS, BILL, PRINTED, DRAWING, MODELLED, BARE = (MADE.format(at) for at in range(60, 66))
#: The source, the project, what it is grouped by and what it was given.
_SOURCES = {
    TEXTS: (
        "text",
        "shared",
        ["category", "raw_text"],
        {
            "text_inputs": [
                "  Mauerwerk 24 cm ",
                {"text": "Dach  Ü", "category": "Roofs", "stage": "07_Envelope"},
                {"raw_text": "Estrich", "ifc_class": "IfcSlab", "project_country": "DE"},
                " ",
                5,
            ]
        },
    ),
    BILL: (
        "boq",
        "shared",
        ["category"],
        {
            "catalogue_region": "DE_BERLIN",
            "boq_rows": [
                {
                    "id": "a",
                    "category": "IfcWall",
                    "ifc_class": "IfcWall",
                    "description": "Wand 240mm",
                    "unit": "m³",
                    "qty": "12,5 m3",
                    "code": " 03.1 ",
                },
                {
                    "row_id": "b",
                    "section": "Walls",
                    "ifc_class": "IfcWallStandardCase",
                    "description": "Wand 240 mm",
                    "unit": "m2",
                    "quantity": 20,
                },
                {"name": " Tür ", "uom": "Stk", "qty": 3, "category": "Doors", "supplier": "x"},
                {"description": "Stahl", "unit": "t", "qty": 1.25, "category": "IfcWall"},
                {"description": "pauschal", "qty": 0, "ifc_class": "Wand"},
                "no row",
            ],
        },
    ),
    PRINTED: (
        "pdf",
        "shared",
        ["page", "description"],
        {"pdf_rows": [{"description": "Beton C30/37 12m2", "page": 2, "qty": 2.5, "unit": "M 3"}, {"text": "x"}]},
    ),
    DRAWING: ("dwg", "mine", [], {}),
    MODELLED: ("text", "foreign", [], {"text_inputs": ["a"]}),
    BARE: ("boq", "shared", [], {}),
}
_DRAWN = [
    {"id": 1, "Category": "Walls", "Layer": "A-WALL", "Area": "2,5 m²", "area (m2)": 1, "Length": 3},
    {"element type": "Block", "Block Name": "D1", "count": 2, "Colour": "red", "level": None},
    {"guid": "", "category": "", "type": "T", "volume": "-"},
    5,
    {"category": "Block", "perimeter": "ca 7 m"},
]
WALLS, WALLS_TOO, DOORS = "category:IfcWall", "category:Walls", "category:Doors"
SLAB, FOREIGN_MONEY = "ifc_class:IfcSlab|level:EG|type_name:slab", "ifc_class:IfcOpeningElement|material:None"
_CANDIDATE = {"id": MADE.format(30), "code": "MATCH 0", "unit": "m2", "unit_rate": 2, "score": 0.81, "extra": [1]}
_FULL = {
    **_CANDIDATE,
    "description": "wall ü",
    "currency": "EUR",
    "vector_score": 0.5,
    "boosts_applied": {"unit": 1},
    "confidence_band": "high",
    "reasoning": "r",
    "region_code": "DE",
    "source": "cwicr",
    "language": "de",
    "classification": {"din276": "330"},
}


async def sources(world: World) -> None:
    for at in ("shared", "mine"):
        await world.db.execute(
            "UPDATE oe_projects_project SET currency = 'EUR', region = 'DE', fx_rates = $2::text::json WHERE id = $1",
            world.projects[at],
            json.dumps([{"code": "USD", "rate": "0.5"}]),
        )
    of_model = await world.db.fetchval(f"SELECT id FROM {MODEL} WHERE project_id = $1", world.projects["foreign"])
    for at, (id, (source, place, fields, metadata)) in enumerate(_SOURCES.items()):
        await world.add(
            SESSION,
            id=id,
            project_id=world.projects[place],
            bim_model_id=of_model if id == MODELLED else None,
            source=source,
            name=source,
            group_by=json.dumps(fields),
            filters="{}",
            excluded_categories="[]",
            auto_confirm_threshold="0.9",
            use_net_quantities=True,
            metadata=json.dumps(metadata),
            is_archived=False,
            last_active_at=START + timedelta(hours=1 + at),
            created_at=START + timedelta(hours=at),
        )
    await world.add(
        DRAWN,
        session_id="match-elements",
        user_id="",
        created_by="",
        filename="plan.dwg",
        file_format="dwg",
        element_count=len(_DRAWN),
        extraction_time=1.0,
        project_id=world.projects["mine"],
        is_permanent=True,
        expires_at=START + timedelta(days=3650),
        elements_data=json.dumps(_DRAWN),
        columns_metadata="{}",
        created_at=START + timedelta(days=90),
    )
    for at, (rate, currency, unit) in enumerate((("250", "usd", "100 м3"), ("7", "CHF", "m2"))):
        await world.add(
            "oe_costs_item",
            id=MADE.format(33 + at),
            code=f"MATCH {3 + at}",
            description="abroad",
            descriptions="{}",
            unit=unit,
            rate=rate,
            currency=currency,
            source="compare",
            region="DE_BERLIN",
            classification="{}",
            components="[]",
            tags="[]",
            metadata="{}",
            is_active=True,
        )
    both = {"gross_area_m2": 10, "net_area_m2": 10.0, "area_m2": 10, "count": 2}
    for at, (key, status, ids, more) in enumerate(
        (
            (
                WALLS,
                "suggested",
                ["a", "boq:3"],
                {"methods": json.dumps({"vector": [_FULL, _CANDIDATE], "llm": None}), "confidence": "0.7"},
            ),
            (WALLS_TOO, "confirmed", ["b"], {"confidence": "0.5", "confirmed_at": START}),
            (DOORS, "unmatched", ["boq:2"], {"chosen_unit": "pcs"}),
            (
                SLAB,
                "applied",
                ["x1", "x2"],
                {"chosen_unit": "m2", "chosen_candidate_id": MADE.format(30), "quantities": json.dumps(both)},
            ),
            (
                FOREIGN_MONEY,
                "applied",
                ["x3"],
                {"chosen_unit": "m3", "chosen_candidate_id": MADE.format(33), "quantities": '{"volume_m3": 4}'},
            ),
            (
                "material:no rate",
                "applied",
                ["x4"],
                {"chosen_unit": "m2", "chosen_candidate_id": MADE.format(34), "quantities": '{"area_m2": 4}'},
            ),
            (
                "material:another measure",
                "applied",
                ["x5"],
                {"chosen_unit": "m", "chosen_candidate_id": MADE.format(30), "quantities": '{"length_m": 4}'},
            ),
        )
    ):
        values = {"methods": "{}", "quantities": '{"count": 1.0}', "metadata": "{}"} | more
        await world.add(
            GROUP,
            id=MADE.format(70 + at),
            session_id=BILL,
            group_key=key,
            signature=None if at == 1 else "0" * 40,
            element_ids=json.dumps(ids),
            element_count=len(ids),
            status=status,
            created_at=START + timedelta(minutes=at),
            **values,
        )


async def leave(world: World) -> None:
    await world.db.execute(f"DELETE FROM {DRAWN} WHERE session_id = 'match-elements'")


_ONE = "/api/v1/match-elements/sessions/{session_id}"
_ALL = ROOT + "sessions"
_LISTED = _ALL + "?project_id={shared}"
_DETAIL = SESSION_AT.format(BILL)
BASE |= {
    _ALL: _LISTED,
    _ONE + "/attributes": _DETAIL + "/attributes",
    _ONE + "/categories": _DETAIL + "/categories",
    f"PATCH {_ONE}": _DETAIL,
    f"POST {_ONE}/groups/split": _DETAIL + "/groups/split",
    f"POST {_ONE}/groups/merge": _DETAIL + "/groups/merge",
    f"POST {_ONE}/no-match": _DETAIL + "/no-match",
}
QUERY = {
    f"POST {_ONE}/groups/split": "?group_key=" + quote(WALLS),
    f"POST {_ONE}/groups/merge": "?group_key=" + quote(WALLS),
}
BODY |= {
    f"PATCH {_ONE}": {"name": "neu"},
    f"POST {_ONE}/groups/split": {"new_group_key": "neu", "element_ids": ["a"]},
    f"POST {_ONE}/groups/merge": {"other_group_key": WALLS_TOO},
    f"POST {_ONE}/no-match": {"group_key": WALLS, "action": "tbd"},
}


def offered(name: str, session: str, what: str, expect: int = 200, **how) -> Case:  # noqa: ANN003
    return Case(name, SESSION_AT.format(session) + what, expect=expect, **how)


def keys(*wanted: str):  # noqa: ANN201
    return lambda body: [row["key"] for row in body] == list(wanted)


def counted(*wanted: tuple[str, str, int]):  # noqa: ANN201
    return lambda body: [(row["category"], row["display_label"], row["count"]) for row in body] == list(wanted)


def valued(body: list) -> bool:
    (bill,) = (row for row in body if row["id"] == BILL)
    numbers = bill["group_count"], bill["confirmed_count"], bill["applied_count"]
    return (bill["total_value"], bill["currency"], *numbers) == ("20.00", "EUR", 7, 1, 4)


CASES += [
    Case("sessions of a project", _LISTED, check=valued),
    Case("sessions with the archived ones", _LISTED + "&include_archived=true", check=size(8)),
    Case("the last two sessions", _LISTED + "&limit=2", check=size(2)),
    Case("no session asked for", _LISTED + "&limit=0", check=size(0)),
    Case("sessions, a limit below zero", _LISTED + "&limit=-1", expect=0, by="python"),
    Case("sessions of a project for an administrator", _LISTED, who="admin", check=valued),
    Case("sessions of a foreign project", _ALL + "?project_id={foreign}", who="stranger", expect=404),
    Case("sessions of a model", _ALL + "?project_id={foreign}", who="ben", by="python", check=size(2)),
    Case("sessions of no project", _ALL, expect=422, by="python"),
    offered("attributes of texts", TEXTS, "/attributes"),
    offered(
        "attributes of a bill",
        BILL,
        "/attributes",
        check=keys(
            *("category", "section", "ifc_class", "description", "unit", "code", "id", "name", "row_id"),
            *("supplier", "uom"),
        ),
    ),
    offered("attributes of a printed bill", PRINTED, "/attributes"),
    offered("attributes of a drawing", DRAWING, "/attributes"),
    offered("attributes of a bill without rows", BARE, "/attributes", check=size(4)),
    offered("attributes of a design", SESSIONS[0], "/attributes", 0, by="python"),
    offered("attributes of a session of a model", MODELLED, "/attributes", who="ben", by="python"),
    offered("attributes of an unknown session", UNKNOWN, "/attributes", 404),
    offered("attributes from outside", BILL, "/attributes", 404, who="stranger"),
    offered("categories of texts", TEXTS, "/categories", check=counted(("Text", "Text", 2), ("Roofs", "Roof", 1))),
    offered(
        "categories of a bill",
        BILL,
        "/categories",
        check=counted(("IfcWall", "Wall", 2), ("Walls", "Wall", 1), ("Doors", "Door", 1), ("BoQ", "BoQ", 1)),
    ),
    offered("categories of a printed bill", PRINTED, "/categories", check=counted(("PDF", "PDF", 2))),
    offered("categories of a drawing", DRAWING, "/categories"),
    offered("categories of a bill without rows", BARE, "/categories", check=size(0)),
    offered("categories of an unknown session", UNKNOWN, "/categories", 404),
    offered("categories from outside", BILL, "/categories", 404, who="stranger"),
]


def patch(name: str, session: str, body: dict, expect: int = 200, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", {SEEN: 1} if expect == 200 else {})
    return Case(name, SESSION_AT.format(session), method="PATCH", body=body, expect=expect, **how)


def act(name: str, what: str, body: dict, expect: int = 200, key: str | None = WALLS, **how) -> Case:  # noqa: ANN003
    how.setdefault("leaves", None if expect == 200 else {})
    path = _DETAIL + what + ("" if key is None else "?group_key=" + quote(key))
    return Case(name, path, method="POST", body=body, expect=expect, **how)


def has(**wanted):  # noqa: ANN003, ANN201
    return lambda body: all(body[name] == value for name, value in wanted.items())


_REGROUPED = {SEEN: 1, f"DELETE {GROUP}": 2, f"UPDATE {GROUP}": 1, f"INSERT {GROUP}": 3}
CASES += [
    patch(
        "settings: all that leave the groups",
        SESSIONS[0],
        {
            "name": " Ü ",
            "auto_confirm_threshold": 0.875,
            "catalogue_id": MADE_CATALOGUE.upper(),
            "is_archived": True,
            "construction_stage": "09_MEP",
        },
        check=has(name=" Ü ", catalogue_id=MADE_CATALOGUE, is_archived=True, auto_confirm_threshold=0.875),
    ),
    patch("settings: nothing sent", BILL, {}),
    patch("settings: nulls", SESSIONS[0], {"name": None, "filters": None, "construction_stage": None}),
    patch("settings: a region", SESSIONS[1], {"catalogue_id": "FR_PARIS"}, check=has(catalogue_id="FR_PARIS")),
    patch("settings: no catalogue", BILL, {"catalogue_id": ""}, check=has(catalogue_id=None)),
    patch("settings: a whole number", BILL, {"auto_confirm_threshold": 1}, check=has(auto_confirm_threshold=1.0)),
    patch("settings: an id without dashes", BILL, {"catalogue_id": "a" * 32}, by="python"),
    patch("settings: twice", BILL, {"name": "x"}, again=200, leaves={SEEN: 2}),
    patch("settings: at once", BILL, {"name": "x"}, together=3, leaves=None),
    patch("groups: net quantities", BILL, {"use_net_quantities": False}, leaves=_REGROUPED),
    patch("groups: by another field", BILL, {"group_by": ["description", "ifc_class"]}, leaves=None),
    patch("groups: by nothing", BILL, {"group_by": []}, leaves=None),
    patch(
        "groups: some of the rows",
        BILL,
        {"filters": {"unit": ["t", "m2"], "section": []}, "excluded_categories": ["Walls", ""]},
        leaves=None,
    ),
    patch("groups: of texts", TEXTS, {"use_net_quantities": True}, leaves={SEEN: 1, f"INSERT {GROUP}": 3}),
    patch("groups: of a printed bill", PRINTED, {"use_net_quantities": True}, leaves={SEEN: 1, f"INSERT {GROUP}": 2}),
    patch("groups: of a drawing", DRAWING, {"group_by": ["category", "layer", "color"]}, leaves=None),
    patch("groups: twice", BILL, {"use_net_quantities": False}, again=200, leaves=None),
    patch("groups: of a design", SESSIONS[0], {"group_by": ["x"]}, 0, by="python", leaves=None),
    patch("settings: a model", BILL, {"bim_model_id": UNKNOWN}, 0, by="python", leaves=None),
    patch("settings: a share above one", BILL, {"auto_confirm_threshold": 1.5}, 422, by="python"),
    patch("settings: no such stage", BILL, {"construction_stage": "x"}, 422, by="python"),
    patch("settings: an unknown session", UNKNOWN, {"name": "x"}, 404),
    patch("settings: from outside", BILL, {"name": "x"}, 404, who="stranger"),
    patch("settings: as viewer", BILL, {"name": "x"}, 403, who="viewer"),
    act(
        "split: a row",
        "/groups/split",
        {"new_group_key": " category:IfcSlab ", "element_ids": ["boq:3"]},
        check=has(group_key="category:IfcSlab", element_ids=["boq:3"], chosen_unit="kg", status="unmatched"),
        leaves={f"INSERT {GROUP}": 1, f"UPDATE {GROUP}": 1},
    ),
    act("split: rows the source has lost", "/groups/split", {"new_group_key": "n", "element_ids": ["x1"]}, key=SLAB),
    act("split: twice", "/groups/split", {"new_group_key": "n", "element_ids": ["a"]}, again=422),
    act("split: no key", "/groups/split", {"new_group_key": " ", "element_ids": ["a"]}, 422),
    act("split: the same key", "/groups/split", {"new_group_key": WALLS, "element_ids": ["a"]}, 422),
    act("split: a strange row", "/groups/split", {"new_group_key": "n", "element_ids": ["a", "z"]}, 422),
    act("split: no row", "/groups/split", {"new_group_key": "n", "element_ids": []}, 422),
    act("split: every row", "/groups/split", {"new_group_key": "n", "element_ids": ["a", "boq:3"]}, 422),
    act("split: a key that is taken", "/groups/split", {"new_group_key": DOORS, "element_ids": ["a"]}, 409),
    act(
        "split: no such group",
        "/groups/split",
        {"new_group_key": "n", "element_ids": ["a"]},
        404,
        key="none",
        by="python",
    ),
    act("split: no group named", "/groups/split", {"new_group_key": "n", "element_ids": []}, 422, None, by="python"),
    act("split: as viewer", "/groups/split", {"new_group_key": "n", "element_ids": ["a"]}, 403, who="viewer"),
    act(
        "merge: two groups",
        "/groups/merge",
        {"other_group_key": WALLS_TOO},
        check=has(group_key=WALLS, element_count=3, status="suggested", confidence_band="medium"),
        leaves={f"DELETE {GROUP}": 1, f"UPDATE {GROUP}": 1},
    ),
    act(
        "merge: under the key of the other",
        "/groups/merge",
        {"other_group_key": f"{DOORS}, ", "new_group_key": DOORS},
        check=has(group_key=DOORS, element_ids=["a", "boq:3", "boq:2"]),
    ),
    act("merge: twice", "/groups/merge", {"other_group_key": DOORS}, again=404),
    act("merge: no other", "/groups/merge", {"other_group_key": " , "}, 422),
    act("merge: into itself", "/groups/merge", {"other_group_key": f"{DOORS},{WALLS}"}, 422),
    act("merge: others that are missing", "/groups/merge", {"other_group_key": f"x,{DOORS},y"}, 404),
    act("merge: a key that is taken", "/groups/merge", {"other_group_key": DOORS, "new_group_key": SLAB}, 409),
    act("merge: no such group", "/groups/merge", {"other_group_key": DOORS}, 404, key="none", by="python"),
    act("merge: as viewer", "/groups/merge", {"other_group_key": DOORS}, 403, who="viewer"),
]


def without(name: str, action: str, expect: int = 200, group: str = WALLS, **how) -> Case:  # noqa: ANN003
    sent = {
        {"description": "custom_description", "unit": "custom_unit", "rate": "custom_rate"}.get(at, at): how.pop(at)
        for at in ("description", "unit", "rate", "save_to_my_catalogue")
        if at in how
    }
    how.setdefault("leaves", {f"UPDATE {GROUP}": 1} if expect == 200 else {})
    return act(name, "/no-match", {"group_key": group, "action": action, **sent}, expect, None, **how)


_SAVED = {f"UPDATE {GROUP}": 1, "INSERT oe_costs_item": 1}
_KEPT = {"description": " Wand Ü ", "unit": "m2", "save_to_my_catalogue": True}
CASES += [
    without("no match: later", "tbd", check=has(status="tbd", notes="Pending - no good catalogue match")),
    without("no match: later, twice", "tbd", again=200),
    without(
        "no match: a slab with openings", "tbd", group=SLAB, check=has(opening_warning=True, trade="architectural")
    ),
    without("no match: an opening", "tbd", group=FOREIGN_MONEY, check=has(is_subtractive=True)),
    without(
        "no match: an own price",
        "custom",
        description=" Wand Ü ",
        unit="m²",
        rate="12.50",
        check=has(notes="Custom: Wand Ü @ 12.50 m²", confidence="1.0000", chosen_method="custom", status="confirmed"),
    ),
    without("no match: a price in numbers", "custom", rate=7.25, unit="  "),
    without("no match: nothing but the wish", "custom", check=has(notes="Custom: Wall @ 0 pcs")),
    without("no match: kept in the catalogue", "custom", rate=3, **_KEPT, leaves=_SAVED),
    without("no match: kept twice", "custom", rate=3, **_KEPT, again=200, leaves=_SAVED | {f"UPDATE {GROUP}": 2}),
    without(
        "no match: kept at another price",
        "custom",
        rate=3,
        **_KEPT,
        then=(
            (
                "POST",
                _DETAIL + "/no-match",
                {
                    "group_key": DOORS,
                    "action": "custom",
                    "custom_description": "wand ü",
                    "custom_unit": "m2",
                    "custom_rate": 4,
                    "save_to_my_catalogue": True,
                },
                200,
            ),
        ),
        leaves={f"UPDATE {GROUP}": 2, "INSERT oe_costs_item": 1, "UPDATE oe_costs_item": 1},
    ),
    without("no match: a request for quotation", "rfq", 0, by="python", leaves=None),
    without("no match: no such group", "tbd", 404, group="none", by="python"),
    without("no match: no such action", "x", 422, by="python"),
    without("no match: as viewer", "tbd", 403, who="viewer"),
    without("no match: from outside", "tbd", 404, who="stranger"),
]
