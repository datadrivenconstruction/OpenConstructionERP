"""Matching elements: stored templates, prompts and the models of a project."""

import json
from datetime import UTC, datetime, timedelta

from kit import UNKNOWN, Case, World

ROOT = "/api/v1/match-elements/"
TEMPLATE, PROMPT, MODEL = "oe_match_elements_template", "oe_match_elements_prompt_template", "oe_bim_model"
TABLES = [TEMPLATE, PROMPT, MODEL, "oe_costs_item"]
MADE = "7c5e0000-0000-4000-800d-0000000000{:02d}"
START = datetime(2026, 5, 6, 7, 8, 9, 1200, tzinfo=UTC)
PROMPTS = [MADE.format(at) for at in range(3)]


async def seed(world: World) -> None:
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
EMPTY = [Case("no models", MODELS.format("{shared}"), check=size(0))]
BASE = {"/api/v1/match-elements/prompt-templates/{template_id}": PROMPT_AT.format(PROMPTS[0])}
