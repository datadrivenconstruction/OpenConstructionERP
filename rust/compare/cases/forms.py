"""Forms: library, categories and submissions."""

from datetime import UTC, datetime, timedelta

from kit import Case, World

TABLES = ["oe_forms_submission", "oe_forms_template"]
ROOT = "/api/v1/forms/"
TEMPLATES = ROOT + "templates"
SUBMISSIONS = ROOT + "submissions?project_id={shared}"
CATEGORIES = ROOT + "categories"
START = datetime(2026, 1, 1, tzinfo=UTC)
FIELDS = '[{"key": "h", "type": "section", "label": "Kopf"}, {"key": "a", "type": "text"}, {"key": "b"}]'


async def seed(world: World) -> None:
    async def template(i: int, project: str | None, category: str, status: str, name: str) -> str:
        return await world.add(
            "oe_forms_template",
            project_id=world.projects[project] if project else None,
            name=name,
            description="Gerüst prüfen" if i == 1 else None,
            category=category,
            status=status,
            fields_data=FIELDS if i else "[]",
            tags='["tägl."]' if i else "[]",
            is_seed=i == 0,
            created_at=START + timedelta(minutes=i),
        )

    world.objects["library"] = await template(0, None, "safety", "published", "Alpha")
    world.objects["local"] = await template(1, "shared", "quality", "draft", "Beta")
    await template(2, None, "safety", "draft", "Gamma")
    world.objects["far"] = await template(3, "foreign", "custom", "published", "Delta")
    for i, status in enumerate(["draft", "completed", "draft"]):
        submission = await world.add(
            "oe_forms_submission",
            project_id=world.projects["shared"],
            template_id=world.objects["library"] if i < 2 else world.objects["local"],
            submission_number=f"FS-{i:03}",
            template_name="Alpha" if i < 2 else "Beta",
            template_category="safety" if i < 2 else "quality",
            template_version=1,
            template_snapshot=FIELDS,
            answers_data='{"a": "Ja", "n": 3}' if i else "{}",
            status=status,
            completed_at="2026-01-02T10:00:00+00:00" if status == "completed" else None,
            title="Kontrolle" if i else None,
            created_at=START + timedelta(minutes=i),
        )
        world.objects[f"sub{i}"] = submission


#: Nothing here can be asked before there are rows to name.
EMPTY: list[Case] = []

CASES = [
    Case("the library", TEMPLATES, check=lambda body: [t["name"] for t in body] == ["Alpha", "Gamma"]),
    Case("with a project", TEMPLATES + "?project_id={shared}", check=lambda body: len(body) == 3),
    Case("one category", TEMPLATES + "?category=safety&status=draft", check=lambda body: len(body) == 1),
    Case(
        "a search",
        TEMPLATES + "?project_id={shared}&q=%20GER%C3%9CST%20",
        check=lambda body: [t["field_count"] for t in body] == [2],
    ),
    Case("a blank search", TEMPLATES + "?q=%20", check=lambda body: len(body) == 2),
    Case("a page", TEMPLATES + "?limit=1&offset=1", check=lambda body: len(body) == 1),
    Case("too large a page", TEMPLATES + "?limit=201", expect=422, by="python"),
    Case("a foreign project", TEMPLATES + "?project_id={foreign}", expect=404, by="python"),
    Case("counts of the library", CATEGORIES, check=lambda body: body[0]["template_count"] == 2),
    Case("counts with a project", CATEGORIES + "?project_id={shared}", check=lambda body: len(body) == 6),
    Case("counts of a foreign project", CATEGORIES + "?project_id={foreign}", expect=404, by="python"),
    Case("a template of a project", TEMPLATES + "/{local}", check=lambda body: len(body["fields"]) == 3),
    Case("a template of the library", TEMPLATES + "/{library}", who="stranger", check=lambda body: body["is_seed"]),
    Case("a template of a foreign project", TEMPLATES + "/{far}", expect=404, by="python"),
    Case("an unknown template", TEMPLATES + "/{nothing}", expect=404, by="python"),
    Case("submissions, newest first", SUBMISSIONS, check=lambda body: body[0]["submission_number"] == "FS-002"),
    Case("completed ones", SUBMISSIONS + "&status=completed", check=lambda body: len(body) == 1),
    Case(
        "of a category and a template",
        SUBMISSIONS + "&category=safety&template_id={library}",
        check=lambda body: len(body) == 2,
    ),
    Case("a page of submissions", SUBMISSIONS + "&limit=1&offset=1", check=lambda body: len(body) == 1),
    Case("no submissions", ROOT + "submissions?project_id={own}", who="lead", check=lambda body: body == []),
    Case("one submission", ROOT + "submissions/{sub1}", check=lambda body: body["answers"]["a"] == "Ja"),
    Case("an unknown submission", ROOT + "submissions/{nothing}", expect=404, by="python"),
]
